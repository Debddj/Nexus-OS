"""Nexus OS — System-wide Resource-Aware Scheduler (Improvements 1 & 5).

Admission checks (budget, provider health, host pressure) are separated from
capacity acquisition. Capacity is acquired atomically through async context
managers backed by ``asyncio.Semaphore`` so concurrent callers can never
oversubscribe the configured limits.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field

from packages.execution_runtime.lease_store import ResourceLeaseRecord, ResourceLeaseStore

try:
    import psutil  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover
    psutil = None


class ResourceSnapshot(BaseModel):
    """Point-in-time snapshot of system, budget, sandbox, and provider capacity."""

    model_config = ConfigDict(extra="forbid")

    cpu_count: int = 1
    cpu_load_pct: float = 0.0
    ram_available_mb: float = 4096.0
    disk_free_gb: float = 10.0
    active_model_requests: int = 0
    active_sandboxes: int = 0
    active_by_provider: dict[str, int] = Field(default_factory=dict)
    active_by_project: dict[str, int] = Field(default_factory=dict)
    active_by_agent: dict[str, int] = Field(default_factory=dict)
    remaining_budget_usd: float | None = None
    provider_status: dict[str, str] = Field(default_factory=dict)
    rate_limited_providers: list[str] = Field(default_factory=list)


class ResourceAdmission(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allowed: bool
    reason: str
    suggested_delay_seconds: float = 0.0
    snapshot: ResourceSnapshot = Field(default_factory=ResourceSnapshot)


class ResourceUnavailableError(RuntimeError):
    """Raised when a capacity lease cannot be acquired before its queue timeout expires."""

    def __init__(self, resource: str, reason: str, *, suggested_delay_seconds: float = 1.0) -> None:
        super().__init__(reason)
        self.resource = resource
        self.reason = reason
        self.suggested_delay_seconds = suggested_delay_seconds


class ResourceLease:
    """Handle for an acquired capacity slot. Released automatically by its context manager."""

    def __init__(
        self,
        *,
        resource: str,
        provider: str | None = None,
        project_id: str | None = None,
        agent_id: str | None = None,
        lease_id: str | None = None,
    ) -> None:
        self.resource = resource
        self.provider = provider
        self.project_id = project_id
        self.agent_id = agent_id
        self.lease_id = lease_id
        self.acquired_at = time.monotonic()
        self.released = False


class ResourceManager:
    """Atomically enforces concurrency limits and evaluates budget, health, and host pressure.

    Leases are process-local (``asyncio.Semaphore`` + context managers) and are
    always released on normal exit, error, timeout, or cancellation. For
    multi-process deployments, replace the semaphores with a shared coordinator
    (e.g. Redis sorted-set leases with expiry) while keeping the same
    ``model_slot``/``sandbox_slot`` contract; ``check_admission`` remains a
    non-authoritative pre-flight check.
    """

    def __init__(
        self,
        *,
        max_concurrent_model_requests: int = 4,
        max_active_sandboxes: int = 4,
        max_concurrent_per_provider: int | None = None,
        max_concurrent_per_project: int | None = None,
        max_concurrent_per_agent: int | None = None,
        queue_timeout_seconds: float = 30.0,
        min_free_disk_gb: float = 1.0,
        min_ram_mb: float = 256.0,
        max_cpu_load_pct: float = 95.0,
        lease_store: ResourceLeaseStore | None = None,
        lease_seconds: float = 300.0,
    ) -> None:
        self.max_concurrent_model_requests = max(1, max_concurrent_model_requests)
        self.max_active_sandboxes = max(1, max_active_sandboxes)
        self.max_concurrent_per_provider = max_concurrent_per_provider
        self.max_concurrent_per_project = max_concurrent_per_project
        self.max_concurrent_per_agent = max_concurrent_per_agent
        self.queue_timeout_seconds = queue_timeout_seconds
        self.min_free_disk_gb = min_free_disk_gb
        self.min_ram_mb = min_ram_mb
        self.max_cpu_load_pct = max_cpu_load_pct
        self.lease_store = lease_store
        self.lease_seconds = lease_seconds

        self._model_slots = asyncio.Semaphore(self.max_concurrent_model_requests)
        self._sandbox_slots = asyncio.Semaphore(self.max_active_sandboxes)
        self._provider_slots: dict[str, asyncio.Semaphore] = {}
        self._project_slots: dict[str, asyncio.Semaphore] = {}
        self._agent_slots: dict[str, asyncio.Semaphore] = {}
        self._state_lock = asyncio.Lock()
        self._active_model_requests = 0
        self._active_sandboxes = 0
        self._active_by_provider: dict[str, int] = {}
        self._active_by_project: dict[str, int] = {}
        self._active_by_agent: dict[str, int] = {}
        self._provider_status: dict[str, str] = {}
        self._rate_limit_until: dict[str, datetime] = {}

    def set_provider_status(self, provider: str, status: str) -> None:
        self._provider_status[provider] = status

    def mark_rate_limited(self, provider: str, *, cooldown_seconds: float = 30.0) -> None:
        until = datetime.now(UTC) + timedelta(seconds=cooldown_seconds)
        self._rate_limit_until[provider] = until
        if self.lease_store is not None:
            self.lease_store.set_rate_limit(provider, until)

    def _provider_semaphore(self, provider: str) -> asyncio.Semaphore | None:
        if not self.max_concurrent_per_provider:
            return None
        sem = self._provider_slots.get(provider)
        if sem is None:
            sem = asyncio.Semaphore(self.max_concurrent_per_provider)
            self._provider_slots[provider] = sem
        return sem

    def _project_semaphore(self, project_id: str) -> asyncio.Semaphore | None:
        if not self.max_concurrent_per_project:
            return None
        sem = self._project_slots.get(project_id)
        if sem is None:
            sem = asyncio.Semaphore(self.max_concurrent_per_project)
            self._project_slots[project_id] = sem
        return sem

    def _agent_semaphore(self, agent_id: str) -> asyncio.Semaphore | None:
        if not self.max_concurrent_per_agent:
            return None
        sem = self._agent_slots.get(agent_id)
        if sem is None:
            sem = asyncio.Semaphore(self.max_concurrent_per_agent)
            self._agent_slots[agent_id] = sem
        return sem

    @asynccontextmanager
    async def _durable_slot(
        self,
        *,
        resource: str,
        provider: str | None,
        project_id: str | None,
        agent_id: str | None,
        timeout: float | None,
    ) -> AsyncIterator[ResourceLease]:
        wait_timeout = self.queue_timeout_seconds if timeout is None else timeout
        deadline = time.monotonic() + wait_timeout
        if resource == "model":
            max_total = self.max_concurrent_model_requests
            detail = f"model request ({max_total} max)"
        else:
            max_total = self.max_active_sandboxes
            detail = f"active sandbox ({max_total} max)"
        assert self.lease_store is not None
        record = None
        while True:
            record = self.lease_store.acquire(
                resource=resource,
                holder=f"pid:{os.getpid()}",
                provider=provider,
                project_id=project_id,
                agent_id=agent_id,
                max_total=max_total,
                max_provider=self.max_concurrent_per_provider,
                max_project=self.max_concurrent_per_project,
                max_agent=self.max_concurrent_per_agent,
                lease_seconds=self.lease_seconds,
            )
            if record is not None:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ResourceUnavailableError(
                    resource,
                    f"Timed out after {wait_timeout:.1f}s waiting for {detail} capacity.",
                )
            await asyncio.sleep(min(0.02, remaining))
        lease = ResourceLease(
            resource=resource,
            provider=provider,
            project_id=project_id,
            agent_id=agent_id,
            lease_id=record.lease_id,
        )
        try:
            yield lease
        finally:
            lease.released = True
            self.lease_store.release(record.lease_id)

    async def _acquire_until(
        self,
        sem: asyncio.Semaphore,
        deadline: float,
        *,
        resource: str,
        detail: str,
    ) -> None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ResourceUnavailableError(
                resource,
                f"Timed out waiting for {detail} capacity.",
            )
        try:
            await asyncio.wait_for(sem.acquire(), timeout=remaining)
        except TimeoutError as exc:
            raise ResourceUnavailableError(
                resource,
                f"Timed out after {self.queue_timeout_seconds:.1f}s waiting for {detail} capacity.",
            ) from exc

    async def _lease_counters(
        self,
        *,
        model: bool,
        provider: str | None,
        project_id: str | None,
        agent_id: str | None = None,
    ) -> None:
        async with self._state_lock:
            if model:
                self._active_model_requests += 1
            if provider:
                self._active_by_provider[provider] = self._active_by_provider.get(provider, 0) + 1
            if project_id:
                self._active_by_project[project_id] = self._active_by_project.get(project_id, 0) + 1
            if agent_id:
                self._active_by_agent[agent_id] = self._active_by_agent.get(agent_id, 0) + 1

    async def _release_counters(
        self,
        *,
        model: bool,
        provider: str | None,
        project_id: str | None,
        agent_id: str | None = None,
    ) -> None:
        async with self._state_lock:
            if model:
                self._active_model_requests = max(0, self._active_model_requests - 1)
            if provider:
                remaining = self._active_by_provider.get(provider, 0) - 1
                if remaining > 0:
                    self._active_by_provider[provider] = remaining
                else:
                    self._active_by_provider.pop(provider, None)
            if project_id:
                remaining = self._active_by_project.get(project_id, 0) - 1
                if remaining > 0:
                    self._active_by_project[project_id] = remaining
                else:
                    self._active_by_project.pop(project_id, None)
            if agent_id:
                remaining = self._active_by_agent.get(agent_id, 0) - 1
                if remaining > 0:
                    self._active_by_agent[agent_id] = remaining
                else:
                    self._active_by_agent.pop(agent_id, None)

    @asynccontextmanager
    async def model_slot(
        self,
        *,
        provider: str | None = None,
        project_id: str | None = None,
        agent_id: str | None = None,
        timeout: float | None = None,
    ) -> AsyncIterator[ResourceLease]:
        """Atomically acquire a model/agent execution slot (plus provider, project, and agent limits)."""
        if self.lease_store is not None:
            async with self._durable_slot(
                resource="model",
                provider=provider,
                project_id=project_id,
                agent_id=agent_id,
                timeout=timeout,
            ) as durable_lease:
                yield durable_lease
            return

        wait_timeout = self.queue_timeout_seconds if timeout is None else timeout
        deadline = time.monotonic() + wait_timeout
        acquired: list[asyncio.Semaphore] = []
        lease = ResourceLease(
            resource="model", provider=provider, project_id=project_id, agent_id=agent_id
        )
        counted = False
        try:
            await self._acquire_until(
                self._model_slots,
                deadline,
                resource="model",
                detail=f"model request ({self.max_concurrent_model_requests} max)",
            )
            acquired.append(self._model_slots)

            provider_sem = self._provider_semaphore(provider) if provider else None
            if provider_sem is not None:
                await self._acquire_until(
                    provider_sem,
                    deadline,
                    resource="model",
                    detail=f"provider '{provider}' ({self.max_concurrent_per_provider} max)",
                )
                acquired.append(provider_sem)

            project_sem = self._project_semaphore(project_id) if project_id else None
            if project_sem is not None:
                await self._acquire_until(
                    project_sem,
                    deadline,
                    resource="model",
                    detail=f"project '{project_id}' ({self.max_concurrent_per_project} max)",
                )
                acquired.append(project_sem)

            agent_sem = self._agent_semaphore(agent_id) if agent_id else None
            if agent_sem is not None:
                await self._acquire_until(
                    agent_sem,
                    deadline,
                    resource="model",
                    detail=f"agent '{agent_id}' ({self.max_concurrent_per_agent} max)",
                )
                acquired.append(agent_sem)

            await self._lease_counters(
                model=True,
                provider=provider,
                project_id=project_id,
                agent_id=agent_id,
            )
            counted = True
            yield lease
        finally:
            lease.released = True
            if counted:
                await self._release_counters(
                    model=True,
                    provider=provider,
                    project_id=project_id,
                    agent_id=agent_id,
                )
            for sem in reversed(acquired):
                sem.release()

    @asynccontextmanager
    async def sandbox_slot(
        self,
        *,
        project_id: str | None = None,
        agent_id: str | None = None,
        timeout: float | None = None,
    ) -> AsyncIterator[ResourceLease]:
        """Atomically acquire a sandbox execution slot."""
        if self.lease_store is not None:
            async with self._durable_slot(
                resource="sandbox",
                provider=None,
                project_id=project_id,
                agent_id=agent_id,
                timeout=timeout,
            ) as durable_lease:
                yield durable_lease
            return

        wait_timeout = self.queue_timeout_seconds if timeout is None else timeout
        deadline = time.monotonic() + wait_timeout
        acquired: list[asyncio.Semaphore] = []
        lease = ResourceLease(resource="sandbox", project_id=project_id, agent_id=agent_id)
        counted = False
        try:
            await self._acquire_until(
                self._sandbox_slots,
                deadline,
                resource="sandbox",
                detail=f"active sandbox ({self.max_active_sandboxes} max)",
            )
            acquired.append(self._sandbox_slots)

            project_sem = self._project_semaphore(project_id) if project_id else None
            if project_sem is not None:
                await self._acquire_until(
                    project_sem,
                    deadline,
                    resource="sandbox",
                    detail=f"project '{project_id}' ({self.max_concurrent_per_project} max)",
                )
                acquired.append(project_sem)

            agent_sem = self._agent_semaphore(agent_id) if agent_id else None
            if agent_sem is not None:
                await self._acquire_until(
                    agent_sem,
                    deadline,
                    resource="sandbox",
                    detail=f"agent '{agent_id}' ({self.max_concurrent_per_agent} max)",
                )
                acquired.append(agent_sem)

            async with self._state_lock:
                self._active_sandboxes += 1
                if project_id:
                    self._active_by_project[project_id] = (
                        self._active_by_project.get(project_id, 0) + 1
                    )
                if agent_id:
                    self._active_by_agent[agent_id] = (
                        self._active_by_agent.get(agent_id, 0) + 1
                    )
            counted = True
            yield lease
        finally:
            lease.released = True
            if counted:
                async with self._state_lock:
                    self._active_sandboxes = max(0, self._active_sandboxes - 1)
                    if project_id:
                        remaining = self._active_by_project.get(project_id, 0) - 1
                        if remaining > 0:
                            self._active_by_project[project_id] = remaining
                        else:
                            self._active_by_project.pop(project_id, None)
                    if agent_id:
                        remaining = self._active_by_agent.get(agent_id, 0) - 1
                        if remaining > 0:
                            self._active_by_agent[agent_id] = remaining
                        else:
                            self._active_by_agent.pop(agent_id, None)
            for sem in reversed(acquired):
                sem.release()

    def _probe_cpu_and_ram(
        self,
        *,
        cpu_load_pct: float | None = None,
        ram_available_mb: float | None = None,
    ) -> tuple[float, float]:
        resolved_cpu = cpu_load_pct
        resolved_ram = ram_available_mb
        if psutil is not None:
            if resolved_cpu is None:
                try:
                    resolved_cpu = float(psutil.cpu_percent(interval=None))
                except Exception:
                    resolved_cpu = 0.0
            if resolved_ram is None:
                try:
                    resolved_ram = round(float(psutil.virtual_memory().available) / (1024**2), 1)
                except Exception:
                    resolved_ram = 4096.0
        return (
            0.0 if resolved_cpu is None else resolved_cpu,
            4096.0 if resolved_ram is None else resolved_ram,
        )

    def snapshot(
        self,
        *,
        remaining_budget_usd: float | None = None,
        cpu_load_pct: float | None = None,
        ram_available_mb: float | None = None,
    ) -> ResourceSnapshot:
        now = datetime.now(UTC)
        disk_free = round(shutil.disk_usage(".").free / (1024**3), 2)
        limited = {p for p, until in self._rate_limit_until.items() if until > now}
        model_requests = self._active_model_requests
        sandboxes = self._active_sandboxes
        by_provider = dict(self._active_by_provider)
        by_project = dict(self._active_by_project)
        by_agent = dict(self._active_by_agent)
        if self.lease_store is not None:
            durable = self.lease_store.snapshot(now=now)
            limited.update(durable.rate_limited_providers)
            model_requests += durable.active_model_requests
            sandboxes += durable.active_sandboxes
            for mapping, durable_mapping in (
                (by_provider, durable.active_by_provider),
                (by_project, durable.active_by_project),
                (by_agent, durable.active_by_agent),
            ):
                for key, count in durable_mapping.items():
                    mapping[key] = mapping.get(key, 0) + count
        cpu_pct, ram_mb = self._probe_cpu_and_ram(
            cpu_load_pct=cpu_load_pct,
            ram_available_mb=ram_available_mb,
        )
        return ResourceSnapshot(
            cpu_count=os.cpu_count() or 1,
            cpu_load_pct=cpu_pct,
            ram_available_mb=ram_mb,
            disk_free_gb=disk_free,
            active_model_requests=model_requests,
            active_sandboxes=sandboxes,
            active_by_provider=by_provider,
            active_by_project=by_project,
            active_by_agent=by_agent,
            remaining_budget_usd=remaining_budget_usd,
            provider_status=dict(self._provider_status),
            rate_limited_providers=sorted(limited),
        )

    def recover_expired_leases(
        self, *, now: datetime | None = None
    ) -> list[ResourceLeaseRecord]:
        """Recover expired durable resource leases (cross-process crash recovery)."""
        if self.lease_store is None:
            return []
        return self.lease_store.recover_expired(now=now)

    def renew_lease(self, lease_id: str, *, lease_seconds: float | None = None) -> bool:
        """Extend an active durable lease before it expires."""
        if self.lease_store is None:
            return False
        return self.lease_store.renew(
            lease_id,
            self.lease_seconds if lease_seconds is None else lease_seconds,
        )

    def check_admission(
        self,
        *,
        target: str,
        provider: str | None = None,
        estimated_cost_usd: float = 0.0,
        remaining_budget_usd: float | None = None,
        cpu_load_pct: float | None = None,
        ram_available_mb: float | None = None,
    ) -> ResourceAdmission:
        """Pre-flight checks that do not depend on slot availability.

        Concurrency capacity is enforced atomically by :meth:`model_slot` and
        :meth:`sandbox_slot`; callers must acquire the corresponding lease before
        executing work.
        """
        snap = self.snapshot(
            remaining_budget_usd=remaining_budget_usd,
            cpu_load_pct=cpu_load_pct,
            ram_available_mb=ram_available_mb,
        )
        if remaining_budget_usd is not None and estimated_cost_usd > remaining_budget_usd:
            return ResourceAdmission(
                allowed=False,
                reason=f"Insufficient model budget (${remaining_budget_usd:.4f} < ${estimated_cost_usd:.4f}).",
                snapshot=snap,
            )
        if provider and provider in snap.rate_limited_providers:
            return ResourceAdmission(
                allowed=False,
                reason=f"Provider '{provider}' is currently rate-limited.",
                suggested_delay_seconds=10.0,
                snapshot=snap,
            )
        if provider and snap.provider_status.get(provider) == "offline":
            return ResourceAdmission(
                allowed=False,
                reason=f"Provider '{provider}' is offline.",
                snapshot=snap,
            )
        if snap.disk_free_gb < self.min_free_disk_gb:
            return ResourceAdmission(
                allowed=False,
                reason=f"Low disk space ({snap.disk_free_gb} GB < {self.min_free_disk_gb} GB).",
                snapshot=snap,
            )
        if snap.ram_available_mb < self.min_ram_mb:
            return ResourceAdmission(
                allowed=False,
                reason=f"Low RAM ({snap.ram_available_mb} MB < {self.min_ram_mb} MB).",
                snapshot=snap,
            )
        if snap.cpu_load_pct > self.max_cpu_load_pct:
            return ResourceAdmission(
                allowed=False,
                reason=f"High CPU load ({snap.cpu_load_pct}% > {self.max_cpu_load_pct}%).",
                suggested_delay_seconds=3.0,
                snapshot=snap,
            )
        return ResourceAdmission(allowed=True, reason="Resources available.", snapshot=snap)
