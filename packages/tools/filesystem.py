"""Nexus OS — Workspace-jailed FilesystemTool and canonical path resolution."""

from __future__ import annotations

import os
import re
import shutil
import stat
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from packages.tools.exceptions import ToolExecutionError, ToolPathEscapeError, ToolValidationError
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

_WINDOWS_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")
_WINDOWS_ABS_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)
MAX_SEARCH_FILE_BYTES = 2 * 1024 * 1024  # 2 MiB


def _is_link_or_junction(path: Path) -> bool:
    """Return True if path is a symlink or Windows NTFS directory junction/reparse point."""
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if callable(isjunction):
        try:
            if isjunction(path):
                return True
        except OSError:
            pass
    reparse_attr = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    if reparse_attr:
        try:
            st = os.lstat(path)
            if getattr(st, "st_file_attributes", 0) & reparse_attr:
                return True
        except OSError:
            pass
    return False


def _unlink_link_or_junction(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        path.rmdir()


def _validate_raw_path_syntax(raw_path: str) -> None:
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ToolPathEscapeError(str(raw_path), "path must be a non-empty string")
    if "\x00" in raw_path:
        raise ToolPathEscapeError(raw_path, "null byte is not permitted in path")
    if raw_path.startswith("~"):
        raise ToolPathEscapeError(raw_path, "home directory expansion '~' is not permitted")
    if raw_path.startswith("\\\\") or raw_path.startswith("//"):
        raise ToolPathEscapeError(raw_path, "UNC network paths are not permitted")

    # Reject Windows drive-relative paths like C:foo.txt
    if _WINDOWS_DRIVE_PREFIX_RE.match(raw_path) and not _WINDOWS_ABS_DRIVE_RE.match(raw_path):
        raise ToolPathEscapeError(raw_path, "drive-relative paths are not permitted")

    # Reject Windows Alternate Data Streams (':' outside the leading drive prefix C:\)
    remainder = raw_path[2:] if _WINDOWS_ABS_DRIVE_RE.match(raw_path) else raw_path
    if ":" in remainder:
        raise ToolPathEscapeError(raw_path, "colon / alternate data streams are not permitted")

    normalized_parts = raw_path.replace("\\", "/").split("/")
    if ".." in normalized_parts:
        raise ToolPathEscapeError(raw_path, "parent traversal '..' is not permitted")


def _extract_relative_parts(
    root: Path,
    workspace_root: Path,
    raw_path: str,
) -> list[str]:
    is_rooted = raw_path.startswith(("/", "\\")) or bool(_WINDOWS_ABS_DRIVE_RE.match(raw_path))
    if not is_rooted:
        parts = [p for p in raw_path.replace("\\", "/").split("/") if p not in ("", ".")]
        return parts

    # On Windows, a leading '/' or '\' without drive letter is rooted at drive root, never valid
    # unless it matches root on POSIX.
    if os.name == "nt" and raw_path.startswith(("/", "\\")):
        raise ToolPathEscapeError(raw_path, "rooted path without drive is outside workspace")

    candidate_abs = Path(os.path.abspath(raw_path))
    ws_abs = Path(os.path.abspath(workspace_root))
    for anchor in (root, ws_abs):
        try:
            rel = candidate_abs.relative_to(anchor)
            return [p for p in rel.parts if p not in ("", ".")]
        except ValueError:
            continue

    raise ToolPathEscapeError(raw_path, "absolute path is outside workspace root")


def _has_git_hooks_segment(parts: list[str]) -> bool:
    lowered = [p.rstrip(". ").lower() for p in parts]
    for idx in range(len(lowered) - 1):
        if lowered[idx] == ".git" and lowered[idx + 1] == "hooks":
            return True
    return False


def _validate_segment_safety(parts: list[str], raw_path: str) -> None:
    for part in parts:
        if part.endswith(".") or part.endswith(" "):
            raise ToolPathEscapeError(
                raw_path, "trailing dot or space in path segment is forbidden"
            )
        stem = part.split(".", 1)[0].upper()
        if stem in _WINDOWS_RESERVED_NAMES:
            raise ToolPathEscapeError(
                raw_path, f"Windows reserved device name '{part}' is forbidden"
            )


def resolve_workspace_path(
    workspace_root: Path,
    raw_path: str,
    *,
    allow_nonexistent: bool = True,
    allow_symlinks: bool = False,
    reject_git_hooks: bool = False,
) -> Path:
    """Resolve and validate raw_path strictly within workspace_root."""
    _validate_raw_path_syntax(raw_path)
    root = Path(os.path.realpath(workspace_root))
    rel_parts = _extract_relative_parts(root, workspace_root, raw_path)
    _validate_segment_safety(rel_parts, raw_path)

    if reject_git_hooks and _has_git_hooks_segment(rel_parts):
        raise ToolPathEscapeError(raw_path, "writing to .git/hooks is forbidden")

    current = root
    for part in rel_parts:
        current = current / part
        if _is_link_or_junction(current):
            resolved_link = Path(os.path.realpath(current))
            if resolved_link != root and root not in resolved_link.parents:
                raise ToolPathEscapeError(raw_path, "symlink/junction target escapes workspace root")
            if not allow_symlinks:
                raise ToolPathEscapeError(
                    raw_path, "symlinks and junctions are not allowed for this operation"
                )

    resolved_final = Path(os.path.realpath(current))
    if resolved_final != root and root not in resolved_final.parents:
        raise ToolPathEscapeError(raw_path, "resolved path escapes workspace root")

    if not allow_nonexistent and not current.exists() and not _is_link_or_junction(current):
        raise ToolValidationError(f"Path '{raw_path}' does not exist.")

    return current


# ---------------------------------------------------------------------------
# Pydantic Input/Output Schemas
# ---------------------------------------------------------------------------


class ListDirInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = "."
    recursive: bool = False
    max_entries: int = Field(default=500, ge=1, le=5000)


class ReadFileInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    offset: int = Field(default=0, ge=0)
    limit_lines: int | None = Field(default=None, ge=1, le=10000)
    max_bytes: int = Field(default=1_048_576, ge=1, le=10_485_760)


class CreateFileInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    content: str = ""
    overwrite: bool = False
    create_parents: bool = True


class UpdateFileInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    content: str | None = None
    old_text: str | None = None
    new_text: str | None = None
    create_if_missing: bool = False


class DeleteFileInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    recursive: bool = False


class SearchFilesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pattern: str = "*"
    content_query: str | None = None
    path: str = "."
    max_results: int = Field(default=200, ge=1, le=2000)


class CopyPathInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str
    destination: str
    overwrite: bool = False


class MovePathInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str
    destination: str
    overwrite: bool = False


class GenerateStructureInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tree: dict[str, Any] | list[str]
    base_path: str = "."
    overwrite: bool = False


class FilesystemEnvelopeInput(BaseModel):
    """Combined JSON schema representation for FilesystemTool."""

    model_config = ConfigDict(extra="forbid")

    action: Literal[
        "list_dir",
        "read_file",
        "create_file",
        "update_file",
        "delete_file",
        "search_files",
        "copy_path",
        "move_path",
        "generate_structure",
    ]
    path: str | None = None
    source: str | None = None
    destination: str | None = None
    content: str | None = None
    old_text: str | None = None
    new_text: str | None = None
    pattern: str | None = None
    content_query: str | None = None
    tree: dict[str, Any] | list[str] | None = None
    base_path: str | None = None
    recursive: bool = False
    overwrite: bool = False
    create_parents: bool = True
    create_if_missing: bool = False
    offset: int = 0
    limit_lines: int | None = None
    max_bytes: int = 1_048_576
    max_entries: int = 500
    max_results: int = 200


class FilesystemOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str
    path: str | None = None
    entries: list[dict[str, Any]] | None = None
    content: str | None = None
    matches: list[dict[str, Any]] | None = None
    created: list[str] | None = None
    deleted: bool | None = None
    bytes_written: int | None = None
    truncated: bool = False


def _is_within_root(root: Path, path: Path) -> bool:
    resolved = Path(os.path.realpath(path))
    return resolved == root or root in resolved.parents


def _safe_rmtree_no_symlinks(root: Path, target: Path) -> None:
    """Recursively delete target without ever descending into symlinks or junctions."""
    if _is_link_or_junction(target):
        _unlink_link_or_junction(target)
        return
    dirs_to_remove: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(target, topdown=True, followlinks=False):
        dp = Path(dirpath)
        safe_dirnames: list[str] = []
        for name in dirnames:
            sub = dp / name
            if _is_link_or_junction(sub):
                _unlink_link_or_junction(sub)
            elif _is_within_root(root, sub):
                safe_dirnames.append(name)
        dirnames[:] = safe_dirnames
        for name in filenames:
            item = dp / name
            if _is_link_or_junction(item) or _is_within_root(root, item):
                item.unlink()
        dirs_to_remove.append(dp)
    for dp in reversed(dirs_to_remove):
        if _is_within_root(root, dp):
            dp.rmdir()


def _assert_no_symlinks_in_tree(source: Path) -> None:
    if _is_link_or_junction(source):
        raise ToolPathEscapeError(
            str(source), "symlinks or junctions cannot be copied or moved"
        )
    if source.is_dir():
        for dirpath, dirnames, filenames in os.walk(source, topdown=True, followlinks=False):
            dp = Path(dirpath)
            for name in [*dirnames, *filenames]:
                candidate = dp / name
                if _is_link_or_junction(candidate):
                    raise ToolPathEscapeError(
                        str(candidate),
                        "symlinks or junctions inside directory cannot be copied or moved",
                    )


class FilesystemTool(BaseTool):
    """Workspace-jailed filesystem operations supporting all 9 core actions."""

    def __init__(self) -> None:
        self.definition = ToolDefinition(
            identifier="filesystem",
            description=(
                "Workspace-jailed filesystem operations: list, read, create, update, delete, "
                "search, copy, move, and scaffold directory structures."
            ),
            input_schema=FilesystemEnvelopeInput.model_json_schema(),
            output_schema=FilesystemOutput.model_json_schema(),
            permission_requirements=PermissionLevel.WORKSPACE_WRITE,
            action_permissions={
                "list_dir": PermissionLevel.READ,
                "read_file": PermissionLevel.READ,
                "search_files": PermissionLevel.READ,
                "create_file": PermissionLevel.WORKSPACE_WRITE,
                "update_file": PermissionLevel.WORKSPACE_WRITE,
                "delete_file": PermissionLevel.WORKSPACE_WRITE,
                "copy_path": PermissionLevel.WORKSPACE_WRITE,
                "move_path": PermissionLevel.WORKSPACE_WRITE,
                "generate_structure": PermissionLevel.WORKSPACE_WRITE,
            },
            execution_environment=ExecutionEnvironment.WORKSPACE_JAILED,
            timeout_seconds=30,
            error_handling=ToolErrorPolicy(
                retryable=False,
                max_retries=0,
                fail_closed=True,
                error_codes=[
                    "PATH_ESCAPE_DENIED",
                    "TOOL_VALIDATION_ERROR",
                    "TOOL_EXECUTION_ERROR",
                ],
            ),
            approval_requirements=ToolApprovalPolicy(
                requires_approval=False,
                approval_actions=[],
                reason_template="Filesystem action '{action}' requires approval.",
            ),
            actions={
                "list_dir": ToolActionSpec(
                    action="list_dir",
                    description="List directory entries inside workspace.",
                    permission_level=PermissionLevel.READ,
                    input_schema=ListDirInput.model_json_schema(),
                ),
                "read_file": ToolActionSpec(
                    action="read_file",
                    description="Read file contents within workspace.",
                    permission_level=PermissionLevel.READ,
                    input_schema=ReadFileInput.model_json_schema(),
                ),
                "search_files": ToolActionSpec(
                    action="search_files",
                    description="Search filenames and file contents inside workspace.",
                    permission_level=PermissionLevel.READ,
                    input_schema=SearchFilesInput.model_json_schema(),
                ),
                "create_file": ToolActionSpec(
                    action="create_file",
                    description="Create a new file in workspace.",
                    permission_level=PermissionLevel.WORKSPACE_WRITE,
                    input_schema=CreateFileInput.model_json_schema(),
                ),
                "update_file": ToolActionSpec(
                    action="update_file",
                    description="Update an existing file in workspace.",
                    permission_level=PermissionLevel.WORKSPACE_WRITE,
                    input_schema=UpdateFileInput.model_json_schema(),
                ),
                "delete_file": ToolActionSpec(
                    action="delete_file",
                    description="Delete a file or directory inside workspace.",
                    permission_level=PermissionLevel.WORKSPACE_WRITE,
                    input_schema=DeleteFileInput.model_json_schema(),
                ),
                "copy_path": ToolActionSpec(
                    action="copy_path",
                    description="Copy a file or directory inside workspace.",
                    permission_level=PermissionLevel.WORKSPACE_WRITE,
                    input_schema=CopyPathInput.model_json_schema(),
                ),
                "move_path": ToolActionSpec(
                    action="move_path",
                    description="Move or rename a file or directory inside workspace.",
                    permission_level=PermissionLevel.WORKSPACE_WRITE,
                    input_schema=MovePathInput.model_json_schema(),
                ),
                "generate_structure": ToolActionSpec(
                    action="generate_structure",
                    description="Generate nested directories and files inside workspace.",
                    permission_level=PermissionLevel.WORKSPACE_WRITE,
                    input_schema=GenerateStructureInput.model_json_schema(),
                ),
            },
        )

    def resolve_resource(self, action: str, arguments: dict[str, Any]) -> str:
        target = arguments.get("path") or arguments.get("destination") or arguments.get("base_path")
        return str(target) if target else f"filesystem:{action}"

    async def execute(
        self,
        action: str,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> ToolResult:
        workspace_root = Path(os.path.realpath(context.workspace_root))
        if action == "list_dir":
            output = self._list_dir(workspace_root, ListDirInput.model_validate(arguments))
        elif action == "read_file":
            output = self._read_file(workspace_root, ReadFileInput.model_validate(arguments))
        elif action == "create_file":
            output = self._create_file(workspace_root, CreateFileInput.model_validate(arguments))
        elif action == "update_file":
            output = self._update_file(workspace_root, UpdateFileInput.model_validate(arguments))
        elif action == "delete_file":
            output = self._delete_file(workspace_root, DeleteFileInput.model_validate(arguments))
        elif action == "search_files":
            output = self._search_files(workspace_root, SearchFilesInput.model_validate(arguments))
        elif action == "copy_path":
            output = self._copy_path(workspace_root, CopyPathInput.model_validate(arguments))
        elif action == "move_path":
            output = self._move_path(workspace_root, MovePathInput.model_validate(arguments))
        elif action == "generate_structure":
            output = self._generate_structure(
                workspace_root, GenerateStructureInput.model_validate(arguments)
            )
        else:
            raise ToolValidationError(f"Unsupported filesystem action '{action}'.")

        return ToolResult(
            invocation_id=context.invocation_id,
            tool_id=self.definition.identifier,
            action=action,
            success=True,
            exit_code=0,
            output=output,
        )

    def _list_dir(self, root: Path, params: ListDirInput) -> dict[str, Any]:
        target = resolve_workspace_path(
            root, params.path, allow_nonexistent=False, allow_symlinks=False
        )
        if not target.is_dir():
            raise ToolValidationError(f"Path '{params.path}' is not a directory.")

        entries: list[dict[str, Any]] = []
        truncated = False

        if not params.recursive:
            for item in sorted(target.iterdir(), key=lambda p: p.name):
                if _is_link_or_junction(item) or not _is_within_root(root, item):
                    continue
                entries.append(
                    {
                        "name": item.name,
                        "path": item.relative_to(root).as_posix(),
                        "type": "dir" if item.is_dir() else "file",
                        "size": item.stat().st_size if item.is_file() else 0,
                    }
                )
                if len(entries) >= params.max_entries:
                    truncated = True
                    break
        else:
            for dirpath, dirnames, filenames in os.walk(target, followlinks=False):
                dp = Path(dirpath)
                # Filter out symlinks/junctions so we never descend into them
                safe_dirnames: list[str] = []
                for dname in sorted(dirnames):
                    sub = dp / dname
                    if _is_link_or_junction(sub) or not _is_within_root(root, sub):
                        continue
                    safe_dirnames.append(dname)
                    entries.append(
                        {
                            "name": dname,
                            "path": sub.relative_to(root).as_posix(),
                            "type": "dir",
                            "size": 0,
                        }
                    )
                    if len(entries) >= params.max_entries:
                        truncated = True
                        break
                dirnames[:] = safe_dirnames
                if truncated:
                    break
                for fname in sorted(filenames):
                    fpath = dp / fname
                    if _is_link_or_junction(fpath) or not _is_within_root(root, fpath):
                        continue
                    entries.append(
                        {
                            "name": fname,
                            "path": fpath.relative_to(root).as_posix(),
                            "type": "file",
                            "size": fpath.stat().st_size,
                        }
                    )
                    if len(entries) >= params.max_entries:
                        truncated = True
                        break
                if truncated:
                    break

        return {
            "action": "list_dir",
            "path": target.relative_to(root).as_posix() or ".",
            "entries": entries,
            "truncated": truncated,
        }

    def _read_file(self, root: Path, params: ReadFileInput) -> dict[str, Any]:
        target = resolve_workspace_path(
            root, params.path, allow_nonexistent=False, allow_symlinks=False
        )
        if target.is_dir():
            raise ToolValidationError(f"Path '{params.path}' is a directory, not a file.")

        chunks: list[bytes] = []
        total_read = 0
        limit = params.max_bytes + 1
        with target.open("rb") as fh:
            while total_read < limit:
                chunk = fh.read(min(65536, limit - total_read))
                if not chunk:
                    break
                chunks.append(chunk)
                total_read += len(chunk)
        raw_bytes = b"".join(chunks)
        truncated = False
        if len(raw_bytes) > params.max_bytes:
            raw_bytes = raw_bytes[: params.max_bytes]
            truncated = True

        text = raw_bytes.decode("utf-8", errors="replace")
        if params.offset > 0 or params.limit_lines is not None:
            lines = text.splitlines(keepends=True)
            end = (
                params.offset + params.limit_lines
                if params.limit_lines is not None
                else len(lines)
            )
            if end < len(lines):
                truncated = True
            text = "".join(lines[params.offset : end])

        return {
            "action": "read_file",
            "path": target.relative_to(root).as_posix(),
            "content": text,
            "truncated": truncated,
        }

    def _create_file(self, root: Path, params: CreateFileInput) -> dict[str, Any]:
        target = resolve_workspace_path(
            root,
            params.path,
            allow_nonexistent=True,
            allow_symlinks=False,
            reject_git_hooks=True,
        )
        if target == root:
            raise ToolValidationError("Cannot overwrite workspace root as a file.")
        if target.exists() and not params.overwrite:
            raise ToolExecutionError(f"File '{params.path}' already exists.")
        if target.exists() and target.is_dir():
            raise ToolValidationError(f"Path '{params.path}' is an existing directory.")
        if params.create_parents:
            target.parent.mkdir(parents=True, exist_ok=True)
        elif not target.parent.exists():
            raise ToolValidationError(f"Parent directory for '{params.path}' does not exist.")

        data = params.content.encode("utf-8")
        target.write_bytes(data)
        return {
            "action": "create_file",
            "path": target.relative_to(root).as_posix(),
            "bytes_written": len(data),
        }

    def _update_file(self, root: Path, params: UpdateFileInput) -> dict[str, Any]:
        target = resolve_workspace_path(
            root,
            params.path,
            allow_nonexistent=params.create_if_missing,
            allow_symlinks=False,
            reject_git_hooks=True,
        )
        if target.is_dir():
            raise ToolValidationError(f"Path '{params.path}' is a directory.")

        if not target.exists():
            if not params.create_if_missing:
                raise ToolValidationError(f"File '{params.path}' does not exist.")
            if params.content is None:
                raise ToolValidationError(
                    "Creating a missing file via update_file requires 'content'."
                )
            target.parent.mkdir(parents=True, exist_ok=True)
            new_body = params.content
        elif params.content is not None:
            new_body = params.content
        elif params.old_text is not None and params.new_text is not None:
            existing = target.read_text(encoding="utf-8")
            if params.old_text not in existing:
                raise ToolValidationError(
                    f"Target snippet not found in '{params.path}' for update_file."
                )
            new_body = existing.replace(params.old_text, params.new_text, 1)
        else:
            raise ToolValidationError(
                "update_file requires either 'content' or both 'old_text' and 'new_text'."
            )

        data = new_body.encode("utf-8")
        target.write_bytes(data)
        return {
            "action": "update_file",
            "path": target.relative_to(root).as_posix(),
            "bytes_written": len(data),
        }

    def _delete_file(self, root: Path, params: DeleteFileInput) -> dict[str, Any]:
        # First check parent & leaf syntax and ensure symlinks never escape root.
        target = resolve_workspace_path(
            root, params.path, allow_nonexistent=False, allow_symlinks=False
        )
        if target == root:
            raise ToolPathEscapeError(params.path, "cannot delete workspace root itself")

        if _is_link_or_junction(target):
            _unlink_link_or_junction(target)
        elif target.is_dir():
            if not params.recursive:
                try:
                    target.rmdir()
                except OSError as exc:
                    raise ToolExecutionError(
                        f"Directory '{params.path}' is not empty; pass recursive=True."
                    ) from exc
            else:
                _safe_rmtree_no_symlinks(root, target)
        else:
            target.unlink()

        return {
            "action": "delete_file",
            "path": target.relative_to(root).as_posix(),
            "deleted": True,
        }

    def _search_files(self, root: Path, params: SearchFilesInput) -> dict[str, Any]:
        base = resolve_workspace_path(
            root, params.path, allow_nonexistent=False, allow_symlinks=False
        )
        if not base.is_dir():
            raise ToolValidationError(f"Search base '{params.path}' is not a directory.")

        matches: list[dict[str, Any]] = []
        truncated = False

        for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
            dp = Path(dirpath)
            dirnames[:] = [
                d
                for d in sorted(dirnames)
                if not _is_link_or_junction(dp / d) and _is_within_root(root, dp / d)
            ]
            for fname in sorted(filenames):
                fpath = dp / fname
                if _is_link_or_junction(fpath) or not _is_within_root(root, fpath):
                    continue
                rel = fpath.relative_to(root).as_posix()
                if not (fnmatchcase(fname, params.pattern) or fnmatchcase(rel, params.pattern)):
                    continue

                if params.content_query is not None:
                    try:
                        if fpath.stat().st_size > MAX_SEARCH_FILE_BYTES:
                            continue
                        matching_lines: list[int] = []
                        matched = False
                        with fpath.open("r", encoding="utf-8", errors="ignore") as fh:
                            for idx, line in enumerate(fh, start=1):
                                if params.content_query in line:
                                    matched = True
                                    if len(matching_lines) < 20:
                                        matching_lines.append(idx)
                        if not matched:
                            continue
                    except OSError:
                        continue
                    matches.append({"path": rel, "lines": matching_lines})
                else:
                    matches.append({"path": rel, "size": fpath.stat().st_size})

                if len(matches) >= params.max_results:
                    truncated = True
                    break
            if truncated:
                break

        return {
            "action": "search_files",
            "path": base.relative_to(root).as_posix() or ".",
            "matches": matches,
            "truncated": truncated,
        }

    def _copy_path(self, root: Path, params: CopyPathInput) -> dict[str, Any]:
        src = resolve_workspace_path(
            root, params.source, allow_nonexistent=False, allow_symlinks=False
        )
        dst = resolve_workspace_path(
            root,
            params.destination,
            allow_nonexistent=True,
            allow_symlinks=False,
            reject_git_hooks=True,
        )
        if src == root:
            raise ToolPathEscapeError(params.source, "cannot copy workspace root itself")
        if dst == src or src in dst.parents:
            raise ToolValidationError("Cannot copy a directory into itself or its descendant.")
        _assert_no_symlinks_in_tree(src)

        if dst.exists():
            if not params.overwrite:
                raise ToolExecutionError(f"Destination '{params.destination}' already exists.")
            if dst.is_dir():
                _safe_rmtree_no_symlinks(root, dst)
            else:
                dst.unlink()

        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst, symlinks=False)
        else:
            shutil.copy2(src, dst)

        return {
            "action": "copy_path",
            "path": dst.relative_to(root).as_posix(),
        }

    def _move_path(self, root: Path, params: MovePathInput) -> dict[str, Any]:
        src = resolve_workspace_path(
            root, params.source, allow_nonexistent=False, allow_symlinks=False
        )
        dst = resolve_workspace_path(
            root,
            params.destination,
            allow_nonexistent=True,
            allow_symlinks=False,
            reject_git_hooks=True,
        )
        if src == root:
            raise ToolPathEscapeError(params.source, "cannot move workspace root itself")
        if dst == src or src in dst.parents:
            raise ToolValidationError("Cannot move a directory into itself or its descendant.")
        _assert_no_symlinks_in_tree(src)

        if dst.exists():
            if not params.overwrite:
                raise ToolExecutionError(f"Destination '{params.destination}' already exists.")
            if dst.is_dir():
                _safe_rmtree_no_symlinks(root, dst)
            else:
                dst.unlink()

        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        return {
            "action": "move_path",
            "path": dst.relative_to(root).as_posix(),
        }

    def _generate_structure(self, root: Path, params: GenerateStructureInput) -> dict[str, Any]:
        base = resolve_workspace_path(
            root,
            params.base_path,
            allow_nonexistent=True,
            allow_symlinks=False,
            reject_git_hooks=True,
        )
        base_rel = base.relative_to(root).as_posix()

        planned_dirs: list[Path] = [base]
        planned_files: list[tuple[Path, str]] = []

        def _collect_dict(prefix_rel: str, node: dict[str, Any]) -> None:
            for name, value in node.items():
                if not isinstance(name, str) or not name or "/" in name or "\\" in name:
                    raise ToolPathEscapeError(
                        str(name), "structure keys must be single path segment names"
                    )
                if name in (".", ".."):
                    raise ToolValidationError(
                        f"Structure key '{name}' is not permitted."
                    )
                rel = f"{prefix_rel}/{name}" if prefix_rel and prefix_rel != "." else name
                resolved = resolve_workspace_path(
                    root,
                    rel,
                    allow_nonexistent=True,
                    allow_symlinks=False,
                    reject_git_hooks=True,
                )
                if isinstance(value, dict):
                    planned_dirs.append(resolved)
                    _collect_dict(rel, value)
                elif isinstance(value, str):
                    planned_files.append((resolved, value))
                elif value is None:
                    planned_files.append((resolved, ""))
                else:
                    raise ToolValidationError(
                        f"Unsupported structure node value type for '{rel}': "
                        f"{type(value).__name__}"
                    )

        if isinstance(params.tree, dict):
            _collect_dict(base_rel, params.tree)
        else:
            for item in params.tree:
                if not isinstance(item, str) or not item.strip():
                    raise ToolValidationError("Structure list entries must be non-empty strings.")
                is_dir_entry = item.endswith("/") or item.endswith("\\")
                clean_item = item.rstrip("/\\")
                if not clean_item or clean_item in (".", "./"):
                    raise ToolValidationError(
                        "Structure list entries must not resolve to '.' or empty."
                    )
                rel = (
                    f"{base_rel}/{clean_item}"
                    if base_rel and base_rel != "."
                    else clean_item
                )
                resolved = resolve_workspace_path(
                    root,
                    rel,
                    allow_nonexistent=True,
                    allow_symlinks=False,
                    reject_git_hooks=True,
                )
                if is_dir_entry:
                    planned_dirs.append(resolved)
                else:
                    if resolved == root:
                        raise ToolValidationError(
                            "Structure file entry cannot target workspace root '.'."
                        )
                    planned_files.append((resolved, ""))

        # Atomic pre-validation: verify zero conflicts before creating/writing anything.
        required_dirs: set[Path] = set()
        for dir_path in planned_dirs:
            cur = dir_path
            while cur != root and root in cur.parents:
                required_dirs.add(cur)
                cur = cur.parent

        seen_files: set[Path] = set()
        for file_path, _ in planned_files:
            if file_path == root:
                raise ToolValidationError("Cannot overwrite workspace root as a file.")
            if file_path in seen_files:
                raise ToolValidationError(
                    f"Duplicate structure file entry '{file_path.relative_to(root).as_posix()}'."
                )
            seen_files.add(file_path)
            cur = file_path.parent
            while cur != root and root in cur.parents:
                required_dirs.add(cur)
                cur = cur.parent

        for dir_path in required_dirs:
            if dir_path in seen_files:
                raise ToolValidationError(
                    f"Structure conflict: '{dir_path.relative_to(root).as_posix()}' "
                    "is declared as both a file and a directory."
                )
            if dir_path.exists() and not dir_path.is_dir():
                raise ToolValidationError(
                    f"Structure conflict: '{dir_path.relative_to(root).as_posix()}' "
                    "already exists as a file."
                )

        for file_path, _ in planned_files:
            rel_file = file_path.relative_to(root).as_posix()
            if file_path.exists():
                if file_path.is_dir():
                    raise ToolValidationError(
                        f"Structure conflict: '{rel_file}' already exists as a directory."
                    )
                if not params.overwrite:
                    raise ToolValidationError(f"File '{rel_file}' already exists.")

        created: list[str] = []
        for dir_path in planned_dirs:
            dir_path.mkdir(parents=True, exist_ok=True)
            rel_str = dir_path.relative_to(root).as_posix()
            if rel_str:
                created.append(f"{rel_str}/")

        for file_path, content in planned_files:
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_bytes(content.encode("utf-8"))
            created.append(file_path.relative_to(root).as_posix())

        return {
            "action": "generate_structure",
            "path": base_rel or ".",
            "created": created,
        }
