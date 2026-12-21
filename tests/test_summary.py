"""Counts-only review output for CI logs."""

import json

import pytest

from mempr.cli import main


@pytest.mark.parametrize("blocked", [True, False])
def test_summary_omits_memory_and_preserves_exit_code(repo, capsys, blocked):
    repo.branch("agent/private")
    if blocked:
        repo.add("payments-api", "database", "mysql-8")
    else:
        repo.add("ledger-worker", "queue", "kafka")
    repo.commit("private fact")
    args = ["--repo", str(repo.path), "check", "--base", "main", "--summary"]
    assert main(args) == int(blocked)
    output = capsys.readouterr()
    assert not output.err
    result = json.loads(output.out)
    assert result["added"] > 0
    assert result == {
        "blocked": blocked,
        "problems": int(blocked),
        "warnings": 0,
        "added": result["added"],
        "removed": 0,
    }
    assert "private" not in output.out


@pytest.mark.parametrize("flag", ["--json", "--out"])
def test_summary_rejects_detailed_artifacts(flag, tmp_path):
    path = tmp_path / "review"
    with pytest.raises(SystemExit) as exc:
        main(["check", "--summary", flag, str(path)])
    assert exc.value.code == 2
    assert not path.exists()


def test_warning_only_summary_passes(repo, capsys):
    repo.branch("agent/warn")
    repo.edit(
        "Fact/payments-api--database--postgres-15",
        'ASSERTED_BY:\n  - "[[Agent/scout]]"\n',
        "",
    )
    repo.commit("remove attribution")
    assert main(["--repo", str(repo.path), "check", "--base", "main", "--summary"]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["warnings"] == 1
    assert summary["removed"] > 0
    assert not summary["blocked"]


def test_unknown_base_does_not_emit_a_passing_summary(repo, capsys):
    assert main(["--repo", str(repo.path), "check", "--base", "missing", "--summary"]) == 2
    output = capsys.readouterr()
    assert not output.out
    assert "mempr check" in output.err
