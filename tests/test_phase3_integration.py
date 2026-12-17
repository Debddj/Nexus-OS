"""Milestone M6: Live Docker and Playwright integration tests (auto-skipped when unavailable)."""

from __future__ import annotations

import functools
import http.server
import importlib.util
import shutil
import socketserver
import subprocess
import threading
from pathlib import Path

import pytest

from packages.sandbox import (
    DockerCLIRuntime,
    NetworkPolicy,
    SandboxConfig,
    SandboxManager,
    SandboxState,
)
from packages.tools import (
    BrowserTool,
    PlaywrightBrowserBackend,
    ToolExecutionContext,
)


@functools.lru_cache(maxsize=1)
def _docker_daemon_available() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        proc = subprocess.run(
            ["docker", "info", "--format", "{{json .SecurityOptions}}"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return proc.returncode == 0
    except Exception:
        return False


@functools.lru_cache(maxsize=1)
def _playwright_chromium_available() -> bool:
    if importlib.util.find_spec("playwright") is None:
        return False
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            exe_path = Path(p.chromium.executable_path)
            return exe_path.is_file()
    except Exception:
        return False


@pytest.mark.skipif(
    not _docker_daemon_available(),
    reason="Live Docker daemon is not running or docker CLI is unavailable on this host.",
)
@pytest.mark.asyncio
async def test_live_docker_sandbox_hardened_exec_and_destroy(tmp_path: Path) -> None:
    workspaces_root = tmp_path / "workspaces"
    project_ws = workspaces_root / "live-docker-proj"
    project_ws.mkdir(parents=True)

    runtime = DockerCLIRuntime()
    manager = SandboxManager(workspaces_root=workspaces_root, runtime=runtime)
    config = SandboxConfig(
        project_id="live-docker-proj",
        agent_id="integration-tester",
        workspace_host_path=project_ws,
        network=NetworkPolicy(enabled=False),
        default_timeout_seconds=30,
    )

    session = await manager.create_session(config)
    try:
        assert session.state == SandboxState.RUNNING
        assert session.container_id is not None

        res = await manager.exec_command(
            session.session_id,
            "id -u && pwd && printf 'nexus-live-docker-ok\\n'",
            timeout_seconds=15,
        )
        assert res.exit_code == 0
        assert res.timed_out is False
        assert "/workspace" in res.stdout
        assert "nexus-live-docker-ok" in res.stdout

        if not session.rootless:
            uid_line = res.stdout.splitlines()[0].strip()
            assert uid_line != "0"
    finally:
        await manager.destroy_session(session.session_id)


class _FixtureHTTPHandler(http.server.BaseHTTPRequestHandler):
    """Minimal local HTTP server handler serving a test form page and downloadable artifact."""

    def do_GET(self) -> None:
        if self.path == "/artifact.txt":
            body = b"nexus-live-playwright-download"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        html = (
            b"<!doctype html><html><head><title>Nexus Live Fixture</title></head><body>"
            b"<h1 id='heading'>Nexus Live Page</h1>"
            b"<input id='name-input' type='text' />"
            b"<button id='submit-btn' type='button' "
            b"onclick=\"document.getElementById('result').textContent = "
            b"'Hello ' + document.getElementById('name-input').value\">Submit</button>"
            b"<div id='result'>idle</div>"
            b"</body></html>"
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(html)))
        self.end_headers()
        self.wfile.write(html)

    def log_message(self, format: str, *args: object) -> None:
        return None


class _ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


@pytest.mark.skipif(
    not _playwright_chromium_available(),
    reason="Playwright Python package or Chromium browser binary is unavailable on this host.",
)
@pytest.mark.asyncio
async def test_live_playwright_browser_navigation_interaction_screenshot_and_download(
    tmp_path: Path,
) -> None:
    server = _ThreadedHTTPServer(("127.0.0.1", 0), _FixtureHTTPHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    workspace = tmp_path / "browser-ws"
    workspace.mkdir(parents=True)

    backend = PlaywrightBrowserBackend(allow_localhost=True, headless=True)
    browser = BrowserTool(
        backend=backend,
        allow_localhost=True,
    )
    ctx = ToolExecutionContext(
        agent_id="integration-tester",
        project_id="live-browser-proj",
        workspace_root=workspace,
    )
    session_id = "live-pw-1"
    base_url = f"http://127.0.0.1:{port}"

    try:
        nav = await browser.execute(
            "navigate", {"session_id": session_id, "url": f"{base_url}/"}, ctx
        )
        assert nav.success is True
        assert nav.output["data"]["title"] == "Nexus Live Fixture"

        insp_head = await browser.execute(
            "inspect", {"session_id": session_id, "selector": "#heading"}, ctx
        )
        assert insp_head.output["data"]["content"] == "Nexus Live Page"

        await browser.execute(
            "fill",
            {"session_id": session_id, "selector": "#name-input", "value": "Nexus"},
            ctx,
        )
        await browser.execute(
            "click",
            {"session_id": session_id, "selector": "#submit-btn"},
            ctx,
        )

        insp_res = await browser.execute(
            "inspect", {"session_id": session_id, "selector": "#result"}, ctx
        )
        assert insp_res.output["data"]["content"] == "Hello Nexus"

        shot = await browser.execute(
            "screenshot", {"session_id": session_id, "filename": "live.png"}, ctx
        )
        assert shot.success is True
        shot_file = workspace / ".nexus" / "screenshots" / "live.png"
        assert shot_file.is_file()
        assert shot_file.read_bytes().startswith(b"\x89PNG")

        dl = await browser.execute(
            "download",
            {
                "session_id": session_id,
                "url": f"{base_url}/artifact.txt",
                "filename": "artifact.txt",
            },
            ctx,
        )
        assert dl.success is True
        dl_file = workspace / "downloads" / "artifact.txt"
        assert dl_file.is_file()
        assert dl_file.read_bytes() == b"nexus-live-playwright-download"
    finally:
        await browser.execute("close_session", {"session_id": session_id}, ctx)
        server.shutdown()
        server.server_close()
