"""Nexus OS — System-wide Resource-Aware Scheduler (Improvements 1 & 5)."""

from __future__ import annotations

import os
import shutil
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field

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
    remaining_budget_usd: float | None = None
    provider_status: dict[str, str] = Field(default_factory=dict)
    rate_limited_providers: list[str] = Field(default_factory=list)


class ResourceAdmission(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allowed: bool
    reason: str
    suggested_delay_seconds: float = 0.0
    snapshot: ResourceSnapshot = Field(default_factory=ResourceSnapshot)


class ResourceManager:
    """Evaluates budgets, concurrency, rate limits, CPU, RAM, disk, sandboxes, and provider health."""

    def __init__(
        self,
        *,
        max_concurrent_model_requests: int = 4,
        max_active_sandboxes: int = 4,
        min_free_disk_gb: float = 1.0,
        min_ram_mb: float = 256.0,
        max_cpu_load_pct: float = 95.0,
    ) -> None:
        self.max_concurrent_model_requests = max_concurrent_model_requests
        self.max_active_sandboxes = max_active_sandboxes
        self.min_free_disk_gb = min_free_disk_gb
        self.min_ram_mb = min_ram_mb
        self.max_cpu_load_pct = max_cpu_load_pct
        self._active_model_requests = 0
        self._active_sandboxes = 0
        self._provider_status: dict[str, str] = {}
        self._rate_limit_until: dict[str, datetime] = {}

    def set_provider_status(self, provider: str, status: str) -> None:
        self._provider_status[provider] = status

    def mark_rate_limited(self, provider: str, *, cooldown_seconds: float = 30.0) -> None:
        self._rate_limit_until[provider] = datetime.now(UTC) + timedelta(seconds=cooldown_seconds)

    def acquire_model_slot(self) -> None:
        self._active_model_requests += 1

    def release_model_slot(self) -> None:
        self._active_model_requests = max(0, self._active_model_requests - 1)

    def acquire_sandbox(self) -> None:
        self._active_sandboxes += 1

    def release_sandbox(self) -> None:
        self._active_sandboxes = max(0, self._active_sandboxes - 1)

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
        limited = [p for p, until in self._rate_limit_until.items() if until > now]
        cpu_pct, ram_mb = self._probe_cpu_and_ram(
            cpu_load_pct=cpu_load_pct,
            ram_available_mb=ram_available_mb,
        )
        return ResourceSnapshot(
            cpu_count=os.cpu_count() or 1,
            cpu_load_pct=cpu_pct,
            ram_available_mb=ram_mb,
            disk_free_gb=disk_free,
            active_model_requests=self._active_model_requests,
            active_sandboxes=self._active_sandboxes,
            remaining_budget_usd=remaining_budget_usd,
            provider_status=dict(self._provider_status),
            rate_limited_providers=limited,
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
        if target in ("model", "agent") and snap.active_model_requests >= self.max_concurrent_model_requests:
            return ResourceAdmission(
                allowed=False,
                reason=f"Concurrent model request limit reached ({snap.active_model_requests}/{self.max_concurrent_model_requests}).",
                suggested_delay_seconds=2.0,
                snapshot=snap,
            )
        if target == "sandbox" and snap.active_sandboxes >= self.max_active_sandboxes:
            return ResourceAdmission(
                allowed=False,
                reason=f"Active sandbox limit reached ({snap.active_sandboxes}/{self.max_active_sandboxes}).",
                suggested_delay_seconds=5.0,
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
