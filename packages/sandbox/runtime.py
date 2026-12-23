"""Container runtime abstractions (Docker CLI + optional Docker SDK) for Nexus OS."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shlex
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol, runtime_checkable
from uuid import uuid4

from packages.sandbox.exceptions import (
    SandboxError,
    SandboxSecurityError,
    SandboxUnavailableError,
)
from packages.sandbox.models import (
    RootlessStatus,
    SandboxConfig,
    validate_env_vars,
    validate_shell_path,
)
from packages.sandbox.pty import InteractiveTransport, SubprocessInteractiveTransport

_ROOTLESS_SOCKET_RE = re.compile(r"/run/user/\d+/docker\.sock")


@dataclass
class ExecOutput:
    """Raw execution output returned by a ContainerRuntime."""

    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False
    duration_ms: int = 0
    truncated: bool = False


@runtime_checkable
class ContainerRuntime(Protocol):
    """Protocol implemented by Docker CLI, Docker SDK, and test mock runtimes."""

    async def detect_environment(self) -> RootlessStatus: ...

    async def create_container(
        self,
        *,
        session_id: str,
        manager_id: str,
        container_name: str,
        config: SandboxConfig,
        expires_at: datetime,
        rootless_status: RootlessStatus,
        restricted_network_name: str | None = None,
        egress_proxy_url: str | None = None,
    ) -> str: ...

    async def exec_command(
        self,
        container_id: str,
        command: str,
        *,
        shell: str = "/bin/sh",
        workdir: str = "/workspace",
        env: dict[str, str] | None = None,
        timeout_seconds: int = 30,
        max_output_bytes: int = 1_048_576,
    ) -> ExecOutput: ...

    async def open_interactive(
        self,
        container_id: str,
        *,
        shell: str = "/bin/sh",
        command: list[str] | None = None,
        workdir: str = "/workspace",
        env: dict[str, str] | None = None,
        cols: int = 80,
        rows: int = 24,
        use_tty: bool = True,
    ) -> InteractiveTransport: ...

    async def inspect_container(self, container_id: str) -> dict[str, Any] | None: ...

    async def remove_container(self, container_id: str, *, force: bool = True) -> None: ...

    async def list_managed_containers(
        self, *, manager_id: str | None = None
    ) -> list[dict[str, Any]]: ...


def _truncate_bytes(data: bytes, max_bytes: int) -> tuple[str, bool]:
    max_bytes = max(max_bytes, 0)
    if len(data) <= max_bytes:
        return data.decode("utf-8", errors="replace"), False
    return data[:max_bytes].decode("utf-8", errors="replace"), True


class _StreamCapture:
    """Bounded byte accumulator retaining at most max_bytes while draining excess."""

    def __init__(self, max_bytes: int) -> None:
        self.max_bytes = max(max_bytes, 0)
        self.buffer = bytearray()
        self.truncated = False

    def append(self, chunk: bytes) -> None:
        if not chunk:
            return
        remaining = self.max_bytes - len(self.buffer)
        if remaining <= 0:
            self.truncated = True
            return
        if len(chunk) <= remaining:
            self.buffer.extend(chunk)
        else:
            self.buffer.extend(chunk[:remaining])
            self.truncated = True

    def decode(self) -> str:
        return bytes(self.buffer).decode("utf-8", errors="replace")


async def _drain_stream(stream: Any, capture: _StreamCapture) -> None:
    if stream is None:
        return
    while True:
        chunk = await stream.read(65536)
        if not chunk:
            break
        capture.append(chunk)


def _validate_workdir(workdir: str) -> str:
    if (
        not workdir.startswith("/")
        or "\x00" in workdir
        or any(c.isspace() for c in workdir)
        or ".." in workdir.split("/")
    ):
        raise SandboxSecurityError(f"Invalid container workdir: {workdir!r}")
    return workdir


def _parse_security_options(raw_stdout: str) -> list[str]:
    text = raw_stdout.strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return [text]
    if isinstance(parsed, list):
        return [str(item) for item in parsed]
    return [str(parsed)]


async def detect_docker_environment(
    docker_bin: str = "docker",
    env: Mapping[str, str] | None = None,
) -> RootlessStatus:
    """Inspect the local Docker environment for availability and rootless mode."""
    env_map = env if env is not None else os.environ
    docker_host = env_map.get("DOCKER_HOST")
    host_indicates_rootless = bool(docker_host and _ROOTLESS_SOCKET_RE.search(docker_host))

    try:
        proc = await asyncio.create_subprocess_exec(
            docker_bin,
            "info",
            "--format",
            "{{json .SecurityOptions}}",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=dict(env_map),
        )
        stdout_bytes, stderr_bytes = await asyncio.wait_for(proc.communicate(), timeout=5.0)
    except FileNotFoundError:
        return RootlessStatus(
            rootless=host_indicates_rootless,
            effective_user="0:0" if host_indicates_rootless else "1000:1000",
            reason=f"Docker CLI binary {docker_bin!r} not found",
            docker_host=docker_host,
            security_options=[],
            docker_available=False,
        )
    except TimeoutError:
        return RootlessStatus(
            rootless=host_indicates_rootless,
            effective_user="0:0" if host_indicates_rootless else "1000:1000",
            reason="Timed out querying 'docker info'",
            docker_host=docker_host,
            security_options=[],
            docker_available=False,
        )
    except OSError as exc:
        return RootlessStatus(
            rootless=host_indicates_rootless,
            effective_user="0:0" if host_indicates_rootless else "1000:1000",
            reason=f"Failed to execute docker info: {exc}",
            docker_host=docker_host,
            security_options=[],
            docker_available=False,
        )

    if proc.returncode != 0:
        err_msg = stderr_bytes.decode("utf-8", errors="replace").strip() or "docker info failed"
        return RootlessStatus(
            rootless=host_indicates_rootless,
            effective_user="0:0" if host_indicates_rootless else "1000:1000",
            reason=err_msg,
            docker_host=docker_host,
            security_options=[],
            docker_available=False,
        )

    security_options = _parse_security_options(stdout_bytes.decode("utf-8", errors="replace"))
    secopt_rootless = any("rootless" in opt.lower() for opt in security_options)
    is_rootless = secopt_rootless or host_indicates_rootless

    if is_rootless:
        reason = (
            "Detected rootless Docker via SecurityOptions"
            if secopt_rootless
            else "Detected rootless Docker via DOCKER_HOST socket path"
        )
        effective_user = "0:0"
    else:
        reason = "Standard rootful Docker daemon detected"
        effective_user = "1000:1000"

    return RootlessStatus(
        rootless=is_rootless,
        effective_user=effective_user,
        reason=reason,
        docker_host=docker_host,
        security_options=security_options,
        docker_available=True,
    )


def _validate_container_id(container_id: str) -> str:
    cleaned = container_id.strip()
    if (
        not cleaned
        or cleaned.startswith("-")
        or "\x00" in cleaned
        or any(c.isspace() for c in cleaned)
    ):
        raise SandboxSecurityError(f"Invalid container identifier: {container_id!r}")
    return cleaned


def _parse_labels_field(raw_labels: Any) -> dict[str, str]:
    if isinstance(raw_labels, dict):
        return {str(k): str(v) for k, v in raw_labels.items()}
    if not isinstance(raw_labels, str) or not raw_labels.strip():
        return {}
    result: dict[str, str] = {}
    for item in raw_labels.split(","):
        if "=" in item:
            k, v = item.split("=", 1)
            result[k.strip()] = v.strip()
    return result


class DockerCLIRuntime:
    """ContainerRuntime powered by `asyncio.create_subprocess_exec('docker', ..., shell=False)`."""

    def __init__(self, docker_bin: str = "docker") -> None:
        self.docker_bin = docker_bin

    async def detect_environment(self) -> RootlessStatus:
        return await detect_docker_environment(docker_bin=self.docker_bin)

    def build_run_args(
        self,
        *,
        session_id: str,
        manager_id: str,
        container_name: str,
        config: SandboxConfig,
        expires_at: datetime,
        rootless_status: RootlessStatus,
        restricted_network_name: str | None = None,
        egress_proxy_url: str | None = None,
    ) -> list[str]:
        """Build hardened `docker run` CLI arguments (without invoking a shell)."""
        if container_name.startswith("-") or any(c.isspace() for c in container_name):
            raise SandboxSecurityError(f"Invalid container name: {container_name!r}")

        workspace_str = str(config.workspace_host_path)
        if "\x00" in workspace_str or "," in workspace_str:
            raise SandboxSecurityError(
                "Workspace host path contains characters unsafe for Docker --mount syntax"
            )

        expires_iso = expires_at.isoformat().replace("+00:00", "Z")
        args: list[str] = [
            "run",
            "--detach",
            "--init",
            "--name",
            container_name,
            "--label",
            "nexus.managed=true",
            "--label",
            f"nexus.manager_id={manager_id}",
            "--label",
            f"nexus.project_id={config.project_id}",
            "--label",
            f"nexus.session_id={session_id}",
            "--label",
            f"nexus.expires_at={expires_iso}",
        ]

        # Non-root enforcement (rootless-aware)
        if not rootless_status.rootless:
            if config.uid <= 0 or config.gid <= 0:
                raise SandboxSecurityError(
                    "Standard Docker mode requires non-root uid > 0 and gid > 0"
                )
            args.extend(["--user", f"{config.uid}:{config.gid}"])
        else:
            effective_user = rootless_status.effective_user or "0:0"
            args.extend(["--user", effective_user])

        # Hardening & filesystem isolation
        args.extend(
            [
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges:true",
            ]
        )
        if config.read_only_rootfs:
            args.append("--read-only")

        args.extend(
            [
                "--tmpfs",
                f"/tmp:rw,noexec,nosuid,nodev,size={config.resources.tmpfs_size_mb}m",
                "--tmpfs",
                "/run:rw,noexec,nosuid,nodev,size=64m",
                "--mount",
                f"type=bind,src={workspace_str},dst=/workspace",
                "--workdir",
                config.container_workdir,
            ]
        )

        # Environment variables (validate & enforce HOME=/tmp)
        merged_env = validate_env_vars(dict(config.env))
        merged_env.setdefault("HOME", "/tmp")

        # Network isolation (fail-closed on restricted mode without proxy/network)
        if not config.network.enabled:
            args.append("--network=none")
        elif config.network.mode == "bridge":
            args.append("--network=bridge")
            for dns in config.network.dns_servers:
                args.extend(["--dns", dns])
        elif config.network.mode == "restricted":
            if not restricted_network_name and not egress_proxy_url:
                raise SandboxSecurityError(
                    "Network mode 'restricted' requires an explicit egress proxy or "
                    "restricted Docker network; failing closed."
                )
            if restricted_network_name:
                if restricted_network_name.startswith("-"):
                    raise SandboxSecurityError("Invalid restricted network name")
                args.append(f"--network={restricted_network_name}")
            else:
                args.append("--network=bridge")
            if egress_proxy_url:
                merged_env.setdefault("HTTP_PROXY", egress_proxy_url)
                merged_env.setdefault("HTTPS_PROXY", egress_proxy_url)
                merged_env.setdefault("http_proxy", egress_proxy_url)
                merged_env.setdefault("https_proxy", egress_proxy_url)
                merged_env.setdefault("http_proxy", egress_proxy_url)
                merged_env.setdefault("https_proxy", egress_proxy_url)
            for dns in config.network.dns_servers:
                args.extend(["--dns", dns])
        else:
            args.append("--network=none")

        for key in sorted(merged_env):
            args.extend(["-e", f"{key}={merged_env[key]}"])

        # Resource limits
        args.extend(
            [
                f"--cpus={config.resources.cpus}",
                f"--memory={config.resources.memory_mb}m",
                f"--memory-swap={config.resources.memory_swap_mb}m",
                f"--pids-limit={config.resources.pids_limit}",
                "--ulimit",
                f"nofile={config.resources.nofile_limit}:{config.resources.nofile_limit}",
            ]
        )

        # Image and keep-alive entrypoint
        args.extend([config.image, "tail", "-f", "/dev/null"])
        return args

    async def create_container(
        self,
        *,
        session_id: str,
        manager_id: str,
        container_name: str,
        config: SandboxConfig,
        expires_at: datetime,
        rootless_status: RootlessStatus,
        restricted_network_name: str | None = None,
        egress_proxy_url: str | None = None,
    ) -> str:
        args = self.build_run_args(
            session_id=session_id,
            manager_id=manager_id,
            container_name=container_name,
            config=config,
            expires_at=expires_at,
            rootless_status=rootless_status,
            restricted_network_name=restricted_network_name,
            egress_proxy_url=egress_proxy_url,
        )
        try:
            proc = await asyncio.create_subprocess_exec(
                self.docker_bin,
                *args,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout_bytes, stderr_bytes = await asyncio.wait_for(proc.communicate(), timeout=30.0)
        except FileNotFoundError as exc:
            raise SandboxUnavailableError(
                f"Docker binary {self.docker_bin!r} was not found"
            ) from exc
        except TimeoutError as exc:
            raise SandboxUnavailableError("Timed out waiting for 'docker run'") from exc
        except OSError as exc:
            raise SandboxUnavailableError(f"Failed to invoke docker run: {exc}") from exc

        if proc.returncode != 0:
            err = stderr_bytes.decode("utf-8", errors="replace").strip()
            lowered = err.lower()
            if (
                "cannot connect to the docker daemon" in lowered
                or "is the docker daemon" in lowered
            ):
                raise SandboxUnavailableError(err)
            raise SandboxError(f"docker run failed with exit code {proc.returncode}: {err}")

        container_id = stdout_bytes.decode("utf-8", errors="replace").strip()
        if not container_id:
            raise SandboxError("docker run succeeded but returned an empty container ID")
        return container_id

    async def _kill_in_container_pgid(self, container_id: str, pid_file: str) -> None:
        """Read PGID from in-container pid_file and run `docker exec <id> kill -KILL -<pgid>`."""
        safe_id = _validate_container_id(container_id)
        pgid: int | None = None
        try:
            cat_proc = await asyncio.create_subprocess_exec(
                self.docker_bin,
                "exec",
                safe_id,
                "cat",
                pid_file,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout_bytes, _ = await asyncio.wait_for(cat_proc.communicate(), timeout=3.0)
            if cat_proc.returncode == 0:
                raw_pid = stdout_bytes.decode("utf-8", errors="replace").strip()
                if raw_pid.isdigit():
                    parsed = int(raw_pid)
                    if parsed > 1:
                        pgid = parsed
        except (OSError, TimeoutError):
            pgid = None

        if pgid is not None:
            try:
                kill_proc = await asyncio.create_subprocess_exec(
                    self.docker_bin,
                    "exec",
                    safe_id,
                    "kill",
                    "-KILL",
                    f"-{pgid}",
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                await asyncio.wait_for(kill_proc.communicate(), timeout=3.0)
                if kill_proc.returncode != 0:
                    fallback_proc = await asyncio.create_subprocess_exec(
                        self.docker_bin,
                        "exec",
                        safe_id,
                        "kill",
                        "-KILL",
                        str(pgid),
                        stdin=asyncio.subprocess.DEVNULL,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                    )
                    await asyncio.wait_for(fallback_proc.communicate(), timeout=3.0)
            except (OSError, TimeoutError):
                pass

        with contextlib.suppress(OSError, TimeoutError):
            rm_proc = await asyncio.create_subprocess_exec(
                self.docker_bin,
                "exec",
                safe_id,
                "rm",
                "-f",
                pid_file,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            await asyncio.wait_for(rm_proc.communicate(), timeout=2.0)

    def build_exec_args(
        self,
        *,
        container_id: str,
        command: str,
        pid_file: str,
        shell: str = "/bin/sh",
        workdir: str = "/workspace",
        env: dict[str, str] | None = None,
        timeout_seconds: int = 30,
    ) -> list[str]:
        """Build hardened `docker exec -i` arguments with PGID/timeout wrapper."""
        safe_id = _validate_container_id(container_id)
        safe_workdir = _validate_workdir(workdir)
        safe_shell = validate_shell_path(shell)
        quoted_shell = shlex.quote(safe_shell)

        args: list[str] = ["exec", "-i", "-w", safe_workdir]
        if env:
            validated_env = validate_env_vars(env)
            for key in sorted(validated_env):
                args.extend(["-e", f"{key}={validated_env[key]}"])

        wrapper_script = (
            f'pid_file="{pid_file}"; '
            'printf "%s\\n" "$$" > "$pid_file"; '
            'trap \'rm -f "$pid_file"\' EXIT; '
            "if command -v timeout >/dev/null 2>&1; then "
            f'exec timeout -s KILL {int(timeout_seconds)} {quoted_shell} -lc "$1"; '
            "else "
            f'exec {quoted_shell} -lc "$1"; '
            "fi"
        )
        args.extend([safe_id, safe_shell, "-c", wrapper_script, "nexus-exec", command])
        return args

    async def exec_command(
        self,
        container_id: str,
        command: str,
        *,
        shell: str = "/bin/sh",
        workdir: str = "/workspace",
        env: dict[str, str] | None = None,
        timeout_seconds: int = 30,
        max_output_bytes: int = 1_048_576,
    ) -> ExecOutput:
        exec_id = uuid4().hex[:12]
        pid_file = f"/tmp/.nexus_exec_{exec_id}.pid"
        args = self.build_exec_args(
            container_id=container_id,
            command=command,
            pid_file=pid_file,
            shell=shell,
            workdir=workdir,
            env=env,
            timeout_seconds=timeout_seconds,
        )

        started = time.monotonic()
        try:
            proc = await asyncio.create_subprocess_exec(
                self.docker_bin,
                *args,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise SandboxUnavailableError(
                f"Docker binary {self.docker_bin!r} was not found"
            ) from exc
        except OSError as exc:
            raise SandboxUnavailableError(f"Failed to execute docker exec: {exc}") from exc

        proc_stdout = getattr(proc, "stdout", None)
        proc_stderr = getattr(proc, "stderr", None)
        if proc_stdout is None and proc_stderr is None and hasattr(proc, "communicate"):
            try:
                stdout_bytes, stderr_bytes = await asyncio.wait_for(
                    proc.communicate(),
                    timeout=float(timeout_seconds),
                )
            except asyncio.CancelledError:
                await self._kill_in_container_pgid(container_id, pid_file)
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                with contextlib.suppress(Exception):
                    await proc.wait()
                raise
            except TimeoutError:
                await self._kill_in_container_pgid(container_id, pid_file)
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                partial_out = b""
                partial_err = b""
                with contextlib.suppress(Exception):
                    partial_out, partial_err = await asyncio.wait_for(
                        proc.communicate(), timeout=2.0
                    )
                elapsed_ms = int((time.monotonic() - started) * 1000)
                stdout_str, out_trunc = _truncate_bytes(partial_out, max_output_bytes)
                stderr_str, err_trunc = _truncate_bytes(partial_err, max_output_bytes)
                return ExecOutput(
                    exit_code=124,
                    stdout=stdout_str,
                    stderr=stderr_str,
                    timed_out=True,
                    duration_ms=elapsed_ms,
                    truncated=out_trunc or err_trunc,
                )

            elapsed_ms = int((time.monotonic() - started) * 1000)
            rc = proc.returncode if proc.returncode is not None else 0
            stdout_str, out_trunc = _truncate_bytes(stdout_bytes, max_output_bytes)
            stderr_str, err_trunc = _truncate_bytes(stderr_bytes, max_output_bytes)
            timed_out = rc == 124 and (elapsed_ms >= max(500, int(timeout_seconds * 900)))
            return ExecOutput(
                exit_code=rc,
                stdout=stdout_str,
                stderr=stderr_str,
                timed_out=timed_out,
                duration_ms=elapsed_ms,
                truncated=out_trunc or err_trunc,
            )

        out_capture = _StreamCapture(max_output_bytes)
        err_capture = _StreamCapture(max_output_bytes)
        out_task = asyncio.create_task(_drain_stream(proc_stdout, out_capture))
        err_task = asyncio.create_task(_drain_stream(proc_stderr, err_capture))
        wait_task = asyncio.create_task(proc.wait())
        gather_fut = asyncio.gather(out_task, err_task, wait_task)

        try:
            await asyncio.wait_for(gather_fut, timeout=float(timeout_seconds))
        except asyncio.CancelledError:
            for task in (out_task, err_task, wait_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(out_task, err_task, wait_task, return_exceptions=True)
            await self._kill_in_container_pgid(container_id, pid_file)
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            with contextlib.suppress(Exception):
                await proc.wait()
            raise
        except TimeoutError:
            for task in (out_task, err_task, wait_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(out_task, err_task, wait_task, return_exceptions=True)
            await self._kill_in_container_pgid(container_id, pid_file)
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(_drain_stream(proc_stdout, out_capture), timeout=0.2)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(_drain_stream(proc_stderr, err_capture), timeout=0.2)
            elapsed_ms = int((time.monotonic() - started) * 1000)
            return ExecOutput(
                exit_code=124,
                stdout=out_capture.decode(),
                stderr=err_capture.decode(),
                timed_out=True,
                duration_ms=elapsed_ms,
                truncated=out_capture.truncated or err_capture.truncated,
            )

        elapsed_ms = int((time.monotonic() - started) * 1000)
        rc = proc.returncode if proc.returncode is not None else 0
        timed_out = rc == 124 and (elapsed_ms >= max(500, int(timeout_seconds * 900)))
        return ExecOutput(
            exit_code=rc,
            stdout=out_capture.decode(),
            stderr=err_capture.decode(),
            timed_out=timed_out,
            duration_ms=elapsed_ms,
            truncated=out_capture.truncated or err_capture.truncated,
        )

    async def open_interactive(
        self,
        container_id: str,
        *,
        shell: str = "/bin/sh",
        command: list[str] | None = None,
        workdir: str = "/workspace",
        env: dict[str, str] | None = None,
        cols: int = 80,
        rows: int = 24,
        use_tty: bool = True,
    ) -> InteractiveTransport:
        safe_id = _validate_container_id(container_id)
        safe_workdir = _validate_workdir(workdir)
        safe_shell = validate_shell_path(shell)
        quoted_shell = shlex.quote(safe_shell)

        shell_id = uuid4().hex[:12]
        pid_file = f"/tmp/.nexus_pty_{shell_id}.pid"

        args: list[str] = ["exec", "-i"]
        master_fd: int | None = None
        slave_fd: int | None = None
        actual_tty = False

        if use_tty and sys.platform != "win32":
            try:
                import fcntl
                import pty as stdlib_pty
                import struct
                import termios

                master_fd, slave_fd = stdlib_pty.openpty()
                winsize = struct.pack("HHHH", rows, cols, 0, 0)
                fcntl.ioctl(master_fd, termios.TIOCSWINSZ, winsize)
                args.append("-t")
                actual_tty = True
            except (ImportError, OSError):
                if master_fd is not None:
                    with contextlib.suppress(OSError):
                        os.close(master_fd)
                if slave_fd is not None:
                    with contextlib.suppress(OSError):
                        os.close(slave_fd)
                master_fd = None
                slave_fd = None
                actual_tty = False

        args.extend(["-w", safe_workdir])
        merged_env = validate_env_vars(env or {})
        merged_env.setdefault("TERM", "xterm-256color")
        merged_env.setdefault("COLUMNS", str(cols))
        merged_env.setdefault("LINES", str(rows))
        for key in sorted(merged_env):
            args.extend(["-e", f"{key}={merged_env[key]}"])

        if command:
            wrapper = (
                f'printf "%s\\n" "$$" > "{pid_file}"; '
                'exec "$@"'
            )
            args.extend([safe_id, safe_shell, "-c", wrapper, "nexus-pty", *command])
        else:
            wrapper = (
                f'printf "%s\\n" "$$" > "{pid_file}"; '
                f"exec {quoted_shell}"
            )
            args.extend([safe_id, safe_shell, "-c", wrapper])

        try:
            if actual_tty and slave_fd is not None:
                proc = await asyncio.create_subprocess_exec(
                    self.docker_bin,
                    *args,
                    stdin=slave_fd,
                    stdout=slave_fd,
                    stderr=slave_fd,
                )
                with contextlib.suppress(OSError):
                    os.close(slave_fd)
                slave_fd = None
            else:
                proc = await asyncio.create_subprocess_exec(
                    self.docker_bin,
                    *args,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
        except FileNotFoundError as exc:
            if master_fd is not None:
                with contextlib.suppress(OSError):
                    os.close(master_fd)
            if slave_fd is not None:
                with contextlib.suppress(OSError):
                    os.close(slave_fd)
            raise SandboxUnavailableError(
                f"Docker binary {self.docker_bin!r} was not found"
            ) from exc
        except OSError as exc:
            if master_fd is not None:
                with contextlib.suppress(OSError):
                    os.close(master_fd)
            if slave_fd is not None:
                with contextlib.suppress(OSError):
                    os.close(slave_fd)
            raise SandboxUnavailableError(f"Failed to start interactive shell: {exc}") from exc

        return SubprocessInteractiveTransport(
            process=proc,
            container_id=safe_id,
            pid_file=pid_file,
            docker_bin=self.docker_bin,
            use_tty=actual_tty,
            master_fd=master_fd,
            cols=cols,
            rows=rows,
        )

    async def inspect_container(self, container_id: str) -> dict[str, Any] | None:
        safe_id = _validate_container_id(container_id)
        try:
            proc = await asyncio.create_subprocess_exec(
                self.docker_bin,
                "inspect",
                safe_id,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout_bytes, _ = await asyncio.wait_for(proc.communicate(), timeout=5.0)
        except (FileNotFoundError, OSError, TimeoutError):
            return None

        if proc.returncode != 0:
            return None
        try:
            data = json.loads(stdout_bytes.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            return None
        if isinstance(data, list) and data and isinstance(data[0], dict):
            return data[0]
        return None

    async def remove_container(self, container_id: str, *, force: bool = True) -> None:
        safe_id = _validate_container_id(container_id)
        args = ["rm"]
        if force:
            args.append("-f")
        args.append(safe_id)

        try:
            proc = await asyncio.create_subprocess_exec(
                self.docker_bin,
                *args,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, stderr_bytes = await asyncio.wait_for(proc.communicate(), timeout=15.0)
        except FileNotFoundError as exc:
            raise SandboxUnavailableError(
                f"Docker binary {self.docker_bin!r} was not found"
            ) from exc
        except (OSError, TimeoutError) as exc:
            raise SandboxError(f"Failed to remove container {safe_id}: {exc}") from exc

        if proc.returncode != 0:
            err = stderr_bytes.decode("utf-8", errors="replace").strip()
            if "no such container" in err.lower():
                return
            raise SandboxError(f"docker rm failed for {safe_id}: {err}")

    async def list_managed_containers(
        self, *, manager_id: str | None = None
    ) -> list[dict[str, Any]]:
        args = ["ps", "-a", "--filter", "label=nexus.managed=true"]
        if manager_id is not None:
            args.extend(["--filter", f"label=nexus.manager_id={manager_id}"])
        args.extend(["--format", "{{json .}}"])

        try:
            proc = await asyncio.create_subprocess_exec(
                self.docker_bin,
                *args,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout_bytes, stderr_bytes = await asyncio.wait_for(proc.communicate(), timeout=10.0)
        except FileNotFoundError as exc:
            raise SandboxUnavailableError(
                f"Docker binary {self.docker_bin!r} was not found"
            ) from exc
        except (OSError, TimeoutError) as exc:
            raise SandboxError(f"Failed to list managed containers: {exc}") from exc

        if proc.returncode != 0:
            err = stderr_bytes.decode("utf-8", errors="replace").strip()
            raise SandboxError(f"docker ps failed: {err}")

        containers: list[dict[str, Any]] = []
        for line in stdout_bytes.decode("utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(entry, dict):
                continue
            containers.append(
                {
                    "id": str(entry.get("ID", entry.get("id", ""))),
                    "name": str(entry.get("Names", entry.get("name", ""))),
                    "state": str(entry.get("State", entry.get("state", ""))),
                    "status": str(entry.get("Status", entry.get("status", ""))),
                    "labels": _parse_labels_field(entry.get("Labels", entry.get("labels"))),
                }
            )
        return containers


class _SDKInteractiveTransport:
    """InteractiveTransport backed by Docker SDK exec_start(socket=True)."""

    def __init__(
        self,
        *,
        container: Any,
        exec_id: str,
        sock: Any,
        pid_file: str,
        use_tty: bool = False,
    ) -> None:
        self._container = container
        self._exec_id = exec_id
        self._sock = sock
        self._pid_file = pid_file
        self._use_tty = use_tty
        self._closed = False
        self._exit_code: int | None = None

    async def write(self, data: bytes) -> None:
        if self._closed:
            raise SandboxError("Cannot write to closed SDK interactive transport")
        raw_sock = getattr(self._sock, "_sock", self._sock)
        await asyncio.to_thread(raw_sock.sendall, data)

    async def read_stdout(self, n: int = 4096) -> bytes:
        if self._closed:
            return b""
        raw_sock = getattr(self._sock, "_sock", self._sock)
        try:
            return await asyncio.to_thread(raw_sock.recv, n)
        except OSError:
            return b""

    async def read_stderr(self, n: int = 4096) -> bytes:
        return b""

    async def wait(self) -> int:
        if self._exit_code is not None:
            return self._exit_code
        client = self._container.client
        info = await asyncio.to_thread(client.api.exec_inspect, self._exec_id)
        rc = info.get("ExitCode")
        self._exit_code = int(rc) if rc is not None else 0
        return self._exit_code

    async def resize(self, cols: int, rows: int) -> None:
        if self._use_tty:
            client = self._container.client
            with contextlib.suppress(Exception):
                await asyncio.to_thread(
                    client.api.exec_resize,
                    self._exec_id,
                    height=rows,
                    width=cols,
                )

    async def signal(self, sig: str) -> None:
        from packages.sandbox.pty import normalize_signal_name

        short_sig = normalize_signal_name(sig)
        if short_sig == "INT" and self._use_tty and not self._closed:
            try:
                await self.write(b"\x03")
                return
            except (SandboxError, OSError, ValueError):
                pass
        script = (
            f'if [ -f "{self._pid_file}" ]; then '
            f'pgid="$(tr -dc "0-9" < "{self._pid_file}")"; '
            'if [ -n "$pgid" ] && [ "$pgid" -gt 1 ] 2>/dev/null; then '
            f'kill -{short_sig} -"$pgid" 2>/dev/null '
            f'|| kill -{short_sig} "$pgid" 2>/dev/null; '
            "fi; fi"
        )
        with contextlib.suppress(Exception):
            await asyncio.to_thread(self._container.exec_run, ["/bin/sh", "-c", script])

    async def terminate(self, force: bool = False) -> int:
        await self.signal("KILL" if force else "TERM")
        with contextlib.suppress(Exception):
            await asyncio.to_thread(self._container.exec_run, ["rm", "-f", self._pid_file])
        await self.close()
        return self._exit_code if self._exit_code is not None else 0

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        with contextlib.suppress(Exception):
            self._sock.close()


class DockerSDKRuntime:
    """Optional ContainerRuntime using lazy-imported `docker` Python SDK."""

    def __init__(self, base_url: str | None = None) -> None:
        self._base_url = base_url
        self._client: Any | None = None

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            import docker
        except ImportError as exc:
            raise SandboxUnavailableError(
                "Optional 'docker' Python SDK is not installed. "
                "Install nexus-sandbox[docker] or use DockerCLIRuntime."
            ) from exc

        try:
            self._client = (
                docker.DockerClient(base_url=self._base_url)
                if self._base_url
                else docker.from_env()
            )
            self._client.ping()
        except Exception as exc:
            raise SandboxUnavailableError(f"Docker SDK daemon unavailable: {exc}") from exc
        return self._client

    async def detect_environment(self) -> RootlessStatus:
        docker_host = self._base_url or os.environ.get("DOCKER_HOST")
        host_rootless = bool(docker_host and _ROOTLESS_SOCKET_RE.search(docker_host))
        try:
            client = await asyncio.to_thread(self._get_client)
            info = await asyncio.to_thread(client.info)
        except SandboxUnavailableError as exc:
            return RootlessStatus(
                rootless=host_rootless,
                effective_user="0:0" if host_rootless else "1000:1000",
                reason=exc.message,
                docker_host=docker_host,
                docker_available=False,
            )

        security_options = [str(x) for x in info.get("SecurityOptions", [])]
        is_rootless = host_rootless or any("rootless" in opt.lower() for opt in security_options)
        return RootlessStatus(
            rootless=is_rootless,
            effective_user="0:0" if is_rootless else "1000:1000",
            reason="Detected via Docker SDK info",
            docker_host=docker_host,
            security_options=security_options,
            docker_available=True,
        )

    async def create_container(
        self,
        *,
        session_id: str,
        manager_id: str,
        container_name: str,
        config: SandboxConfig,
        expires_at: datetime,
        rootless_status: RootlessStatus,
        restricted_network_name: str | None = None,
        egress_proxy_url: str | None = None,
    ) -> str:
        client = await asyncio.to_thread(self._get_client)
        import docker.types

        if not rootless_status.rootless:
            if config.uid <= 0 or config.gid <= 0:
                raise SandboxSecurityError(
                    "Standard Docker mode requires non-root uid > 0 and gid > 0"
                )
            user_spec = f"{config.uid}:{config.gid}"
        else:
            user_spec = rootless_status.effective_user or "0:0"

        merged_env = validate_env_vars(dict(config.env))
        merged_env.setdefault("HOME", "/tmp")

        if not config.network.enabled:
            network_mode = "none"
        elif config.network.mode == "bridge":
            network_mode = "bridge"
        elif config.network.mode == "restricted":
            if not restricted_network_name and not egress_proxy_url:
                raise SandboxSecurityError(
                    "Network mode 'restricted' requires an explicit egress proxy or "
                    "restricted Docker network; failing closed."
                )
            network_mode = restricted_network_name or "bridge"
            if egress_proxy_url:
                merged_env.setdefault("HTTP_PROXY", egress_proxy_url)
                merged_env.setdefault("HTTPS_PROXY", egress_proxy_url)
                merged_env.setdefault("http_proxy", egress_proxy_url)
                merged_env.setdefault("https_proxy", egress_proxy_url)
        else:
            network_mode = "none"

        expires_iso = expires_at.isoformat().replace("+00:00", "Z")
        labels = {
            "nexus.managed": "true",
            "nexus.manager_id": manager_id,
            "nexus.project_id": config.project_id,
            "nexus.session_id": session_id,
            "nexus.expires_at": expires_iso,
        }
        mounts = [
            docker.types.Mount(
                target="/workspace",
                source=str(config.workspace_host_path),
                type="bind",
                read_only=False,
            )
        ]
        ulimits = [
            docker.types.Ulimit(
                name="nofile",
                soft=config.resources.nofile_limit,
                hard=config.resources.nofile_limit,
            )
        ]
        tmpfs = {
            "/tmp": f"rw,noexec,nosuid,nodev,size={config.resources.tmpfs_size_mb}m",
            "/run": "rw,noexec,nosuid,nodev,size=64m",
        }

        container = await asyncio.to_thread(
            client.containers.run,
            config.image,
            command=["tail", "-f", "/dev/null"],
            detach=True,
            init=True,
            name=container_name,
            labels=labels,
            user=user_spec,
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
            read_only=config.read_only_rootfs,
            tmpfs=tmpfs,
            mounts=mounts,
            working_dir=config.container_workdir,
            environment=merged_env,
            nano_cpus=int(config.resources.cpus * 1_000_000_000),
            mem_limit=f"{config.resources.memory_mb}m",
            memswap_limit=f"{config.resources.memory_swap_mb}m",
            pids_limit=config.resources.pids_limit,
            ulimits=ulimits,
            network_mode=network_mode,
            dns=config.network.dns_servers or None,
        )
        return str(container.id)

    async def _kill_container_pgid(
        self,
        container: Any,
        shell: str,
        pid_file: str,
    ) -> None:
        kill_script = (
            f'if [ -f "{pid_file}" ]; then '
            f'pgid="$(tr -dc "0-9" < "{pid_file}")"; '
            'if [ -n "$pgid" ] && [ "$pgid" -gt 1 ] 2>/dev/null; then '
            'kill -KILL -"$pgid" 2>/dev/null || kill -KILL "$pgid" 2>/dev/null; '
            f'fi; rm -f "{pid_file}"; fi'
        )
        with contextlib.suppress(Exception):
            await asyncio.to_thread(container.exec_run, [shell, "-c", kill_script])

    async def exec_command(
        self,
        container_id: str,
        command: str,
        *,
        shell: str = "/bin/sh",
        workdir: str = "/workspace",
        env: dict[str, str] | None = None,
        timeout_seconds: int = 30,
        max_output_bytes: int = 1_048_576,
    ) -> ExecOutput:
        safe_id = _validate_container_id(container_id)
        safe_workdir = _validate_workdir(workdir)
        safe_shell = validate_shell_path(shell)
        quoted_shell = shlex.quote(safe_shell)
        client = await asyncio.to_thread(self._get_client)
        container = await asyncio.to_thread(client.containers.get, safe_id)
        exec_id = uuid4().hex[:12]
        pid_file = f"/tmp/.nexus_exec_{exec_id}.pid"
        wrapper = (
            f'pid_file="{pid_file}"; '
            'printf "%s\\n" "$$" > "$pid_file"; '
            'trap \'rm -f "$pid_file"\' EXIT; '
            "if command -v timeout >/dev/null 2>&1; then "
            f'exec timeout -s KILL {int(timeout_seconds)} {quoted_shell} -lc "$1"; '
            "else "
            f'exec {quoted_shell} -lc "$1"; '
            "fi"
        )
        started = time.monotonic()
        try:
            res = await asyncio.wait_for(
                asyncio.to_thread(
                    container.exec_run,
                    [safe_shell, "-c", wrapper, "nexus-exec", command],
                    workdir=safe_workdir,
                    environment=validate_env_vars(env) if env else None,
                    demux=True,
                ),
                timeout=float(timeout_seconds),
            )
        except asyncio.CancelledError:
            await self._kill_container_pgid(container, safe_shell, pid_file)
            raise
        except TimeoutError:
            await self._kill_container_pgid(container, safe_shell, pid_file)
            elapsed_ms = int((time.monotonic() - started) * 1000)
            return ExecOutput(
                exit_code=124,
                stdout="",
                stderr="",
                timed_out=True,
                duration_ms=elapsed_ms,
            )

        elapsed_ms = int((time.monotonic() - started) * 1000)
        stdout_raw, stderr_raw = (
            res.output if isinstance(res.output, tuple) else (res.output, b"")
        )
        stdout_str, out_trunc = _truncate_bytes(stdout_raw or b"", max_output_bytes)
        stderr_str, err_trunc = _truncate_bytes(stderr_raw or b"", max_output_bytes)
        return ExecOutput(
            exit_code=int(res.exit_code or 0),
            stdout=stdout_str,
            stderr=stderr_str,
            timed_out=False,
            duration_ms=elapsed_ms,
            truncated=out_trunc or err_trunc,
        )

    async def open_interactive(
        self,
        container_id: str,
        *,
        shell: str = "/bin/sh",
        command: list[str] | None = None,
        workdir: str = "/workspace",
        env: dict[str, str] | None = None,
        cols: int = 80,
        rows: int = 24,
        use_tty: bool = True,
    ) -> InteractiveTransport:
        safe_id = _validate_container_id(container_id)
        safe_workdir = _validate_workdir(workdir)
        safe_shell = validate_shell_path(shell)
        quoted_shell = shlex.quote(safe_shell)
        client = await asyncio.to_thread(self._get_client)
        container = await asyncio.to_thread(client.containers.get, safe_id)
        pid_file = f"/tmp/.nexus_pty_{uuid4().hex[:12]}.pid"
        if command:
            cmd = [
                safe_shell,
                "-c",
                f'printf "%s\\n" "$$" > "{pid_file}"; exec "$@"',
                "nexus-pty",
                *command,
            ]
        else:
            cmd = [
                safe_shell,
                "-c",
                f'printf "%s\\n" "$$" > "{pid_file}"; exec {quoted_shell}',
            ]
        exec_obj = await asyncio.to_thread(
            client.api.exec_create,
            container.id,
            cmd,
            stdin=True,
            stdout=True,
            stderr=True,
            tty=use_tty,
            workdir=safe_workdir,
            environment=validate_env_vars(env) if env else None,
        )
        sock = await asyncio.to_thread(
            client.api.exec_start,
            exec_obj["Id"],
            tty=use_tty,
            socket=True,
        )
        return _SDKInteractiveTransport(
            container=container,
            exec_id=exec_obj["Id"],
            sock=sock,
            pid_file=pid_file,
            use_tty=use_tty,
        )

    async def inspect_container(self, container_id: str) -> dict[str, Any] | None:
        client = await asyncio.to_thread(self._get_client)
        safe_id = _validate_container_id(container_id)
        try:
            container = await asyncio.to_thread(client.containers.get, safe_id)
            return dict(container.attrs)
        except (OSError, RuntimeError, ValueError, LookupError):
            return None

    async def remove_container(self, container_id: str, *, force: bool = True) -> None:
        client = await asyncio.to_thread(self._get_client)
        safe_id = _validate_container_id(container_id)
        try:
            container = await asyncio.to_thread(client.containers.get, safe_id)
            await asyncio.to_thread(container.remove, force=force)
        except Exception as exc:
            if "not found" in str(exc).lower() or "no such container" in str(exc).lower():
                return
            raise SandboxError(f"Failed to remove container {safe_id}: {exc}") from exc

    async def list_managed_containers(
        self, *, manager_id: str | None = None
    ) -> list[dict[str, Any]]:
        client = await asyncio.to_thread(self._get_client)
        label_filters = ["nexus.managed=true"]
        if manager_id is not None:
            label_filters.append(f"nexus.manager_id={manager_id}")
        containers = await asyncio.to_thread(
            client.containers.list,
            all=True,
            filters={"label": label_filters},
        )
        results: list[dict[str, Any]] = []
        for container in containers:
            results.append(
                {
                    "id": str(container.id),
                    "name": str(container.name),
                    "state": str(container.status),
                    "status": str(container.status),
                    "labels": dict(container.labels or {}),
                }
            )
        return results


__all__ = [
    "ContainerRuntime",
    "DockerCLIRuntime",
    "DockerSDKRuntime",
    "ExecOutput",
    "detect_docker_environment",
]
