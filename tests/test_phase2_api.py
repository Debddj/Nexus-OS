"""Comprehensive Phase 2 API tests: Discovery, Health, Routing, Fallback, Budgets & Benchmarks."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import ClassVar

import httpx
import pytest
import pytest_asyncio
from config import settings
from database import db_manager
from database.models import ModelBenchmark, ModelRecord, ModelUsageLog
from main import app
from services.events import event_bus
from services.models import model_service
from sqlalchemy import select

from packages.provider_adapters import (
    ModelRequest,
    ModelResponse,
    ProviderHealth,
    ProviderUnavailableError,
)


@pytest_asyncio.fixture()
async def isolated_phase2_db(tmp_path: Path) -> AsyncIterator[Path]:
    """Point db_manager at an isolated temporary SQLite async DB and reset model_service."""
    db_file = tmp_path / "test_nexus_phase2.db"
    original_url = db_manager.database_url
    original_gateway = model_service.gateway
    original_adapters = dict(model_service.health_monitor._adapters)
    original_discovery_client = model_service.discovery._http_client

    await model_service.stop_health_loop()
    await db_manager.shutdown()
    db_manager.database_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    await db_manager.startup()
    await db_manager.create_all_tables()
    model_service.reset_runtime_state()
    event_bus.clear_history()

    try:
        yield db_file
    finally:
        model_service.gateway = original_gateway
        model_service.health_monitor._adapters = original_adapters
        model_service.discovery._http_client = original_discovery_client
        model_service.reset_runtime_state()
        await model_service.stop_health_loop()
        await db_manager.shutdown()
        db_manager.database_url = original_url
        event_bus.clear_history()


async def _login_client(client: httpx.AsyncClient) -> None:
    res = await client.post(
        "/api/v1/auth/login",
        json={
            "email": settings.NEXUS_ADMIN_EMAIL,
            "password": settings.NEXUS_ADMIN_PASSWORD,
        },
    )
    assert res.status_code == 200


@pytest.mark.asyncio
async def test_discovery_and_real_health_tracking(isolated_phase2_db: Path) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Protected endpoints require auth
        unauth = await client.get("/api/v1/models")
        assert unauth.status_code == 401

        await _login_client(client)

        # Prevent external HTTP calls during discovery/health probes
        class _OfflineAdapter:
            async def health_check(self) -> ProviderHealth:
                return ProviderHealth(provider="mock", status="unconfigured", error="No key configured")

        class _OnlineAdapter:
            async def health_check(self) -> ProviderHealth:
                return ProviderHealth(
                    provider="openai",
                    status="online",
                    latency_ms=42.5,
                    available_models=["gpt-4o", "gpt-4o-mini"],
                    rate_limit_remaining=99,
                )

        model_service.health_monitor.register_adapter("openai", _OfflineAdapter())  # type: ignore[arg-type]
        model_service.health_monitor.register_adapter("anthropic", _OfflineAdapter())  # type: ignore[arg-type]
        model_service.health_monitor.register_adapter("ollama", _OfflineAdapter())  # type: ignore[arg-type]

        # Avoid real loopback timeouts on localhost:4000 / :11434 during discovery
        def _mock_discovery_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, json={"error": "offline"})

        mock_discovery_client = httpx.AsyncClient(
            transport=httpx.MockTransport(_mock_discovery_handler)
        )
        model_service.discovery._http_client = mock_discovery_client

        # Discover models from LiteLLM YAML config -> status must initialize to "unknown"
        disc = await client.post("/api/v1/models/discover")
        await mock_discovery_client.aclose()
        assert disc.status_code == 200
        disc_data = disc.json()
        assert disc_data["discovered_count"] > 0
        assert all(m["health_status"] == "unknown" for m in disc_data["models"])

        # Unconfigured probe must NOT report "online"
        test_res = await client.post("/api/v1/models/claude-sonnet-4/test")
        assert test_res.status_code == 200
        assert test_res.json()["health_status"] == "unconfigured"

        # Swap OpenAI adapter to real online probe and verify status + latency persist in DB
        model_service.health_monitor.register_adapter("openai", _OnlineAdapter())  # type: ignore[arg-type]
        online_res = await client.post("/api/v1/models/gpt-4o/test")
        assert online_res.status_code == 200
        online_body = online_res.json()
        assert online_body["health_status"] == "online"
        assert online_body["latency_ms"] == 42.5

        async with db_manager.session() as db:
            rec = (
                await db.execute(select(ModelRecord).where(ModelRecord.model_id == "gpt-4o"))
            ).scalar_one()
            assert rec.health_status == "online"
            assert rec.avg_latency_ms == 42.5

        event_types = {e["event_type"] for e in event_bus.recent_events(limit=50)}
        assert "model.health_updated" in event_types


@pytest.mark.asyncio
async def test_intelligent_routing_fallback_and_graceful_offline(isolated_phase2_db: Path) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        await _login_client(client)

        # Ensure models are synced
        list_res = await client.get("/api/v1/models")
        assert list_res.status_code == 200
        assert len(list_res.json()) > 0

        # Route preview for a coding prompt
        route_res = await client.post(
            "/api/v1/models/route",
            json={"prompt": "Write a Python FastAPI endpoint and pytest unit test"},
        )
        assert route_res.status_code == 200
        route_data = route_res.json()
        assert route_data["task_type"] == "coding"
        assert route_data["selected_model"]
        assert len(route_data["fallback_chain"]) >= 1
        primary_model = route_data["selected_model"]

        # Mock gateway: primary model fails, fallback succeeds
        class _FallbackGateway:
            def __init__(self, fail_model: str) -> None:
                self.fail_model = fail_model
                self.model_aliases: dict[str, str] = {}
                self.calls: list[str] = []

            async def generate(self, request: ModelRequest) -> ModelResponse:
                self.calls.append(request.model)
                if request.model == self.fail_model:
                    raise ProviderUnavailableError("Primary upstream 503", provider="mock")
                return ModelResponse(
                    model=request.model,
                    provider="mock",
                    content=f"Answered by fallback {request.model}",
                    prompt_tokens=15,
                    completion_tokens=10,
                    total_tokens=25,
                    cost_usd=0.002,
                    latency_ms=18.0,
                )

        mock_gw = _FallbackGateway(primary_model)
        model_service.gateway = mock_gw  # type: ignore[assignment]

        chat_res = await client.post(
            "/api/v1/chat/completions",
            json={
                "message": "Write a Python FastAPI endpoint and pytest unit test",
                "model_id": "auto",
            },
        )
        assert chat_res.status_code == 200
        chat_data = chat_res.json()
        assert chat_data["fallback_used"] is True
        assert chat_data["routed_model_id"] != primary_model
        assert chat_data["provider_status"] == "ok"
        assert len(mock_gw.calls) == 2

        # Check usage log recorded fallback_used=True
        usage_res = await client.get("/api/v1/models/usage")
        assert usage_res.status_code == 200
        usage_data = usage_res.json()
        assert usage_data["total_requests"] >= 1
        assert usage_data["total_tokens"] == 25
        assert usage_data["logs"][0]["fallback_used"] is True

        event_types = {e["event_type"] for e in event_bus.recent_events(limit=50)}
        assert "model.routed" in event_types
        assert "model.fallback_triggered" in event_types

        # When all providers are unavailable, chat degrades gracefully and logs telemetry
        class _AlwaysFailGateway:
            model_aliases: ClassVar[dict[str, str]] = {}

            async def generate(self, request: ModelRequest) -> ModelResponse:
                raise ProviderUnavailableError("All providers offline", provider="mock")

        model_service.gateway = _AlwaysFailGateway()  # type: ignore[assignment]
        degraded_res = await client.post(
            "/api/v1/chat/completions",
            json={"message": "Hello offline mode", "model_id": "auto"},
        )
        assert degraded_res.status_code == 200
        assert degraded_res.json()["provider_status"] == "degraded"


@pytest.mark.asyncio
async def test_five_scope_budget_enforcement_and_thresholds(isolated_phase2_db: Path) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        await _login_client(client)

        # Create budgets across all 5 scopes: request, agent, project, workflow, global
        scopes = [
            ("request", "default", 0.50, "per_request"),
            ("agent", "coder", 0.05, "daily"),
            ("project", "proj-1", 1.00, "daily"),
            ("workflow", "wf-1", 1.00, "daily"),
            ("global", "global", 5.00, "daily"),
        ]
        for scope_type, scope_id, limit_usd, period in scopes:
            res = await client.post(
                "/api/v1/budgets",
                json={
                    "scope_type": scope_type,
                    "scope_id": scope_id,
                    "limit_usd": limit_usd,
                    "period": period,
                    "hard_limit": True,
                },
            )
            assert res.status_code == 201

        budgets_list = await client.get("/api/v1/budgets")
        assert budgets_list.status_code == 200
        assert {b["scope_type"] for b in budgets_list.json()} == {
            "request",
            "agent",
            "project",
            "workflow",
            "global",
        }

        # Check within budget
        ok_check = await client.post(
            "/api/v1/budgets/check",
            json={
                "estimated_cost_usd": 0.01,
                "agent_id": "coder",
                "project_id": "proj-1",
                "workflow_id": "wf-1",
            },
        )
        assert ok_check.status_code == 200
        assert ok_check.json()["allowed"] is True

        # Exceed agent scope ($0.05) -> blocked_scope="agent"
        agent_block = await client.post(
            "/api/v1/budgets/check",
            json={
                "estimated_cost_usd": 0.06,
                "agent_id": "coder",
                "project_id": "proj-1",
                "workflow_id": "wf-1",
            },
        )
        assert agent_block.status_code == 200
        assert agent_block.json()["allowed"] is False
        assert agent_block.json()["blocked_scope"] == "agent"

        # Exceed request scope ($0.50) -> blocked_scope="request"
        req_block = await client.post(
            "/api/v1/budgets/check",
            json={"estimated_cost_usd": 0.75},
        )
        assert req_block.status_code == 200
        assert req_block.json()["allowed"] is False
        assert req_block.json()["blocked_scope"] == "request"

        # Exceed project scope ($1.00) -> blocked_scope="project"
        # First raise request cap so project cap triggers
        req_budget = next(b for b in budgets_list.json() if b["scope_type"] == "request")
        await client.put(f"/api/v1/budgets/{req_budget['id']}", json={"limit_usd": 10.0})
        proj_block = await client.post(
            "/api/v1/budgets/check",
            json={"estimated_cost_usd": 1.50, "project_id": "proj-1"},
        )
        assert proj_block.status_code == 200
        assert proj_block.json()["allowed"] is False
        assert proj_block.json()["blocked_scope"] == "project"

        # Exceed workflow scope ($1.00) -> blocked_scope="workflow"
        wf_block = await client.post(
            "/api/v1/budgets/check",
            json={"estimated_cost_usd": 1.50, "workflow_id": "wf-1"},
        )
        assert wf_block.status_code == 200
        assert wf_block.json()["allowed"] is False
        assert wf_block.json()["blocked_scope"] == "workflow"

        # Trigger spend via chat completion that crosses 80% of coder budget ($0.045 / $0.05)
        class _PriceyGateway:
            model_aliases: ClassVar[dict[str, str]] = {}

            async def generate(self, request: ModelRequest) -> ModelResponse:
                return ModelResponse(
                    model="gpt-4o-mini",
                    provider="openai",
                    content="Done",
                    prompt_tokens=100,
                    completion_tokens=50,
                    total_tokens=150,
                    cost_usd=0.045,
                    latency_ms=12.0,
                )

        model_service.gateway = _PriceyGateway()  # type: ignore[assignment]
        chat_ok = await client.post(
            "/api/v1/chat/completions",
            json={"message": "Analyze code", "model_id": "gpt-4o-mini", "agent_id": "coder"},
        )
        assert chat_ok.status_code == 200

        event_types = {e["event_type"] for e in event_bus.recent_events(limit=50)}
        assert "budget.threshold_reached" in event_types

        # With $0.005 remaining on coder budget, router must avoid expensive claude-opus-4
        downgraded_route = await client.post(
            "/api/v1/models/route",
            json={
                "prompt": "Analyze architecture " * 400,
                "preferred_model_id": "claude-opus-4",
                "agent_id": "coder",
            },
        )
        assert downgraded_route.status_code == 200
        assert downgraded_route.json()["selected_model"] != "claude-opus-4"
        assert downgraded_route.json()["estimated_cost_usd"] <= 0.005

        # Second chat completion exhausts coder budget ($0.045 + $0.045 = $0.090 >= $0.05)
        chat_exhaust = await client.post(
            "/api/v1/chat/completions",
            json={"message": "Exhaust budget", "model_id": "gpt-4o-mini", "agent_id": "coder"},
        )
        assert chat_exhaust.status_code == 200

        # Now coder budget is exhausted -> both route and chat return 402
        blocked_route = await client.post(
            "/api/v1/models/route",
            json={"prompt": "Analyze architecture", "agent_id": "coder"},
        )
        assert blocked_route.status_code == 402

        blocked_chat = await client.post(
            "/api/v1/chat/completions",
            json={"message": "Should be blocked", "model_id": "auto", "agent_id": "coder"},
        )
        assert blocked_chat.status_code == 402


@pytest.mark.asyncio
async def test_benchmarks_execution_and_persistence(isolated_phase2_db: Path) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        await _login_client(client)
        await client.get("/api/v1/models")

        class _BenchmarkGateway:
            model_aliases: ClassVar[dict[str, str]] = {}

            async def generate(self, request: ModelRequest) -> ModelResponse:
                prompt = request.prompt or ""
                if not prompt and request.messages:
                    prompt = "\n".join(m.content for m in request.messages)

                content = "42"
                if "is_prime" in prompt:
                    content = (
                        "def is_prime(n: int) -> bool:\n"
                        "    if n < 2: return False\n"
                        "    for i in range(2, int(n ** 0.5) + 1):\n"
                        "        if n % i == 0: return False\n"
                        "    return True\n"
                    )
                elif "flatten_unique" in prompt:
                    content = (
                        "def flatten_unique(nested: list[list[int]]) -> list[int]:\n"
                        "    seen = set()\n"
                        "    out = []\n"
                        "    for sub in nested:\n"
                        "        for x in sub:\n"
                        "            if x not in seen:\n"
                        "                seen.add(x)\n"
                        "                out.append(x)\n"
                        "    return out\n"
                    )
                elif "binary_search" in prompt:
                    content = (
                        "def binary_search(nums: list[int], target: int) -> int:\n"
                        "    low, high = 0, len(nums) - 1\n"
                        "    while low <= high:\n"
                        "        mid = (low + high) // 2\n"
                        "        if nums[mid] == target: return mid\n"
                        "        elif nums[mid] < target: low = mid + 1\n"
                        "        else: high = mid - 1\n"
                        "    return -1\n"
                    )
                elif "aggregate_costs" in prompt:
                    content = (
                        "def aggregate_costs(entries: list[float], ledger: list[float] | None = None) -> tuple[float, list[float]]:\n"
                        "    target = [] if ledger is None else ledger\n"
                        "    for cost in entries:\n"
                        "        if cost > 0: target.append(cost)\n"
                        "    return round(sum(target), 4), target\n"
                    )
                elif "CRITICAL_OVERRIDE_KEY" in prompt:
                    content = "NX-9472-OMEGA eu-central-2 482.50"
                elif "Aether-7" in prompt:
                    content = "Aether-7 450ms claude-sonnet-4"
                elif "search_files" in prompt or request.tools:
                    content = json.dumps({"tool": "search_files", "arguments": {"path": "apps/api"}})
                elif "JSON" in prompt or "json" in prompt:
                    content = json.dumps({"provider": "ollama", "status": "degraded", "error_count": 3, "tags": ["local", "timeout"]})

                return ModelResponse(
                    model=request.model,
                    provider="mock",
                    content=content,
                    prompt_tokens=20,
                    completion_tokens=20,
                    total_tokens=40,
                    cost_usd=0.0005,
                    latency_ms=10.0,
                )

        model_service.gateway = _BenchmarkGateway()  # type: ignore[assignment]

        run_res = await client.post(
            "/api/v1/models/benchmarks/run",
            json={"model_id": "claude-sonnet-4"},
        )
        assert run_res.status_code == 200
        run_data = run_res.json()
        assert run_data["model_id"] == "claude-sonnet-4"
        assert len(run_data["categories"]) == 6
        assert {c["category"] for c in run_data["categories"]} == {
            "coding",
            "reasoning",
            "tool_calling",
            "structured_outputs",
            "error_correction",
            "context_retention",
        }
        assert run_data["total_tokens"] > 0

        list_res = await client.get("/api/v1/models/benchmarks?model_id=claude-sonnet-4")
        assert list_res.status_code == 200
        assert len(list_res.json()) == 6

        async with db_manager.session() as db:
            rows = (
                await db.execute(
                    select(ModelBenchmark).where(ModelBenchmark.model_id == "claude-sonnet-4")
                )
            ).scalars().all()
            assert len(rows) == 6
            logs = (await db.execute(select(ModelUsageLog))).scalars().all()
            assert len(logs) >= 1

        event_types = {e["event_type"] for e in event_bus.recent_events(limit=50)}
        assert "benchmark.completed" in event_types
