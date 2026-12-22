"""Validate detailed `mempr check --json` reports against the published JSON Schema."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, ValidationError

from mempr.cli import main

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT / "schemas" / "check-report-v1.schema.json"
DB = "payments-api--database--postgres-15"


def load_schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text("utf-8"))


def validator() -> Draft202012Validator:
    return Draft202012Validator(load_schema())


def run_check_json(
    repo,
    tmp_path: Path,
    head: str,
    *,
    base: str = "main",
    expected_code: int,
    name: str = "report.json",
) -> dict[str, Any]:
    out = tmp_path / name
    code = main(
        [
            "--repo",
            str(repo.path),
            "check",
            "--base",
            base,
            "--head",
            head,
            "--json",
            str(out),
        ]
    )
    assert code == expected_code
    return json.loads(out.read_text("utf-8"))


def make_blocking_report(repo, tmp_path: Path) -> dict[str, Any]:
    repo.branch("agent/bad")
    repo.add("payments-api", "database", "mysql-8", agent="builder")
    repo.commit("learn conflicting database")
    return run_check_json(repo, tmp_path, "agent/bad", expected_code=1, name="blocking.json")


def test_schema_is_valid_draft_2020_12():
    schema = load_schema()
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    Draft202012Validator.check_schema(schema)


def test_passing_report_validates(repo, tmp_path):
    repo.branch("agent/ok")
    repo.add("ledger-worker", "queue", "kafka")
    repo.commit("learn queue")

    report = run_check_json(repo, tmp_path, "agent/ok", expected_code=0)

    assert report["blocked"] is False
    assert report["problems"] == 0
    assert report["findings"] == []
    assert {triple[0] for triple in report["added"]} == {"node", "prop", "rel"}
    validator().validate(report)


def test_warning_report_validates(repo, tmp_path):
    repo.branch("agent/warn")
    repo.edit(
        f"Fact/{DB}",
        'ASSERTED_BY:\n  - "[[Agent/scout]]"\n',
        "",
    )
    repo.commit("remove attribution")

    report = run_check_json(repo, tmp_path, "agent/warn", expected_code=0)

    assert report["blocked"] is False
    assert report["problems"] == 0
    assert report["removed"]
    assert [f["rule"] for f in report["findings"]] == ["unattributed-fact"]
    assert [f["severity"] for f in report["findings"]] == ["warn"]
    validator().validate(report)


def test_blocking_finding_and_custom_row_columns_validate(repo, tmp_path):
    (repo.path / "memory-rules.yaml").write_text(
        """\
- id: custom-extra-columns
  severity: warn
  title: Custom rule with arbitrary columns
  message: "Fact/{fact} has custom metadata for {entity}."
  cypher: |
    MATCH (f:Fact)-[:ABOUT]->(e:Entity)
    WHERE f.value = 'mysql-8'
    RETURN f.name AS fact, e.name AS entity, 2 AS priority, true AS flagged,
           null AS reviewer, ['db', 'migration'] AS tags
""",
        encoding="utf-8",
    )
    repo.commit("add custom rule")

    report = make_blocking_report(repo, tmp_path)

    assert report["blocked"] is True
    assert report["problems"] == 1
    by_rule = {f["rule"]: f for f in report["findings"]}
    assert by_rule["contradiction"]["severity"] == "block"
    custom_row = by_rule["custom-extra-columns"]["row"]
    assert custom_row["priority"] == 2
    assert custom_row["flagged"] is True
    assert custom_row["reviewer"] is None
    assert custom_row["tags"] == ["db", "migration"]
    validator().validate(report)


def test_merge_damage_report_validates(repo, tmp_path):
    note = f"Fact/{DB}"
    repo.branch("agent/a")
    repo.edit(note, "type: Fact\n", "type: Fact\nreviewed: by-agent-a\n")
    repo.commit("a reviews")
    repo.git("checkout", "-q", "main")
    repo.edit(note, "value: postgres-15\n", "value: postgres-15\nreviewed: by-human\n")
    repo.commit("human reviews")

    report = run_check_json(repo, tmp_path, "agent/a", expected_code=1)

    assert report["blocked"] is True
    assert not report["git_conflicts"]
    assert report["property_conflicts"]
    assert [issue["kind"] for issue in report["file_issues"]] == ["duplicate_key"]
    assert report["dropped"]
    validator().validate(report)


def test_git_conflict_report_validates(repo, tmp_path):
    note = f"Fact/{DB}"
    repo.branch("agent/conflict")
    repo.edit(note, "status: active", "status: retracted")
    repo.commit("retract on branch")
    repo.git("checkout", "-q", "main")
    repo.edit(note, "status: active", "status: verified")
    repo.commit("verify on main")

    report = run_check_json(repo, tmp_path, "agent/conflict", expected_code=1)

    assert report["blocked"] is True
    assert report["git_conflicts"] == [f"memory/{note}.md"]
    validator().validate(report)


def test_missing_verdict_and_required_top_level_fields_fail_validation(repo, tmp_path):
    report = make_blocking_report(repo, tmp_path)
    check = validator()

    required_keys = [
        "base",
        "head",
        "merge_base",
        "blocked",
        "problems",
        "added",
        "removed",
        "git_conflicts",
        "property_conflicts",
        "dropped",
        "file_issues",
        "findings",
    ]
    for key in required_keys:
        invalid = copy.deepcopy(report)
        del invalid[key]
        with pytest.raises(ValidationError, match=key):
            check.validate(invalid)

    for bad_blocked in ("true", 1, None):
        invalid = copy.deepcopy(report)
        invalid["blocked"] = bad_blocked
        with pytest.raises(ValidationError):
            check.validate(invalid)

    for bad_problems in (-1, 1.5, True, "1"):
        invalid = copy.deepcopy(report)
        invalid["problems"] = bad_problems
        with pytest.raises(ValidationError):
            check.validate(invalid)


def test_invalid_severity_triples_and_nested_objects_fail_validation(repo, tmp_path):
    report = make_blocking_report(repo, tmp_path)
    check = validator()

    for bad_severity in ("error", "warning", "info", "", 1, None):
        invalid = copy.deepcopy(report)
        invalid["findings"][0]["severity"] = bad_severity
        with pytest.raises(ValidationError):
            check.validate(invalid)

    for bad_triple in (
        ["node"],
        ["node", "Fact/a", "extra"],
        ["prop", "Fact/a", "value"],
        ["prop", "Fact/a", "value", '"x"', "extra"],
        ["rel", "Fact/a", "ABOUT", "Entity/e"],
        ["rel", "Fact/a", "ABOUT", "Entity/e", "{}", "extra"],
        ["edge", "Fact/a", "ABOUT", "Entity/e", "{}"],
        ["prop", "Fact/a", "value", 123],
    ):
        invalid = copy.deepcopy(report)
        invalid["added"] = [bad_triple]
        with pytest.raises(ValidationError):
            check.validate(invalid)

    invalid_issue_kind = copy.deepcopy(report)
    invalid_issue_kind["file_issues"] = [
        {"kind": "unknown_issue", "path": "Fact/example.md", "detail": "unexpected"}
    ]
    with pytest.raises(ValidationError):
        check.validate(invalid_issue_kind)

    for missing_finding_key in ("rule", "severity", "text", "cypher", "row"):
        invalid = copy.deepcopy(report)
        del invalid["findings"][0][missing_finding_key]
        with pytest.raises(ValidationError, match=missing_finding_key):
            check.validate(invalid)

    invalid_row = copy.deepcopy(report)
    invalid_row["findings"][0]["row"] = ["not", "an", "object"]
    with pytest.raises(ValidationError):
        check.validate(invalid_row)

    missing_conflict_key = copy.deepcopy(report)
    missing_conflict_key["property_conflicts"] = [
        {"node": "Fact/a", "key": "status", "base_value": '"active"'}
    ]
    with pytest.raises(ValidationError, match="head_value"):
        check.validate(missing_conflict_key)

    missing_issue_key = copy.deepcopy(report)
    missing_issue_key["file_issues"] = [{"kind": "bad_frontmatter", "path": "Fact/a.md"}]
    with pytest.raises(ValidationError, match="detail"):
        check.validate(missing_issue_key)


def test_forward_compatible_additions_and_file_issue_kinds_validate(repo, tmp_path):
    report = make_blocking_report(repo, tmp_path)
    check = validator()

    for kind in ("duplicate_key", "bad_frontmatter", "conflict_marker", "name_mismatch"):
        candidate = copy.deepcopy(report)
        candidate["file_issues"] = [
            {"kind": kind, "path": "Fact/example.md", "detail": "synthetic detail"}
        ]
        check.validate(candidate)

    extended = copy.deepcopy(report)
    extended["schema_version"] = "1"
    extended["metadata"] = {"tool": "mempr"}
    extended["property_conflicts"] = [
        {
            "node": "Fact/example",
            "key": "reviewed",
            "base_value": '"by-human"',
            "head_value": '"by-agent"',
            "resolution_hint": "rebase",
        }
    ]
    extended["file_issues"] = [
        {
            "kind": "name_mismatch",
            "path": "Fact/example.md",
            "detail": "`name: other` does not match the file name",
            "line": 2,
        }
    ]
    extended["findings"][0]["fix"] = "Add SUPERSEDES."
    extended["findings"][0]["row"]["extra_nested"] = {
        "score": 0.5,
        "ok": True,
        "note": None,
        "items": [1, "two"],
    }

    check.validate(extended)
