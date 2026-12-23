"""Nexus OS — Controlled BrowserTool with SSRF protection and workspace-jailed artifacts."""

from __future__ import annotations

import ipaddress
import os
import re
import socket
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import urljoin, urlparse
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from packages.tools.exceptions import ToolExecutionError, ToolPathEscapeError, ToolValidationError
from packages.tools.filesystem import resolve_workspace_path
from packages.tools.schemas import (
    BaseTool,
    ExecutionEnvironment,
    PermissionLevel,
    ToolActionSpec,
    ToolApprovalPolicy,
    ToolDefinition,
    ToolErrorPolicy,
    ToolExecutionContext,
    ToolResult,
)

DEFAULT_MAX_DOWNLOAD_BYTES = 26_214_400  # 25 MiB
_BLOCKED_METADATA_HOSTS = {
    "metadata.google.internal",
    "metadata.goog",
    "169.254.169.254",
    "metadata",
}
_NUMERIC_IPV4_LABEL_RE = re.compile(r"^(?:0[xX][0-9a-fA-F]+|0[0-7]*|[1-9][0-9]*)$")


def _is_domain_allowed(hostname: str, allowed_domains: list[str] | None) -> bool:
    if not allowed_domains:
        return True
    host_l = hostname.lower().rstrip(".")
    for domain in allowed_domains:
        d = domain.lower().strip().lstrip(".").rstrip(".")
        if host_l == d or host_l.endswith(f".{d}"):
            return True
    return False


def _is_obfuscated_ipv4(hostname: str) -> bool:
    parts = hostname.split(".")
    if not 1 <= len(parts) <= 4:
        return False
    return all(_NUMERIC_IPV4_LABEL_RE.match(part) is not None for part in parts)


def _validate_ip_address(ip_str: str, *, allow_localhost: bool) -> None:
    ip_obj = ipaddress.ip_address(ip_str)
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    if ip_obj.is_loopback and allow_localhost:
        return
    if (
        not ip_obj.is_global
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_private
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
    ):
        raise ToolValidationError(
            f"Blocked SSRF target IP address '{ip_str}'.",
            code="SSRF_BLOCKED",
        )


def validate_browser_url(
    url: str,
    *,
    allowed_domains: list[str] | None = None,
    allow_localhost: bool = False,
    resolve_dns: bool = False,
    fail_on_dns_error: bool = True,
) -> str:
    """Validate URL scheme, host, IP address ranges, and optional domain allowlist."""
    if not isinstance(url, str) or not url.strip():
        raise ToolValidationError("URL must be a non-empty string.", code="SSRF_BLOCKED")
    trimmed = url.strip()
    try:
        parsed = urlparse(trimmed)
        raw_hostname = parsed.hostname
        parsed_port = parsed.port
    except ValueError as exc:
        raise ToolValidationError(
            f"Malformed URL '{trimmed}': {exc}",
            code="SSRF_BLOCKED",
        ) from exc

    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise ToolValidationError(
            f"URL scheme '{scheme or 'none'}' is not allowed; only http/https are permitted.",
            code="SSRF_BLOCKED",
        )

    hostname = (raw_hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise ToolValidationError("URL must include a hostname.", code="SSRF_BLOCKED")

    if hostname in _BLOCKED_METADATA_HOSTS or hostname.endswith(".internal"):
        raise ToolValidationError(
            f"Access to internal/metadata host '{hostname}' is blocked.",
            code="SSRF_BLOCKED",
        )

    if (
        hostname in ("localhost", "localhost.localdomain")
        or hostname.endswith(".localhost")
    ) and not allow_localhost:
        raise ToolValidationError("Access to localhost is blocked.", code="SSRF_BLOCKED")

    # Strip IPv6 zone index if present
    ip_candidate = hostname.split("%", 1)[0]
    try:
        _validate_ip_address(ip_candidate, allow_localhost=allow_localhost)
        is_literal_ip = True
    except ValueError:
        is_literal_ip = False

    if not is_literal_ip and _is_obfuscated_ipv4(hostname):
        raise ToolValidationError(
            f"Non-canonical or obfuscated IPv4 host '{hostname}' is blocked.",
            code="SSRF_BLOCKED",
        )

    if not is_literal_ip and resolve_dns and hostname != "localhost":
        addr_info: list[Any] = []
        try:
            port = parsed_port or (443 if scheme == "https" else 80)
            addr_info = socket.getaddrinfo(hostname, port)
        except OSError as exc:
            if fail_on_dns_error:
                raise ToolValidationError(
                    f"DNS resolution failed for host '{hostname}'.",
                    code="SSRF_BLOCKED",
                ) from exc
        if addr_info:
            for _, _, _, _, sockaddr in addr_info:
                resolved_ip = str(sockaddr[0]).split("%", 1)[0]
                _validate_ip_address(resolved_ip, allow_localhost=allow_localhost)
        elif fail_on_dns_error:
            raise ToolValidationError(
                f"DNS resolution returned no addresses for host '{hostname}'.",
                code="SSRF_BLOCKED",
            )

    if not _is_domain_allowed(hostname, allowed_domains):
        raise ToolValidationError(
            f"Domain '{hostname}' is not in the configured allowlist.",
            code="DOMAIN_NOT_ALLOWED",
        )

    return trimmed


class BrowserBackend(Protocol):
    """Pluggable async browser automation backend."""

    async def navigate(self, session_id: str, url: str) -> dict[str, Any]: ...

    async def click(self, session_id: str, selector: str) -> dict[str, Any]: ...

    async def fill(self, session_id: str, selector: str, value: str) -> dict[str, Any]: ...

    async def screenshot(
        self, session_id: str, output_path: Path, *, full_page: bool = False
    ) -> dict[str, Any]: ...

    async def inspect(
        self, session_id: str, *, selector: str | None = None
    ) -> dict[str, Any]: ...

    async def download(
        self,
        session_id: str,
        url: str,
        destination_path: Path,
        *,
        max_bytes: int,
        allowed_domains: list[str] | None = None,
        allow_localhost: bool = False,
    ) -> dict[str, Any]: ...

    async def run_tests(
        self, session_id: str, steps: list[dict[str, Any]]
    ) -> dict[str, Any]: ...

    async def close_session(self, session_id: str) -> dict[str, Any]: ...


class FakeBrowserBackend:
    """Deterministic in-memory BrowserBackend for isolated unit and workflow tests."""

    def __init__(
        self,
        *,
        allowed_domains: list[str] | None = None,
        allow_localhost: bool = False,
    ) -> None:
        self._allowed_domains = allowed_domains
        self._allow_localhost = allow_localhost
        self.sessions: dict[str, dict[str, Any]] = {}
        self.pages: dict[str, dict[str, Any]] = {}
        self.downloads: dict[str, dict[str, Any]] = {}

    def register_page(
        self,
        url: str,
        *,
        title: str = "Test Page",
        text: str = "Hello Nexus",
        selectors: dict[str, str] | None = None,
        redirect_url: str | None = None,
    ) -> None:
        self.pages[url] = {
            "url": url,
            "title": title,
            "text": text,
            "selectors": dict(selectors or {"body": text}),
            "redirect_url": redirect_url,
        }

    def register_download(
        self,
        url: str,
        *,
        data: bytes = b"sample-artifact",
        redirect_url: str | None = None,
    ) -> None:
        self.downloads[url] = {"data": data, "redirect_url": redirect_url}

    def _get_session(self, session_id: str) -> dict[str, Any]:
        if session_id not in self.sessions:
            self.sessions[session_id] = {
                "url": "about:blank",
                "title": "",
                "text": "",
                "selectors": {},
                "inputs": {},
                "clicks": [],
            }
        return self.sessions[session_id]

    async def navigate(self, session_id: str, url: str) -> dict[str, Any]:
        state = self._get_session(session_id)
        page = self.pages.get(
            url,
            {
                "url": url,
                "title": f"Page {url}",
                "text": f"Loaded {url}",
                "selectors": {"body": f"Loaded {url}"},
                "redirect_url": None,
            },
        )
        final_url = page["url"]
        if page.get("redirect_url"):
            final_url = validate_browser_url(
                str(page["redirect_url"]),
                allowed_domains=self._allowed_domains,
                allow_localhost=self._allow_localhost,
            )
            page = self.pages.get(final_url, {**page, "url": final_url})
        state["url"] = final_url
        state["title"] = page["title"]
        state["text"] = page["text"]
        state["selectors"] = dict(page["selectors"])
        return {"url": final_url, "title": state["title"], "status": 200}

    async def click(self, session_id: str, selector: str) -> dict[str, Any]:
        state = self._get_session(session_id)
        state["clicks"].append(selector)
        return {"clicked": selector, "url": state["url"]}

    async def fill(self, session_id: str, selector: str, value: str) -> dict[str, Any]:
        state = self._get_session(session_id)
        state["inputs"][selector] = value
        return {"filled": selector, "length": len(value)}

    async def screenshot(
        self, session_id: str, output_path: Path, *, full_page: bool = False
    ) -> dict[str, Any]:
        _ = self._get_session(session_id)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        # Minimal valid PNG signature + metadata marker
        png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
        output_path.write_bytes(png_bytes)
        return {
            "path": str(output_path),
            "bytes": len(png_bytes),
            "full_page": full_page,
        }

    async def inspect(self, session_id: str, *, selector: str | None = None) -> dict[str, Any]:
        state = self._get_session(session_id)
        if selector is not None:
            return {
                "url": state["url"],
                "title": state["title"],
                "selector": selector,
                "found": selector in state["selectors"],
                "content": state["selectors"].get(selector, ""),
            }
        return {
            "url": state["url"],
            "title": state["title"],
            "text": state["text"],
            "selectors": list(state["selectors"].keys()),
        }

    async def download(
        self,
        session_id: str,
        url: str,
        destination_path: Path,
        *,
        max_bytes: int,
        allowed_domains: list[str] | None = None,
        allow_localhost: bool = False,
    ) -> dict[str, Any]:
        _ = self._get_session(session_id)
        entry = self.downloads.get(url, {"data": b"downloaded-content", "redirect_url": None})
        effective_url = url
        if entry.get("redirect_url"):
            effective_url = validate_browser_url(
                str(entry["redirect_url"]),
                allowed_domains=allowed_domains,
                allow_localhost=allow_localhost,
            )
            entry = self.downloads.get(effective_url, entry)

        payload: bytes = entry["data"]
        if len(payload) > max_bytes:
            raise ToolValidationError(
                f"Download exceeds max_download_bytes ({len(payload)} > {max_bytes}).",
                code="DOWNLOAD_SIZE_EXCEEDED",
            )
        destination_path.parent.mkdir(parents=True, exist_ok=True)
        destination_path.write_bytes(payload)
        return {"url": effective_url, "bytes": len(payload)}

    async def run_tests(self, session_id: str, steps: list[dict[str, Any]]) -> dict[str, Any]:
        state = self._get_session(session_id)
        results: list[dict[str, Any]] = []
        passed = 0
        failed = 0

        for idx, step in enumerate(steps):
            op = str(step.get("op") or step.get("action") or "")
            ok = True
            detail = ""
            if op == "goto":
                url = validate_browser_url(
                    str(step["url"]),
                    allowed_domains=self._allowed_domains,
                    allow_localhost=self._allow_localhost,
                )
                await self.navigate(session_id, url)
                detail = f"navigated to {state['url']}"
            elif op == "click":
                sel = str(step["selector"])
                await self.click(session_id, sel)
                detail = f"clicked {sel}"
            elif op == "fill":
                sel = str(step["selector"])
                val = str(step["value"])
                await self.fill(session_id, sel, val)
                detail = f"filled {sel}"
            elif op == "assert_text":
                expected = str(step["text"])
                ok = expected in state["text"]
                detail = f"expected text '{expected}'"
            elif op == "assert_selector":
                sel = str(step["selector"])
                ok = sel in state["selectors"]
                detail = f"expected selector '{sel}'"
            elif op == "assert_url":
                expected_url = str(step["url"])
                ok = expected_url in state["url"]
                detail = f"expected url containing '{expected_url}'"
            else:
                ok = False
                detail = f"unsupported test op '{op}'"

            if ok:
                passed += 1
            else:
                failed += 1
            results.append({"step": idx, "op": op, "passed": ok, "detail": detail})

        return {
            "passed": passed,
            "failed": failed,
            "total": len(steps),
            "success": failed == 0,
            "results": results,
        }

    async def close_session(self, session_id: str) -> dict[str, Any]:
        existed = self.sessions.pop(session_id, None) is not None
        return {"session_id": session_id, "closed": existed}


class PlaywrightBrowserBackend:
    """Live Playwright Chromium backend with page.route SSRF & redirect interception."""

    def __init__(
        self,
        *,
        allowed_domains: list[str] | None = None,
        allow_localhost: bool = False,
        headless: bool = True,
    ) -> None:
        self._allowed_domains = allowed_domains
        self._allow_localhost = allow_localhost
        self._headless = headless
        self._playwright: Any = None
        self._browser: Any = None
        self._pages: dict[str, Any] = {}

    async def _ensure_page(self, session_id: str) -> Any:
        if session_id in self._pages:
            return self._pages[session_id]
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise ToolExecutionError(
                "Playwright is not installed. Install nexus-tools[browser] for live browser.",
                code="BROWSER_UNAVAILABLE",
            ) from exc

        if self._playwright is None:
            self._playwright = await async_playwright().start()
            self._browser = await self._playwright.chromium.launch(headless=self._headless)

        context = await self._browser.new_context(accept_downloads=True)
        page = await context.new_page()

        async def _route_interceptor(route: Any) -> None:
            req_url = str(route.request.url)
            try:
                validate_browser_url(
                    req_url,
                    allowed_domains=self._allowed_domains,
                    allow_localhost=self._allow_localhost,
                    resolve_dns=True,
                )
            except ToolValidationError:
                await route.abort()
                return

            response = await route.fetch(max_redirects=0)
            if response.status in (301, 302, 303, 307, 308):
                location = response.headers.get("location")
                if location:
                    redirect_target = urljoin(req_url, location)
                    try:
                        validate_browser_url(
                            redirect_target,
                            allowed_domains=self._allowed_domains,
                            allow_localhost=self._allow_localhost,
                            resolve_dns=True,
                        )
                    except ToolValidationError:
                        await route.abort()
                        return
            await route.fulfill(response=response)

        await page.route("**/*", _route_interceptor)
        self._pages[session_id] = page
        return page

    async def navigate(self, session_id: str, url: str) -> dict[str, Any]:
        page = await self._ensure_page(session_id)
        resp = await page.goto(url, wait_until="domcontentloaded")
        return {
            "url": page.url,
            "title": await page.title(),
            "status": resp.status if resp is not None else 200,
        }

    async def click(self, session_id: str, selector: str) -> dict[str, Any]:
        page = await self._ensure_page(session_id)
        await page.click(selector)
        return {"clicked": selector, "url": page.url}

    async def fill(self, session_id: str, selector: str, value: str) -> dict[str, Any]:
        page = await self._ensure_page(session_id)
        await page.fill(selector, value)
        return {"filled": selector, "length": len(value)}

    async def screenshot(
        self, session_id: str, output_path: Path, *, full_page: bool = False
    ) -> dict[str, Any]:
        page = await self._ensure_page(session_id)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        raw = await page.screenshot(path=str(output_path), full_page=full_page)
        return {"path": str(output_path), "bytes": len(raw), "full_page": full_page}

    async def inspect(self, session_id: str, *, selector: str | None = None) -> dict[str, Any]:
        page = await self._ensure_page(session_id)
        if selector is not None:
            locator = page.locator(selector)
            count = await locator.count()
            content = await locator.first.inner_text() if count > 0 else ""
            return {
                "url": page.url,
                "title": await page.title(),
                "selector": selector,
                "found": count > 0,
                "content": content,
            }
        text = await page.locator("body").inner_text()
        return {"url": page.url, "title": await page.title(), "text": text}

    async def download(
        self,
        session_id: str,
        url: str,
        destination_path: Path,
        *,
        max_bytes: int,
        allowed_domains: list[str] | None = None,
        allow_localhost: bool = False,
    ) -> dict[str, Any]:
        page = await self._ensure_page(session_id)
        current_url = validate_browser_url(
            url,
            allowed_domains=allowed_domains,
            allow_localhost=allow_localhost,
            resolve_dns=True,
        )
        # Follow redirects manually with per-hop SSRF validation.
        for _ in range(5):
            response = await page.request.get(current_url, max_redirects=0)
            if response.status in (301, 302, 303, 307, 308):
                location = response.headers.get("location")
                if not location:
                    break
                current_url = validate_browser_url(
                    urljoin(current_url, location),
                    allowed_domains=allowed_domains,
                    allow_localhost=allow_localhost,
                    resolve_dns=True,
                )
                continue
            content_length_raw = response.headers.get("content-length")
            if content_length_raw is not None:
                try:
                    content_length = int(content_length_raw)
                except ValueError:
                    content_length = -1
                if content_length > max_bytes:
                    raise ToolValidationError(
                        f"Download exceeds max_download_bytes ({content_length} > {max_bytes}).",
                        code="DOWNLOAD_SIZE_EXCEEDED",
                    )
            body = await response.body()
            if len(body) > max_bytes:
                raise ToolValidationError(
                    f"Download exceeds max_download_bytes ({len(body)} > {max_bytes}).",
                    code="DOWNLOAD_SIZE_EXCEEDED",
                )
            destination_path.parent.mkdir(parents=True, exist_ok=True)
            destination_path.write_bytes(body)
            return {"url": current_url, "bytes": len(body)}

        raise ToolExecutionError("Exceeded maximum download redirect hops.")

    async def run_tests(self, session_id: str, steps: list[dict[str, Any]]) -> dict[str, Any]:
        page = await self._ensure_page(session_id)
        results: list[dict[str, Any]] = []
        passed = 0
        failed = 0

        for idx, step in enumerate(steps):
            op = str(step.get("op") or step.get("action") or "")
            ok = True
            detail = ""
            if op == "goto":
                target_url = validate_browser_url(
                    str(step["url"]),
                    allowed_domains=self._allowed_domains,
                    allow_localhost=self._allow_localhost,
                    resolve_dns=True,
                )
                await page.goto(target_url, wait_until="domcontentloaded")
                detail = f"navigated to {page.url}"
            elif op == "click":
                await page.click(str(step["selector"]))
                detail = f"clicked {step['selector']}"
            elif op == "fill":
                await page.fill(str(step["selector"]), str(step["value"]))
                detail = f"filled {step['selector']}"
            elif op == "assert_text":
                body_text = await page.locator("body").inner_text()
                ok = str(step["text"]) in body_text
                detail = f"assert_text '{step['text']}'"
            elif op == "assert_selector":
                ok = await page.locator(str(step["selector"])).count() > 0
                detail = f"assert_selector '{step['selector']}'"
            elif op == "assert_url":
                ok = str(step["url"]) in page.url
                detail = f"assert_url '{step['url']}'"
            else:
                ok = False
                detail = f"unsupported test op '{op}'"

            if ok:
                passed += 1
            else:
                failed += 1
            results.append({"step": idx, "op": op, "passed": ok, "detail": detail})

        return {
            "passed": passed,
            "failed": failed,
            "total": len(steps),
            "success": failed == 0,
            "results": results,
        }

    async def close_session(self, session_id: str) -> dict[str, Any]:
        page = self._pages.pop(session_id, None)
        if page is not None:
            await page.context.close()
        return {"session_id": session_id, "closed": page is not None}


# ---------------------------------------------------------------------------
# Pydantic Input / Output Schemas
# ---------------------------------------------------------------------------


class BrowserNavigateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = "default"
    url: str


class BrowserClickInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = "default"
    selector: str


class BrowserFillInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = "default"
    selector: str
    value: str


class BrowserScreenshotInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = "default"
    filename: str | None = None
    full_page: bool = False


class BrowserInspectInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = "default"
    selector: str | None = None


class BrowserDownloadInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = "default"
    url: str
    filename: str


class BrowserRunTestsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = "default"
    steps: list[dict[str, Any]] = Field(min_length=1)


class BrowserCloseSessionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = "default"


class BrowserEnvelopeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal[
        "navigate",
        "click",
        "fill",
        "screenshot",
        "inspect",
        "download",
        "run_tests",
        "close_session",
    ]
    session_id: str = "default"
    url: str | None = None
    selector: str | None = None
    value: str | None = None
    filename: str | None = None
    full_page: bool = False
    steps: list[dict[str, Any]] | None = None


class BrowserOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str
    session_id: str
    data: dict[str, Any] = Field(default_factory=dict)
    artifact_path: str | None = None


class BrowserTool(BaseTool):
    """Controlled headless browser automation tool with SSRF and path-jail enforcement."""

    def __init__(
        self,
        backend: BrowserBackend | None = None,
        *,
        allowed_domains: list[str] | None = None,
        allowed_download_domains: list[str] | None = None,
        allow_localhost: bool = False,
        max_download_bytes: int = DEFAULT_MAX_DOWNLOAD_BYTES,
    ) -> None:
        self._backend: BrowserBackend = backend or PlaywrightBrowserBackend(
            allowed_domains=allowed_domains,
            allow_localhost=allow_localhost,
        )
        self._allowed_domains = allowed_domains
        self._allowed_download_domains = allowed_download_domains
        self._allow_localhost = allow_localhost
        self._max_download_bytes = max_download_bytes

        self.definition = ToolDefinition(
            identifier="browser",
            description=(
                "Controlled headless browser tool for navigating, interacting, screenshotting, "
                "inspecting DOM, safely downloading files, and running UI assertion tests."
            ),
            input_schema=BrowserEnvelopeInput.model_json_schema(),
            output_schema=BrowserOutput.model_json_schema(),
            permission_requirements=PermissionLevel.WORKSPACE_WRITE,
            action_permissions={
                "navigate": PermissionLevel.READ,
                "inspect": PermissionLevel.READ,
                "screenshot": PermissionLevel.READ,
                "close_session": PermissionLevel.READ,
                "click": PermissionLevel.WORKSPACE_WRITE,
                "fill": PermissionLevel.WORKSPACE_WRITE,
                "download": PermissionLevel.WORKSPACE_WRITE,
                "run_tests": PermissionLevel.WORKSPACE_WRITE,
            },
            execution_environment=ExecutionEnvironment.BROWSER_SANDBOX,
            timeout_seconds=60,
            error_handling=ToolErrorPolicy(
                retryable=False,
                max_retries=0,
                fail_closed=True,
                error_codes=[
                    "SSRF_BLOCKED",
                    "DOMAIN_NOT_ALLOWED",
                    "DOWNLOAD_SIZE_EXCEEDED",
                    "PATH_ESCAPE_DENIED",
                    "BROWSER_UNAVAILABLE",
                ],
            ),
            approval_requirements=ToolApprovalPolicy(
                requires_approval=False,
                approval_actions=[],
                reason_template=(
                    "Browser action '{action}' targeting '{resource}' requires approval."
                ),
            ),
            actions={
                act: ToolActionSpec(action=act, permission_level=lvl)
                for act, lvl in {
                    "navigate": PermissionLevel.READ,
                    "inspect": PermissionLevel.READ,
                    "screenshot": PermissionLevel.READ,
                    "close_session": PermissionLevel.READ,
                    "click": PermissionLevel.WORKSPACE_WRITE,
                    "fill": PermissionLevel.WORKSPACE_WRITE,
                    "download": PermissionLevel.WORKSPACE_WRITE,
                    "run_tests": PermissionLevel.WORKSPACE_WRITE,
                }.items()
            },
        )

    def resolve_required_level(
        self,
        action: str,
        arguments: dict[str, Any],
    ) -> PermissionLevel:
        if action == "download" and self._allowed_download_domains:
            url = str(arguments.get("url") or "").strip()
            try:
                host = (urlparse(url).hostname or "").strip().lower().rstrip(".")
            except ValueError:
                host = ""
            if host and not _is_domain_allowed(host, self._allowed_download_domains):
                return PermissionLevel.SENSITIVE
        return super().resolve_required_level(action, arguments)

    def resolve_resource(self, action: str, arguments: dict[str, Any]) -> str:
        if arguments.get("url"):
            return str(arguments["url"])
        return f"browser:{action}:{arguments.get('session_id', 'default')}"

    def _jail_artifact_path(
        self, workspace_root: Path, subdir: str, filename: str
    ) -> tuple[Path, str]:
        if (
            not isinstance(filename, str)
            or not filename.strip()
            or filename.strip() in (".", "..")
        ):
            raise ToolValidationError("Artifact filename must be a non-empty file name.")
        if "/" in filename or "\\" in filename:
            raise ToolPathEscapeError(
                filename, f"artifact filename must stay inside '{subdir}' without subpaths"
            )
        rel = f"{subdir}/{filename}"
        resolved = resolve_workspace_path(
            workspace_root,
            rel,
            allow_nonexistent=True,
            allow_symlinks=False,
            reject_git_hooks=True,
        )
        if resolved.exists() and resolved.is_dir():
            raise ToolValidationError(
                f"Artifact path '{rel}' is an existing directory, not a file."
            )
        return resolved, resolved.relative_to(Path(os.path.realpath(workspace_root))).as_posix()

    async def execute(
        self,
        action: str,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> ToolResult:
        root = Path(os.path.realpath(context.workspace_root))

        if action == "navigate":
            params = BrowserNavigateInput.model_validate(arguments)
            safe_url = validate_browser_url(
                params.url,
                allowed_domains=self._allowed_domains,
                allow_localhost=self._allow_localhost,
                resolve_dns=True,
                fail_on_dns_error=not isinstance(self._backend, FakeBrowserBackend),
            )
            data = await self._backend.navigate(params.session_id, safe_url)
            return ToolResult(
                invocation_id=context.invocation_id,
                tool_id=self.definition.identifier,
                action=action,
                success=True,
                output={"action": action, "session_id": params.session_id, "data": data},
            )

        if action == "click":
            params = BrowserClickInput.model_validate(arguments)
            data = await self._backend.click(params.session_id, params.selector)
            return ToolResult(
                invocation_id=context.invocation_id,
                tool_id=self.definition.identifier,
                action=action,
                success=True,
                output={"action": action, "session_id": params.session_id, "data": data},
            )

        if action == "fill":
            params = BrowserFillInput.model_validate(arguments)
            data = await self._backend.fill(params.session_id, params.selector, params.value)
            return ToolResult(
                invocation_id=context.invocation_id,
                tool_id=self.definition.identifier,
                action=action,
                success=True,
                output={"action": action, "session_id": params.session_id, "data": data},
            )

        if action == "screenshot":
            params = BrowserScreenshotInput.model_validate(arguments)
            fname = params.filename or f"screenshot-{uuid4().hex[:12]}.png"
            target, rel_path = self._jail_artifact_path(root, ".nexus/screenshots", fname)
            data = await self._backend.screenshot(
                params.session_id, target, full_page=params.full_page
            )
            return ToolResult(
                invocation_id=context.invocation_id,
                tool_id=self.definition.identifier,
                action=action,
                success=True,
                output_reference=rel_path,
                output={
                    "action": action,
                    "session_id": params.session_id,
                    "artifact_path": rel_path,
                    "data": data,
                },
            )

        if action == "inspect":
            params = BrowserInspectInput.model_validate(arguments)
            data = await self._backend.inspect(params.session_id, selector=params.selector)
            return ToolResult(
                invocation_id=context.invocation_id,
                tool_id=self.definition.identifier,
                action=action,
                success=True,
                output={"action": action, "session_id": params.session_id, "data": data},
            )

        if action == "download":
            params = BrowserDownloadInput.model_validate(arguments)
            domain_filter = (
                None
                if context.approval_verified
                else (self._allowed_download_domains or self._allowed_domains)
            )
            safe_url = validate_browser_url(
                params.url,
                allowed_domains=domain_filter,
                allow_localhost=self._allow_localhost,
                resolve_dns=True,
                fail_on_dns_error=not isinstance(self._backend, FakeBrowserBackend),
            )
            target, rel_path = self._jail_artifact_path(root, "downloads", params.filename)
            data = await self._backend.download(
                params.session_id,
                safe_url,
                target,
                max_bytes=self._max_download_bytes,
                allowed_domains=domain_filter,
                allow_localhost=self._allow_localhost,
            )
            return ToolResult(
                invocation_id=context.invocation_id,
                tool_id=self.definition.identifier,
                action=action,
                success=True,
                output_reference=rel_path,
                output={
                    "action": action,
                    "session_id": params.session_id,
                    "artifact_path": rel_path,
                    "data": data,
                },
            )

        if action == "run_tests":
            params = BrowserRunTestsInput.model_validate(arguments)
            for step in params.steps:
                op = str(step.get("op") or step.get("action") or "")
                if op == "goto" and "url" in step:
                    validate_browser_url(
                        str(step["url"]),
                        allowed_domains=self._allowed_domains,
                        allow_localhost=self._allow_localhost,
                        resolve_dns=True,
                        fail_on_dns_error=not isinstance(self._backend, FakeBrowserBackend),
                    )
            data = await self._backend.run_tests(params.session_id, params.steps)
            return ToolResult(
                invocation_id=context.invocation_id,
                tool_id=self.definition.identifier,
                action=action,
                success=bool(data.get("success", False)),
                exit_code=0 if data.get("success", False) else 1,
                output={"action": action, "session_id": params.session_id, "data": data},
            )

        if action == "close_session":
            params = BrowserCloseSessionInput.model_validate(arguments)
            data = await self._backend.close_session(params.session_id)
            return ToolResult(
                invocation_id=context.invocation_id,
                tool_id=self.definition.identifier,
                action=action,
                success=True,
                output={"action": action, "session_id": params.session_id, "data": data},
            )

        raise ToolValidationError(f"Unsupported browser action '{action}'.")
