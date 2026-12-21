"""`mempr setup`: wire the memory into a coding agent, and the hook that recalls it."""

from __future__ import annotations

import json
import shlex
import shutil
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from . import memory
from .vault import open_vault, rows

AGENTS = ("claude", "cursor", "codex")
UVX = ["uvx", "--from", "git+https://github.com/himanshu748/memory-pr", "mempr"]
EDITS = "Edit|MultiEdit|Write"


def base_command() -> list[str]:
    found = shutil.which("mempr")
    return [found] if found else list(UVX)


class SetupError(ValueError):
    """An existing configuration file cannot be updated."""


@dataclass(frozen=True)
class Write:
    path: Path
    text: str


def _merged(repo: Path, path: Path, update) -> str:
    """The new text of a JSON config file, with `update` applied to what is there now."""
    if path.exists():
        try:
            data = json.loads(path.read_text("utf-8"))
        except json.JSONDecodeError as err:
            # Name the file and position only: never echo existing configuration values.
            where = path.relative_to(repo).as_posix()
            raise SetupError(f"{where}: not valid JSON (line {err.lineno})") from None
        if not isinstance(data, dict):
            raise SetupError(f"{path.relative_to(repo).as_posix()}: expected a JSON object")
    else:
        data = {}
    update(data)
    return json.dumps(data, indent=2) + "\n"


def _server(data: dict, cmd: list[str], repo: Path, vault: str) -> None:
    args = cmd[1:] + ["--repo", str(repo), "--vault", vault, "mcp"]
    servers = data.setdefault("mcpServers", {})
    env = servers.get("memory", {}).get("env")
    servers["memory"] = {"command": cmd[0], "args": args, **({"env": env} if env else {})}


def _ours(handler: dict) -> bool:
    try:
        words = shlex.split(handler.get("command", ""))
    except ValueError:
        return False
    # Exactly the shape _hook writes: <...> mempr --repo R --vault V hook
    if len(words) < 6 or words[-5::2] != ["--repo", "--vault", "hook"]:
        return False
    exe = PureWindowsPath(words[-6])
    return exe.stem.lower() == "mempr" and exe.suffix.lower() in ("", ".exe", ".cmd", ".bat")


def _hook(data: dict, cmd: list[str], repo: Path, vault: str) -> None:
    line = shlex.join(cmd + ["--repo", str(repo), "--vault", vault, "hook"])
    groups = data.setdefault("hooks", {}).setdefault("PreToolUse", [])
    for group in groups:
        group["hooks"] = [h for h in group.get("hooks", []) if not _ours(h)]
    groups[:] = [g for g in groups if g["hooks"]]
    groups.append({"matcher": EDITS, "hooks": [{"type": "command", "command": line}]})


def plan(
    repo: Path, vault: str, agents: list[str], cmd: list[str] | None = None
) -> tuple[list[Write], list[str]]:
    """The files setup writes into `repo`, with their new text, and what it reports, one line each.
    Reads existing files but changes nothing."""
    repo, cmd, writes, done = repo.resolve(), cmd or base_command(), [], []
    if "claude" in agents:
        mcp_json, settings = repo / ".mcp.json", repo / ".claude" / "settings.json"
        skill = (Path(__file__).with_name("SKILL.md")).read_text("utf-8")
        writes += [
            Write(mcp_json, _merged(repo, mcp_json, lambda d: _server(d, cmd, repo, vault))),
            Write(settings, _merged(repo, settings, lambda d: _hook(d, cmd, repo, vault))),
            Write(repo / ".claude" / "skills" / "memory-pr" / "SKILL.md", skill),
        ]
        done += [
            "Claude Code: MCP server in .mcp.json",
            "Claude Code: recall hook before every edit in .claude/settings.json",
            "Claude Code: skill in .claude/skills/memory-pr/SKILL.md",
        ]
    if "cursor" in agents:
        cursor = repo / ".cursor" / "mcp.json"
        writes.append(Write(cursor, _merged(repo, cursor, lambda d: _server(d, cmd, repo, vault))))
        done.append("Cursor: MCP server in .cursor/mcp.json")
    if "codex" in agents:
        args = shlex.join(cmd + ["--repo", str(repo), "--vault", vault, "mcp"])
        done.append(f"Codex: run `codex mcp add memory -- {args}` (Codex keeps it in ~/.codex)")
    return writes, done


def setup(repo: Path, vault: str, agents: list[str], cmd: list[str] | None = None) -> list[str]:
    """Write each agent's config into `repo`; returns what was done, one line each."""
    writes, done = plan(repo, vault, agents, cmd)
    # Every file is planned before any is written, so a bad file leaves the others untouched.
    for write in writes:
        write.path.parent.mkdir(parents=True, exist_ok=True)
        write.path.write_text(write.text, "utf-8")
    return done


def preview(repo: Path, vault: str, agents: list[str], cmd: list[str] | None = None) -> list[str]:
    """What setup would do, without writing: each file as `create`, `update` or `unchanged`
    with its path relative to `repo`, then any instruction setup prints (Codex)."""
    writes, done = plan(repo, vault, agents, cmd)
    root, lines = repo.resolve(), []
    for write in writes:
        if not write.path.exists():
            status = "create"
        elif write.path.read_text("utf-8") == write.text:
            status = "unchanged"
        else:
            status = "update"
        lines.append(f"{status}: {write.path.relative_to(root).as_posix()}")
    return lines + [line for line in done if line.startswith("Codex:")]


def _path(payload: dict[str, Any]) -> str:
    tool = payload.get("tool_input") or {}
    return str(tool.get("file_path") or tool.get("path") or tool.get("notebook_path") or "")


def recall_for_edit(vault: Path, payload: dict[str, Any]) -> dict[str, Any] | None:
    """What the memory says about the entities a file to be edited belongs to, if anything."""
    path = _path(payload)
    if not path or not vault.is_dir():
        return None
    parts = {p.lower() for p in PurePosixPath(path.replace("\\", "/")).parts}
    if "memory" in parts:
        return None
    with open_vault(vault) as conn:
        names = [r["name"] for r in rows(conn, "MATCH (e:Entity) RETURN e.name AS name")]
    hits = sorted(n for n in names if isinstance(n, str) and n.lower() in parts)
    lines = []
    for entity in hits:
        for f in memory.recall(vault, entity):
            sources = ", ".join(f["source_urls"] or f["sources"]) or "no source"
            lines.append(f"- {entity} {f['predicate']} = {f['value']} [{sources}]")
    if not lines:
        return None
    text = (
        f"Shared memory (memory-pr, reviewed facts) about what {path} belongs to:\n"
        + "\n".join(lines)
        + "\nIf this edit changes one of these, propose the new fact with its source "
        "(propose_fact, or `mempr add-fact` on a branch) so the memory stays true."
    )
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": text}}
