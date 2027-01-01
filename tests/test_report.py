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

    def test_conflict_paths_stay_on_one_line_in_markdown_only(self) -> None:
        path = "memory/team`s\nnotes.md"
        review = Review(base="a", head="b", merge_base="c", git_conflicts=[path])
        self.assertIn("- ``memory/team`s\\nnotes.md``", render(review).splitlines())
        self.assertEqual(review.to_dict()["git_conflicts"], [path])

    def test_conflict_paths_keep_backslashes_and_line_endings_distinct(self) -> None:
        paths = ["memory/a\nb.txt", "memory/a\r\nb.txt", r"memory/a\nb.txt"]
        review = Review(base="a", head="b", merge_base="c", git_conflicts=paths)
        lines = render(review).splitlines()
        for name in (r"a\nb.txt", r"a\r\nb.txt", r"a\\nb.txt"):
            self.assertIn(f"- `memory/{name}`", lines)
        self.assertEqual(review.to_dict()["git_conflicts"], paths)

    def test_conflict_paths_preserve_whitespace_around_backticks(self) -> None:
        paths = ["a`", " a` ", "a b", "a  b", "a\tb", r"a\tb", r"a\x20b"]
        review = Review(base="a", head="b", merge_base="c", git_conflicts=paths)
        lines = render(review).splitlines()
        for label in (
            r"`` a` ``",
            r"``\x20a`\x20``",
            r"`a b`",
            r"`a \x20b`",
            r"`a\tb`",
            r"`a\\tb`",
            r"`a\\x20b`",
        ):
            self.assertIn(f"- {label}", lines)
        self.assertEqual(review.to_dict()["git_conflicts"], paths)

    def test_conflict_paths_escape_control_characters_only_in_markdown(self) -> None:
        path = "memory/库存 👩‍💻\v\f\x1c\x7f\x85\u2028\u2029.txt"
        review = Review(base="a", head="b", merge_base="c", git_conflicts=[path])
        self.assertIn(
            r"- `memory/库存 👩‍💻\x0b\x0c\x1c\x7f\x85\u2028\u2029.txt`",
            render(review).splitlines(),
        )
        self.assertEqual(review.to_dict()["git_conflicts"], [path])

    def test_conflict_paths_fit_gfm_code_span_delimiters(self) -> None:
        paths = ["memory/" + "`" * 80, "memory/" + r"\x60" * 80]
        review = Review(base="a", head="b", merge_base="c", git_conflicts=paths)
        lines = render(review).splitlines()
        for run in (r"\x60" * 80, r"\\x60" * 80):
            self.assertIn(f"- `memory/{run}`", lines)
        self.assertEqual(review.to_dict()["git_conflicts"], paths)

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
