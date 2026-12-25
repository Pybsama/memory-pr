"""Offline tests for the local snapshot, API boundaries and review behavior."""

import http.client
import json
import socket
import subprocess
import threading

import pytest

from mempr import gitutil
from mempr.cli import main
from mempr.rules import RuleConfigError
from mempr.serve import make_server, snapshot


def test_snapshot_pins_vault_and_rules_then_cleans_up(repo):
    repo.vault.rename(repo.path / "notes")
    repo.commit("move vault")
    with snapshot(repo.path, "notes") as state:
        original = repo.git("rev-parse", "HEAD")
        assert state.revision == original
        (repo.path / "memory-rules.yaml").write_text("not a list")
        repo.commit("broken rules")
        assert state.revision == original
        assert state.directory.exists()
        with pytest.raises(RuleConfigError):
            with snapshot(repo.path, "notes"):
                pytest.fail("accepted invalid configuration")
    assert not state.directory.exists()
    with snapshot(repo.path, "notes", original) as pinned:
        assert pinned.revision == original


@pytest.mark.parametrize("path", ["../outside", "/etc", "missing", "memory/*", ":/", "."])
def test_vault_must_be_a_committed_directory(repo, path):
    with pytest.raises(ValueError):
        with snapshot(repo.path, path):
            pytest.fail("invalid path accepted")


def test_missing_ref_and_symlink(repo):
    with pytest.raises(gitutil.GitError):
        with snapshot(repo.path, "memory", "missing-ref"):
            pytest.fail("missing ref accepted")
    (repo.vault / "link").symlink_to("../other")
    repo.commit("symlink")
    with pytest.raises(ValueError, match="symlink"):
        with snapshot(repo.path, "memory"):
            pytest.fail("symlink accepted")


@pytest.fixture
def request_local(repo):
    (repo.path / "dirty.txt").write_text("uncommitted")
    before = repo.git("status", "--porcelain")
    with snapshot(repo.path, "memory") as state, make_server(state, "127.0.0.1", 0) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def call(path, body=None, **headers):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=15)
            try:
                if body is not None:
                    headers.setdefault("Content-Type", "application/json")
                conn.request("GET" if body is None else "POST", path, body, headers)
                reply = conn.getresponse()
                assert reply.getheader("Access-Control-Allow-Origin") is None
                assert reply.getheader("Cache-Control") == "no-store"
                return reply.status, json.loads(reply.read())
            finally:
                conn.close()

        try:
            yield call
        finally:
            server.shutdown()
            thread.join()
    assert repo.git("status", "--porcelain") == before
    assert (repo.path / "dirty.txt").read_text() == "uncommitted"


def test_private_routes_and_bad_requests(request_local):
    call = request_local
    for path in ["/api/learn", "/api/pull-requests", "/api/reviews", "/.git/config"]:
        assert call(path)[0] == 404
    assert call("/api/graph", Origin="https://other.invalid")[0] == 403
    assert call("/api/graph", Host="other.invalid")[0] == 403
    assert call("/api/recall")[0] == 400
    assert call("/api/recall?entity=absent")[1]["known"] is False
    assert call("/api/review", "{}")[0] == 422
    assert call("/api/review", "{")[0] == 400
    assert call("/api/review", "x" * 20000)[0] == 413
    assert call("/api/review", "{}", **{"Content-Type": "text/plain"})[0] == 415
    assert call("/api/review", "{}", **{"If-Match": "old"})[0] == 412


def test_previews_are_disposable(request_local):
    call = request_local
    draft = dict(entity="payments-api", agent="dev", source="guide.md", value="mysql")
    for predicate, blocked in [("database", True), ("queue", False), ("queue", False)]:
        body = json.dumps({"draft": dict(draft, predicate=predicate)})
        status, review = call("/api/review", body)
        assert status == 200 and review["blocked"] is blocked
    assert call("/api/search?q=mysql")[1]["hits"] == []


def test_patch_requires_displayed_revision(request_local):
    revision = request_local("/api/health")[1]["revision"]
    assert request_local("/api/patch", "{}")[0] == 428
    code, error = request_local("/api/patch", "{}", **{"If-Match": "old"})
    assert code == 412 and "reload" in error["error"] and "patch" not in error
    body = json.dumps({"merged": [{}], "draft": {}})
    assert request_local("/api/patch", body, **{"If-Match": revision})[0] == 422


def test_patch_skips_unrelated_line_ending_changes(repo):
    from mempr.serve import _patch

    note = repo.vault / "Fact/checkout-web--runtime--node-22.md"
    note.write_bytes(note.read_bytes().replace(b"\n", b"\r\n").rstrip(b"\r\n"))
    repo.commit("keep CRLF without a final newline")
    draft = dict(entity="payments-api", predicate="queue", value="redis", agent="dev")
    with snapshot(repo.path, "memory") as state:
        patch = _patch(state, {"draft": draft})["patch"]
    assert "payments-api--queue--redis.md" in patch
    assert note.name not in patch


@pytest.mark.parametrize("blocked", [False, True], ids=["supersession", "contradiction"])
def test_patch_matches_check_in_another_clone(
    request_local, repo, tmp_path, monkeypatch, capsys, blocked
):
    outbound = []
    connect = socket.socket.connect

    def local_only(sock, address):
        if address[0] != "127.0.0.1":
            outbound.append(address)
            raise AssertionError("non-local connection")
        return connect(sock, address)

    monkeypatch.setattr(socket.socket, "connect", local_only)
    revision = repo.git("rev-parse", "HEAD")
    draft = dict(
        entity="payments-api",
        predicate="database",
        value="mysql",
        agent="dev",
        source="docs/payments-api.md",
    )
    if not blocked:
        draft["supersedes"] = ["payments-api--database--postgres-15"]
        draft["retract"] = ["payments-api--migration-tool--pg-migrate"]
    body = json.dumps({"draft": draft})
    headers = {"If-Match": revision}
    status, preview = request_local("/api/review", body, **headers)
    assert status == 200 and preview["blocked"] is blocked
    status, data = request_local("/api/patch", body, **headers)
    assert status == 200 and not outbound
    assert data["revision"] == revision and data["blocked"] is blocked
    assert ("BLOCKED" if blocked else "PASSED") in data["patch"].splitlines()[0]

    clone = tmp_path / "review"
    repo.git("clone", "-q", "--no-local", ".", str(clone))
    patch = data["patch"].encode()

    def git(*args, **kwargs):
        return subprocess.run(["git", *args], cwd=clone, check=True, capture_output=True, **kwargs)

    git("switch", "-c", "proposal", revision)
    git("apply", "--check", "--index", "-", input=patch)
    git("apply", "--index", "-", input=patch)
    paths = git("diff", "--cached", "--name-only").stdout.decode().splitlines()
    assert paths and all(p.startswith("memory/") and p.endswith(".md") for p in paths)
    assert not {"memory/index.md", "memory/log.md"}.intersection(paths)
    git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-m", "proposal")
    assert main(["--repo", str(clone), "check", "--base", revision, "--summary"]) == int(blocked)
    verdict = json.loads(capsys.readouterr().out)
    assert verdict["blocked"] is blocked
    assert verdict["problems"] == preview["problems"] == data["problems"]
