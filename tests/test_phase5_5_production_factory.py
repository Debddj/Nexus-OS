"""Phase 5.5 tests: Stages 1–10 Production-Ready Software Factory validation."""

from __future__ import annotations

import asyncio
import json
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from apps.worker.graphs.nexus_graph import NexusOrchestrationGraph
from apps.worker.graphs.state import NexusState
from apps.worker.orchestration.checkpointer import InMemoryCheckpointer
from apps.worker.orchestration.factory_bridge import UnifiedFactoryExecutionHandler
from apps.worker.runtime import (
    LLM_SPECIALIST_IDS,
    AgentRuntimeContext,
    DynamicAgentExecutor,
    ExecutionManager,
    OutputValidator,
    SpecialistAgentSuite,
)
from apps.worker.workflows import (
    LANGUAGE_ADAPTERS,
    AdvancedQAPipeline,
    BackgroundJobQueue,
    FactoryTask,
    ProjectArtifactManager,
    RepositoryIndexer,
    SoftwareFactoryRunner,
    WorktreeWorkspaceManager,
    detect_project_languages,
)
from packages.agent_registry import build_default_registry
from packages.provider_adapters import (
    ModelProvider,
    ModelRequest,
    ModelResponse,
    ModelStreamChunk,
    ProviderCapabilities,
    ProviderHealth,
)


class _StubGatewayProvider(ModelProvider):
    """Test ModelProvider simulating LiteLLM responses (including invalid-JSON-then-valid retry)."""

    def __init__(self, responses: list[str] | None = None, *, delay: float = 0.0) -> None:
        self.responses = list(responses or [])
        self.calls: list[ModelRequest] = []
        self.delay = delay

    async def generate(self, request: ModelRequest) -> ModelResponse:
        self.calls.append(request)
        if self.delay:
            await asyncio.sleep(self.delay)
        content = self.responses.pop(0) if self.responses else json.dumps({"summary": "ok", "files": {}})
        return ModelResponse(
            content=content,
            model=request.model,
            provider="litellm_stub",
            prompt_tokens=12,
            completion_tokens=8,
            total_tokens=20,
        )

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamChunk]:
        yield ModelStreamChunk(delta="ok", model=request.model, provider="litellm_stub")

    async def health_check(self) -> ProviderHealth:
        return ProviderHealth(provider="litellm_stub", status="online")

    def get_capabilities(self, model_name: str | None = None) -> ProviderCapabilities:
        return ProviderCapabilities(provider="litellm_stub", model_name=model_name or "stub")


@pytest.mark.asyncio
async def test_stage1_runtime_validation_retry_timeout_and_tracking() -> None:
    # Invalid JSON on attempt 1 -> automatic correction retry succeeds on attempt 2
    from pydantic import BaseModel

    class _Simple(BaseModel):
        summary: str

    provider = _StubGatewayProvider(
        responses=["not valid json at all", '```json\n{"summary": "fixed"}\n```']
    )
    mgr = ExecutionManager()
    exec_engine = DynamicAgentExecutor(provider=provider, execution_manager=mgr)

    res = await exec_engine.execute(
        "backend_engineer",
        AgentRuntimeContext(run_id="r1", objective="Say fixed"),
        output_model=_Simple,
        max_validation_retries=1,
    )
    assert res.status == "completed"
    assert res.mode == "llm"
    assert res.attempts == 2
    assert res.output.summary == "fixed"
    assert res.prompt_tokens == 24
    assert len(mgr.list_all(run_id="r1")) == 1

    # Timeout triggers clean timed_out status
    slow = _StubGatewayProvider(delay=1.5)
    res_to = await DynamicAgentExecutor(provider=slow).execute(
        "backend_engineer",
        AgentRuntimeContext(objective="Slow task"),
        timeout_seconds=0.05,
    )
    assert res_to.status == "timed_out"

    # Cancellation blocks execution
    mgr.cancel_run("r_cancel")
    res_c = await exec_engine.execute(
        "backend_engineer",
        AgentRuntimeContext(run_id="r_cancel", objective="Cancelled"),
    )
    assert res_c.status == "cancelled"

    # OutputValidator handles fenced JSON
    assert OutputValidator().validate('```json\n{"summary": "hi"}\n```', _Simple).valid is True


@pytest.mark.asyncio
async def test_stage2_all_11_llm_specialists_registered_and_routed() -> None:
    reg = build_default_registry()
    assert len(LLM_SPECIALIST_IDS) == 11
    for agent_id in LLM_SPECIALIST_IDS:
        assert reg.get(agent_id) is not None

    provider = _StubGatewayProvider(
        responses=[
            json.dumps({"summary": "Research ok", "recommendations": ["FastAPI"], "tradeoffs": []})
        ]
    )
    suite = SpecialistAgentSuite(DynamicAgentExecutor(provider=provider))
    out = await suite.research("Best Python API framework")
    assert out.status == "completed"
    assert out.mode == "llm"
    assert out.output.recommendations == ["FastAPI"]
    assert len(provider.calls) == 1


@pytest.mark.asyncio
async def test_stage3_unified_central_intelligence_bridge(tmp_path: Path) -> None:
    bridge = UnifiedFactoryExecutionHandler(workspaces_root=tmp_path / "ws")
    graph = NexusOrchestrationGraph(
        checkpointer=InMemoryCheckpointer(),
        execution_handler=bridge.handle,
    )
    state = await graph.run(
        NexusState(
            user_request="Create a FastAPI inventory service with unit tests",
            metadata={"project_name": "UnifiedBench"},
        )
    )
    assert state.status == "completed"
    assert len(state.completed_tasks) == 5
    assert any(a["name"] == "README.md" for a in state.artifacts)


def test_stage4_and_stage5_repo_indexer_and_multilang_adapters(tmp_path: Path) -> None:
    repo = tmp_path / "polyrepo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "auth.py").write_text(
        "import os\n\ndef verify_token(token: str) -> bool:\n    return bool(token)\n",
        encoding="utf-8",
    )
    (repo / "requirements.txt").write_text("fastapi>=0.110\npytest>=8.0\n", encoding="utf-8")
    (repo / "package.json").write_text(json.dumps({"dependencies": {"next": "15.0.0"}}), encoding="utf-8")
    (repo / "go.mod").write_text("module example.com/app\nrequire github.com/gin-gonic/gin v1.9.1\n", encoding="utf-8")
    (repo / "Cargo.toml").write_text('[dependencies]\nserde = "1.0"\n', encoding="utf-8")
    (repo / "pom.xml").write_text("<project></project>", encoding="utf-8")

    indexer = RepositoryIndexer()
    summary = indexer.scan(repo)
    assert "python" in summary["languages"]
    assert "verify_token" in summary["symbols"]["src/auth.py"]
    assert "os" in summary["relationships"]["src/auth.py"]
    assert "fastapi>=0.110" in summary["dependencies"]["python"]
    assert "next" in summary["dependencies"]["javascript_typescript"]

    hits = indexer.exact_search(repo, "verify_token")
    assert len(hits) == 1 and hits[0]["line"] == 3

    sem = indexer.semantic_retrieve(repo, "token verification auth")
    assert len(sem) == 1 and sem[0]["path"] == "src/auth.py"

    # Stage 5: all 5 languages registered and detected
    assert set(LANGUAGE_ADAPTERS.keys()) == {
        "python",
        "javascript_typescript",
        "java",
        "go",
        "rust",
    }
    detected = {a.language for a in detect_project_languages(repo)}
    assert detected == {"python", "javascript_typescript", "java", "go", "rust"}


@pytest.mark.asyncio
async def test_stage6_parallel_semaphore_and_failed_worktree_retention(tmp_path: Path) -> None:
    proj = tmp_path / "wt_proj"
    mgr = WorktreeWorkspaceManager(proj)
    mgr.init_repo()

    tasks = [
        FactoryTask(task_id="T1", title="OK task", description="ok", assigned_agent="backend_engineer"),
        FactoryTask(task_id="T2", title="Fail task", description="fail", assigned_agent="frontend_engineer"),
    ]

    async def _exec(task: FactoryTask, wt: Path) -> None:
        if task.task_id == "T2":
            (wt / "broken.txt").write_text("debug me", encoding="utf-8")
            raise RuntimeError("simulated task failure")
        (wt / "ok.txt").write_text("ok", encoding="utf-8")

    results = await mgr.execute_wave_concurrently(
        tasks,
        _exec,
        max_concurrency=1,
        retain_failed_worktrees=True,
    )
    assert results["T1"][1] is None
    assert "simulated task failure" in str(results["T2"][1])
    # Failed worktree retained for post-mortem inspection!
    retained = mgr.worktrees_root / "t2"
    assert retained.exists() and (retained / "broken.txt").is_file()
    mgr.cleanup_all_worktrees()


@pytest.mark.asyncio
async def test_stage7_8_9_10_qa_artifacts_jobs_and_benchmark_apps(tmp_path: Path) -> None:
    exports = tmp_path / "exports"
    art_mgr = ProjectArtifactManager(exports)
    qa = AdvancedQAPipeline()

    # Stage 10: Run TWO real benchmark applications end-to-end
    benchmarks = [
        ("BookmarkAPI", "Build a bookmark storage API with validation and tests"),
        ("HabitTracker", "Build a daily habit tracking backend service with tests"),
    ]
    for name, req in benchmarks:
        ws = tmp_path / "benchmarks" / name
        res = await SoftwareFactoryRunner().run(
            project_name=name,
            request=req,
            workspace_path=ws,
        )
        assert res.status == "completed"
        assert (ws / "source" / "app.py").is_file()
        assert (ws / "tests" / "test_app.py").is_file()

        # Stage 7: Real pytest + static analysis + security audit
        qa_report = qa.run(ws)
        assert qa_report.unit_tests.all_passed is True
        assert qa_report.security_audit.passed is True
        assert "python" in qa_report.detected_languages

        # Stage 8: Artifact versioning & zip archive
        v1 = art_mgr.register_and_archive(project_name=name, workspace_path=ws)
        v2 = art_mgr.register_and_archive(project_name=name, workspace_path=ws)
        assert v1.version == 1 and v2.version == 2
        assert v1.archive_path and Path(v1.archive_path).is_file()
        with zipfile.ZipFile(v1.archive_path, "r") as zf:
            names = zf.namelist()
            assert "source/app.py" in names
            assert "README.md" in names

    # Stage 9: Background job queue enqueue + live events + cancel
    events: list[str] = []

    async def _on_evt(evt: str, _job) -> None:
        events.append(evt)

    q = BackgroundJobQueue(event_callback=_on_evt)
    job = await q.enqueue(
        job_type="software_factory",
        payload={"project": "AsyncBench"},
        handler=lambda _j: asyncio.sleep(0, result={"ok": True}),
        owner_id="u1",
    )
    done = await q.wait_for(job.job_id)
    assert done.status == "completed"
    assert done.result == {"ok": True}
    assert "job.queued" in events and "job.completed" in events

    slow_job = await q.enqueue(
        job_type="software_factory",
        payload={"project": "SlowBench"},
        handler=lambda _j: asyncio.sleep(10, result={"ok": False}),
        owner_id="u1",
    )
    cancelled = await q.cancel(slow_job.job_id)
    assert cancelled is not None and cancelled.status == "cancelled"
    await asyncio.sleep(0.05)
