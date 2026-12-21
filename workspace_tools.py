"""Bounded local workspace and read-only Git tools for designated agents."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Iterable

from tool_runtime import ToolRegistry, ToolSpec

MAX_READ_BYTES = 1_000_000
MAX_SEARCH_FILES = 2_000
EXCLUDED = {".git", ".venv", "venv", "__pycache__", "node_modules", ".tox"}


class WorkspaceToolError(RuntimeError):
    pass


def _workspace_path(root: Path, relative: str) -> Path:
    if not isinstance(relative, str) or not relative or "\x00" in relative:
        raise WorkspaceToolError("A valid relative workspace path is required.")
    relative_path = Path(relative)
    if relative_path.is_absolute() or ".." in relative_path.parts:
        raise WorkspaceToolError("Only non-traversing relative workspace paths are allowed.")

    # Check every lexical component before resolving: checking is_symlink()
    # after resolve() would hide an in-workspace symlink's original path.
    candidate = root
    for part in relative_path.parts:
        if part in {"", "."}:
            continue
        candidate = candidate / part
        if candidate.is_symlink():
            raise WorkspaceToolError("Symbolic links are not allowed in workspace paths.")

    candidate = candidate.resolve()
    try:
        candidate.relative_to(root)
    except ValueError as error:
        raise WorkspaceToolError("Path escapes the configured workspace.") from error
    return candidate


def _git(root: Path, args: list[str]) -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, timeout=10, check=False,
            shell=False, env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                               "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise WorkspaceToolError(f"Git command failed: {type(error).__name__}") from error
    if result.returncode:
        raise WorkspaceToolError("Git read-only operation failed.")
    return result.stdout[:100_000]


def register_workspace_tools(registry: ToolRegistry, workspace: str | os.PathLike[str],
                             agent_ids: Iterable[str]) -> None:
    """Register bounded workspace read/search and read-only Git tools.

    File writes, shell execution, network access, and arbitrary Git commands are
    intentionally not exposed in this first built-in tool pack.
    """
    root = Path(workspace).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("workspace must be an existing directory.")
    allowed = frozenset(agent_ids)
    if not allowed or any(not isinstance(item, str) or not item.strip() for item in allowed):
        raise ValueError("At least one valid designated agent_id is required.")

    def list_files(args):
        directory = _workspace_path(root, args.get("path", "."))
        if not directory.is_dir():
            raise WorkspaceToolError("Requested path is not a directory.")
        items = []
        for entry in sorted(directory.iterdir(), key=lambda p: p.name):
            if entry.name in EXCLUDED:
                continue
            items.append({"name": entry.name, "type": "directory" if entry.is_dir() else "file"})
            if len(items) >= 500:
                break
        return {"path": str(directory.relative_to(root)), "entries": items}

    def read_text(args):
        path = _workspace_path(root, args["path"])
        if path.is_symlink() or not path.is_file():
            raise WorkspaceToolError("Only regular workspace files can be read.")
        data = path.read_bytes()
        if len(data) > MAX_READ_BYTES:
            raise WorkspaceToolError("File exceeds the 1 MB read limit.")
        try:
            return {"path": str(path.relative_to(root)), "content": data.decode("utf-8")}
        except UnicodeDecodeError as error:
            raise WorkspaceToolError("File is not UTF-8 text.") from error

    def search_text(args):
        query = args["query"]
        if not query.strip():
            raise WorkspaceToolError("Search query cannot be empty.")
        matches = []
        visited = 0
        for current, dirs, names in os.walk(root, followlinks=False):
            dirs[:] = [name for name in dirs if name not in EXCLUDED]
            for name in names:
                path = Path(current) / name
                if path.is_symlink():
                    continue
                visited += 1
                if visited > MAX_SEARCH_FILES:
                    return {"matches": matches, "truncated": True, "files_scanned": visited}
                try:
                    if path.stat().st_size > MAX_READ_BYTES:
                        continue
                    lines = path.read_text(encoding="utf-8").splitlines()
                except (OSError, UnicodeDecodeError):
                    continue
                for number, line in enumerate(lines, 1):
                    if query.casefold() in line.casefold():
                        matches.append({"path": str(path.relative_to(root)),
                                        "line": number, "text": line[:500]})
                        if len(matches) >= 200:
                            return {"matches": matches, "truncated": True,
                                    "files_scanned": visited}
        return {"matches": matches, "truncated": False, "files_scanned": visited}

    common = {"allowed_agents": allowed, "source": "workspace"}
    registry.register(ToolSpec(
        name="workspace.list_files", description="List entries in the configured workspace.",
        input_schema={"type": "object", "properties": {"path": {"type": "string"}},
                      "additionalProperties": False},
        handler=list_files, **common,
    ))
    registry.register(ToolSpec(
        name="workspace.read_text", description="Read a UTF-8 text file (maximum 1 MB) inside the workspace.",
        input_schema={"type": "object", "properties": {"path": {"type": "string", "minLength": 1}},
                      "required": ["path"], "additionalProperties": False},
        handler=read_text, output_schema={"type": "object", "required": ["path", "content"]},
        **common,
    ))
    registry.register(ToolSpec(
        name="workspace.search_text", description="Search text in bounded UTF-8 files inside the workspace.",
        input_schema={"type": "object", "properties": {"query": {"type": "string", "minLength": 1}},
                      "required": ["query"], "additionalProperties": False},
        handler=search_text, **common,
    ))
    registry.register(ToolSpec(
        name="git.status", description="Read-only git status --short for the configured workspace.",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        handler=lambda _: {"status": _git(root, ["status", "--short"])},
        **common,
    ))
    registry.register(ToolSpec(
        name="git.diff_stat", description="Read-only git diff --stat for the configured workspace.",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        handler=lambda _: {"diff_stat": _git(root, ["diff", "--stat"])},
        **common,
    ))
    registry.register(ToolSpec(
        name="git.recent_commits", description="Read-only list of the last 10 commits in the configured workspace.",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        handler=lambda _: {"commits": _git(root, ["log", "-10", "--oneline"])},
        **common,
    ))


__all__ = ["register_workspace_tools", "WorkspaceToolError"]
