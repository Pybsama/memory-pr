"""Optional review audit log in Neon Postgres, for the hosted backend only.

Off unless `NEON_DATABASE_URL` (or `DATABASE_URL`) is set. With neither set, nothing here
opens a connection and every endpoint answers exactly as before. With one set, each hosted
review is recorded as one row in `review_logs` through Neon's HTTP SQL endpoint
(`https://<database host>/sql`), using only the standard library, so no database driver
is added to the install. Logging is best effort: any database error, timeout or bad URL is
swallowed, and the review response is unchanged.

A row holds the endpoint, the verdict, counts and rule ids. It never holds the draft, the
request body, an IP address or the connection string.
"""

from __future__ import annotations

import json
import os
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlsplit

ENV_VARS = ("NEON_DATABASE_URL", "DATABASE_URL")
TIMEOUT = 3.0  # seconds per HTTP call to Neon
DEFAULT_LIMIT = 20
MAX_LIMIT = 100

CREATE_TABLE = """CREATE TABLE IF NOT EXISTS review_logs (
  id BIGSERIAL PRIMARY KEY,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  endpoint TEXT NOT NULL,
  event_type TEXT NOT NULL,
  verdict TEXT NOT NULL CHECK (verdict IN ('passed', 'blocked')),
  blocked BOOLEAN NOT NULL,
  blocked_count INTEGER NOT NULL DEFAULT 0,
  warning_count INTEGER NOT NULL DEFAULT 0,
  rules TEXT[] NOT NULL DEFAULT '{}',
  metadata JSONB NOT NULL DEFAULT '{}'::jsonb
)"""

INSERT = """INSERT INTO review_logs
  (endpoint, event_type, verdict, blocked, blocked_count, warning_count, rules, metadata)
VALUES ($1, $2, $3, $4, $5, $6, ARRAY(SELECT jsonb_array_elements_text($7::jsonb)), $8::jsonb)"""

SELECT_RECENT = """SELECT id, created_at, endpoint, event_type, verdict, blocked,
  blocked_count, warning_count, rules, metadata
FROM review_logs ORDER BY created_at DESC, id DESC LIMIT $1"""

# transport(url, headers, body) -> decoded JSON response. Replaced in tests.
Transport = Callable[[str, dict[str, str], dict[str, Any]], Any]


def database_url(env: Mapping[str, str] | None = None) -> str | None:
    """The configured connection string, NEON_DATABASE_URL first, or None when stateless."""
    env = os.environ if env is None else env
    for name in ENV_VARS:
        value = (env.get(name) or "").strip()
        if value:
            return value
    return None


def configured(env: Mapping[str, str] | None = None) -> bool:
    return database_url(env) is not None


def endpoint_for(connection: str) -> str:
    """Neon's HTTP SQL endpoint for a Postgres connection string."""
    host = urlsplit(connection).hostname
    if not host or not connection.startswith(("postgres://", "postgresql://")):
        raise ValueError("the database URL must be a postgres:// connection string")
    return f"https://{host}/sql"


def _http(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
    request = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST"
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return json.loads(response.read().decode("utf-8"))


def query(
    connection: str,
    sql: str,
    params: list[Any] | None = None,
    transport: Transport | None = None,
) -> list[dict[str, Any]]:
    """Run one parameterized statement over HTTP and return its rows as dicts."""
    headers = {"Content-Type": "application/json", "Neon-Connection-String": connection}
    result = (transport or _http)(
        endpoint_for(connection), headers, {"query": sql, "params": params or []}
    )
    rows = result.get("rows", []) if isinstance(result, dict) else []
    return [row for row in rows if isinstance(row, dict)]


def ensure_table(connection: str, transport: Transport | None = None) -> None:
    query(connection, CREATE_TABLE, [], transport)


def _findings(review: Any, severity: str) -> int:
    items = review.get("findings") if isinstance(review, dict) else None
    if not isinstance(items, list):
        return 0
    return sum(1 for f in items if isinstance(f, dict) and f.get("severity") == severity)


def event(
    endpoint: str,
    event_type: str,
    result: Mapping[str, Any],
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The audit row for one review result: verdict, counts, rule ids and small metadata."""
    blocked = bool(result.get("blocked"))
    review = result.get("review")
    problems = result.get("problems")
    blocked_count = problems if isinstance(problems, int) else _findings(review, "block")
    rules = result.get("rules")
    return {
        "endpoint": endpoint,
        "event_type": event_type,
        "verdict": "blocked" if blocked else "passed",
        "blocked": blocked,
        "blocked_count": int(blocked_count or 0),
        "warning_count": _findings(review, "warn"),
        "rules": [str(rule) for rule in rules] if isinstance(rules, list) else [],
        "metadata": dict(metadata or {}),
    }


def record(
    entry: Mapping[str, Any],
    env: Mapping[str, str] | None = None,
    transport: Transport | None = None,
) -> bool:
    """Write one audit row. Returns True when written, False when off or on any failure."""
    connection = database_url(env)
    if connection is None:
        return False
    try:
        ensure_table(connection, transport)
        query(
            connection,
            INSERT,
            [
                entry["endpoint"],
                entry["event_type"],
                entry["verdict"],
                entry["blocked"],
                entry["blocked_count"],
                entry["warning_count"],
                json.dumps(entry["rules"]),
                json.dumps(entry["metadata"], ensure_ascii=False),
            ],
            transport,
        )
        return True
    except Exception:  # fail open: the log must never break a review
        return False


def log_review(
    endpoint: str,
    event_type: str,
    result: Mapping[str, Any],
    metadata: Mapping[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
) -> bool:
    """Record a hosted review when Neon is configured. Never raises."""
    try:
        if not configured(env):
            return False
        return record(event(endpoint, event_type, result, metadata), env)
    except Exception:
        return False


def _limit(value: Any) -> int:
    try:
        limit = int(value)
    except (TypeError, ValueError):
        return DEFAULT_LIMIT
    return max(1, min(limit, MAX_LIMIT))


def _rules(value: Any) -> list[str]:
    """A TEXT[] column: a JSON list, or a Postgres array literal such as {a,b}."""
    if isinstance(value, list):
        return [str(v) for v in value]
    if isinstance(value, str) and value.startswith("{") and value.endswith("}"):
        inner = value[1:-1]
        return [part.strip('"') for part in inner.split(",")] if inner else []
    return []


def recent(
    limit: Any = DEFAULT_LIMIT,
    env: Mapping[str, str] | None = None,
    transport: Transport | None = None,
) -> dict[str, Any]:
    """Recent logged reviews, newest first. Stateless deployments answer configured: false."""
    connection = database_url(env)
    if connection is None:
        return {"configured": False, "reviews": []}
    try:
        ensure_table(connection, transport)
        rows = query(connection, SELECT_RECENT, [_limit(limit)], transport)
    except Exception:
        return {"configured": True, "reviews": [], "error": "the review log could not be read"}
    reviews = []
    for row in rows:
        meta = row.get("metadata")
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except ValueError:
                meta = {}
        reviews.append(
            {
                "id": row.get("id"),
                "created_at": row.get("created_at"),
                "endpoint": row.get("endpoint"),
                "event_type": row.get("event_type"),
                "verdict": row.get("verdict"),
                "blocked": row.get("blocked"),
                "blocked_count": row.get("blocked_count"),
                "warning_count": row.get("warning_count"),
                "rules": _rules(row.get("rules")),
                "metadata": meta if isinstance(meta, dict) else {},
            }
        )
    return {"configured": True, "reviews": reviews}
