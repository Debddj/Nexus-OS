"""Pydantic v2 models and backward-compatible policy types for Nexus OS sandboxes."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from packages.sandbox.exceptions import SandboxSecurityError

_PROJECT_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")
_SHELL_PATH_RE = re.compile(r"^/[A-Za-z0-9/_.-]+$")

BLOCKED_ENV_KEYS: frozenset[str] = frozenset(
    {
        "LD_PRELOAD",
        "LD_AUDIT",
        "LD_LIBRARY_PATH",
        "DYLD_INSERT_LIBRARIES",
        "DYLD_LIBRARY_PATH",
        "BASH_ENV",
        "ENV",
    }
)


def utc_now() -> datetime:
    """Return the current timezone-aware UTC datetime."""
    return datetime.now(UTC)


def validate_env_vars(env: dict[str, str]) -> dict[str, str]:
    """Validate sandbox environment variables against blocked keys and injection vectors."""
    cleaned: dict[str, str] = {}
    for raw_key, raw_value in env.items():
        key = str(raw_key)
        value = str(raw_value)
        if not key or "\x00" in key or "=" in key or any(c.isspace() for c in key):
            raise SandboxSecurityError(f"Invalid environment variable name: {key!r}")
        if "\x00" in value:
            raise SandboxSecurityError(f"Null byte disallowed in environment variable {key!r}")
        if key.upper() in BLOCKED_ENV_KEYS:
            raise SandboxSecurityError(
                f"Environment variable {key!r} is blocked by sandbox security policy"
            )
        cleaned[key] = value
    return cleaned


def validate_shell_path(shell: str) -> str:
    """Validate that a container shell path is an absolute safe path without metacharacters."""
    if (
        not shell
        or "\x00" in shell
        or not _SHELL_PATH_RE.match(shell)
        or ".." in shell.split("/")
        or shell.endswith("/")
    ):
        raise SandboxSecurityError(f"Invalid container shell: {shell!r}")
    return shell


@dataclass
class SandboxPolicy:
    """Backward-compatible sandbox policy dataclass."""

    timeout_seconds: int = 30
    network_enabled: bool = False
    working_dir: str = "/workspace"


class SandboxState(str, Enum):
    """Lifecycle states for a managed sandbox session."""

    CREATING = "creating"
    RUNNING = "running"
    STOPPED = "stopped"
    DESTROYED = "destroyed"
    ERROR = "error"


class ResourceLimits(BaseModel):
    """CPU, memory, PID, file descriptor, and tmpfs limits for a container."""

    model_config = ConfigDict(extra="forbid")

    cpus: float = Field(default=1.0, gt=0.0, le=16.0)
    memory_mb: int = Field(default=512, ge=64, le=32768)
    memory_swap_mb: int = Field(default=512, ge=64, le=32768)
    pids_limit: int = Field(default=128, ge=16, le=4096)
    nofile_limit: int = Field(default=1024, ge=64)
    tmpfs_size_mb: int = Field(default=256, ge=16, le=4096)

    @model_validator(mode="after")
    def _validate_swap(self) -> ResourceLimits:
        if "memory_swap_mb" not in self.model_fields_set:
            self.memory_swap_mb = self.memory_mb
        elif self.memory_swap_mb < self.memory_mb:
            raise ValueError("memory_swap_mb must be greater than or equal to memory_mb")
        return self


class NetworkPolicy(BaseModel):
    """Container network isolation policy."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    mode: Literal["none", "bridge", "restricted"] = "none"
    allowed_domains: list[str] = Field(default_factory=list)
    dns_servers: list[str] = Field(default_factory=list)

    @field_validator("dns_servers")
    @classmethod
    def _validate_dns(cls, servers: list[str]) -> list[str]:
        for server in servers:
            if (
                not server
                or server.startswith("-")
                or "\x00" in server
                or any(c.isspace() for c in server)
            ):
                raise ValueError(f"Invalid DNS server entry: {server!r}")
        return servers

    @model_validator(mode="after")
    def _validate_mode(self) -> NetworkPolicy:
        if not self.enabled:
            self.mode = "none"
        elif self.mode == "none":
            if "mode" not in self.model_fields_set:
                self.mode = "bridge"
            else:
                raise ValueError("NetworkPolicy.mode cannot be 'none' when enabled is True")
        return self


class MountSpec(BaseModel):
    """Restricted bind mount specification."""

    model_config = ConfigDict(extra="forbid")

    source: Path
    target: str = "/workspace"
    read_only: bool = False
    mount_type: Literal["bind"] = "bind"

    @field_validator("target")
    @classmethod
    def _validate_target(cls, target: str) -> str:
        if not target.startswith("/") or "\x00" in target or "," in target:
            raise ValueError(f"Invalid container mount target: {target!r}")
        return target


class SandboxConfig(BaseModel):
    """Complete configuration for creating a hardened sandbox container."""

    model_config = ConfigDict(extra="forbid")

    project_id: str
    agent_id: str | None = None
    workspace_host_path: Path
    container_workdir: str = "/workspace"
    image: str = "python:3.11-slim"
    shell: str = "/bin/sh"
    resources: ResourceLimits = Field(default_factory=ResourceLimits)
    network: NetworkPolicy = Field(default_factory=NetworkPolicy)
    default_timeout_seconds: int = Field(default=30, ge=1, le=600)
    idle_ttl_seconds: int = Field(default=1800, ge=30, le=86400)
    read_only_rootfs: bool = True
    uid: int = Field(default=1000, ge=0)
    gid: int = Field(default=1000, ge=0)
    env: dict[str, str] = Field(default_factory=lambda: {"HOME": "/tmp"})

    @field_validator("project_id")
    @classmethod
    def _validate_project_id(cls, value: str) -> str:
        if not _PROJECT_ID_RE.match(value) or ".." in value:
            raise ValueError(
                "project_id must match ^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$ without '..'"
            )
        return value

    @field_validator("container_workdir")
    @classmethod
    def _validate_abs_container_path(cls, value: str) -> str:
        if (
            not value.startswith("/")
            or "\x00" in value
            or any(c.isspace() for c in value)
            or ".." in value.split("/")
        ):
            raise ValueError(f"Invalid container path: {value!r}")
        return value

    @field_validator("shell")
    @classmethod
    def _validate_shell(cls, value: str) -> str:
        return validate_shell_path(value)

    @field_validator("image")
    @classmethod
    def _validate_image(cls, value: str) -> str:
        if (
            not value
            or value.startswith("-")
            or "\x00" in value
            or any(c.isspace() for c in value)
        ):
            raise ValueError(f"Invalid container image reference: {value!r}")
        return value

    @field_validator("env")
    @classmethod
    def _validate_env(cls, value: dict[str, str]) -> dict[str, str]:
        cleaned = validate_env_vars(value)
        cleaned.setdefault("HOME", "/tmp")
        return cleaned


class RootlessStatus(BaseModel):
    """Detected Docker daemon rootless and availability status."""

    model_config = ConfigDict(extra="forbid")

    rootless: bool = False
    effective_user: str = "1000:1000"
    reason: str = ""
    docker_host: str | None = None
    security_options: list[str] = Field(default_factory=list)
    docker_available: bool = True


class CommandResult(BaseModel):
    """Structured result of executing a command inside a sandbox container."""

    model_config = ConfigDict(extra="forbid")

    session_id: str
    command: str
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    duration_ms: int = Field(default=0, ge=0)
    truncated: bool = False


class SandboxSession(BaseModel):
    """Active or historical sandbox session metadata."""

    model_config = ConfigDict(extra="forbid")

    session_id: str
    container_id: str | None = None
    container_name: str
    project_id: str
    agent_id: str | None = None
    workspace_host_path: Path
    state: SandboxState = SandboxState.CREATING
    rootless: bool = False
    created_at: datetime = Field(default_factory=utc_now)
    last_active_at: datetime = Field(default_factory=utc_now)
    expires_at: datetime = Field(default_factory=utc_now)
    config: SandboxConfig


class SandboxLogEntry(BaseModel):
    """Structured JSON log payload emitted under the nexus.sandbox logger."""

    model_config = ConfigDict(extra="forbid")

    timestamp: datetime = Field(default_factory=utc_now)
    level: str = "INFO"
    service: str = "sandbox"
    event: str
    manager_id: str
    session_id: str | None = None
    project_id: str | None = None
    container_id: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class TerminalOutputChunk(BaseModel):
    """Streaming output event emitted by an InteractiveShellSession."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["stdout", "stderr", "exit", "error"]
    data: str = ""
    exit_code: int | None = None
    error: str | None = None
    timestamp: datetime = Field(default_factory=utc_now)
