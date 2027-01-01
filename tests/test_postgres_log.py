"""Opt in with MEMPR_TEST_POSTGRES=1 on a Unix host with PostgreSQL tools installed."""

import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote

import pytest

from mempr import review_log

SCHEMA = Path(__file__).resolve().parents[1] / "sql" / "review_logs.sql"


@pytest.mark.skipif(os.environ.get("MEMPR_TEST_POSTGRES") != "1", reason="opt-in PostgreSQL test")
def test_postgres_history(monkeypatch):
    # Never use a developer's database, service file, host address or credentials.
    for name in list(os.environ):
        if name.startswith("PG"):
            monkeypatch.delenv(name)
    import psycopg

    # Use a short private Unix socket path even on hosts with a long TMPDIR.
    with TemporaryDirectory(dir="/tmp") as directory:
        root = Path(directory)
        data = root / "data"
        url = f"postgresql://audit@/postgres?host={quote(directory, safe='')}"
        subprocess.run(
            ["initdb", "-D", data, "-U", "audit", "-A", "trust", "-E", "UTF8", "--no-locale"],
            check=True,
        )
        ctl = ["pg_ctl", "-D", data, "-w"]
        start = ["-l", root / "postgres.log", "-o", f"-h '' -k {directory}"]
        subprocess.run([*ctl, "start", *start], check=True)
        try:
            assert "error" in review_log.recent_local(url)
            with psycopg.connect(url) as db:
                db.execute(SCHEMA.read_text())
            warned = {
                "blocked": False,
                "review": {"findings": [{"severity": "warn", "message": "private note"}] * 2},
            }
            blocked = {
                "blocked": True,
                "problems": 2,
                "rules": ["a,b", "operator's rule"],
                "draft": "private draft",
                "metadata": {"unapproved": True},
            }
            review_log.record_local(url, warned, 0)
            review_log.record_local(url, blocked, 1)
            with psycopg.connect(url) as db:
                # Exercise the id tie-breaker on equal timestamps.
                db.execute("UPDATE review_logs SET created_at = now()")
            subprocess.run([*ctl, "restart", *start], check=True)
            latest, previous = review_log.recent_local(url)["reviews"]
            assert review_log.recent_local(url, 1)["reviews"] == [latest]
            assert latest["verdict"] == "blocked" and latest["blocked_count"] == 2
            assert latest["rules"] == blocked["rules"]
            assert latest["metadata"] == {"merged_drafts": 1}
            assert previous["verdict"] == "passed" and previous["warning_count"] == 2
            serialized = json.dumps([latest, previous])
            assert "private" not in serialized and "unapproved" not in serialized
        finally:
            subprocess.run([*ctl, "stop", "-m", "fast"], check=True)

        review_log.record_local(url, warned, 0)
        assert "error" in review_log.recent_local(url)
