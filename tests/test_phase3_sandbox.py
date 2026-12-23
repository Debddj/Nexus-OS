"""Isolated unit tests for packages/sandbox/ (no live Docker daemon required)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from packages.sandbox import (
    ContainerRuntime,
    DockerCLIRuntime,
    DockerSDKRuntime,
    InteractiveShellSession,
    NetworkPolicy,
    ResourceLimits,
    RootlessStatus,
    SandboxConfig,
    SandboxManager,
    SandboxPolicy,
    SandboxSecurityError,
    SandboxSessionNotFoundError,
    SandboxState,
    SandboxUnavailableError,
    SubprocessInteractiveTransport,
    TerminalOutputChunk,
    detect_docker_environment,
    redact_sandbox_secrets,
)
from packages.sandbox.runtime import ExecOutput


class FakeInteractiveTransport:
    """In-memory InteractiveTransport for deterministic PTY/pipe unit tests."""

    def __init__(self, *, exit_code: int = 0) -> None:
        self.written: list[bytes] = []
        self.stdout_chunks: asyncio.Queue[bytes] = asyncio.Queue()
        self.stderr_chunks: asyncio.Queue[bytes] = asyncio.Queue()
        self.resized_to: list[tuple[int, int]] = []
        self.signals: list[str] = []
        self.terminated: list[bool] = []
        self.closed = False
        self._exit_code = exit_code
        self._done = asyncio.Event()

    async def write(self, data: bytes) -> None:
        self.written.append(data)

    async def read_stdout(self, n: int = 4096) -> bytes:
        return await self.stdout_chunks.get()

    async def read_stderr(self, n: int = 4096) -> bytes:
        return await self.stderr_chunks.get()

    async def wait(self) -> int:
        await self._done.wait()
        return self._exit_code

    async def resize(self, cols: int, rows: int) -> None:
        self.resized_to.append((cols, rows))

    async def signal(self, sig: str) -> None:
        self.signals.append(sig)

    async def terminate(self, force: bool = False) -> int:
        self.terminated.append(force)
        self.finish()
        return self._exit_code

    async def close(self) -> None:
        self.closed = True

    def finish(self) -> None:
        self.stdout_chunks.put_nowait(b"")
        self.stderr_chunks.put_nowait(b"")
        self._done.set()


class MockContainerRuntime:
    """Mock ContainerRuntime implementing the ContainerRuntime protocol."""

    def __init__(self, *, rootless_status: RootlessStatus | None = None) -> None:
        self.status = rootless_status or RootlessStatus(
            rootless=False,
            effective_user="1000:1000",
            reason="Mock rootful Docker",
            docker_available=True,
        )
        self.created: list[dict[str, Any]] = []
        self.removed: list[tuple[str, bool]] = []
        self.executed: list[dict[str, Any]] = []
        self.containers: dict[str, dict[str, Any]] = {}
        self.next_exec_output = ExecOutput(
            exit_code=0, stdout="ok\n", stderr="", timed_out=False, duration_ms=5
        )
        self.last_transport: FakeInteractiveTransport | None = None

    async def detect_environment(self) -> RootlessStatus:
        return self.status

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
        cid = f"cid-{session_id}"
        labels = {
            "nexus.managed": "true",
            "nexus.manager_id": manager_id,
            "nexus.project_id": config.project_id,
            "nexus.session_id": session_id,
            "nexus.expires_at": expires_at.isoformat().replace("+00:00", "Z"),
        }
        record = {
            "id": cid,
            "name": container_name,
            "state": "running",
            "status": "Up 1 second",
            "labels": labels,
            "config": config,
            "rootless_status": rootless_status,
            "restricted_network_name": restricted_network_name,
            "egress_proxy_url": egress_proxy_url,
        }
        self.created.append(record)
        self.containers[cid] = record
        return cid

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
        self.executed.append(
            {
                "container_id": container_id,
                "command": command,
                "shell": shell,
                "workdir": workdir,
                "env": env,
                "timeout_seconds": timeout_seconds,
                "max_output_bytes": max_output_bytes,
            }
        )
        return self.next_exec_output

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
    ) -> FakeInteractiveTransport:
        transport = FakeInteractiveTransport()
        self.last_transport = transport
        return transport

    async def inspect_container(self, container_id: str) -> dict[str, Any] | None:
        item = self.containers.get(container_id)
        if item is None:
            return None
        return {
            "Id": container_id,
            "Name": f"/{item['name']}",
            "State": {"Running": item["state"] == "running", "Status": item["state"]},
            "Config": {"Labels": item["labels"]},
        }

    async def remove_container(self, container_id: str, *, force: bool = True) -> None:
        self.removed.append((container_id, force))
        self.containers.pop(container_id, None)

    async def list_managed_containers(
        self, *, manager_id: str | None = None
    ) -> list[dict[str, Any]]:
        results = []
        for item in self.containers.values():
            labels = item["labels"]
            if labels.get("nexus.managed") != "true":
                continue
            if manager_id is not None and labels.get("nexus.manager_id") != manager_id:
                continue
            results.append(item)
        return results


def test_backward_compatible_sandbox_policy() -> None:
    policy = SandboxPolicy()
    assert policy.timeout_seconds == 30
    assert policy.network_enabled is False
    assert policy.working_dir == "/workspace"

    custom = SandboxPolicy(timeout_seconds=60, network_enabled=True, working_dir="/app")
    assert custom.timeout_seconds == 60
    assert custom.network_enabled is True
    assert custom.working_dir == "/app"


def test_models_validation_and_defaults(tmp_path: Path) -> None:
    limits = ResourceLimits(memory_mb=1024)
    assert limits.memory_swap_mb == 1024
    with pytest.raises(ValidationError):
        ResourceLimits(memory_mb=1024, memory_swap_mb=512)

    disabled_net = NetworkPolicy(enabled=False, mode="bridge")
    assert disabled_net.mode == "none"

    enabled_net = NetworkPolicy(enabled=True)
    assert enabled_net.mode == "bridge"

    with pytest.raises(ValidationError):
        NetworkPolicy(enabled=True, mode="none")

    cfg = SandboxConfig(project_id="demo-proj_1", workspace_host_path=tmp_path / "demo-proj_1")
    assert cfg.env["HOME"] == "/tmp"

    with pytest.raises(ValidationError):
        SandboxConfig(project_id="../escape", workspace_host_path=tmp_path)

    with pytest.raises(SandboxSecurityError):
        SandboxConfig(
            project_id="demo",
            workspace_host_path=tmp_path / "demo",
            env={"LD_PRELOAD": "/tmp/evil.so"},
        )


def test_detect_docker_environment_variants() -> None:
    class FakeProc:
        def __init__(self, returncode: int, stdout: bytes, stderr: bytes = b"") -> None:
            self.returncode = returncode
            self._stdout = stdout
            self._stderr = stderr

        async def communicate(self) -> tuple[bytes, bytes]:
            return self._stdout, self._stderr

    async def _run() -> None:
        # 1. Standard rootful Docker
        async def exec_rootful(*args: Any, **kwargs: Any) -> FakeProc:
            assert args[0] == "docker"
            assert "shell" not in kwargs
            return FakeProc(0, b'["name=seccomp,profile=builtin"]\n')

        with patch("asyncio.create_subprocess_exec", side_effect=exec_rootful):
            status = await detect_docker_environment(env={})
        assert status.docker_available is True
        assert status.rootless is False
        assert status.effective_user == "1000:1000"

        # 2. Rootless via SecurityOptions
        async def exec_rootless(*args: Any, **kwargs: Any) -> FakeProc:
            return FakeProc(0, b'["name=seccomp,profile=builtin","name=rootless"]\n')

        with patch("asyncio.create_subprocess_exec", side_effect=exec_rootless):
            status_rl = await detect_docker_environment(env={})
        assert status_rl.docker_available is True
        assert status_rl.rootless is True
        assert status_rl.effective_user == "0:0"

        # 3. Rootless via DOCKER_HOST
        with patch("asyncio.create_subprocess_exec", side_effect=exec_rootful):
            status_host = await detect_docker_environment(
                env={"DOCKER_HOST": "unix:///run/user/1000/docker.sock"}
            )
        assert status_host.docker_available is True
        assert status_host.rootless is True
        assert status_host.effective_user == "0:0"

        # 4. Daemon unreachable
        async def exec_down(*args: Any, **kwargs: Any) -> FakeProc:
            return FakeProc(1, b"", b"Cannot connect to the Docker daemon")

        with patch("asyncio.create_subprocess_exec", side_effect=exec_down):
            status_down = await detect_docker_environment(env={})
        assert status_down.docker_available is False

    asyncio.run(_run())


def test_docker_cli_runtime_hardened_run_args(tmp_path: Path) -> None:
    runtime = DockerCLIRuntime()
    ws = (tmp_path / "proj-alpha").resolve()
    expires = datetime(2026, 12, 16, 19, 0, 0, tzinfo=UTC)
    cfg = SandboxConfig(
        project_id="proj-alpha",
        workspace_host_path=ws,
        resources=ResourceLimits(cpus=1.5, memory_mb=768, pids_limit=64, tmpfs_size_mb=128),
        network=NetworkPolicy(enabled=False),
    )

    rootful = RootlessStatus(rootless=False, effective_user="1000:1000", docker_available=True)
    args = runtime.build_run_args(
        session_id="sess123",
        manager_id="mgr999",
        container_name="nexus-sbx-sess123",
        config=cfg,
        expires_at=expires,
        rootless_status=rootful,
    )

    assert args[:5] == ["run", "--detach", "--init", "--name", "nexus-sbx-sess123"]
    assert "nexus.managed=true" in args
    assert "nexus.manager_id=mgr999" in args
    assert "nexus.project_id=proj-alpha" in args
    assert "nexus.session_id=sess123" in args
    assert "nexus.expires_at=2026-12-16T19:00:00Z" in args
    assert "--user" in args and args[args.index("--user") + 1] == "1000:1000"
    assert "--cap-drop=ALL" in args
    assert "--security-opt=no-new-privileges:true" in args
    assert "--read-only" in args
    assert "/tmp:rw,noexec,nosuid,nodev,size=128m" in args
    assert "/run:rw,noexec,nosuid,nodev,size=64m" in args
    assert f"type=bind,src={ws},dst=/workspace" in args
    assert "HOME=/tmp" in args
    assert "--network=none" in args
    assert "--cpus=1.5" in args
    assert "--memory=768m" in args
    assert "--memory-swap=768m" in args
    assert "--pids-limit=64" in args
    assert "nofile=1024:1024" in args
    assert args[-4:] == ["python:3.11-slim", "tail", "-f", "/dev/null"]

    # Non-rootless rejects uid=0 or gid=0
    root_cfg = cfg.model_copy(update={"uid": 0, "gid": 0})
    with pytest.raises(SandboxSecurityError):
        runtime.build_run_args(
            session_id="s1",
            manager_id="m1",
            container_name="nexus-sbx-s1",
            config=root_cfg,
            expires_at=expires,
            rootless_status=rootful,
        )

    # Rootless maps cleanly to effective_user=0:0
    rootless = RootlessStatus(rootless=True, effective_user="0:0", docker_available=True)
    rl_args = runtime.build_run_args(
        session_id="s1",
        manager_id="m1",
        container_name="nexus-sbx-s1",
        config=root_cfg,
        expires_at=expires,
        rootless_status=rootless,
    )
    assert rl_args[rl_args.index("--user") + 1] == "0:0"

    # Network modes: bridge & fail-closed restricted
    bridge_cfg = cfg.model_copy(
        update={"network": NetworkPolicy(enabled=True, mode="bridge", dns_servers=["1.1.1.1"])}
    )
    bridge_args = runtime.build_run_args(
        session_id="s2",
        manager_id="m1",
        container_name="nexus-sbx-s2",
        config=bridge_cfg,
        expires_at=expires,
        rootless_status=rootful,
    )
    assert "--network=bridge" in bridge_args
    assert "--dns" in bridge_args and "1.1.1.1" in bridge_args

    restricted_cfg = cfg.model_copy(
        update={"network": NetworkPolicy(enabled=True, mode="restricted")}
    )
    with pytest.raises(SandboxSecurityError):
        runtime.build_run_args(
            session_id="s3",
            manager_id="m1",
            container_name="nexus-sbx-s3",
            config=restricted_cfg,
            expires_at=expires,
            rootless_status=rootful,
        )

    restricted_ok_args = runtime.build_run_args(
        session_id="s4",
        manager_id="m1",
        container_name="nexus-sbx-s4",
        config=restricted_cfg,
        expires_at=expires,
        rootless_status=rootful,
        restricted_network_name="nexus-egress",
        egress_proxy_url="http://proxy.internal:3128",
    )
    assert "--network=nexus-egress" in restricted_ok_args
    assert "HTTP_PROXY=http://proxy.internal:3128" in restricted_ok_args


def test_docker_cli_runtime_exec_timeout_kills_pgid_and_truncates() -> None:
    runtime = DockerCLIRuntime()
    invocations: list[tuple[str, ...]] = []

    class HangingProc:
        def __init__(self) -> None:
            self.returncode: int | None = None
            self.killed = False

        async def communicate(self) -> tuple[bytes, bytes]:
            if not self.killed:
                await asyncio.sleep(10.0)
            return b"partial", b""

        def kill(self) -> None:
            self.killed = True
            self.returncode = -9

    class QuickProc:
        def __init__(self, rc: int, out: bytes, err: bytes = b"") -> None:
            self.returncode = rc
            self._out = out
            self._err = err

        async def communicate(self) -> tuple[bytes, bytes]:
            return self._out, self._err

    async def _run() -> None:
        # 1. Timeout triggers cat pid_file + kill -KILL -<pgid> + rm pid_file
        async def fake_exec_timeout(*args: Any, **kwargs: Any) -> Any:
            invocations.append(tuple(str(a) for a in args))
            if len(invocations) == 1:
                return HangingProc()
            if "cat" in args:
                return QuickProc(0, b"4242\n")
            return QuickProc(0, b"")

        with patch("asyncio.create_subprocess_exec", side_effect=fake_exec_timeout):
            res = await runtime.exec_command("cid-123", "sleep 60", timeout_seconds=1)

        assert res.timed_out is True
        assert res.exit_code == 124
        assert any("kill" in cmd and "-KILL" in cmd and "-4242" in cmd for cmd in invocations)
        assert any("/tmp/.nexus_exec_" in part for part in invocations[0])
        assert any("timeout -s KILL 1" in part for part in invocations[0])

        # 2. Output truncation
        async def fake_exec_large(*args: Any, **kwargs: Any) -> Any:
            return QuickProc(0, b"A" * 200, b"B" * 200)

        with patch("asyncio.create_subprocess_exec", side_effect=fake_exec_large):
            trunc_res = await runtime.exec_command(
                "cid-123", "echo huge", timeout_seconds=5, max_output_bytes=64
            )
        assert trunc_res.truncated is True
        assert len(trunc_res.stdout.encode("utf-8")) == 64
        assert len(trunc_res.stderr.encode("utf-8")) == 64

    asyncio.run(_run())


def test_docker_cli_runtime_cancellation_kills_pgid() -> None:
    runtime = DockerCLIRuntime()
    invocations: list[tuple[str, ...]] = []

    class CancelableProc:
        def __init__(self) -> None:
            self.returncode: int | None = None

        async def communicate(self) -> tuple[bytes, bytes]:
            await asyncio.sleep(10.0)
            return b"", b""

        def kill(self) -> None:
            self.returncode = -9

        async def wait(self) -> int:
            return -9

    class QuickProc:
        def __init__(self, rc: int, out: bytes) -> None:
            self.returncode = rc
            self._out = out

        async def communicate(self) -> tuple[bytes, bytes]:
            return self._out, b""

    async def fake_exec(*args: Any, **kwargs: Any) -> Any:
        invocations.append(tuple(str(a) for a in args))
        if len(invocations) == 1:
            return CancelableProc()
        if "cat" in args:
            return QuickProc(0, b"7777\n")
        return QuickProc(0, b"")

    async def _run() -> None:
        with patch("asyncio.create_subprocess_exec", side_effect=fake_exec):
            task = asyncio.create_task(runtime.exec_command("cid-99", "sleep 60"))
            await asyncio.sleep(0.05)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        assert any("kill" in cmd and "-KILL" in cmd and "-7777" in cmd for cmd in invocations)

    asyncio.run(_run())


def test_docker_sdk_runtime_lazy_import() -> None:
    sdk_runtime = DockerSDKRuntime()

    async def _run_missing() -> None:
        with patch.dict(sys.modules, {"docker": None}):
            status = await sdk_runtime.detect_environment()
            assert status.docker_available is False
            with pytest.raises(SandboxUnavailableError):
                await sdk_runtime.remove_container("cid-1")

    asyncio.run(_run_missing())

    captured_run_kwargs: dict[str, Any] = {}

    class FakeContainer:
        def __init__(self) -> None:
            self.id = "sdk-cid-1"
            self.name = "nexus-sbx-s1"
            self.status = "running"
            self.labels = {"nexus.managed": "true"}
            self.attrs = {"State": {"Running": True}}

    class FakeContainers:
        def run(self, image: str, **kwargs: Any) -> FakeContainer:
            captured_run_kwargs["image"] = image
            captured_run_kwargs.update(kwargs)
            return FakeContainer()

    class FakeClient:
        containers = FakeContainers()

        def ping(self) -> bool:
            return True

        def info(self) -> dict[str, Any]:
            return {"SecurityOptions": ["name=seccomp"]}

    fake_docker_types = SimpleNamespace(
        Mount=lambda **kw: ("Mount", kw),
        Ulimit=lambda **kw: ("Ulimit", kw),
    )
    fake_docker = SimpleNamespace(
        from_env=lambda: FakeClient(),
        DockerClient=lambda base_url=None: FakeClient(),
        types=fake_docker_types,
    )

    async def _run_mocked_sdk() -> None:
        with patch.dict(sys.modules, {"docker": fake_docker, "docker.types": fake_docker_types}):
            sdk = DockerSDKRuntime()
            status = await sdk.detect_environment()
            assert status.docker_available is True
            assert status.rootless is False
            cid = await sdk.create_container(
                session_id="s1",
                manager_id="mgr1",
                container_name="nexus-sbx-s1",
                config=SandboxConfig(project_id="demo", workspace_host_path=Path("/tmp/demo")),
                expires_at=datetime(2026, 12, 16, 19, 0, 0, tzinfo=UTC),
                rootless_status=status,
            )
            assert cid == "sdk-cid-1"
            assert captured_run_kwargs["cap_drop"] == ["ALL"]
            assert captured_run_kwargs["security_opt"] == ["no-new-privileges:true"]
            assert captured_run_kwargs["read_only"] is True
            assert captured_run_kwargs["network_mode"] == "none"
            assert captured_run_kwargs["init"] is True

    asyncio.run(_run_mocked_sdk())


def test_interactive_shell_session_io_resize_signal_and_terminate() -> None:
    async def _run() -> None:
        transport = FakeInteractiveTransport(exit_code=0)
        shell = InteractiveShellSession(
            session_id="s-pty",
            container_id="cid-pty",
            transport=transport,
            cols=80,
            rows=24,
        )

        await shell.write_stdin("ls -la\n")
        assert transport.written == [b"ls -la\n"]

        await shell.resize(120, 40)
        assert shell.cols == 120
        assert shell.rows == 40
        assert transport.resized_to == [(120, 40)]

        await shell.signal("SIGINT")
        assert transport.signals == ["SIGINT"]
        with pytest.raises(SandboxSecurityError):
            await shell.signal("BADSIG")

        transport.stdout_chunks.put_nowait(b"hello\n")
        transport.stderr_chunks.put_nowait(b"warn\n")
        transport.finish()

        events: list[TerminalOutputChunk] = []
        async for chunk in shell.read_events():
            events.append(chunk)

        types = [e.type for e in events]
        assert "stdout" in types
        assert "stderr" in types
        assert types[-1] == "exit"
        assert events[-1].exit_code == 0

        # Explicit terminate on active session
        t2 = FakeInteractiveTransport(exit_code=137)
        s2 = InteractiveShellSession(session_id="s2", container_id="cid-2", transport=t2)
        rc = await s2.terminate(force=True)
        assert rc == 137
        assert t2.terminated == [True]
        assert s2.closed is True

    asyncio.run(_run())


def test_sandbox_manager_security_redaction_and_cleanup(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    workspaces_root = tmp_path / "workspaces"
    workspaces_root.mkdir()
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()

    runtime = MockContainerRuntime()
    manager = SandboxManager(workspaces_root=workspaces_root, runtime=runtime, manager_id="mgr-a")
    assert isinstance(runtime, ContainerRuntime)

    async def _run() -> None:
        # 1. Path traversal / outside mount rejected
        with pytest.raises(SandboxSecurityError):
            await manager.create_session(
                SandboxConfig(project_id="bad", workspace_host_path=outside_dir)
            )
        with pytest.raises(SandboxSecurityError):
            await manager.create_session(
                SandboxConfig(project_id="root", workspace_host_path=workspaces_root)
            )

        # Symlink pointing outside workspaces_root rejected (if symlinks supported on OS)
        symlink_path = workspaces_root / "sym-proj"
        try:
            os.symlink(outside_dir, symlink_path)
        except OSError:
            symlink_path = None
        if symlink_path is not None:
            with pytest.raises(SandboxSecurityError):
                await manager.create_session(
                    SandboxConfig(
                        project_id="sym-proj",
                        workspace_host_path=symlink_path / "nested" / "file",
                    )
                )

        # 2. Docker unavailable raises SandboxUnavailableError
        down_runtime = MockContainerRuntime(
            rootless_status=RootlessStatus(docker_available=False, reason="Daemon stopped")
        )
        down_mgr = SandboxManager(workspaces_root=workspaces_root, runtime=down_runtime)
        with pytest.raises(SandboxUnavailableError):
            await down_mgr.create_session(
                SandboxConfig(
                    project_id="proj-1",
                    workspace_host_path=workspaces_root / "proj-1",
                )
            )

        # 3. Create session, exec with secret redaction in logs, interactive shell, destroy
        with caplog.at_level(logging.INFO, logger="nexus.sandbox"):
            session = await manager.create_session(
                SandboxConfig(
                    project_id="proj-1",
                    workspace_host_path=workspaces_root / "proj-1",
                    env={"API_KEY": "sk-supersecretkey1234567890", "HOME": "/tmp"},
                    idle_ttl_seconds=60,
                )
            )
            assert session.state == SandboxState.RUNNING
            assert (workspaces_root / "proj-1").is_dir()

            inspected = await manager.inspect_session(session.session_id)
            assert inspected.state == SandboxState.RUNNING

            res = await manager.exec_command(
                session.session_id,
                "curl -H 'Authorization: Bearer my-jwt-token-secret-123' "
                "https://user:pw@example.com",
                env={"TOKEN": "ghp_1234567890abcdefghij123456"},
            )
            assert res.exit_code == 0

            shell = await manager.open_interactive_shell(session.session_id, cols=100, rows=30)
            await shell.write_stdin("pwd\n")

            await manager.destroy_session(session.session_id)
            assert shell.closed is True
            assert (session.container_id, True) in runtime.removed
            with pytest.raises(SandboxSessionNotFoundError):
                manager.get_session(session.session_id)

        # Verify structured JSON logs never contain raw secrets
        log_text = "\n".join(rec.getMessage() for rec in caplog.records)
        assert "sk-supersecretkey1234567890" not in log_text
        assert "my-jwt-token-secret-123" not in log_text
        assert "ghp_1234567890abcdefghij123456" not in log_text
        for rec in caplog.records:
            parsed = json.loads(rec.getMessage())
            assert parsed["service"] == "sandbox"
            assert parsed["manager_id"] == "mgr-a"

        # 4. TTL expiration cleanup
        s_keep = await manager.create_session(
            SandboxConfig(
                project_id="keep",
                workspace_host_path=workspaces_root / "keep",
                idle_ttl_seconds=3600,
            ),
            session_id="keep-1",
        )
        s_exp = await manager.create_session(
            SandboxConfig(
                project_id="exp",
                workspace_host_path=workspaces_root / "exp",
                idle_ttl_seconds=30,
            ),
            session_id="exp-1",
        )
        future = datetime.now(UTC) + timedelta(seconds=120)
        cleaned = await manager.cleanup_expired_sessions(now=future)
        assert cleaned == 1
        assert manager.get_session(s_keep.session_id).state == SandboxState.RUNNING
        with pytest.raises(SandboxSessionNotFoundError):
            manager.get_session(s_exp.session_id)

        # 5. Orphan container cleanup scoped by manager_id vs include_all_expired=True
        past_iso = (datetime.now(UTC) - timedelta(minutes=10)).isoformat().replace("+00:00", "Z")
        future_iso = (datetime.now(UTC) + timedelta(minutes=30)).isoformat().replace("+00:00", "Z")
        runtime.containers["orphan-mine"] = {
            "id": "orphan-mine",
            "name": "nexus-sbx-orphan-mine",
            "state": "running",
            "status": "Up",
            "labels": {
                "nexus.managed": "true",
                "nexus.manager_id": "mgr-a",
                "nexus.expires_at": future_iso,
            },
        }
        runtime.containers["other-active"] = {
            "id": "other-active",
            "name": "nexus-sbx-other-active",
            "state": "running",
            "status": "Up",
            "labels": {
                "nexus.managed": "true",
                "nexus.manager_id": "mgr-other",
                "nexus.expires_at": future_iso,
            },
        }
        runtime.containers["other-expired"] = {
            "id": "other-expired",
            "name": "nexus-sbx-other-expired",
            "state": "running",
            "status": "Up",
            "labels": {
                "nexus.managed": "true",
                "nexus.manager_id": "mgr-other",
                "nexus.expires_at": past_iso,
            },
        }

        removed_scoped = await manager.cleanup_orphan_containers(include_all_expired=False)
        assert removed_scoped == 1
        assert "orphan-mine" not in runtime.containers
        assert "other-active" in runtime.containers
        assert "other-expired" in runtime.containers
        assert s_keep.container_id in runtime.containers

        removed_all = await manager.cleanup_orphan_containers(include_all_expired=True)
        assert removed_all == 1
        assert "other-expired" not in runtime.containers
        assert "other-active" in runtime.containers
        assert s_keep.container_id in runtime.containers

        await manager.destroy_session(s_keep.session_id)

    asyncio.run(_run())


def test_sandbox_config_rejects_shell_metacharacters(tmp_path: Path) -> None:
    ws = tmp_path / "shell-test"
    valid = SandboxConfig(project_id="shell-test", workspace_host_path=ws, shell="/bin/bash")
    assert valid.shell == "/bin/bash"

    bad_shells = [
        "/bin/sh;id",
        "/bin/sh && id",
        "/bin/sh|cat",
        "/bin/$SHELL",
        "/bin/`id`",
        "/bin/'sh'",
        '/bin/"sh"',
        "/bin/../bin/sh",
        "sh",
        "/bin/sh\x00",
        "/bin/sh ",
        "/bin/",
    ]
    for bad in bad_shells:
        with pytest.raises((SandboxSecurityError, ValidationError)):
            SandboxConfig(project_id="shell-test", workspace_host_path=ws, shell=bad)

    runtime = DockerCLIRuntime()
    with pytest.raises(SandboxSecurityError):
        runtime.build_exec_args(
            container_id="cid-1",
            command="echo hi",
            pid_file="/tmp/p.pid",
            shell="/bin/sh;id",
        )
    exec_args = runtime.build_exec_args(
        container_id="cid-1",
        command="echo hi",
        pid_file="/tmp/p.pid",
        shell="/bin/bash",
        timeout_seconds=5,
    )
    assert any("exec timeout -s KILL 5 /bin/bash -lc" in part for part in exec_args)


def test_docker_cli_runtime_streaming_bounded_timeout_and_order() -> None:
    runtime = DockerCLIRuntime()

    class StreamingProc:
        def __init__(self, *, hang: bool, events: list[str] | None = None) -> None:
            self.returncode: int | None = None if hang else 0
            self.stdout = asyncio.StreamReader()
            self.stderr = asyncio.StreamReader()
            self._hang = hang
            self._events = events
            self._done = asyncio.Event()
            if not hang:
                self._done.set()

        async def wait(self) -> int:
            await self._done.wait()
            if self.returncode is None:
                self.returncode = 0
            return self.returncode

        def kill(self) -> None:
            if self._events is not None:
                self._events.append("host_kill")
            self.returncode = -9
            self.stdout.feed_eof()
            self.stderr.feed_eof()
            self._done.set()

    class QuickProc:
        def __init__(self, rc: int, out: bytes, on_communicate: Any = None) -> None:
            self.returncode = rc
            self._out = out
            self._on_communicate = on_communicate

        async def communicate(self) -> tuple[bytes, bytes]:
            if self._on_communicate is not None:
                self._on_communicate()
            return self._out, b""

    async def _run() -> None:
        # 1. Bounded streaming retains at most max_output_bytes while draining excess
        stream_proc = StreamingProc(hang=False)
        chunk = b"X" * 32768
        for _ in range(8):
            stream_proc.stdout.feed_data(chunk)
            stream_proc.stderr.feed_data(b"Y" * 32768)
        stream_proc.stdout.feed_eof()
        stream_proc.stderr.feed_eof()

        async def fake_stream_exec(*args: Any, **kwargs: Any) -> Any:
            return stream_proc

        with patch("asyncio.create_subprocess_exec", side_effect=fake_stream_exec):
            res = await runtime.exec_command(
                "cid-stream",
                "yes",
                timeout_seconds=5,
                max_output_bytes=1024,
            )
        assert res.exit_code == 0
        assert res.truncated is True
        assert len(res.stdout.encode("utf-8")) == 1024
        assert len(res.stderr.encode("utf-8")) == 1024

        # 2. Timeout preserves partial streamed output and kills container PGID BEFORE host kill
        events: list[str] = []
        hang_proc = StreamingProc(hang=True, events=events)
        hang_proc.stdout.feed_data(b"partial-stdout\n")
        hang_proc.stderr.feed_data(b"partial-stderr\n")

        call_idx = 0

        async def fake_timeout_exec(*args: Any, **kwargs: Any) -> Any:
            nonlocal call_idx
            call_idx += 1
            if call_idx == 1:
                return hang_proc
            if "cat" in args:
                return QuickProc(0, b"4242\n", lambda: events.append("pgid_cat"))
            if "kill" in args:
                return QuickProc(0, b"", lambda: events.append("pgid_kill"))
            return QuickProc(0, b"")

        with patch("asyncio.create_subprocess_exec", side_effect=fake_timeout_exec):
            timeout_res = await runtime.exec_command(
                "cid-timeout",
                "sleep 60",
                timeout_seconds=1,
                max_output_bytes=1024,
            )

        assert timeout_res.timed_out is True
        assert timeout_res.exit_code == 124
        assert "partial-stdout" in timeout_res.stdout
        assert "partial-stderr" in timeout_res.stderr
        assert "pgid_kill" in events
        assert "host_kill" in events
        assert events.index("pgid_kill") < events.index("host_kill")

    asyncio.run(_run())


def test_docker_sdk_runtime_proxy_parity_and_cancellation() -> None:
    captured_run_kwargs: dict[str, Any] = {}
    exec_calls: list[Any] = []
    started_exec = asyncio.Event()

    class FakeContainer:
        def __init__(self) -> None:
            self.id = "sdk-cid-proxy"
            self.name = "nexus-sbx-proxy"

        def exec_run(self, cmd: Any, **kwargs: Any) -> Any:
            exec_calls.append(cmd)
            if isinstance(cmd, list) and len(cmd) >= 3 and "nexus-exec" in cmd:
                started_exec.set()
                import time as _time

                _time.sleep(0.5)
            return SimpleNamespace(exit_code=0, output=(b"", b""))

    class FakeContainers:
        def run(self, image: str, **kwargs: Any) -> FakeContainer:
            captured_run_kwargs.update(kwargs)
            return FakeContainer()

        def get(self, cid: str) -> FakeContainer:
            return FakeContainer()

    class FakeClient:
        containers = FakeContainers()

        def ping(self) -> bool:
            return True

        def info(self) -> dict[str, Any]:
            return {"SecurityOptions": ["name=seccomp"]}

    fake_docker_types = SimpleNamespace(
        Mount=lambda **kw: ("Mount", kw),
        Ulimit=lambda **kw: ("Ulimit", kw),
    )
    fake_docker = SimpleNamespace(
        from_env=lambda: FakeClient(),
        DockerClient=lambda base_url=None: FakeClient(),
        types=fake_docker_types,
    )

    async def _run() -> None:
        with patch.dict(sys.modules, {"docker": fake_docker, "docker.types": fake_docker_types}):
            sdk = DockerSDKRuntime()
            status = RootlessStatus(rootless=False, effective_user="1000:1000")
            cfg = SandboxConfig(
                project_id="demo",
                workspace_host_path=Path("/tmp/demo"),
                network=NetworkPolicy(enabled=True, mode="restricted"),
            )
            await sdk.create_container(
                session_id="s-proxy",
                manager_id="mgr1",
                container_name="nexus-sbx-s-proxy",
                config=cfg,
                expires_at=datetime(2026, 12, 16, 19, 0, 0, tzinfo=UTC),
                rootless_status=status,
                egress_proxy_url="http://proxy.internal:3128",
            )
            env = captured_run_kwargs["environment"]
            assert env["HTTP_PROXY"] == "http://proxy.internal:3128"
            assert env["HTTPS_PROXY"] == "http://proxy.internal:3128"
            assert env["http_proxy"] == "http://proxy.internal:3128"
            assert env["https_proxy"] == "http://proxy.internal:3128"

            task = asyncio.create_task(
                sdk.exec_command("sdk-cid-proxy", "sleep 10", timeout_seconds=30)
            )
            await asyncio.wait_for(started_exec.wait(), timeout=2.0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

            assert any(
                isinstance(cmd, list) and any("kill -KILL" in str(part) for part in cmd)
                for cmd in exec_calls
            )

    asyncio.run(_run())


def test_interactive_shell_terminate_race_bounded_queue_and_tty_sigint() -> None:
    async def _run() -> None:
        # 1. terminate() vs _pump_streams() race always emits exit before ending
        for idx in range(15):
            transport = FakeInteractiveTransport(exit_code=143)
            session = InteractiveShellSession(
                session_id=f"race-{idx}",
                container_id="cid-race",
                transport=transport,
            )
            collected: list[TerminalOutputChunk] = []

            async def _consume(
                s: InteractiveShellSession = session,
                out: list[TerminalOutputChunk] = collected,
            ) -> None:
                async for item in s.read_events():
                    out.append(item)

            consumer = asyncio.create_task(_consume())
            await asyncio.sleep(0)
            rc = await session.terminate(force=True)
            assert rc == 143
            await asyncio.wait_for(consumer, timeout=2.0)
            assert any(item.type == "exit" and item.exit_code == 143 for item in collected)

        # 2. Bounded queue (maxsize=1024) drops oldest chunks without blocking or dropping exit
        flood_transport = FakeInteractiveTransport(exit_code=0)
        flood_session = InteractiveShellSession(
            session_id="bounded",
            container_id="cid-bounded",
            transport=flood_transport,
        )
        assert flood_session._queue.maxsize == 1024
        for i in range(1200):
            flood_transport.stdout_chunks.put_nowait(f"line-{i}\n".encode())
        flood_transport.finish()

        flood_events: list[TerminalOutputChunk] = []
        async for ev in flood_session.read_events():
            flood_events.append(ev)
        assert flood_events[-1].type == "exit"
        assert flood_events[-1].exit_code == 0
        assert len(flood_events) <= 1025

        # 3. SubprocessInteractiveTransport SIGINT writes \x03 in TTY mode, kill -INT in non-TTY
        fake_proc = SimpleNamespace(stdin=None, stdout=None, stderr=None, returncode=None)
        tty_writes: list[tuple[int, bytes]] = []
        pgid_signals: list[tuple[str, str, str]] = []

        async def fake_pgid_sig(cid: str, pid_file: str, sig: str) -> bool:
            pgid_signals.append((cid, pid_file, sig))
            return True

        tty_transport = SubprocessInteractiveTransport(
            process=fake_proc,  # type: ignore[arg-type]
            container_id="cid-tty",
            pid_file="/tmp/p.pid",
            use_tty=True,
            master_fd=77,
            pgid_signal_fn=fake_pgid_sig,
        )
        def fake_os_write(fd: int, data: bytes) -> int:
            tty_writes.append((fd, data))
            return len(data)

        with patch("os.write", side_effect=fake_os_write):
            await tty_transport.signal("SIGINT")
        assert tty_writes == [(77, b"\x03")]
        assert pgid_signals == []

        pipe_transport = SubprocessInteractiveTransport(
            process=fake_proc,  # type: ignore[arg-type]
            container_id="cid-pipe",
            pid_file="/tmp/p2.pid",
            use_tty=False,
            master_fd=None,
            pgid_signal_fn=fake_pgid_sig,
        )
        await pipe_transport.signal("SIGINT")
        assert pgid_signals == [("cid-pipe", "/tmp/p2.pid", "INT")]

        # 4. close() safely guards against os.read OSError/ValueError race
        with (
            patch("os.read", side_effect=OSError("bad fd")),
            patch("os.close", side_effect=OSError("already closed")),
        ):
            assert await tty_transport.read_stdout(64) == b""
            await tty_transport.close()
            assert await tty_transport.read_stdout(64) == b""

    asyncio.run(_run())


def test_sandbox_manager_secret_redaction_parity() -> None:
    jwt = (
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
        "eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkFsaWNlIn0."
        "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
    )
    samples = [
        f"token={jwt}",
        f"raw {jwt} end",
        "Authorization: Bearer dXNlcjpwYXNzMTIzNA==",
        "postgresql+asyncpg://appuser:pgsecret123@db.internal:5432/nexus",
        "mongodb+srv://admin:mongosecret@cluster.example.net/db",
        "rediss://redisuser:redissecret@cache.internal:6379/0",
        "ssh://deploy:sshpass123@git.internal/repo.git",
        "redis://:emptyusersecret@localhost:6379/0",
        "https://ghp_useronlytoken12345@github.com/org/repo.git",
        "db_password=hunter2 my_api_token='tok_secret_value'",
        "-----BEGIN PKCS8 PRIVATE KEY-----\nMIIBVQIBADANBg\n-----END PKCS8 PRIVATE KEY-----",
        "-----BEGIN EC PRIVATE KEY-----\nMHQCAQEEI\n-----END EC PRIVATE KEY-----",
        "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1r\n-----END OPENSSH PRIVATE KEY-----",
    ]
    redacted = [redact_sandbox_secrets(s) for s in samples]

    assert jwt not in redacted[0]
    assert jwt not in redacted[1]
    assert "dXNlcjpwYXNzMTIzNA==" not in redacted[2]
    assert "Bearer [REDACTED]" in redacted[2]
    assert "pgsecret123" not in redacted[3]
    assert "postgresql+asyncpg://appuser:[REDACTED]@db.internal:5432/nexus" == redacted[3]
    assert "mongosecret" not in redacted[4]
    assert "redissecret" not in redacted[5]
    assert "sshpass123" not in redacted[6]
    assert redacted[7] == "redis://:[REDACTED]@localhost:6379/0"
    assert "ghp_useronlytoken12345" not in redacted[8]
    assert redacted[8] == "https://[REDACTED]@github.com/org/repo.git"
    assert "hunter2" not in redacted[9]
    assert "tok_secret_value" not in redacted[9]
    assert "MIIBVQIBADANBg" not in redacted[10]
    assert "MHQCAQEEI" not in redacted[11]
    assert "b3BlbnNzaC1r" not in redacted[12]
