"""Tests for Markdown report rendering of property values."""

from __future__ import annotations

import json
import unittest

from mempr.check import Review
from mempr.report import MARKER, _bullets, fact, render


class ReportFormattingTests(unittest.TestCase):
    def test_ordinary_and_empty_values(self) -> None:
        self.assertEqual(
            fact(("prop", "svc", "owner", json.dumps("team-a"))), "`svc`.owner = `team-a`"
        )
        self.assertEqual(fact(("prop", "svc", "note", json.dumps(""))), "`svc`.note = ``")
        self.assertEqual(fact(("prop", "svc", "replicas", json.dumps(3))), "`svc`.replicas = `3`")

    def test_backticks_and_edge_padding(self) -> None:
        self.assertEqual(
            fact(("prop", "svc", "expr", json.dumps("`lead"))),
            "`svc`.expr = `` `lead ``",
        )
        self.assertEqual(
            fact(("prop", "svc", "expr", json.dumps("trail`"))),
            "`svc`.expr = `` trail` ``",
        )
        self.assertEqual(
            fact(("prop", "svc", "expr", json.dumps("a``b"))),
            "`svc`.expr = ```a``b```",
        )

    def test_multiline_unicode_and_long_values_stay_single_bullet(self) -> None:
        raw = "line1 🌍\n- fake bullet\r\nline3 café"
        triple = ("prop", "svc", "desc", json.dumps(raw))
        bullets = _bullets([triple], "added")
        self.assertEqual(len(bullets), 1)
        self.assertNotIn("\n", bullets[0])
        self.assertIn("line1 🌍\\n- fake bullet\\nline3 café", bullets[0])

        long_val = "x" * 120
        long_triple = ("prop", "svc", "summary", json.dumps(long_val))
        rendered_long = fact(long_triple)
        self.assertIn("x" * 77 + "...", rendered_long)

        review = Review(
            base="abcdef1234567",
            head="1234567abcdef",
            merge_base="0000000abcdef",
            added=[long_triple],
        )
        md = render(review)
        self.assertTrue(md.startswith(MARKER))
        self.assertEqual(json.loads(review.to_dict()["added"][0][3]), long_val)


if __name__ == "__main__":
    unittest.main()
