"""GET /api/reviews?limit=20: recent hosted review verdicts from the optional Neon log.

Without NEON_DATABASE_URL or DATABASE_URL the backend stays stateless and this answers
{"configured": false, "reviews": []}. With one set it returns the newest rows of review_logs.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from mempr import review_log  # noqa: E402
from mempr.web import Endpoint  # noqa: E402


class handler(Endpoint):  # noqa: N801 - the name Vercel's Python runtime looks for
    def get(self, query):
        return review_log.recent(query.get("limit", review_log.DEFAULT_LIMIT))
