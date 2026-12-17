"""SandboxManager lifecycle, security enforcement, and structured logging."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from packages.sandbox.exceptions import (
    SandboxError,
    SandboxSecurityError,
    SandboxSessionNotFoundError,
    SandboxUnavailableError,
)
from packages.sandbox.models import (
    CommandResult,
    RootlessStatus,
    SandboxConfig,
    SandboxLogEntry,
    SandboxSession,
    SandboxState,
    utc_now,
    validate_env_vars,
)
from packages.sandbox.pty import InteractiveShellSession
from packages.sandbox.runtime import ContainerRuntime, DockerCLIRuntime

REDACTED_PLACEHOLDER = "[REDACTED]"

_SENSITIVE_KEY_SUBSTRINGS = (
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "access_key",
    "secret_key",
    "private_key",
    "authorization",
    "cookie",
    "set_cookie",
    "credential",
    "dsn",
    "connection_string",
    "master_key",
    "bearer",
)

_DSN_SCHEME = (
    r"(?:postgres(?:ql)?|mysql|mongodb|rediss?|amqps?|https?|ssh)"
    r"(?:\+[a-z0-9_.-]+)?"
)

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?"
            r"-----END [A-Z0-9 ]*PRIVATE KEY-----",
            re.MULTILINE,
        ),
        REDACTED_PLACEHOLDER,
    ),
    (re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{16,}\b"), REDACTED_PLACEHOLDER),
    (re.compile(r"\b(?:ghp|gho)_[A-Za-z0-9]{20,}\b"), REDACTED_PLACEHOLDER),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), REDACTED_PLACEHOLDER),
    (
        re.compile(r"(?i)\bbearer\s+[A-Za-z0-9+/._=-]{10,}"),
        f"Bearer {REDACTED_PLACEHOLDER}",
    ),
    (
        re.compile(r"\beyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\b"),
        REDACTED_PLACEHOLDER,
    ),
    (
        re.compile(rf"(?i)({_DSN_SCHEME}://[^:\s/@]*:)[^@\s/]+(@)"),
        rf"\1{REDACTED_PLACEHOLDER}\2",
    ),
    (
        re.compile(rf"(?i)({_DSN_SCHEME}://)[^:\s/@]+(@)"),
        rf"\1{REDACTED_PLACEHOLDER}\2",
    ),
    (
        re.compile(
            r"(?i)\b([a-z0-9_]*(?:password|passwd|pwd|api_key|apikey|token|"
            r"secret|access_key|secret_key|private_key|master_key))"
            r"(\s*=\s*)(['\"]?)([^\s'\"]+)\3"
        ),
        rf"\1\2\3{REDACTED_PLACEHOLDER}\3",
    ),
)

_SESSION_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")


def redact_sandbox_secrets(value: Any) -> Any:
    """Recursively redact secrets, tokens, passwords, and private keys from log payloads."""
    if isinstance(value, str):
        redacted = value
        for pattern, replacement in _SECRET_PATTERNS:
            redacted = pattern.sub(replacement, redacted)
        return redacted
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            lowered = key_str.lower()
            if any(sub in lowered for sub in _SENSITIVE_KEY_SUBSTRINGS):
                result[key_str] = REDACTED_PLACEHOLDER
            else:
                result[key_str] = redact_sandbox_secrets(v)
        return result
    if isinstance(value, list):
        return [redact_sandbox_secrets(item) for item in value]
    if isinstance(value, tuple):
        return [redact_sandbox_secrets(item) for item in value]
    return value


def _parse_iso_datetime(raw: str | None) -> datetime | None:
    if not raw:
        return None
    normalized = raw.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class SandboxManager:
    """Manages hardened Docker sandbox containers, exec calls, PTY shells, and TTL cleanup."""

    def __init__(
        self,
        workspaces_root: Path | str | None = None,
        *,
        runtime: ContainerRuntime | None = None,
        manager_id: str | None = None,
        max_output_bytes: int = 1_048_576,
        restricted_network_name: str | None = None,
        egress_proxy_url: str | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        default_root = Path.cwd() / "workspaces" / "projects"
        self.workspaces_root = Path(
            workspaces_root if workspaces_root is not None else default_root
        )
        self.runtime: ContainerRuntime = runtime if runtime is not None else DockerCLIRuntime()
        self.manager_id = manager_id or uuid4().hex[:12]
        self.max_output_bytes = max_output_bytes
        self.restricted_network_name = restricted_network_name
        self.egress_proxy_url = egress_proxy_url
        self.logger = logger or logging.getLogger("nexus.sandbox")

        self._sessions: dict[str, SandboxSession] = {}
        self._shells: dict[str, list[InteractiveShellSession]] = {}
        self._rootless_status: RootlessStatus | None = None
        self._lock = asyncio.Lock()

    def _emit_log(
        self,
        *,
        level: str,
        event: str,
        session_id: str | None = None,
        project_id: str | None = None,
        container_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        redacted_details = redact_sandbox_secrets(details or {})
        entry = SandboxLogEntry(
            level=level,
            event=event,
            manager_id=self.manager_id,
            session_id=session_id,
            project_id=project_id,
            container_id=container_id,
            details=redacted_details if isinstance(redacted_details, dict) else {},
        )
        payload = entry.model_dump_json()
        log_level = getattr(logging, level.upper(), logging.INFO)
        self.logger.log(log_level, payload)

    def validate_workspace_path(self, workspace_host_path: Path | str) -> Path:
        """Strictly validate that workspace_host_path resolves inside workspaces_root."""
        raw_str = str(workspace_host_path)
        if not raw_str or "\x00" in raw_str:
            raise SandboxSecurityError("Workspace host path cannot be empty or contain null bytes")

        raw_path = Path(raw_str)
        if ".." in raw_path.parts:
            raise SandboxSecurityError(
                f"Workspace path {workspace_host_path!r} must not contain '..' traversal segments"
            )

        root_abs = Path(os.path.abspath(self.workspaces_root))
        root = Path(os.path.realpath(self.workspaces_root))
        candidate = raw_path if raw_path.is_absolute() else root / raw_path
        candidate_abs = Path(os.path.abspath(candidate))

        rel: Path | None = None
        for base in (root, root_abs):
            try:
                rel = candidate_abs.relative_to(base)
                break
            except ValueError:
                continue

        if rel is None or rel == Path("."):
            raise SandboxSecurityError(
                f"Workspace mount must be a subdirectory strictly inside {root!r}, "
                f"got {workspace_host_path!r}"
            )

        # Walk every component from root down to target to catch symlink escapes pre-mkdir.
        probe = root
        for part in rel.parts:
            probe = probe / part
            if probe.exists() or probe.is_symlink():
                probe_real = Path(os.path.realpath(probe))
                if probe_real != root and root not in probe_real.parents:
                    raise SandboxSecurityError(
                        f"Workspace path {workspace_host_path!r} escapes workspaces_root {root!r}"
                    )

        resolved = Path(os.path.realpath(candidate))
        if resolved == root or root not in resolved.parents:
            raise SandboxSecurityError(
                f"Workspace mount must be a subdirectory strictly inside {root!r}, "
                f"got {resolved!r}"
            )
        return resolved

    async def detect_environment(self, *, refresh: bool = False) -> RootlessStatus:
        """Detect Docker daemon availability and rootless mode."""
        if self._rootless_status is None or refresh:
            self._rootless_status = await self.runtime.detect_environment()
        return self._rootless_status

    async def create_session(
        self,
        config: SandboxConfig,
        *,
        session_id: str | None = None,
    ) -> SandboxSession:
        """Validate security policy, create workspace dir if needed, and start sandbox container."""
        sid = session_id or uuid4().hex[:16]
        if not _SESSION_ID_RE.match(sid) or ".." in sid:
            raise SandboxSecurityError(f"Invalid sandbox session_id: {sid!r}")

        resolved_workspace = self.validate_workspace_path(config.workspace_host_path)
        validate_env_vars(config.env)

        if (
            config.network.enabled
            and config.network.mode == "restricted"
            and not self.restricted_network_name
            and not self.egress_proxy_url
        ):
            raise SandboxSecurityError(
                "Network mode 'restricted' requires restricted_network_name or "
                "egress_proxy_url configured on SandboxManager; failing closed."
            )

        status = await self.detect_environment()
        if not status.docker_available:
            raise SandboxUnavailableError(
                status.reason or "Docker daemon is unavailable for sandbox creation"
            )

        if not status.rootless and (config.uid <= 0 or config.gid <= 0):
            raise SandboxSecurityError(
                "Root UID/GID (0) is forbidden when Docker is not running in rootless mode"
            )

        resolved_workspace.mkdir(parents=True, exist_ok=True)
        resolved_workspace = self.validate_workspace_path(resolved_workspace)

        effective_config = config.model_copy(update={"workspace_host_path": resolved_workspace})
        now = utc_now()
        expires_at = now + timedelta(seconds=effective_config.idle_ttl_seconds)
        container_name = f"nexus-sbx-{sid}"

        container_id = await self.runtime.create_container(
            session_id=sid,
            manager_id=self.manager_id,
            container_name=container_name,
            config=effective_config,
            expires_at=expires_at,
            rootless_status=status,
            restricted_network_name=self.restricted_network_name,
            egress_proxy_url=self.egress_proxy_url,
        )

        session = SandboxSession(
            session_id=sid,
            container_id=container_id,
            container_name=container_name,
            project_id=effective_config.project_id,
            agent_id=effective_config.agent_id,
            workspace_host_path=resolved_workspace,
            state=SandboxState.RUNNING,
            rootless=status.rootless,
            created_at=now,
            last_active_at=now,
            expires_at=expires_at,
            config=effective_config,
        )

        async with self._lock:
            self._sessions[sid] = session
            self._shells.setdefault(sid, [])

        self._emit_log(
            level="INFO",
            event="session_created",
            session_id=sid,
            project_id=effective_config.project_id,
            container_id=container_id,
            details={
                "container_name": container_name,
                "image": effective_config.image,
                "rootless": status.rootless,
                "effective_user": (
                    status.effective_user
                    if status.rootless
                    else f"{effective_config.uid}:{effective_config.gid}"
                ),
                "network_enabled": effective_config.network.enabled,
                "network_mode": effective_config.network.mode,
                "env_keys": sorted(effective_config.env.keys()),
            },
        )
        return session

    def get_session(self, session_id: str) -> SandboxSession:
        """Return an active SandboxSession or raise SandboxSessionNotFoundError."""
        session = self._sessions.get(session_id)
        if session is None or session.state == SandboxState.DESTROYED:
            raise SandboxSessionNotFoundError(session_id)
        return session

    def list_sessions(self) -> list[SandboxSession]:
        """Return all active tracked sandbox sessions."""
        return [
            s for s in self._sessions.values() if s.state != SandboxState.DESTROYED
        ]

    async def inspect_session(self, session_id: str) -> SandboxSession:
        """Inspect container state via runtime and return updated SandboxSession."""
        session = self.get_session(session_id)
        if session.container_id:
            info = await self.runtime.inspect_container(session.container_id)
            if info is None:
                session.state = SandboxState.STOPPED
            else:
                state_obj = info.get("State")
                if isinstance(state_obj, dict):
                    if state_obj.get("Running") is True:
                        session.state = SandboxState.RUNNING
                    elif state_obj.get("Status") in {"exited", "dead"}:
                        session.state = SandboxState.STOPPED
        return session

    async def exec_command(
        self,
        session_id: str,
        command: str,
        *,
        timeout_seconds: int | None = None,
        env: dict[str, str] | None = None,
        workdir: str | None = None,
        max_output_bytes: int | None = None,
    ) -> CommandResult:
        """Execute a command inside the session's container with timeout and PGID cleanup."""
        session = self.get_session(session_id)
        if not session.container_id:
            raise SandboxError(f"Session '{session_id}' has no attached container")

        validated_env = validate_env_vars(env) if env else None
        effective_timeout = (
            timeout_seconds
            if timeout_seconds is not None
            else session.config.default_timeout_seconds
        )
        if effective_timeout < 1:
            raise SandboxError("timeout_seconds must be >= 1")

        effective_workdir = workdir or session.config.container_workdir
        effective_max_bytes = (
            max_output_bytes if max_output_bytes is not None else self.max_output_bytes
        )

        raw = await self.runtime.exec_command(
            session.container_id,
            command,
            shell=session.config.shell,
            workdir=effective_workdir,
            env=validated_env,
            timeout_seconds=effective_timeout,
            max_output_bytes=effective_max_bytes,
        )

        now = utc_now()
        session.last_active_at = now
        session.expires_at = now + timedelta(seconds=session.config.idle_ttl_seconds)

        self._emit_log(
            level="WARNING" if raw.timed_out else "INFO",
            event="command_executed",
            session_id=session_id,
            project_id=session.project_id,
            container_id=session.container_id,
            details={
                "command": command,
                "exit_code": raw.exit_code,
                "timed_out": raw.timed_out,
                "duration_ms": raw.duration_ms,
                "truncated": raw.truncated,
                "env_keys": sorted(validated_env.keys()) if validated_env else [],
            },
        )

        return CommandResult(
            session_id=session_id,
            command=command,
            exit_code=raw.exit_code,
            stdout=raw.stdout,
            stderr=raw.stderr,
            timed_out=raw.timed_out,
            duration_ms=raw.duration_ms,
            truncated=raw.truncated,
        )

    async def open_interactive_shell(
        self,
        session_id: str,
        *,
        cols: int = 80,
        rows: int = 24,
        command: list[str] | None = None,
        env: dict[str, str] | None = None,
        use_tty: bool = True,
        idle_timeout_seconds: int | None = None,
    ) -> InteractiveShellSession:
        """Open a bidirectional interactive shell stream inside the session's container."""
        session = self.get_session(session_id)
        if not session.container_id:
            raise SandboxError(f"Session '{session_id}' has no attached container")
        if cols < 1 or rows < 1:
            raise SandboxError("Terminal dimensions cols and rows must be >= 1")

        validated_env = validate_env_vars(env) if env else None
        transport = await self.runtime.open_interactive(
            session.container_id,
            shell=session.config.shell,
            command=command,
            workdir=session.config.container_workdir,
            env=validated_env,
            cols=cols,
            rows=rows,
            use_tty=use_tty,
        )

        shell_session = (
            transport
            if isinstance(transport, InteractiveShellSession)
            else InteractiveShellSession(
                session_id=session_id,
                container_id=session.container_id,
                transport=transport,
                cols=cols,
                rows=rows,
                use_tty=use_tty,
                idle_timeout_seconds=idle_timeout_seconds,
            )
        )

        now = utc_now()
        session.last_active_at = now
        session.expires_at = now + timedelta(seconds=session.config.idle_ttl_seconds)

        async with self._lock:
            self._shells.setdefault(session_id, []).append(shell_session)

        self._emit_log(
            level="INFO",
            event="interactive_shell_opened",
            session_id=session_id,
            project_id=session.project_id,
            container_id=session.container_id,
            details={"cols": cols, "rows": rows, "use_tty": use_tty},
        )
        return shell_session

    async def destroy_session(self, session_id: str) -> None:
        """Terminate active interactive shells, force-remove container, and unregister session."""
        async with self._lock:
            session = self._sessions.get(session_id)
            if session is None or session.state == SandboxState.DESTROYED:
                raise SandboxSessionNotFoundError(session_id)
            shells = list(self._shells.pop(session_id, []))

        for shell in shells:
            with contextlib.suppress(Exception):
                await shell.terminate(force=True)

        if session.container_id:
            with contextlib.suppress(SandboxError):
                await self.runtime.remove_container(session.container_id, force=True)

        session.state = SandboxState.DESTROYED
        async with self._lock:
            self._sessions.pop(session_id, None)

        self._emit_log(
            level="INFO",
            event="session_destroyed",
            session_id=session_id,
            project_id=session.project_id,
            container_id=session.container_id,
            details={},
        )

    async def cleanup_expired_sessions(self, *, now: datetime | None = None) -> int:
        """Destroy all tracked sessions past expires_at or idle_ttl_seconds."""
        current = now or utc_now()
        async with self._lock:
            candidates = list(self._sessions.values())

        expired_ids: list[str] = []
        for session in candidates:
            if session.state == SandboxState.DESTROYED:
                continue
            idle_elapsed = (current - session.last_active_at).total_seconds()
            if current >= session.expires_at or idle_elapsed >= session.config.idle_ttl_seconds:
                expired_ids.append(session.session_id)

        cleaned = 0
        for sid in expired_ids:
            try:
                await self.destroy_session(sid)
                cleaned += 1
            except SandboxSessionNotFoundError:
                continue
        return cleaned

    async def cleanup_orphan_containers(
        self,
        *,
        include_all_expired: bool = False,
        now: datetime | None = None,
    ) -> int:
        """Remove unattached nexus.managed=true containers owned by this manager (or expired)."""
        current = now or utc_now()
        containers = await self.runtime.list_managed_containers(
            manager_id=None if include_all_expired else self.manager_id
        )

        async with self._lock:
            active_ids = {
                s.container_id for s in self._sessions.values() if s.container_id is not None
            }
            active_names = {s.container_name for s in self._sessions.values()}

        removed = 0
        for item in containers:
            cid = str(item.get("id", ""))
            cname = str(item.get("name", ""))
            labels = item.get("labels")
            if not isinstance(labels, dict):
                continue
            if labels.get("nexus.managed") != "true":
                continue
            if (cid and cid in active_ids) or (cname and cname in active_names):
                continue

            owns_container = labels.get("nexus.manager_id") == self.manager_id
            expired_other = False
            if not owns_container and include_all_expired:
                exp_dt = _parse_iso_datetime(labels.get("nexus.expires_at"))
                if exp_dt is not None and exp_dt <= current:
                    expired_other = True

            if owns_container or expired_other:
                target = cid or cname
                if target:
                    with contextlib.suppress(SandboxError):
                        await self.runtime.remove_container(target, force=True)
                        removed += 1

        self._emit_log(
            level="INFO",
            event="orphan_containers_cleaned",
            details={
                "removed_count": removed,
                "include_all_expired": include_all_expired,
            },
        )
        return removed


__all__ = [
    "REDACTED_PLACEHOLDER",
    "SandboxManager",
    "redact_sandbox_secrets",
]
