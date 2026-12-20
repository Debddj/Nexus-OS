"""Nexus OS — Hybrid Repository Scanner & Code Indexer (Phase 5.5 Stage 4).

Combines structural AST / tree-sitter parsing, ripgrep (with Python fallback) exact search,
lightweight embedding-based semantic retrieval, file relationship mapping, and git history.
"""

from __future__ import annotations

import ast
import hashlib
import json
import math
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

_SKIP_DIRS = {".git", "node_modules", ".next", "__pycache__", ".venv", "venv", "target", "dist", "build"}
_CODE_EXTS = {".py", ".ts", ".tsx", ".js", ".jsx", ".java", ".go", ".rs", ".sql"}


def _embed_text(text: str, dims: int = 32) -> list[float]:
    """Deterministic hashed bag-of-tokens embedding vector for semantic code retrieval."""
    tokens = re.findall(r"[A-Za-z_][A-Za-z0-9_]{1,}", text.lower())
    vec = [0.0] * dims
    if not tokens:
        return vec
    counts = Counter(tokens)
    for tok, cnt in counts.items():
        idx = int(hashlib.blake2b(tok.encode("utf-8"), digest_size=4).hexdigest(), 16) % dims
        vec[idx] += float(cnt)
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=False))


def _detect_languages(files: list[Path]) -> list[str]:
    exts = {f.suffix.lower() for f in files}
    langs: list[str] = []
    if ".py" in exts:
        langs.append("python")
    if exts & {".js", ".jsx", ".ts", ".tsx"}:
        langs.append("javascript_typescript")
    if ".java" in exts:
        langs.append("java")
    if ".go" in exts:
        langs.append("go")
    if ".rs" in exts:
        langs.append("rust")
    return langs


def _extract_dependencies(root: Path) -> dict[str, list[str]]:
    deps: dict[str, list[str]] = {}
    req = root / "requirements.txt"
    if req.exists():
        deps["python"] = [
            ln.strip() for ln in req.read_text(encoding="utf-8", errors="replace").splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ][:50]
    pyproj = root / "pyproject.toml"
    if pyproj.exists() and "python" not in deps:
        text = pyproj.read_text(encoding="utf-8", errors="replace")
        found = re.findall(r'"([a-zA-Z0-9_.-]+)(?:[<>=!~][^"]*)?"', text)
        if found:
            deps["python"] = found[:50]
    pkg = root / "package.json"
    if pkg.exists():
        try:
            data = json.loads(pkg.read_text(encoding="utf-8", errors="replace"))
            js_deps = list((data.get("dependencies") or {}).keys()) + list((data.get("devDependencies") or {}).keys())
            if js_deps:
                deps["javascript_typescript"] = js_deps[:80]
        except json.JSONDecodeError:
            pass
    gomod = root / "go.mod"
    if gomod.exists():
        mods = re.findall(r"^\s*([a-zA-Z0-9_./-]+\.[a-zA-Z0-9_./-]+)\s+v", gomod.read_text(encoding="utf-8", errors="replace"), re.M)
        if mods:
            deps["go"] = mods[:50]
    cargo = root / "Cargo.toml"
    if cargo.exists():
        crates = re.findall(r"^([a-zA-Z0-9_-]+)\s*=", cargo.read_text(encoding="utf-8", errors="replace"), re.M)
        if crates:
            deps["rust"] = crates[:50]
    return deps


def _extract_symbols_and_imports(path: Path) -> tuple[list[str], list[str]]:
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix.lower() == ".py":
        try:
            tree = ast.parse(text)
            symbols = [
                n.name
                for n in ast.walk(tree)
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            ]
            imports: list[str] = []
            for n in ast.walk(tree):
                if isinstance(n, ast.Import):
                    imports.extend(a.name for a in n.names)
                elif isinstance(n, ast.ImportFrom) and n.module:
                    imports.append(n.module)
            return symbols[:40], sorted(set(imports))[:30]
        except SyntaxError:
            pass
    # Regex structural extraction fallback for TS/JS/Java/Go/Rust
    symbols = re.findall(r"(?:function|class|def|fn|func|interface|struct)\s+([A-Za-z_][A-Za-z0-9_]*)", text)
    imports = re.findall(r"(?:import|from|use)\s+['\"]?([A-Za-z0-9_./-]+)", text)
    return list(dict.fromkeys(symbols))[:40], list(dict.fromkeys(imports))[:30]


class RepositoryIndexer:
    """Scans a repository for structure, symbols, deps, relationships, search, and git history."""

    def _iter_files(self, root: Path, *, max_files: int = 300) -> list[Path]:
        found: list[Path] = []
        if not root.exists():
            return found
        for p in sorted(root.rglob("*")):
            if any(part in _SKIP_DIRS for part in p.parts):
                continue
            if p.is_file():
                found.append(p)
                if len(found) >= max_files:
                    break
        return found

    @staticmethod
    def _relative_posix(path: Path, root: Path) -> str:
        """Render a hit path relative to ``root`` so ripgrep and Python agree."""
        try:
            return path.resolve().relative_to(root).as_posix()
        except ValueError:
            return path.as_posix()

    def scan(self, root: Path) -> dict[str, Any]:
        root = root.resolve()
        files = self._iter_files(root)
        languages = _detect_languages(files)
        deps = _extract_dependencies(root)
        code_files = [f for f in files if f.suffix.lower() in _CODE_EXTS]

        relationships: dict[str, list[str]] = {}
        symbols_index: dict[str, list[str]] = {}
        for cf in code_files[:100]:
            rel = cf.relative_to(root).as_posix()
            syms, imps = _extract_symbols_and_imports(cf)
            if syms:
                symbols_index[rel] = syms
            if imps:
                relationships[rel] = imps

        git_history: list[str] = []
        if (root / ".git").exists():
            proc = subprocess.run(
                ["git", "log", "-n", "10", "--pretty=format:%h %s"],
                cwd=str(root),
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if proc.returncode == 0:
                git_history = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]

        top_dirs = sorted({f.relative_to(root).parts[0] for f in files if len(f.relative_to(root).parts) > 1})
        return {
            "root": str(root),
            "file_count": len(files),
            "languages": languages,
            "project_type": languages[0] if languages else "generic",
            "top_directories": top_dirs,
            "dependencies": deps,
            "symbols": symbols_index,
            "relationships": relationships,
            "git_history": git_history,
            "ripgrep_available": shutil.which("rg") is not None,
        }

    def exact_search(self, root: Path, query: str, *, max_hits: int = 20) -> list[dict[str, Any]]:
        """Exact search using ripgrep when installed, otherwise Python fallback."""
        root = root.resolve()
        if shutil.which("rg"):
            # --null emits "path\0line:text" so Windows drive letters (and any
            # colons inside the path) are never mistaken for the line separator.
            proc = subprocess.run(
                ["rg", "--null", "--line-number", "--fixed-strings", "--max-count", "5", query, str(root)],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            hits: list[dict[str, Any]] = []
            for line in proc.stdout.splitlines():
                path_part, sep, remainder = line.partition("\0")
                if not sep:
                    continue
                line_part, _, text = remainder.partition(":")
                hits.append(
                    {
                        "path": self._relative_posix(Path(path_part), root),
                        "line": int(line_part) if line_part.isdigit() else 0,
                        "text": text[:240],
                    }
                )
                if len(hits) >= max_hits:
                    break
            return hits

        hits = []
        q_low = query.lower()
        for p in self._iter_files(root):
            if p.suffix.lower() not in _CODE_EXTS and p.suffix.lower() not in (".md", ".json", ".toml", ".yaml", ".yml"):
                continue
            for idx, ln in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
                if q_low in ln.lower():
                    hits.append({"path": p.relative_to(root).as_posix(), "line": idx, "text": ln[:240]})
                    if len(hits) >= max_hits:
                        return hits
        return hits

    def semantic_retrieve(self, root: Path, query: str, *, top_k: int = 5) -> list[dict[str, Any]]:
        """Rank code files using deterministic embedding cosine similarity."""
        root = root.resolve()
        q_vec = _embed_text(query)
        scored: list[tuple[float, dict[str, Any]]] = []
        for p in self._iter_files(root):
            if p.suffix.lower() not in _CODE_EXTS:
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            score = _cosine(q_vec, _embed_text(text[:4000]))
            if score > 0:
                scored.append(
                    (
                        score,
                        {
                            "path": p.relative_to(root).as_posix(),
                            "score": round(score, 4),
                            "content": text[:1000],
                        },
                    )
                )
        scored.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in scored[:top_k]]
