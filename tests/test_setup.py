import io
import json
import shlex

from mempr import cli
from mempr.setup import plan, preview, recall_for_edit, setup

CMD = ["mempr"]


def test_setup_writes_each_agent_config_and_keeps_what_was_there(repo):
    servers = {"other": {"command": "x"}, "memory": {"type": "http", "url": "u", "env": {"A": "1"}}}
    (repo.path / ".mcp.json").write_text(json.dumps({"mcpServers": servers}))
    other = {"type": "command", "command": "python tools/mempr.py --repo . --vault m hook"}
    claude = repo.path / ".claude"
    claude.mkdir()
    (claude / "settings.json").write_text(
        json.dumps({"hooks": {"PreToolUse": [{"matcher": "Edit", "hooks": [other]}]}})
    )
    done = setup(repo.path, "memory", ["claude", "cursor", "codex"], CMD)
    setup(repo.path, "memory", ["claude"], CMD)  # twice: still one hook

    mcp = json.loads((repo.path / ".mcp.json").read_text())
    assert set(mcp["mcpServers"]) == {"other", "memory"}
    assert mcp["mcpServers"]["memory"]["args"][-1] == "mcp"
    assert mcp["mcpServers"]["memory"]["env"] == {"A": "1"}
    assert "url" not in mcp["mcpServers"]["memory"]
    assert str(repo.path.resolve()) in mcp["mcpServers"]["memory"]["args"]
    cursor = json.loads((repo.path / ".cursor" / "mcp.json").read_text())
    assert cursor["mcpServers"]["memory"]["args"] == mcp["mcpServers"]["memory"]["args"]
    hooks = json.loads((repo.path / ".claude" / "settings.json").read_text())["hooks"]
    assert hooks["PreToolUse"][0]["hooks"] == [other]
    assert len(hooks["PreToolUse"]) == 2
    assert hooks["PreToolUse"][1]["matcher"] == "Edit|MultiEdit|Write"
    assert shlex.split(hooks["PreToolUse"][1]["hooks"][0]["command"])[-1] == "hook"
    assert (repo.path / ".claude" / "skills" / "memory-pr" / "SKILL.md").is_file()
    assert any("codex mcp add memory" in line for line in done)


def test_packaged_skill_is_the_repository_skill():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    packaged = (root / "src" / "mempr" / "SKILL.md").read_text()
    assert packaged == (root / ".claude" / "skills" / "memory-pr" / "SKILL.md").read_text()


def test_hook_recalls_the_entity_a_file_belongs_to(repo):
    repo.add("payments-api", "database", "postgres-15")
    payload = {"tool_name": "Edit", "tool_input": {"file_path": "services/payments-api/db.go"}}
    out = recall_for_edit(repo.path / "memory", payload)
    context = out["hookSpecificOutput"]["additionalContext"]
    assert out["hookSpecificOutput"]["hookEventName"] == "PreToolUse"
    assert "payments-api database = postgres-15" in context


def test_hook_is_silent_when_nothing_is_known(repo, monkeypatch, capsys):
    repo.add("payments-api", "database", "postgres-15")
    assert recall_for_edit(repo.path / "memory", {"tool_input": {"file_path": "web/x.ts"}}) is None
    assert recall_for_edit(repo.path / "memory", {"tool_input": {}}) is None
    monkeypatch.setattr("sys.stdin", io.StringIO("not json"))
    assert cli.main(["--repo", str(repo.path), "hook"]) == 0
    assert capsys.readouterr().out == ""


def test_paths_with_spaces_stay_one_argument(tmp_path):
    repo = tmp_path / "my repo é"
    repo.mkdir()
    done = setup(repo, "memory", ["claude", "codex"], CMD)
    hooks = json.loads((repo / ".claude" / "settings.json").read_text())["hooks"]
    assert str(repo.resolve()) in shlex.split(hooks["PreToolUse"][0]["hooks"][0]["command"])
    codex = next(line for line in done if "codex mcp add" in line)
    assert str(repo.resolve()) in shlex.split(codex.split("`")[1])


def test_rerun_with_a_windows_executable_keeps_one_hook(tmp_path):
    exe = ["C:\\Tools\\mempr.exe"]
    setup(tmp_path, "memory", ["claude"], exe)
    setup(tmp_path, "other", ["claude"], exe)
    hooks = json.loads((tmp_path / ".claude" / "settings.json").read_text())["hooks"]
    assert len(hooks["PreToolUse"]) == 1
    assert shlex.split(hooks["PreToolUse"][0]["hooks"][0]["command"])[0] == exe[0]


def _snapshot(root):
    """Every file's bytes and every directory under root, to show a preview changed nothing."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes() if path.is_file() else None
        for path in sorted(root.rglob("*"))
    }


def test_dry_run_on_a_clean_checkout_lists_creates_and_writes_nothing(tmp_path, capsys):
    before = _snapshot(tmp_path)
    assert cli.main(["--repo", str(tmp_path), "setup", "--dry-run"]) == 0
    assert _snapshot(tmp_path) == before
    lines = capsys.readouterr().out.splitlines()
    assert lines[:4] == [
        "create: .mcp.json",
        "create: .claude/settings.json",
        "create: .claude/skills/memory-pr/SKILL.md",
        "create: .cursor/mcp.json",
    ]
    assert lines[4].startswith("Codex: run `codex mcp add memory -- ")
    assert len(lines) == 5


def test_dry_run_after_setup_reports_unchanged(tmp_path):
    setup(tmp_path, "memory", ["claude", "cursor"], CMD)
    before = _snapshot(tmp_path)
    lines = preview(tmp_path, "memory", ["claude", "cursor"], CMD)
    assert _snapshot(tmp_path) == before
    assert lines == [
        "unchanged: .mcp.json",
        "unchanged: .claude/settings.json",
        "unchanged: .claude/skills/memory-pr/SKILL.md",
        "unchanged: .cursor/mcp.json",
    ]


def test_dry_run_reports_an_update_without_printing_existing_values(tmp_path):
    secret = "token-that-must-not-print"
    servers = {"other": {"command": "x", "env": {"KEY": secret}}}
    (tmp_path / ".cursor").mkdir()
    (tmp_path / ".cursor" / "mcp.json").write_text(json.dumps({"mcpServers": servers}))
    before = _snapshot(tmp_path)
    lines = preview(tmp_path, "memory", ["cursor"], CMD)
    assert _snapshot(tmp_path) == before
    assert lines == ["update: .cursor/mcp.json"]
    assert secret not in "\n".join(lines)


def test_dry_run_for_codex_only_lists_the_instruction(tmp_path):
    lines = preview(tmp_path, "memory", ["codex"], CMD)
    assert len(lines) == 1
    assert lines[0].startswith("Codex: run `codex mcp add memory -- ")
    assert list(tmp_path.iterdir()) == []


def test_dry_run_matches_what_setup_then_writes(tmp_path):
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}))
    writes, _ = plan(tmp_path, "memory", ["claude"], CMD)
    setup(tmp_path, "memory", ["claude"], CMD)
    for write in writes:
        assert write.path.read_text("utf-8") == write.text


def test_malformed_json_stops_setup_and_preview_without_writing(tmp_path, capsys):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text('{"hooks": {"secret": "abc",}\n')
    before = _snapshot(tmp_path)
    for args in (["setup", "--dry-run"], ["setup", "--agent", "claude"]):
        assert cli.main(["--repo", str(tmp_path), *args]) == 2
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == "mempr setup: .claude/settings.json: not valid JSON (line 1)\n"
        assert _snapshot(tmp_path) == before  # .mcp.json, planned first, is not written either
