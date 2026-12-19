"""Nexus OS — Multi-Language development, lint, and test adapters (Phase 5.5 Stage 5)."""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class LanguageAdapter:
    language: str
    marker_files: tuple[str, ...]
    extensions: tuple[str, ...]
    test_command: tuple[str, ...]
    static_analysis_command: tuple[str, ...] | None
    binary_hint: str


LANGUAGE_ADAPTERS: dict[str, LanguageAdapter] = {
    "python": LanguageAdapter(
        language="python",
        marker_files=("pyproject.toml", "requirements.txt", "setup.py"),
        extensions=(".py",),
        test_command=(sys.executable, "-m", "pytest", "-q"),
        static_analysis_command=(sys.executable, "-m", "ruff", "check", "."),
        binary_hint="python",
    ),
    "javascript_typescript": LanguageAdapter(
        language="javascript_typescript",
        marker_files=("package.json", "tsconfig.json"),
        extensions=(".js", ".jsx", ".ts", ".tsx"),
        test_command=("npm", "test", "--", "--runInBand"),
        static_analysis_command=("npx", "tsc", "--noEmit"),
        binary_hint="npm",
    ),
    "java": LanguageAdapter(
        language="java",
        marker_files=("pom.xml", "build.gradle", "build.gradle.kts"),
        extensions=(".java",),
        test_command=("mvn", "test"),
        static_analysis_command=None,
        binary_hint="mvn",
    ),
    "go": LanguageAdapter(
        language="go",
        marker_files=("go.mod",),
        extensions=(".go",),
        test_command=("go", "test", "./..."),
        static_analysis_command=("go", "vet", "./..."),
        binary_hint="go",
    ),
    "rust": LanguageAdapter(
        language="rust",
        marker_files=("Cargo.toml",),
        extensions=(".rs",),
        test_command=("cargo", "test"),
        static_analysis_command=("cargo", "check"),
        binary_hint="cargo",
    ),
}


def detect_project_languages(workspace: Path) -> list[LanguageAdapter]:
    """Detect all supported language adapters matching markers or source files."""
    matched: list[LanguageAdapter] = []
    exts = {p.suffix.lower() for p in workspace.rglob("*") if p.is_file() and ".git" not in p.parts}
    for adapter in LANGUAGE_ADAPTERS.values():
        if any((workspace / m).exists() for m in adapter.marker_files) or (exts & set(adapter.extensions)):
            matched.append(adapter)
    return matched


def run_adapter_command(
    workspace: Path,
    command: tuple[str, ...],
    *,
    timeout_seconds: int = 120,
) -> dict:
    """Execute a language tool command if its binary exists; report availability honestly."""
    executable = command[0]
    if not Path(executable).exists() and shutil.which(executable) is None:
        return {
            "command": " ".join(command),
            "executed": False,
            "exit_code": 127,
            "stdout": "",
            "stderr": f"Executable '{executable}' not installed in this environment.",
            "duration_ms": 0,
        }
    start = time.monotonic()
    proc = subprocess.run(
        list(command),
        cwd=str(workspace),
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
        check=False,
    )
    return {
        "command": " ".join(command),
        "executed": True,
        "exit_code": proc.returncode,
        "stdout": proc.stdout[-2000:],
        "stderr": proc.stderr[-2000:],
        "duration_ms": int((time.monotonic() - start) * 1000),
    }
