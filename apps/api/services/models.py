"""Nexus OS — Dynamic Model Registry, Discovery, Health Monitor & Routing Service."""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import suppress
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from packages.evaluations import DEFAULT_BENCHMARK_SUITE, BenchmarkCategory, BenchmarkRunner
from packages.model_registry import (
    BudgetCheckResult,
    HealthMonitor,
    ModelConfig,
    ModelDiscoveryService,
    ModelHealthState,
    ModelRegistry,
    ModelRouter,
    RoutingConstraints,
    RoutingDecision,
)
from packages.provider_adapters import (
    AnthropicAdapter,
    LiteLLMGatewayAdapter,
    ModelRequest,
    ModelResponse,
    OllamaAdapter,
    OpenAIAdapter,
)

try:
    from config import settings
    from database.models import ModelBenchmark, ModelRecord
    from services.audit import record_audit_log
    from services.budgets import check_budget, record_usage
    from services.events import event_bus
except ImportError:  # pragma: no cover
    from apps.api.config import settings
    from apps.api.database.models import ModelBenchmark, ModelRecord
    from apps.api.services.audit import record_audit_log
    from apps.api.services.budgets import check_budget, record_usage
    from apps.api.services.events import event_bus

logger = logging.getLogger("nexus.models")


def serialize_model_record(record: ModelRecord) -> dict[str, Any]:
    return {
        "id": record.model_id,
        "model_id": record.model_id,
        "provider": record.provider,
        "display_name": record.model_name,
        "model_name": record.model_name,
        "litellm_model": record.litellm_model,
        "status": record.health_status,
        "health_status": record.health_status,
        "context_window": record.context_window,
        "capabilities": list(record.capabilities or []),
        "supports_streaming": record.supports_streaming,
        "supports_vision": record.supports_vision,
        "supports_structured_output": record.supports_structured_output,
        "is_local": record.is_local,
        "enabled": record.enabled,
        "metadata_verified": record.metadata_verified,
        "cost_per_1k_input": float(record.cost_per_1k_input),
        "cost_per_1k_output": float(record.cost_per_1k_output),
        "avg_latency_ms": record.avg_latency_ms,
        "error_count": record.error_count,
        "rate_limit_remaining": record.rate_limit_remaining,
        "last_checked_at": record.last_checked_at,
        "last_error": record.last_error,
    }


def record_to_config(
    record: ModelRecord,
    benchmark_scores: dict[str, float] | None = None,
) -> ModelConfig:
    return ModelConfig(
        model_id=record.model_id,
        provider=record.provider,
        model_name=record.model_name,
        display_name=record.model_name,
        capabilities=list(record.capabilities or []),
        context_window=record.context_window,
        supports_streaming=record.supports_streaming,
        supports_vision=record.supports_vision,
        supports_structured_output=record.supports_structured_output,
        is_local=record.is_local,
        enabled=record.enabled,
        cost_per_1k_input=float(record.cost_per_1k_input),
        cost_per_1k_output=float(record.cost_per_1k_output),
        metadata_verified=record.metadata_verified,
        litellm_model=record.litellm_model,
        avg_latency_ms=record.avg_latency_ms,
        benchmark_scores=benchmark_scores or {},
    )


class ModelGatewayService:
    """Coordinates discovery, DB persistence, live health monitoring, and ModelRouter."""

    def __init__(self) -> None:
        self.registry = ModelRegistry()
        self.discovery = ModelDiscoveryService(
            config_path=settings.LITELLM_CONFIG_PATH,
            litellm_base_url=settings.LITELLM_BASE_URL,
            litellm_api_key=settings.LITELLM_MASTER_KEY,
            ollama_base_url=settings.OLLAMA_HOST,
            timeout_seconds=1.5,
        )
        self.gateway = LiteLLMGatewayAdapter(
            base_url=settings.LITELLM_BASE_URL,
            api_key=settings.LITELLM_MASTER_KEY,
            config_path=settings.LITELLM_CONFIG_PATH,
        )
        self.health_monitor = HealthMonitor(
            adapters={
                "openai": OpenAIAdapter(
                    api_key=settings.OPENAI_API_KEY,
                    litellm_base_url=settings.LITELLM_BASE_URL,
                    gateway=self.gateway,
                    timeout_seconds=2.5,
                ),
                "anthropic": AnthropicAdapter(
                    api_key=settings.ANTHROPIC_API_KEY,
                    litellm_base_url=settings.LITELLM_BASE_URL,
                    gateway=self.gateway,
                    timeout_seconds=2.5,
                ),
                "ollama": OllamaAdapter(
                    base_url=settings.OLLAMA_HOST,
                    gateway=self.gateway,
                    timeout_seconds=2.0,
                ),
            }
        )
        self._health_task: asyncio.Task[None] | None = None

    def reset_runtime_state(self) -> None:
        """Reset in-memory registry, health states, and gateway cooldowns."""
        self.registry = ModelRegistry()
        self.health_monitor._states.clear()
        self.gateway._cooldowns.clear()

    async def sync_discovered_models(
        self,
        db: AsyncSession,
        *,
        include_remote: bool = True,
        owner_id: uuid.UUID | None = None,
    ) -> list[dict[str, Any]]:
        """Discover models from config/proxy/Ollama and upsert into DB with 'unknown' initial health."""
        if include_remote:
            discovered = await self.discovery.discover_all(self.registry)
        else:
            discovered = self.discovery.discover_from_yaml()
            self.registry.register_many(discovered)

        existing_rows = (await db.execute(select(ModelRecord))).scalars().all()
        by_id = {row.model_id: row for row in existing_rows}

        for cfg in discovered:
            row = by_id.get(cfg.model_id)
            if row is None:
                self.health_monitor._states[cfg.model_id] = ModelHealthState(
                    model_id=cfg.model_id,
                    status="unknown",
                )
                row = ModelRecord(
                    owner_id=owner_id,
                    model_id=cfg.model_id,
                    provider=cfg.provider,
                    model_name=cfg.model_name,
                    litellm_model=cfg.litellm_model,
                    capabilities=list(cfg.capabilities),
                    context_window=cfg.context_window,
                    supports_streaming=cfg.supports_streaming,
                    supports_vision=cfg.supports_vision,
                    supports_structured_output=cfg.supports_structured_output,
                    is_local=cfg.is_local,
                    enabled=cfg.enabled,
                    metadata_verified=cfg.metadata_verified,
                    cost_per_1k_input=Decimal(str(cfg.cost_per_1k_input)),
                    cost_per_1k_output=Decimal(str(cfg.cost_per_1k_output)),
                    health_status="unknown",
                    status="unknown",
                    scope="system",
                )
                db.add(row)
                by_id[cfg.model_id] = row
            else:
                row.provider = cfg.provider
                row.model_name = cfg.model_name
                row.litellm_model = cfg.litellm_model
                row.capabilities = list(cfg.capabilities)
                row.context_window = cfg.context_window
                row.supports_streaming = cfg.supports_streaming
                row.supports_vision = cfg.supports_vision
                row.supports_structured_output = cfg.supports_structured_output
                row.is_local = cfg.is_local
                row.metadata_verified = row.metadata_verified or cfg.metadata_verified
                row.cost_per_1k_input = Decimal(str(cfg.cost_per_1k_input))
                row.cost_per_1k_output = Decimal(str(cfg.cost_per_1k_output))

        await db.flush()
        ordered = sorted(by_id.values(), key=lambda r: (r.provider, r.model_id))
        return [serialize_model_record(r) for r in ordered]

    async def sync_registry_from_db(self, db: AsyncSession) -> list[ModelRecord]:
        """Ensure in-memory ModelRegistry and HealthMonitor reflect all DB ModelRecord rows."""
        records = (
            await db.execute(select(ModelRecord).order_by(ModelRecord.provider, ModelRecord.model_id))
        ).scalars().all()
        if not records:
            await self.sync_discovered_models(db, include_remote=False)
            records = (
                await db.execute(select(ModelRecord).order_by(ModelRecord.provider, ModelRecord.model_id))
            ).scalars().all()

        bench_rows = (await db.execute(select(ModelBenchmark))).scalars().all()
        scores_by_model: dict[str, dict[str, float]] = {}
        for b in bench_rows:
            scores_by_model.setdefault(b.model_id, {})[b.category] = float(b.score)

        configs: list[ModelConfig] = []
        for rec in records:
            cfg = record_to_config(rec, benchmark_scores=scores_by_model.get(rec.model_id))
            configs.append(cfg)
            if rec.litellm_model:
                self.gateway.model_aliases[rec.model_id] = rec.litellm_model
            state = self.health_monitor.ensure_registered(rec.model_id)
            if state.status == "unknown" and rec.health_status != "unknown":
                self.health_monitor._states[rec.model_id] = ModelHealthState(
                    model_id=rec.model_id,
                    status=rec.health_status,  # type: ignore[arg-type]
                    latency_ms=rec.avg_latency_ms,
                    error_count=rec.error_count,
                    rate_limit_remaining=rec.rate_limit_remaining,
                    last_checked_at=rec.last_checked_at,
                    last_error=rec.last_error,
                )
        self.registry.register_many(configs)
        return list(records)

    async def list_models(self, db: AsyncSession) -> list[dict[str, Any]]:
        records = await self.sync_registry_from_db(db)
        return [serialize_model_record(r) for r in records]

    async def get_model(self, db: AsyncSession, model_id: str) -> dict[str, Any] | None:
        await self.sync_registry_from_db(db)
        rec = (
            await db.execute(select(ModelRecord).where(ModelRecord.model_id == model_id))
        ).scalar_one_or_none()
        if rec is None:
            return None
        return serialize_model_record(rec)

    def _apply_health_state_to_record(self, rec: ModelRecord, state: ModelHealthState) -> None:
        rec.health_status = state.status
        rec.status = state.status
        rec.avg_latency_ms = state.latency_ms
        rec.error_count = state.error_count
        rec.rate_limit_remaining = state.rate_limit_remaining
        rec.last_checked_at = state.last_checked_at
        rec.last_error = state.last_error

    async def check_model_health(
        self,
        db: AsyncSession,
        model_id: str,
        *,
        owner_id: uuid.UUID | None = None,
    ) -> dict[str, Any] | None:
        await self.sync_registry_from_db(db)
        rec = (
            await db.execute(select(ModelRecord).where(ModelRecord.model_id == model_id))
        ).scalar_one_or_none()
        if rec is None:
            return None

        cfg = self.registry.get(model_id) or record_to_config(rec)
        state = await self.health_monitor.check_model(cfg)
        self._apply_health_state_to_record(rec, state)
        await db.flush()

        await record_audit_log(
            db,
            action="model.test",
            resource=f"model:{model_id}",
            actor_id=str(owner_id) if owner_id else "system",
            user_id=owner_id,
            details={"health_status": state.status, "latency_ms": state.latency_ms, "error": state.last_error},
        )
        await event_bus.emit(
            "model.health_updated",
            payload={
                "model_id": model_id,
                "status": state.status,
                "health_status": state.status,
                "latency_ms": state.latency_ms,
                "error_count": state.error_count,
                "last_error": state.last_error,
            },
        )
        return serialize_model_record(rec)

    async def check_all_models_health(self, db: AsyncSession) -> list[dict[str, Any]]:
        records = await self.sync_registry_from_db(db)
        enabled_configs = [self.registry.get(r.model_id) or record_to_config(r) for r in records if r.enabled]
        states = await self.health_monitor.check_all(enabled_configs)

        updated_items: list[dict[str, Any]] = []
        for rec in records:
            state = states.get(rec.model_id)
            if state is not None:
                self._apply_health_state_to_record(rec, state)
                await event_bus.emit(
                    "model.health_updated",
                    payload={
                        "model_id": rec.model_id,
                        "status": state.status,
                        "health_status": state.status,
                        "latency_ms": state.latency_ms,
                        "error_count": state.error_count,
                        "last_error": state.last_error,
                    },
                )
            updated_items.append(serialize_model_record(rec))

        await db.flush()
        return updated_items

    def build_router(self, db: AsyncSession) -> ModelRouter:
        async def _budget_checker(estimated_cost_usd: float, context: dict[str, Any]) -> BudgetCheckResult:
            res = await check_budget(
                db,
                estimated_cost_usd=estimated_cost_usd,
                agent_id=context.get("agent_id"),
                project_id=context.get("project_id"),
                workflow_id=context.get("workflow_id"),
                request_id=context.get("request_id"),
            )
            return BudgetCheckResult(
                allowed=bool(res["allowed"]),
                reason=str(res["reason"]),
                blocked_scope=res.get("blocked_scope"),
            )

        return ModelRouter(
            registry=self.registry,
            health_monitor=self.health_monitor,
            gateway=self.gateway,
            budget_checker=_budget_checker,
            fallback_groups=self.discovery.load_fallback_groups(),
        )

    async def route_prompt(
        self,
        db: AsyncSession,
        *,
        prompt: str,
        constraints: RoutingConstraints,
    ) -> RoutingDecision:
        await self.sync_registry_from_db(db)
        router = self.build_router(db)
        decision = await router.route(prompt, constraints)
        await event_bus.emit(
            "model.routed",
            payload={
                "selected_model": decision.selected_model,
                "fallback_chain": decision.fallback_chain,
                "task_type": decision.task_type,
                "estimated_cost_usd": decision.estimated_cost_usd,
                "reason": decision.reason,
            },
        )
        return decision

    async def _persist_health_states(self, db: AsyncSession, model_ids: list[str] | None = None) -> None:
        records = (await db.execute(select(ModelRecord))).scalars().all()
        rec_by_id = {r.model_id: r for r in records}
        targets = model_ids if model_ids is not None else list(rec_by_id.keys())
        for model_id in targets:
            rec = rec_by_id.get(model_id)
            if rec is not None:
                state = self.health_monitor.get_state(model_id)
                self._apply_health_state_to_record(rec, state)

    async def route_and_generate(
        self,
        db: AsyncSession,
        *,
        request: ModelRequest,
        constraints: RoutingConstraints | None = None,
    ) -> tuple[ModelResponse, RoutingDecision | None]:
        await self.sync_registry_from_db(db)
        router = self.build_router(db)
        try:
            response = await router.route_and_generate(request, constraints=constraints)
        except Exception:
            await self._persist_health_states(db)
            await db.flush()
            raise

        await self._persist_health_states(db, response.attempted_models)

        decision_dict = response.raw.get("routing_decision") if isinstance(response.raw, dict) else None
        decision = RoutingDecision(**decision_dict) if isinstance(decision_dict, dict) else None

        if decision is not None:
            await event_bus.emit(
                "model.routed",
                payload={
                    "selected_model": decision.selected_model,
                    "fallback_chain": decision.fallback_chain,
                    "task_type": decision.task_type,
                    "estimated_cost_usd": decision.estimated_cost_usd,
                },
            )
        if response.fallback_used:
            await event_bus.emit(
                "model.fallback_triggered",
                payload={
                    "selected_model": response.model,
                    "attempted_models": response.attempted_models,
                    "provider": response.provider,
                },
            )
        await db.flush()
        return response, decision

    async def list_benchmarks(
        self,
        db: AsyncSession,
        *,
        model_id: str | None = None,
        category: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        stmt = select(ModelBenchmark).order_by(ModelBenchmark.created_at.desc()).limit(limit)
        if model_id:
            stmt = stmt.where(ModelBenchmark.model_id == model_id)
        if category:
            stmt = stmt.where(ModelBenchmark.category == category)
        rows = (await db.execute(stmt)).scalars().all()
        return [
            {
                "id": str(r.id),
                "model_id": r.model_id,
                "suite_name": r.suite_name,
                "category": r.category,
                "score": float(r.score),
                "passed_cases": r.passed_cases,
                "total_cases": r.total_cases,
                "avg_latency_ms": r.avg_latency_ms,
                "total_cost_usd": float(r.total_cost_usd),
                "details": r.details or {},
                "status": r.status,
                "created_at": r.created_at,
            }
            for r in rows
        ]

    async def run_benchmarks(
        self,
        db: AsyncSession,
        *,
        model_id: str,
        owner_id: uuid.UUID | None = None,
        suite_name: str = DEFAULT_BENCHMARK_SUITE.name,
        categories: list[str] | None = None,
    ) -> dict[str, Any] | None:
        await self.sync_registry_from_db(db)
        rec = (
            await db.execute(select(ModelRecord).where(ModelRecord.model_id == model_id))
        ).scalar_one_or_none()
        if rec is None:
            return None

        parsed_categories: list[BenchmarkCategory] | None = None
        if categories:
            parsed_categories = [BenchmarkCategory(c) for c in categories]

        runner = BenchmarkRunner(registry=self.registry)
        suite_result = await runner.run(
            self.gateway,
            model_id=model_id,
            categories=parsed_categories,
            suite_name=suite_name,
        )

        persisted_records: list[dict[str, Any]] = []
        category_items: list[dict[str, Any]] = []
        for cat_score in suite_result.category_scores.values():
            cat_name = cat_score.category.value if hasattr(cat_score.category, "value") else str(cat_score.category)
            row = ModelBenchmark(
                owner_id=owner_id,
                model_id=model_id,
                suite_name=suite_result.suite_name,
                category=cat_name,
                score=float(cat_score.score),
                passed_cases=cat_score.passed_cases,
                total_cases=cat_score.total_cases,
                avg_latency_ms=cat_score.avg_latency_ms,
                total_cost_usd=Decimal(str(round(cat_score.total_cost_usd, 6))),
                details=cat_score.model_dump(mode="json"),
                status="completed",
                scope="evaluation",
            )
            db.add(row)
            await db.flush()

            self.registry.update_benchmark_score(model_id, cat_name, float(cat_score.score))
            category_items.append(
                {
                    "category": cat_name,
                    "score": float(cat_score.score),
                    "passed_cases": cat_score.passed_cases,
                    "total_cases": cat_score.total_cases,
                    "avg_latency_ms": float(cat_score.avg_latency_ms),
                    "total_cost_usd": float(cat_score.total_cost_usd),
                }
            )
            persisted_records.append(
                {
                    "id": str(row.id),
                    "model_id": row.model_id,
                    "suite_name": row.suite_name,
                    "category": row.category,
                    "score": float(row.score),
                    "passed_cases": row.passed_cases,
                    "total_cases": row.total_cases,
                    "avg_latency_ms": row.avg_latency_ms,
                    "total_cost_usd": float(row.total_cost_usd),
                    "details": row.details or {},
                    "status": row.status,
                    "created_at": row.created_at,
                }
            )

        if suite_result.total_tokens > 0 or suite_result.total_cost_usd > 0:
            await record_usage(
                db,
                owner_id=owner_id,
                model_id=model_id,
                provider=rec.provider,
                prompt_tokens=suite_result.total_tokens,
                completion_tokens=0,
                cost_usd=float(suite_result.total_cost_usd),
                latency_ms=suite_result.avg_latency_ms,
                status="success",
            )

        await record_audit_log(
            db,
            action="model.benchmark",
            resource=f"model:{model_id}",
            actor_id=str(owner_id) if owner_id else "system",
            user_id=owner_id,
            details={
                "suite_name": suite_result.suite_name,
                "overall_score": suite_result.overall_score,
                "total_cases": suite_result.total_cases,
            },
        )
        await event_bus.emit(
            "benchmark.completed",
            payload={
                "model_id": model_id,
                "suite_name": suite_result.suite_name,
                "overall_score": suite_result.overall_score,
                "passed_cases": suite_result.passed_cases,
                "total_cases": suite_result.total_cases,
                "total_cost_usd": suite_result.total_cost_usd,
            },
        )

        return {
            "model_id": model_id,
            "suite_name": suite_result.suite_name,
            "overall_score": float(suite_result.overall_score),
            "avg_latency_ms": float(suite_result.avg_latency_ms),
            "total_tokens": int(suite_result.total_tokens),
            "total_cost_usd": float(suite_result.total_cost_usd),
            "categories": category_items,
            "records": persisted_records,
        }

    def start_health_loop(self, db_manager: Any) -> None:
        """Start periodic background health probing if not already running."""
        if self._health_task is not None and not self._health_task.done():
            return

        async def _loop() -> None:
            interval = max(5, int(settings.MODEL_HEALTH_CHECK_INTERVAL_SECONDS))
            while True:
                await asyncio.sleep(interval)
                try:
                    async with db_manager.session() as db:
                        await self.check_all_models_health(db)
                except asyncio.CancelledError:
                    raise
                except (SQLAlchemyError, OSError, RuntimeError, ValueError) as exc:
                    logger.warning("Periodic model health check iteration failed: %s", exc)

        self._health_task = asyncio.create_task(_loop(), name="nexus-model-health-loop")

    async def stop_health_loop(self) -> None:
        """Stop the periodic background health probing task gracefully."""
        if self._health_task is not None:
            self._health_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._health_task
            self._health_task = None


model_service = ModelGatewayService()
