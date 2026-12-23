"""Keyword search plus the facts a match reaches along DERIVED_FROM."""

from __future__ import annotations

from pathlib import Path

import pytest

from mempr.memory import add_fact
from mempr.search import LEXICAL, NEIGHBORHOOD, format_search, search

ROOT = Path(__file__).resolve().parents[1]
MEMORY = ROOT / "memory"


def test_postgres_also_returns_facts_that_do_not_say_postgres():
    result = search(MEMORY, "postgres")
    values = {hit["value"] for hit in result["hits"]}
    assert values == {"postgres-15"}
    connected = {row["fact"]: row for row in result["connected"]}
    assert connected["payments-api--backup-job--nightly-pg-dump"]["via"] == "follows"
    assert connected["payments-api--backup-job--nightly-pg-dump"]["hops"] == 1
    # The restore drill is two hops away and its text does not contain "postgres".
    restore = connected["payments-api--restore-drill--quarterly-pg-restore"]
    assert restore["via"] == "follows" and restore["hops"] == 2
    assert "postgres" not in restore["value"]
    text = format_search(result)
    assert "match" in text and "follows" in text


def test_a_derived_fact_search_walks_back_to_what_supports_it():
    result = search(MEMORY, "pg-dump")
    assert [hit["fact"] for hit in result["hits"]] == ["payments-api--backup-job--nightly-pg-dump"]
    support = next(row for row in result["connected"] if row["via"] == "supports")
    assert support["fact"] == "payments-api--database--postgres-15"
    assert support["hops"] == 1


def test_search_keeps_the_shortest_path_per_fact_and_direction(tmp_path):
    evidence = {"agent": "scout", "source": "docs/operations.md"}
    database = add_fact(
        tmp_path, entity="database", predicate="engine", value="postgres", **evidence
    )
    backup = add_fact(
        tmp_path,
        entity="backups",
        predicate="frequency",
        value="daily",
        derived_from=[database],
        **evidence,
    )
    restore = add_fact(
        tmp_path,
        entity="restore",
        predicate="schedule",
        value="weekly",
        derived_from=[database, backup],
        **evidence,
    )

    followers = search(tmp_path, "postgres")["connected"]
    assert [(row["fact"], row["via"], row["hops"]) for row in followers] == [
        (backup, "follows", 1),
        (restore, "follows", 1),
    ]
    supporters = search(tmp_path, "weekly")["connected"]
    assert [(row["fact"], row["via"], row["hops"]) for row in supporters] == [
        (backup, "supports", 1),
        (database, "supports", 1),
    ]


def test_search_stops_at_six_hops_in_both_directions(repo):
    chain = []
    for i in range(8):
        chain.append(repo.add(f"step-{i}", "state", "ready", derived_from=chain[-1:]))

    def check_both_directions(distances):
        for start, via, path in ((0, "follows", chain), (7, "supports", chain[::-1])):
            result = search(repo.vault, f"step-{start}")
            assert [hit["fact"] for hit in result["hits"]] == [path[0]]
            actual = [(row["fact"], row["via"], row["hops"]) for row in result["connected"]]
            expected = [(path[i], via, hops) for i, hops in enumerate(distances, start=1)]
            assert sorted(actual) == sorted(expected)

    check_both_directions([1, 2, 3, 4, 5, 6])

    # Keep the six-hop path and add a shortcut that also brings the far end within reach.
    repo.add("step-6", "state", "ready", derived_from=[chain[5], chain[1]])
    check_both_directions([1, 2, 3, 4, 5, 2, 3])


def test_a_source_path_is_a_match():
    result = search(MEMORY, "service.yaml")
    assert result["hits"]
    assert all(
        any("service.yaml" in (uri or "") for uri in hit["sources"]) for hit in result["hits"]
    )


def test_a_short_query_does_not_scan():
    result = search(MEMORY, " p ")
    assert result["hits"] == [] and result["connected"] == []
    assert "at least" in result["note"]
    assert "at least" in format_search(result)


@pytest.mark.parametrize(
    ("direct_count", "connected_count", "truncated"),
    [(40, 40, False), (41, 0, True), (1, 41, True), (41, 41, True)],
)
def test_plain_search_warns_only_when_results_are_truncated(
    tmp_path, direct_count, connected_count, truncated
):
    evidence = {"agent": "scout", "source": "notes/sample.md"}
    direct = [
        add_fact(
            tmp_path, entity=f"orchard-{index:02d}", predicate="fruit", value="apple", **evidence
        )
        for index in range(direct_count)
    ]
    connected = [
        add_fact(
            tmp_path,
            entity=f"basket-{index:02d}",
            predicate="colour",
            value="green",
            derived_from=[direct[0]],
            **evidence,
        )
        for index in range(connected_count)
    ]

    result = search(tmp_path, "orchard")
    assert [row["fact"] for row in result["hits"]] == direct[:40]
    assert [row["fact"] for row in result["connected"]] == connected[:40]
    assert result["truncated"] is truncated
    assert format_search(result).count("Try a narrower search.") == int(truncated)


def test_the_page_runs_the_same_cypher():
    page = (ROOT / "site" / "search.js").read_text()
    for query in (LEXICAL, NEIGHBORHOOD):
        assert " ".join(query.split()) in " ".join(page.split())
