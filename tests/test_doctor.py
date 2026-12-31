"""Setup checks run against local, disposable repositories."""

import subprocess
from unittest.mock import patch

from mempr.cli import main


def test_ready_is_read_only_with_custom_vault(repo, capsys, monkeypatch):
    repo.git("remote", "add", "origin", "https://example.invalid/private-remote")
    monkeypatch.setenv("DATABASE_URL", "private-url")
    repo.vault.rename(repo.path / "shared")
    (repo.path / "shared/private.md").write_text("private-fact")
    args = ["--repo", str(repo.path), "--vault", "shared", "doctor", "--base", "main"]

    def snapshot():
        return {
            p: (p.stat().st_mtime_ns, p.read_bytes()) for p in repo.path.rglob("*") if p.is_file()
        }

    before = snapshot()
    assert main(args) == 0
    out, err = capsys.readouterr()
    assert err == ""
    assert [line.split(":")[0] for line in out.splitlines()] == [
        "PASS git",
        "PASS repo",
        "PASS vault",
        "PASS base",
    ]
    assert "private" not in out
    assert snapshot() == before


def test_missing_shallow_base_is_not_fetched(repo, tmp_path, capsys):
    repo.git("branch", "other")
    dest = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "-q", "--depth=1", "--single-branch", repo.path.as_uri(), str(dest)],
        check=True,
    )
    assert main(["--repo", str(dest), "doctor", "--base", "origin/other"]) == 2
    out = capsys.readouterr().out
    assert "FAIL base" in out and "shallow" in out and "--base" in out
    assert repo.path.as_uri() not in out
    assert not (dest / ".git/FETCH_HEAD").exists()


def test_missing_vault_does_not_mask_a_valid_base(repo, capsys):
    args = ["--repo", str(repo.path), "--vault", "absent", "doctor", "--base", "HEAD"]
    assert main(args) == 2
    out = capsys.readouterr().out
    assert "FAIL vault" in out and "--vault" in out and "PASS base" in out
    assert not (repo.path / "absent").exists()


def test_inaccessible_vault_does_not_hide_base_or_print_path(repo, capsys):
    args = ["--repo", str(repo.path), "--vault", "private-vault", "doctor", "--base", "HEAD"]
    with patch("pathlib.Path.is_dir", side_effect=PermissionError("private-vault")):
        assert main(args) == 2
    out, err = capsys.readouterr()
    assert "FAIL vault" in out and "--vault" in out and "PASS base" in out
    assert "private-vault" not in out and err == ""


def test_outside_git_and_missing_git_have_remedies(tmp_path, capsys, monkeypatch):
    args = ["--repo", str(tmp_path), "doctor"]
    assert main(args) == 2
    out = capsys.readouterr().out
    assert "PASS git" in out and "FAIL repo" in out and "--repo" in out
    monkeypatch.setenv("PATH", "")
    assert main(args) == 2
    out = capsys.readouterr().out
    assert "FAIL git" in out and "Install Git" in out
    assert out.count("FAIL") == out.count("Remedy")
