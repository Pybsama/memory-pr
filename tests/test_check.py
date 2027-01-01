from __future__ import annotations

import io

import pytest

from mempr import gitutil
from mempr.check import review, three_way
from mempr.cli import main
from mempr.memory import add_fact, retract
from mempr.report import MARKER, render
from mempr.rules import default_rules

DB = "payments-api--database--postgres-15"


def run(repo, head, base="main"):
    return review(repo.path, base, head, "memory", default_rules())


def rule_ids(result):
    return [f.rule.id for f in result.findings]


def test_new_sourced_fact_passes(repo):
    repo.branch("agent/ok")
    repo.add("ledger-worker", "queue", "kafka")
    repo.commit("learn queue")
    result = run(repo, "agent/ok")
    assert not result.blocked
    assert ("node", "Fact/ledger-worker--queue--kafka") in result.added
    assert "passed" in render(result)


def test_contradiction_is_blocked_with_the_path(repo):
    repo.branch("agent/bad")
    repo.add("payments-api", "database", "mysql-8", agent="builder")
    repo.commit("learn database")
    result = run(repo, "agent/bad")
    assert result.blocked
    assert rule_ids(result) == ["contradiction"]
    text = render(result)
    assert text.startswith(MARKER)
    assert "(Entity/payments-api)<-[:ABOUT]-" in text


def test_contradiction_between_two_branches_git_merges_cleanly(repo):
    repo.branch("agent/a")
    repo.add("checkout-web", "port", "3000")
    repo.commit("a")
    repo.branch("agent/b")
    repo.add("checkout-web", "port", "8080")
    repo.commit("b")
    assert not run(repo, "agent/a").blocked
    assert not run(repo, "agent/b").blocked
    repo.git("checkout", "-q", "main")
    repo.git("merge", "-q", "--no-ff", "agent/a", "-m", "merge a")
    result = run(repo, "agent/b")
    assert not result.git_conflicts
    assert rule_ids(result) == ["contradiction"]


def test_superseding_resolves_the_contradiction_but_flags_derived_facts(repo):
    repo.branch("agent/supersede")
    repo.add("payments-api", "database", "mysql-8", supersedes=[DB])
    repo.commit("database moved")
    result = run(repo, "agent/supersede")
    assert rule_ids(result) == ["stale-derivation"]
    row = result.findings[0].row
    assert row["fact"] == "payments-api--migration-tool--pg-migrate"
    assert row["reason"] == "superseded"


def test_superseding_and_retracting_the_derived_fact_passes(repo):
    repo.branch("agent/clean")
    repo.add("payments-api", "database", "mysql-8", supersedes=[DB])
    from mempr import memory

    memory.retract(repo.vault, "payments-api--migration-tool--pg-migrate")
    repo.commit("database moved, migration tool retracted")
    assert not run(repo, "agent/clean").blocked


def test_superseding_and_replacing_the_derived_fact_passes(repo):
    repo.branch("agent/replace")
    new = repo.add("payments-api", "database", "mysql-8", supersedes=[DB]).removeprefix("Fact/")
    repo.add(
        "payments-api",
        "migration-tool",
        "flyway",
        supersedes=["payments-api--migration-tool--pg-migrate"],
        derived_from=[new],
    )
    repo.commit("database moved, migration tool replaced")
    assert not run(repo, "agent/replace").blocked


def test_a_fact_resting_on_a_replaced_derived_fact_is_still_flagged(repo):
    repo.branch("agent/chain")
    repo.add(
        "payments-api",
        "backup-job",
        "pg-dump",
        derived_from=["payments-api--migration-tool--pg-migrate"],
    )
    repo.commit("backup job rests on the migration tool")
    repo.branch("agent/replace-middle", "agent/chain")
    repo.add(
        "payments-api",
        "migration-tool",
        "flyway",
        supersedes=["payments-api--migration-tool--pg-migrate"],
    )
    repo.commit("migration tool replaced")
    result = run(repo, "agent/replace-middle", base="agent/chain")
    assert rule_ids(result) == ["stale-derivation"]
    assert result.findings[0].row["fact"] == "payments-api--backup-job--pg-dump"


def test_existing_problems_on_base_are_not_blamed_on_the_pull_request(repo):
    repo.add("payments-api", "database", "mysql-8")
    repo.commit("contradiction already on main")
    repo.branch("agent/ok")
    repo.add("ledger-worker", "queue", "kafka")
    repo.commit("unrelated")
    assert not run(repo, "agent/ok").blocked


def test_unsourced_fact_and_dangling_link_are_blocked(repo):
    repo.branch("agent/sloppy")
    (repo.vault / "Fact" / "ledger-worker--queue--kafka.md").write_text(
        "---\ntype: Fact\nname: ledger-worker--queue--kafka\npredicate: queue\n"
        'status: active\nvalue: kafka\nABOUT:\n  - "[[Entity/ledger-worker]]"\n---\n'
    )
    repo.commit("hand-written fact")
    result = run(repo, "agent/sloppy")
    assert set(rule_ids(result)) == {"dangling-link", "unsourced-fact", "unattributed-fact"}
    assert result.blocked


@pytest.mark.parametrize("field", ["predicate", "value", "status"])
def test_handwritten_fact_with_a_missing_field_is_blocked(repo, field):
    repo.branch("agent/incomplete")
    fact = repo.add("ledger-worker", "queue", "kafka")
    path = repo.vault / "Fact" / f"{fact}.md"
    lines = path.read_text().splitlines(keepends=True)
    path.write_text("".join(line for line in lines if not line.startswith(f"{field}:")))
    repo.commit("write an incomplete fact")
    assert rule_ids(run(repo, "agent/incomplete")) == ["incomplete-fact"]


def test_a_link_to_an_agent_does_not_count_as_evidence(repo):
    repo.branch("agent/no-evidence")
    fact = repo.add("ledger-worker", "queue", "kafka")
    path = repo.vault / "Fact" / f"{fact}.md"
    text, _, _ = path.read_text().partition("SOURCE:\n")
    path.write_text(f'{text}SOURCE:\n  - "[[Agent/scout]]"\n---\n')
    repo.commit("confuse an author with a source")
    assert rule_ids(run(repo, "agent/no-evidence")) == ["unsourced-fact"]


def test_a_fact_cannot_supersede_a_different_entity(repo):
    repo.branch("agent/wrong-replacement")
    repo.add("ledger-worker", "runtime", "node-24", supersedes=["checkout-web--runtime--node-22"])
    repo.commit("replace an unrelated database")
    assert rule_ids(run(repo, "agent/wrong-replacement")) == ["unrelated-replacement"]


def test_clean_git_merge_that_damages_the_graph_is_blocked(repo):
    """Both branches add `reviewed` to one note on different lines: git merges, Relate loses it."""
    note = f"Fact/{DB}"
    repo.branch("agent/a")
    repo.edit(note, "type: Fact\n", "type: Fact\nreviewed: by-agent-a\n")
    repo.commit("a reviews")
    repo.git("checkout", "-q", "main")
    repo.edit(note, "value: postgres-15\n", "value: postgres-15\nreviewed: by-human\n")
    repo.commit("human reviews")
    result = run(repo, "agent/a")
    assert not result.git_conflicts
    assert [(c.node, c.key) for c in result.property_conflicts] == [(note, "reviewed")]
    assert [i.kind for i in result.file_issues] == ["duplicate_key"]
    assert ("rel", note, "ABOUT", "Entity/payments-api", "{}") in result.dropped
    text = render(result)
    assert "silently drop" in text and "set twice" in text


def test_git_conflict_is_reported(repo):
    note = f"Fact/{DB}"
    repo.branch("agent/a")
    repo.edit(note, "status: active", "status: retracted")
    repo.commit("a")
    repo.git("checkout", "-q", "main")
    repo.edit(note, "status: active", "status: verified")
    repo.commit("main")
    result = run(repo, "agent/a")
    assert result.git_conflicts == [f"memory/{note}.md"]
    assert result.blocked


def test_git_conflicts_include_quoted_vault_paths(repo, monkeypatch):
    repo.git("config", "core.quotePath", "true")
    paths = ["memory/plain.md", "memory/库存.md"]
    repo.branch("agent/a")
    for branch in ("agent/a", "main"):
        repo.git("checkout", "-q", branch)
        for path in [*paths, "outside.txt"]:
            (repo.path / path).write_text(branch + "\n", encoding="utf-8")
        repo.commit(branch)
    result = run(repo, "agent/a")
    assert result.git_conflicts == paths
    assert result.problem_count == 2
    assert "- `memory/库存.md`" in render(result)

    output = io.BytesIO()
    stream = io.TextIOWrapper(output, encoding="ascii", write_through=True)
    monkeypatch.setattr("sys.stdout", stream)
    args = ["--repo", str(repo.path), "check", "--base", "main", "--head", "agent/a"]
    assert main(args) == 1
    assert rb"memory/\u5e93\u5b58.md" in output.getvalue()


def test_git_conflicts_filter_bytes_before_displaying_non_utf8_paths():
    paths = [rb"vault\xff/keep.txt", b"vault\xff/omit.txt"]
    assert gitutil._conflict_paths(paths, r"vault\xff") == (r"vault\xff/keep.txt",)
    # If nothing matches, keep reporting the conflicts that prevent the merge.
    assert len(gitutil._conflict_paths(paths, "other")) == 2


def test_git_conflicts_distinguish_a_byte_from_its_literal_escape():
    paths = [rb"memory/note\xff.txt", b"memory/note\xff.txt"]
    literal, raw = gitutil._conflict_paths(paths, "memory")
    assert literal == r"memory/note\xff.txt"
    assert raw == literal + " [non-UTF-8]"


def test_three_way_keeps_removals_and_reports_only_unexpected_losses():
    node, a, b, c = (
        ("node", "N/x"),
        ("rel", "N/x", "R", "N/a", "{}"),
        ("rel", "N/x", "R", "N/b", "{}"),
        ("rel", "N/x", "R", "N/c", "{}"),
    )
    ancestor = frozenset({node, a, b})
    target = frozenset({node, a, b, c})
    head = frozenset({node, a})  # head removed b on purpose
    conflicts, dropped = three_way(ancestor, target, head, frozenset({node, a, c}))
    assert conflicts == [] and dropped == []
    conflicts, dropped = three_way(ancestor, target, head, frozenset({node, a}))
    assert dropped == [c]


def test_a_second_replacement_is_not_a_contradiction_with_the_first_value(repo):
    for value, old in (("postgres-16", "postgres-15"), ("postgres-17", "postgres-16")):
        repo.git("checkout", "-q", "-b", f"agent/{value}", "main")
        add_fact(
            repo.vault,
            entity="payments-api",
            predicate="database",
            value=value,
            agent="scout",
            source="docs/payments-api.md",
            supersedes=[f"payments-api--database--{old}"],
        )
        retract(repo.vault, "payments-api--migration-tool--pg-migrate")
        repo.commit(f"move to {value}")
        result = run(repo, head=f"agent/{value}")
        assert not result.blocked, [f.rule.id for f in result.findings]
        repo.git("checkout", "-q", "main")
        repo.git("merge", "-q", "--no-ff", f"agent/{value}", "-m", f"merge {value}")


def test_facts_that_replace_each_other_in_a_circle_are_blocked(repo):
    repo.branch("agent/circle")
    repo.add("payments-api", "database", "postgres-16", supersedes=[DB])
    repo.edit(
        f"Fact/{DB}",
        "status: active\n",
        'status: active\nSUPERSEDES:\n  - "[[Fact/payments-api--database--postgres-16]]"\n',
    )
    retract(repo.vault, "payments-api--migration-tool--pg-migrate")
    repo.commit("circle")
    assert "supersedes-cycle" in rule_ids(run(repo, head="agent/circle"))


def test_a_long_replacement_chain_passes_until_it_closes_a_cycle(repo):
    repo.branch("agent/long-chain")
    original = repo.add("cache", "version", "v0")
    current = original
    for version in range(1, 10):
        current = repo.add("cache", "version", f"v{version}", supersedes=[current])
    repo.commit("add a long replacement chain")
    assert not run(repo, "agent/long-chain").blocked

    repo.branch("agent/long-cycle", "agent/long-chain")
    repo.edit(f"Fact/{original}", "\n---\n", f'\nSUPERSEDES:\n  - "[[Fact/{current}]]"\n---\n')
    repo.commit("link the oldest version back to the newest")
    result = run(repo, "agent/long-cycle", base="agent/long-chain")
    assert set(rule_ids(result)) == {"supersedes-cycle"}
    assert {finding.row["hops"] for finding in result.blocking} == {10}


def test_a_derived_value_may_transform_its_source(repo):
    repo.branch("agent/transformed-value")
    request_timeout = repo.add("edge-proxy", "timeout", "30s")
    probe_policy = repo.add("probe-policy", "timeout", "5s", derived_from=[request_timeout])
    repo.add("health-probe", "timeout", "5s", derived_from=[probe_policy], preserve_value=True)
    repo.commit("set a shorter health-probe timeout")
    assert not run(repo, "agent/transformed-value").blocked


def test_a_derived_fact_that_disagrees_with_its_ancestor_is_blocked(repo):
    repo.branch("agent/hop")
    repo.add("backup-policy", "cadence", "nightly", derived_from=[DB])
    repo.add(
        "backup-policy",
        "window",
        "sunday",
        derived_from=["backup-policy--cadence--nightly"],
    )
    repo.add(
        "backup-policy",
        "database",
        "mysql-8",
        derived_from=["backup-policy--window--sunday"],
        preserve_value=True,
    )
    repo.commit("three hops")
    result = run(repo, "agent/hop")
    assert rule_ids(result) == ["multi-hop-contradiction"]
    row = result.findings[0].row
    assert row["hops"] == 3
    assert row["root"] == DB
    assert "Fact/backup-policy--database--mysql-8" in row["path"]
    assert "```cypher" in render(result)
    assert "DERIVED_FROM*1..6" in render(result)


def test_a_many_predicate_may_differ_along_a_derivation(repo):
    pred = repo.vault / "Predicate"
    pred.mkdir()
    (pred / "owner.md").write_text("---\ntype: Predicate\nname: owner\ncardinality: many\n---\n")
    alice = repo.add("payments-api", "owner", "alice")
    repo.commit("alice owns it")
    repo.branch("agent/owners")
    repo.add("payments-api", "owner", "bob", derived_from=[alice], preserve_value=True)
    repo.commit("bob too")
    result = run(repo, "agent/owners")
    assert "multi-hop-contradiction" not in rule_ids(result)
    assert "contradiction" not in rule_ids(result)
    assert not result.blocked


def test_restating_a_fact_without_about_drops_the_link(repo):
    repo.branch("agent/detach")
    repo.add("payments-api", "database", "postgres-15", about=False)
    repo.commit("detach the fact")
    result = run(repo, "agent/detach")
    assert rule_ids(result) == ["orphan-fact"]
    assert ("rel", f"Fact/{DB}", "ABOUT", "Entity/payments-api", "{}") in result.removed


def test_agreeing_with_the_ancestor_is_not_a_multi_hop_contradiction(repo):
    repo.branch("agent/same")
    repo.add("backup-policy", "database", "postgres-15", derived_from=[DB])
    repo.commit("same value")
    assert not run(repo, "agent/same").blocked


def test_a_fact_with_no_about_link_is_blocked(repo):
    repo.branch("agent/orphan")
    repo.add("payments-api", "region", "eu-west", about=False)
    repo.commit("unattached")
    result = run(repo, "agent/orphan")
    assert rule_ids(result) == ["orphan-fact"]
    assert "no `ABOUT` link" in render(result)


def test_a_retracted_source_blocks_the_fact_and_what_was_derived_from_it(repo):
    repo.branch("agent/source")
    root = repo.add("ledger-worker", "region", "eu-west", source_status="retracted")
    child = repo.add(
        "ledger-worker",
        "failover",
        "eu-central",
        source="docs/failover.md",
        derived_from=[root.removeprefix("Fact/")],
    )
    repo.commit("retracted source")
    result = run(repo, "agent/source")
    assert set(rule_ids(result)) == {"broken-provenance"}
    hops = {finding.row["fact"]: finding.row["hops"] for finding in result.findings}
    assert hops[root.removeprefix("Fact/")] == 0
    assert hops[child.removeprefix("Fact/")] == 1
    assert "Source/" in result.findings[0].row["path"]


def test_the_shipped_memory_is_clean():
    from pathlib import Path

    from mempr.vault import load

    root = Path(__file__).resolve().parents[1] / "memory"
    findings = load(root, default_rules()).findings
    assert {rule: rows for rule, rows in findings.items() if rows} == {}


def test_review_rejects_a_vault_missing_from_both_refs(repo):
    with pytest.raises(gitutil.GitError, match="vault directory 'memroy' is missing from both"):
        review(repo.path, "main", "main", "memroy", default_rules())


def test_review_accepts_a_vault_added_only_on_the_head(repo):
    repo.branch("agent/new-vault")
    team_vault = repo.path / "team" / "memory"
    team_vault.parent.mkdir()
    repo.vault.rename(team_vault)
    repo.commit("Set up the team vault")

    result = review(repo.path, "main", "agent/new-vault", "team/memory", default_rules())

    assert not result.blocked
    assert result.added


def test_no_common_ancestor_is_a_clear_error(repo):
    repo.git("checkout", "-q", "--orphan", "agent/unrelated")
    repo.git("rm", "-q", "-rf", ".")
    (repo.path / "note.txt").write_text("x")
    repo.commit("orphan")
    repo.git("checkout", "-q", "main")
    with pytest.raises(gitutil.GitError, match="no common ancestor"):
        run(repo, head="agent/unrelated")


def test_shallow_checkout_explains_how_to_restore_history(repo, tmp_path):
    repo.branch("agent/learn")
    repo.add("ledger-worker", "queue", "kafka")
    repo.commit("learn queue")
    repo.git("checkout", "-q", "main")
    repo.add("billing-worker", "queue", "rabbitmq")
    repo.commit("learn another queue")
    shallow = tmp_path / "shallow"
    repo.git("clone", "-q", "--depth=1", "--no-single-branch", repo.path.as_uri(), str(shallow))
    with pytest.raises(gitutil.GitError, match="git fetch --unshallow"):
        gitutil.merge_base(shallow, "main", "origin/agent/learn")
    gitutil.git(shallow, "fetch", "-q", "--unshallow")
    ancestor = repo.git("rev-parse", "main^")
    assert gitutil.merge_base(shallow, "main", "origin/agent/learn") == ancestor
