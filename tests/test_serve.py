"""Offline tests for the local snapshot, API boundaries and review behavior."""

import http.client
import json
import threading

import pytest

from mempr import gitutil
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
