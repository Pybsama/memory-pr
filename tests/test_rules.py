from __future__ import annotations

import pytest

from mempr.rules import RuleConfigError, default_rules, load_rules


def _rule(rule_id: str, severity: str = "block", title: str = "custom") -> str:
    return (
        f"- id: {rule_id}\n"
        f"  severity: {severity}\n"
        f"  title: {title}\n"
        "  message: found {x}\n"
        "  cypher: RETURN 1 AS x LIMIT 0\n"
    )


@pytest.mark.parametrize(
    ("text", "first", "second"),
    [
        (_rule("custom") + _rule("custom"), 1, 2),
        (_rule("custom") + _rule("other") + _rule("custom"), 1, 3),
    ],
    ids=["adjacent", "non-adjacent"],
)
def test_a_repeated_id_in_one_file_is_refused(text, first, second):
    with pytest.raises(RuleConfigError) as err:
        load_rules(text)
    message = str(err.value)
    assert f"rule #{second}" in message
    assert f"rule #{first}" in message
    assert "'custom'" in message
    # The error names positions, not the rule body.
    assert "RETURN" not in message
    assert "severity" not in message


def test_distinct_ids_are_all_kept():
    rules = load_rules(_rule("first") + _rule("second"))
    ids = [rule.id for rule in rules]
    assert ids.count("first") == 1
    assert ids.count("second") == 1
    assert len(rules) == len(default_rules()) + 2


def test_a_rule_can_still_replace_a_default_once():
    rules = load_rules(_rule("contradiction", severity="warn", title="softer"))
    replaced = [rule for rule in rules if rule.id == "contradiction"]
    assert len(replaced) == 1
    assert replaced[0].severity == "warn"
    assert replaced[0].title == "softer"
    assert len(rules) == len(default_rules())


def test_the_shipped_defaults_have_no_repeated_ids():
    ids = [rule.id for rule in default_rules()]
    assert len(ids) == len(set(ids))
