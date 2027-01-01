"""The optional Neon Postgres review audit log: off by default, best effort when configured."""

from __future__ import annotations

import importlib.util
import json
import threading
import urllib.error
import urllib.request
from http.server import HTTPServer
from pathlib import Path

import pytest

from mempr import review_log

ROOT = Path(__file__).resolve().parent.parent
NEON = "postgresql://user:secret@ep-example-123.ap-southeast-1.aws.neon.tech/neondb?sslmode=require"
MYSQL = {
    "agent": "visitor",
    "entity": "payments-api",
    "predicate": "database",
    "value": "mysql-8",
    "source": "docs/design.md",
}
OWNER = {
    "agent": "visitor",
    "entity": "checkout-web",
    "predicate": "owner",
    "value": "team-storefront",
    "source": "docs/design.md",
}


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"api_{name}_log", ROOT / "api" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeNeon:
    """Stands in for Neon's HTTP SQL endpoint and remembers every statement."""

    def __init__(self, rows=None, fail: Exception | None = None):
        self.calls: list[tuple[str, dict, dict]] = []
        self.rows = rows or []
        self.fail = fail

    def __call__(self, url, headers, body):
        self.calls.append((url, headers, body))
        if self.fail:
            raise self.fail
        if body["query"].lstrip().upper().startswith("SELECT"):
            return {"rows": self.rows}
        return {"rows": []}

    @property
    def queries(self):
        return [body["query"] for _, _, body in self.calls]


@pytest.fixture
def neon(monkeypatch):
    fake = FakeNeon()
    monkeypatch.setattr(review_log, "_http", fake)
    return fake


def serve(name: str):
    httpd = HTTPServer(("127.0.0.1", 0), load(name).handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


@pytest.fixture(scope="module")
def review_server():
    httpd = serve("review")
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


@pytest.fixture(scope="module")
def reviews_server():
    httpd = serve("reviews")
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


def call(url: str, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        url,
        data=data,
        method="POST" if body is not None else "GET",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request) as response:
            return response.status, json.loads(response.read().decode())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode())


# --- configuration -------------------------------------------------------------------


def test_no_database_url_means_stateless():
    assert review_log.database_url({}) is None
    assert review_log.database_url({"NEON_DATABASE_URL": "  "}) is None
    assert not review_log.configured({})


def test_neon_url_wins_over_database_url():
    env = {"NEON_DATABASE_URL": NEON, "DATABASE_URL": "postgresql://other/db"}
    assert review_log.database_url(env) == NEON
    assert review_log.database_url({"DATABASE_URL": NEON}) == NEON


def test_http_endpoint_is_the_neon_sql_host():
    assert (
        review_log.endpoint_for(NEON) == "https://ep-example-123.ap-southeast-1.aws.neon.tech/sql"
    )
    with pytest.raises(ValueError):
        review_log.endpoint_for("mysql://host/db")


# --- default: stateless ----------------------------------------------------------------


def test_stateless_review_makes_no_database_call(review_server, neon):
    status, body = call(review_server, {"draft": MYSQL})
    assert status == 200
    assert body["blocked"] is True
    assert "contradiction" in body["rules"]
    assert neon.calls == []


def test_stateless_reviews_endpoint_says_not_configured(reviews_server, neon):
    status, body = call(reviews_server)
    assert status == 200
    assert body == {"configured": False, "reviews": []}
    assert neon.calls == []


def test_record_is_a_no_op_without_a_database(neon):
    entry = review_log.event("/api/review", "review", {"blocked": False})
    assert review_log.record(entry, env={}) is False
    assert neon.calls == []


# --- configured: writes ------------------------------------------------------------------


def test_configured_review_writes_one_audit_row(review_server, neon, monkeypatch):
    monkeypatch.setenv("NEON_DATABASE_URL", NEON)
    status, body = call(review_server, {"draft": MYSQL})
    assert status == 200 and body["blocked"] is True
    assert len(neon.calls) == 2  # create table if missing, then insert
    url, headers, _ = neon.calls[0]
    assert url == "https://ep-example-123.ap-southeast-1.aws.neon.tech/sql"
    assert headers["Neon-Connection-String"] == NEON
    assert neon.queries[0].startswith("CREATE TABLE IF NOT EXISTS review_logs")
    insert = neon.calls[1][2]
    assert insert["query"].startswith("INSERT INTO review_logs")
    endpoint, event_type, verdict, blocked, blocked_count, warnings, rules, metadata = insert[
        "params"
    ]
    assert (endpoint, event_type, verdict, blocked) == ("/api/review", "review", "blocked", True)
    assert blocked_count == body["problems"] >= 1
    assert isinstance(warnings, int)
    assert "contradiction" in json.loads(rules)
    assert json.loads(metadata) == {"merged_drafts": 0}
    # Only the verdict is stored, never the draft itself or the password anywhere but the header.
    assert "mysql-8" not in json.dumps(insert)


def test_configured_passing_review_is_logged_as_passed(review_server, neon, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", NEON)
    status, body = call(review_server, {"draft": OWNER})
    assert status == 200
    insert = neon.calls[-1][2]
    assert insert["params"][2] == ("blocked" if body["blocked"] else "passed")


def test_rejected_drafts_are_not_logged(review_server, neon, monkeypatch):
    monkeypatch.setenv("NEON_DATABASE_URL", NEON)
    status, _ = call(review_server, {"nope": 1})
    assert status == 422
    assert neon.calls == []


# --- configured: failures never break a review ---------------------------------------------


@pytest.mark.parametrize(
    "failure",
    [urllib.error.URLError("down"), TimeoutError("slow"), ValueError("bad json"), OSError("reset")],
)
def test_database_errors_do_not_change_the_review(review_server, monkeypatch, failure):
    _, before = call(review_server, {"draft": MYSQL})
    monkeypatch.setenv("NEON_DATABASE_URL", NEON)
    monkeypatch.setattr(review_log, "_http", FakeNeon(fail=failure))
    status, after = call(review_server, {"draft": MYSQL})
    assert status == 200
    before.pop("elapsed_ms", None)
    after.pop("elapsed_ms", None)
    assert after == before


def test_bad_database_url_does_not_change_the_review(review_server, neon, monkeypatch):
    monkeypatch.setenv("NEON_DATABASE_URL", "not-a-url")
    status, body = call(review_server, {"draft": MYSQL})
    assert status == 200 and body["blocked"] is True
    assert neon.calls == []


def test_log_review_never_raises(monkeypatch):
    monkeypatch.setenv("NEON_DATABASE_URL", NEON)
    monkeypatch.setattr(review_log, "record", lambda *a, **k: 1 / 0)
    assert review_log.log_review("/api/review", "review", {"blocked": True}) is False


# --- configured: reads ---------------------------------------------------------------------


def test_recent_reviews_are_returned_newest_first(reviews_server, monkeypatch):
    monkeypatch.setenv("NEON_DATABASE_URL", NEON)
    rows = [
        {
            "id": 2,
            "created_at": "2026-12-18 03:00:00+00",
            "endpoint": "/api/review",
            "event_type": "review",
            "verdict": "blocked",
            "blocked": True,
            "blocked_count": 1,
            "warning_count": 0,
            "rules": "{contradiction}",
            "metadata": '{"merged_drafts": 0}',
        }
    ]
    fake = FakeNeon(rows=rows)
    monkeypatch.setattr(review_log, "_http", fake)
    status, body = call(reviews_server + "?limit=5")
    assert status == 200 and body["configured"] is True
    assert body["reviews"][0]["rules"] == ["contradiction"]
    assert body["reviews"][0]["metadata"] == {"merged_drafts": 0}
    assert body["reviews"][0]["verdict"] == "blocked"
    select = fake.calls[-1][2]
    assert "ORDER BY created_at DESC" in select["query"]
    assert select["params"] == [5]


@pytest.mark.parametrize(
    ("given", "expected"),
    [(None, 20), ("abc", 20), ("0", 1), ("-3", 1), ("500", 100), ("7", 7)],
)
def test_limit_is_bounded(given, expected, neon):
    review_log.recent(given, env={"NEON_DATABASE_URL": NEON})
    assert neon.calls[-1][2]["params"] == [expected]


def test_read_errors_are_reported_without_details(reviews_server, monkeypatch):
    monkeypatch.setenv("NEON_DATABASE_URL", NEON)
    monkeypatch.setattr(review_log, "_http", FakeNeon(fail=OSError("secret host down")))
    status, body = call(reviews_server)
    assert status == 200
    assert body == {
        "configured": True,
        "reviews": [],
        "error": "the review log could not be read",
    }


# --- event shaping -------------------------------------------------------------------------


def test_event_counts_warnings_from_findings():
    result = {
        "blocked": False,
        "problems": 0,
        "rules": [],
        "review": {"findings": [{"severity": "warn"}, {"severity": "warn"}, {"severity": "block"}]},
    }
    entry = review_log.event("/api/learn", "scan", result, {"repo": "o/r"})
    assert entry["verdict"] == "passed"
    assert entry["blocked_count"] == 0
    assert entry["warning_count"] == 2
    assert entry["metadata"] == {"repo": "o/r"}


def test_schema_file_matches_the_auto_created_table():
    schema = (ROOT / "sql" / "review_logs.sql").read_text()
    for line in review_log.CREATE_TABLE.splitlines():
        if line.strip():
            assert line.strip() in schema


def test_local_history_does_not_forward_unknown_metadata(monkeypatch):
    from datetime import datetime, timezone

    def read(*args):
        return [
            {"created_at": datetime.now(timezone.utc), "metadata": metadata}
            for metadata in [
                {"merged_drafts": 2, "draft": "private"},
                {"merged_drafts": "private"},
                None,
            ]
        ]

    monkeypatch.setattr(review_log, "_postgres", read)
    rows = review_log.recent_local("postgresql://local/only")["reviews"]
    assert [row["metadata"] for row in rows] == [{"merged_drafts": 2}, {}, {}]
