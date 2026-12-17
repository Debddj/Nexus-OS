"""Interactive shell session (PTY/pipe transport) for Nexus OS sandboxes."""

from __future__ import annotations

import asyncio
import contextlib
import os
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Protocol, runtime_checkable

from packages.sandbox.exceptions import SandboxError, SandboxSecurityError
from packages.sandbox.models import TerminalOutputChunk

_ALLOWED_SIGNALS: dict[str, str] = {
    "INT": "INT",
    "SIGINT": "INT",
    "TERM": "TERM",
    "SIGTERM": "TERM",
    "KILL": "KILL",
    "SIGKILL": "KILL",
    "HUP": "HUP",
    "SIGHUP": "HUP",
    "QUIT": "QUIT",
    "SIGQUIT": "QUIT",
}


def normalize_signal_name(sig: str) -> str:
    """Validate and normalize a POSIX signal name into short form (e.g. INT, TERM, KILL)."""
    normalized = sig.strip().upper()
    if normalized not in _ALLOWED_SIGNALS:
        raise SandboxSecurityError(f"Unsupported or disallowed signal: {sig!r}")
    return _ALLOWED_SIGNALS[normalized]


@runtime_checkable
class InteractiveTransport(Protocol):
    """Transport abstraction for interactive in-container shell streams."""

    async def write(self, data: bytes) -> None: ...

    async def read_stdout(self, n: int = 4096) -> bytes: ...

    async def read_stderr(self, n: int = 4096) -> bytes: ...

    async def wait(self) -> int: ...

    async def resize(self, cols: int, rows: int) -> None: ...

    async def signal(self, sig: str) -> None: ...

    async def terminate(self, force: bool = False) -> int: ...

    async def close(self) -> None: ...


class SubprocessInteractiveTransport:
    """Async subprocess transport for `docker exec -i [-t]` with PGID cleanup."""

    def __init__(
        self,
        *,
        process: asyncio.subprocess.Process,
        container_id: str,
        pid_file: str,
        docker_bin: str = "docker",
        use_tty: bool = False,
        master_fd: int | None = None,
        cols: int = 80,
        rows: int = 24,
        pgid_signal_fn: Callable[[str, str, str], Awaitable[bool]] | None = None,
    ) -> None:
        self._process = process
        self._container_id = container_id
        self._pid_file = pid_file
        self._docker_bin = docker_bin
        self._use_tty = use_tty
        self._master_fd = master_fd
        self._cols = cols
        self._rows = rows
        self._pgid_signal_fn = pgid_signal_fn
        self._closed = False
        self._pending_read: asyncio.Future[bytes] | None = None

    async def write(self, data: bytes) -> None:
        if self._closed:
            raise SandboxError("Cannot write to a closed interactive transport")
        fd = self._master_fd
        if fd is not None:
            loop = asyncio.get_running_loop()
            try:
                await loop.run_in_executor(None, os.write, fd, data)
            except (OSError, ValueError) as exc:
                raise SandboxError(f"Failed to write to interactive PTY: {exc}") from exc
            return
        if self._process.stdin is None:
            raise SandboxError("Interactive process stdin is not available")
        self._process.stdin.write(data)
        await self._process.stdin.drain()

    async def read_stdout(self, n: int = 4096) -> bytes:
        if self._closed:
            return b""
        fd = self._master_fd
        if fd is not None:
            loop = asyncio.get_running_loop()
            fut = loop.run_in_executor(None, os.read, fd, n)
            self._pending_read = fut
            try:
                return await fut
            except (OSError, ValueError):
                return b""
            finally:
                if self._pending_read is fut:
                    self._pending_read = None
        if self._process.stdout is None:
            return b""
        return await self._process.stdout.read(n)

    async def read_stderr(self, n: int = 4096) -> bytes:
        if self._closed or self._master_fd is not None or self._process.stderr is None:
            return b""
        return await self._process.stderr.read(n)

    async def wait(self) -> int:
        return await self._process.wait()

    async def resize(self, cols: int, rows: int) -> None:
        self._cols = cols
        self._rows = rows
        fd = self._master_fd
        if fd is not None and not self._closed and sys.platform != "win32":
            import fcntl
            import struct
            import termios

            winsize = struct.pack("HHHH", rows, cols, 0, 0)
            with contextlib.suppress(OSError, ValueError):
                fcntl.ioctl(fd, termios.TIOCSWINSZ, winsize)

    async def _signal_in_container(self, short_sig: str) -> bool:
        if self._pgid_signal_fn is not None:
            return await self._pgid_signal_fn(self._container_id, self._pid_file, short_sig)

        script = (
            f'if [ -f "{self._pid_file}" ]; then '
            f'pgid="$(tr -dc "0-9" < "{self._pid_file}")"; '
            'if [ -n "$pgid" ] && [ "$pgid" -gt 1 ] 2>/dev/null; then '
            f'kill -{short_sig} -"$pgid" 2>/dev/null '
            f'|| kill -{short_sig} "$pgid" 2>/dev/null; '
            "fi; "
            "fi"
        )
        try:
            proc = await asyncio.create_subprocess_exec(
                self._docker_bin,
                "exec",
                self._container_id,
                "/bin/sh",
                "-c",
                script,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            await asyncio.wait_for(proc.communicate(), timeout=5.0)
            return proc.returncode == 0
        except (OSError, TimeoutError):
            return False

    async def _cleanup_pid_file(self) -> None:
        try:
            proc = await asyncio.create_subprocess_exec(
                self._docker_bin,
                "exec",
                self._container_id,
                "rm",
                "-f",
                self._pid_file,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            await asyncio.wait_for(proc.communicate(), timeout=3.0)
        except (OSError, TimeoutError):
            pass

    async def signal(self, sig: str) -> None:
        short_sig = normalize_signal_name(sig)
        if short_sig == "INT" and self._use_tty and not self._closed:
            try:
                await self.write(b"\x03")
                return
            except (SandboxError, OSError, ValueError):
                pass
        sent = await self._signal_in_container(short_sig)
        if not sent and short_sig == "INT" and not self._closed:
            with contextlib.suppress(SandboxError, OSError, ValueError):
                await self.write(b"\x03")

    async def terminate(self, force: bool = False) -> int:
        # Kill in-container PGID first so no orphaned shell/child survives inside container.
        short_sig = "KILL" if force else "TERM"
        await self._signal_in_container(short_sig)
        if not force and self._process.returncode is None:
            await self._signal_in_container("KILL")
        await self._cleanup_pid_file()

        if self._process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                if force:
                    self._process.kill()
                else:
                    self._process.terminate()
            try:
                await asyncio.wait_for(self._process.wait(), timeout=3.0)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    self._process.kill()
                await self._process.wait()

        await self.close()
        return self._process.returncode if self._process.returncode is not None else 0

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._process.stdin is not None:
            with contextlib.suppress(OSError, RuntimeError):
                self._process.stdin.close()
        pending = self._pending_read
        if pending is not None and not pending.done():
            with contextlib.suppress(Exception):
                await asyncio.wait_for(asyncio.shield(pending), timeout=0.2)
        fd = self._master_fd
        self._master_fd = None
        if fd is not None:
            with contextlib.suppress(OSError, ValueError):
                os.close(fd)


class InteractiveShellSession:
    """Async bidirectional interactive shell session inside a sandbox container."""

    def __init__(
        self,
        *,
        session_id: str,
        container_id: str,
        transport: InteractiveTransport,
        cols: int = 80,
        rows: int = 24,
        use_tty: bool = True,
        idle_timeout_seconds: int | None = None,
    ) -> None:
        self.session_id = session_id
        self.container_id = container_id
        self._transport = transport
        self.cols = cols
        self.rows = rows
        self.use_tty = use_tty
        self.idle_timeout_seconds = idle_timeout_seconds
        self.closed = False
        self.exit_code: int | None = None
        self.last_activity_at = datetime.now(UTC)

        self._queue: asyncio.Queue[TerminalOutputChunk | None] = asyncio.Queue(maxsize=1024)
        self._pump_task: asyncio.Task[None] | None = None
        self._started = False
        self._terminating = False
        self._exit_emitted = False
        self._sentinel_emitted = False
        self._terminate_lock = asyncio.Lock()

    def _enqueue(self, item: TerminalOutputChunk | None) -> None:
        while self._queue.full():
            with contextlib.suppress(asyncio.QueueEmpty):
                self._queue.get_nowait()
        with contextlib.suppress(asyncio.QueueFull):
            self._queue.put_nowait(item)

    def _emit_exit_once(self, exit_code: int) -> None:
        if not self._exit_emitted:
            self._exit_emitted = True
            self._enqueue(TerminalOutputChunk(type="exit", exit_code=exit_code))

    def _emit_sentinel_once(self) -> None:
        if not self._sentinel_emitted:
            self._sentinel_emitted = True
            self._enqueue(None)

    async def write_stdin(self, data: str | bytes) -> None:
        """Write raw bytes or UTF-8 text to the interactive shell stdin."""
        if self.closed:
            raise SandboxError(f"Interactive shell for session '{self.session_id}' is closed")
        payload = data.encode("utf-8") if isinstance(data, str) else data
        self.last_activity_at = datetime.now(UTC)
        await self._transport.write(payload)

    async def resize(self, cols: int, rows: int) -> None:
        """Resize the interactive shell PTY dimensions."""
        if cols < 1 or rows < 1:
            raise SandboxError("Terminal dimensions cols and rows must be positive integers")
        self.cols = cols
        self.rows = rows
        self.last_activity_at = datetime.now(UTC)
        await self._transport.resize(cols, rows)

    async def signal(self, sig: str = "SIGINT") -> None:
        """Send a POSIX signal (SIGINT, SIGTERM, SIGKILL, etc.) to the in-container PGID."""
        normalize_signal_name(sig)
        await self._transport.signal(sig)

    async def terminate(self, force: bool = False) -> int:
        """Terminate the in-container shell PGID and close host transport handles."""
        async with self._terminate_lock:
            if self.closed and self._sentinel_emitted:
                return self.exit_code if self.exit_code is not None else 0

            self._terminating = True
            self.closed = True
            rc = await self._transport.terminate(force=force)
            self.exit_code = rc

            if self._pump_task is not None and not self._pump_task.done():
                self._pump_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await self._pump_task

            self._emit_exit_once(rc)
            self._emit_sentinel_once()
            return rc

    def _ensure_started(self) -> None:
        if not self._started and not self.closed:
            self._started = True
            self._pump_task = asyncio.create_task(self._pump_streams())

    async def _read_stream(
        self,
        stream_type: str,
        reader: Callable[[int], Awaitable[bytes]],
    ) -> None:
        while not self.closed:
            chunk = await reader(4096)
            if not chunk or self.closed:
                break
            self.last_activity_at = datetime.now(UTC)
            text = chunk.decode("utf-8", errors="replace")
            if stream_type == "stdout":
                self._enqueue(TerminalOutputChunk(type="stdout", data=text))
            else:
                self._enqueue(TerminalOutputChunk(type="stderr", data=text))

    async def _pump_streams(self) -> None:
        terminating_cancelled = False
        try:
            await asyncio.gather(
                self._read_stream("stdout", self._transport.read_stdout),
                self._read_stream("stderr", self._transport.read_stderr),
            )
            rc = await self._transport.wait()
            self.exit_code = rc
            self.closed = True
            await self._transport.close()
            self._emit_exit_once(rc)
        except asyncio.CancelledError:
            terminating_cancelled = True
            raise
        except (SandboxError, OSError, RuntimeError, ValueError) as exc:
            self.closed = True
            self._enqueue(TerminalOutputChunk(type="error", error=str(exc)))
        finally:
            if not terminating_cancelled and not self._terminating:
                self._emit_sentinel_once()

    async def read_events(self) -> AsyncIterator[TerminalOutputChunk]:
        """Yield TerminalOutputChunk events until the interactive shell closes."""
        self._ensure_started()
        while True:
            try:
                if self.idle_timeout_seconds is not None:
                    item = await asyncio.wait_for(
                        self._queue.get(),
                        timeout=float(self.idle_timeout_seconds),
                    )
                else:
                    item = await self._queue.get()
            except TimeoutError:
                self._enqueue(
                    TerminalOutputChunk(
                        type="error",
                        error=(
                            "Interactive shell idle timeout after "
                            f"{self.idle_timeout_seconds}s"
                        ),
                    )
                )
                await self.terminate(force=True)
                continue

            if item is None:
                break
            yield item


__all__ = [
    "InteractiveShellSession",
    "InteractiveTransport",
    "SubprocessInteractiveTransport",
    "normalize_signal_name",
]
