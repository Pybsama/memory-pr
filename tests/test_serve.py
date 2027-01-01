"""Offline tests for the local snapshot, API boundaries and review behavior."""

import http.client
import json
import signal
import socket
import subprocess
import sys
import threading
import time

import pytest

from mempr import gitutil, review_log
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


def test_reload_retains_reader_and_rejects_extra_snapshot(repo):
    from mempr.serve import SnapshotManager

    manager = SnapshotManager(snapshot(repo.path, "memory"))
    try:
        first = repo.git("rev-parse", "HEAD")
        with manager.read() as held:
            assert held.revision == first
            repo.add("cache", "engine", "redis")
            repo.commit("new memory")
            second = repo.git("rev-parse", "HEAD")
            assert manager.reload(snapshot(repo.path, "memory"))
            with manager.read() as current:
                assert current.revision == second
                assert current.directory != held.directory
                assert held.directory.exists()
                assert manager.readiness()["ok"]
                repo.add("cache2", "engine", "sqlite")
                repo.commit("next memory")
                assert not manager.reload(snapshot(repo.path, "memory"))
                assert manager.readiness()["last_reload"] == "busy"
            assert held.directory.exists()
        assert not held.directory.exists()
        assert manager.reload(snapshot(repo.path, "memory"))
        assert not current.directory.exists()
        with manager.read() as active:
            directory = active.directory
            assert active.revision == repo.git("rev-parse", "HEAD")
        assert manager.reload(snapshot(repo.path, "memory"))
        assert manager.readiness()["last_reload"] == "unchanged"
        assert directory.exists()
    finally:
        manager.close()
    assert not directory.exists()


def test_reload_http_health_readiness_and_recovery(repo):
    from mempr.serve import SnapshotManager

    manager = SnapshotManager(snapshot(repo.path, "memory"))
    with make_server(manager, "127.0.0.1", 0) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def call(path):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=15)
            try:
                conn.request("GET", path)
                response = conn.getresponse()
                return response.status, json.loads(response.read())
            finally:
                conn.close()

        try:
            first = repo.git("rev-parse", "HEAD")
            assert call("/api/ready")[1]["revision"] == first
            (repo.path / "memory-rules.yaml").write_text("not a list")
            repo.commit("invalid rules")
            assert not manager.reload(snapshot(repo.path, "memory"))
            status, readiness = call("/api/ready")
            assert status == 503
            assert readiness == {
                "ok": False,
                "revision": first,
                "last_reload": "failed",
                "serving_previous": True,
            }
            assert call("/api/health")[0] == 200
            assert call("/api/graph")[1]["revision"] == first
            (repo.path / "memory-rules.yaml").unlink()
            repo.add("cache", "engine", "redis")
            repo.commit("recover")
            second = repo.git("rev-parse", "HEAD")
            assert manager.reload(snapshot(repo.path, "memory"))
            assert call("/api/ready")[0] == 200
            assert call("/api/health")[1]["revision"] == second
            assert call("/api/graph")[1]["revision"] == second
            assert call("/api/search?q=redis")[1]["revision"] == second
        finally:
            server.shutdown()
            thread.join()
    manager.close()


def test_reload_does_not_change_in_flight_http_request(repo, monkeypatch):
    from mempr import serve

    reached_body = threading.Event()
    release_body = threading.Event()
    original_read = serve.read_json

    def pause_read(*args):
        reached_body.set()
        if not release_body.wait(15):
            raise AssertionError("request was not released")
        return original_read(*args)

    monkeypatch.setattr(serve, "read_json", pause_read)
    manager = serve.SnapshotManager(serve.snapshot(repo.path, "memory"))
    with make_server(manager, "127.0.0.1", 0) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        first = repo.git("rev-parse", "HEAD")
        with manager.read() as old:
            old_path = old.directory
        response = []

        def request(path, body=None, **headers):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=20)
            try:
                conn.request("GET" if body is None else "POST", path, body, headers)
                reply = conn.getresponse()
                return reply.status, json.loads(reply.read())
            finally:
                conn.close()

        body = json.dumps(
            {"draft": dict(entity="payments-api", predicate="queue", value="redis", agent="dev")}
        )
        headers = {"Content-Type": "application/json", "If-Match": first}
        client = threading.Thread(
            target=lambda: response.append(request("/api/review", body, **headers)),
            daemon=True,
        )
        client.start()
        try:
            assert reached_body.wait(15)
            repo.add("cache", "engine", "sqlite")
            repo.commit("new memory")
            second = repo.git("rev-parse", "HEAD")
            assert manager.reload(serve.snapshot(repo.path, "memory"))
            assert old_path.exists()
            assert request("/api/graph")[1]["revision"] == second
            assert request("/api/patch", body, **headers)[0] == 412
        finally:
            release_body.set()
            client.join(20)
            server.shutdown()
            worker.join()
    try:
        assert response and response[0][0] == 200
        assert response[0][1]["revision"] == first
        assert not old_path.exists()
    finally:
        manager.close()


@pytest.mark.skipif(not hasattr(signal, "SIGHUP"), reason="Unix signal support required")
def test_serve_cli_reloads_on_sighup(repo, tmp_path):
    first = repo.git("rev-parse", "HEAD")
    with (tmp_path / "server.log").open("w+") as log:
        proc = subprocess.Popen(
            [sys.executable, "-m", "mempr.cli", "--repo", str(repo.path), "serve", "--port", "0"],
            stdout=log,
            stderr=log,
        )
        try:
            deadline = time.monotonic() + 30
            port = None
            while time.monotonic() < deadline:
                log.seek(0)
                for line in log.read().splitlines():
                    if line.startswith("Serving "):
                        port = int(line.rsplit(":", 1)[-1])
                        break
                if port is not None:
                    break
                assert proc.poll() is None
                time.sleep(0.1)
            assert port is not None

            def ready():
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                try:
                    conn.request("GET", "/api/ready")
                    reply = conn.getresponse()
                    return reply.status, json.loads(reply.read())
                finally:
                    conn.close()

            assert ready()[1]["revision"] == first
            repo.add("cache", "engine", "redis")
            repo.commit("new local revision")
            second = repo.git("rev-parse", "HEAD")
            proc.send_signal(signal.SIGHUP)
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                status, data = ready()
                if data["revision"] == second:
                    break
                time.sleep(0.1)
            assert status == 200
            assert data["revision"] == second
            assert data["last_reload"] == "reloaded"
        finally:
            proc.terminate()
            proc.wait(timeout=20)


@pytest.fixture
def hosted_settings(monkeypatch):
    monkeypatch.setenv("NEON_DATABASE_URL", "postgresql://hosted/unused")
    monkeypatch.setenv("DATABASE_URL", "postgresql://hosted/unused")


@pytest.fixture
def local_history(hosted_settings, monkeypatch):
    monkeypatch.setenv("MEMPR_REVIEW_POSTGRES_URL", "postgresql://local/only")


@pytest.mark.usefixtures("hosted_settings")
def test_local_review_ignores_hosted_settings(request_local):
    draft = dict(
        entity="payments-api", predicate="queue", agent="dev", source="guide.md", value="a"
    )
    assert request_local("/api/review", json.dumps({"draft": draft}))[0] == 200
    assert request_local("/api/reviews")[0] == 404


@pytest.mark.usefixtures("local_history")
def test_local_review_with_unavailable_history(request_local, monkeypatch):
    monkeypatch.setitem(sys.modules, "psycopg", None)
    draft = dict(
        entity="payments-api", predicate="database", agent="dev", source="a", value="mysql"
    )
    status, result = request_local("/api/review", json.dumps({"draft": draft}))
    assert status == 200 and result["blocked"]
    assert request_local("/api/reviews", Origin="https://other.invalid")[0] == 403
    assert request_local("/api/reviews") == (
        200,
        {"configured": True, "reviews": [], "error": "the review log could not be read"},
    )


@pytest.mark.usefixtures("local_history")
def test_local_history_records_only_completed_reviews(request_local, monkeypatch):
    calls = []

    def query(url, sql, params):
        calls.append((url, sql, params))
        return []

    monkeypatch.setattr(review_log, "_postgres", query)
    assert request_local("/api/review", "{}")[0] == 422
    assert calls == []
    draft = dict(
        entity="payments-api", predicate="database", agent="dev", source="a", value="mysql"
    )
    status, result = request_local("/api/review", json.dumps({"draft": draft}))
    assert status == 200 and result["blocked"]
    assert request_local("/api/reviews?limit=999") == (200, {"configured": True, "reviews": []})
    write, read = calls
    assert write[:2] == ("postgresql://local/only", review_log.INSERT)
    assert write[2][:6] == ["/api/review", "review", "blocked", True, result["problems"], 0]
    assert json.loads(write[2][6]) == result["rules"]
    assert json.loads(write[2][7]) == {"merged_drafts": 0}
    assert read == ("postgresql://local/only", review_log.SELECT_RECENT, [100])


@pytest.mark.usefixtures("local_history")
def test_stalled_database_does_not_hold_the_verdict(request_local, monkeypatch):
    waiting = threading.Event()
    finished = threading.Event()
    release = threading.Event()

    def stalled(*args):
        waiting.set()
        release.wait(timeout=4)
        finished.set()
        raise TimeoutError

    monkeypatch.setattr(review_log, "_postgres", stalled)
    monkeypatch.setattr(review_log, "TIMEOUT", 0.1)
    draft = dict(
        entity="payments-api", predicate="database", agent="dev", source="a", value="mysql"
    )
    try:
        status, result = request_local("/api/review", json.dumps({"draft": draft}))
        assert status == 200 and result["blocked"]
        assert waiting.is_set() and not finished.is_set()
    finally:
        release.set()
