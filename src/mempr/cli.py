"""mempr command line."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import __version__, export, gitutil, memory, search
from .check import review
from .report import render
from .rules import RuleConfigError, load_rules
from .scenarios import SCENARIOS
from .vault import open_vault, rows


def _repo(args: argparse.Namespace) -> Path:
    return Path(args.repo).resolve()


def _vault(args: argparse.Namespace) -> Path:
    return _repo(args) / args.vault


def _fact_id(value: str) -> str:
    """Accept both a bare fact name and the graph ID printed by add-fact."""
    return value.removeprefix("Fact/")


def cmd_check(args: argparse.Namespace) -> int:
    # Rules come from the base branch, so a pull request cannot switch off its own review.
    try:
        rules = load_rules(gitutil.read_file(_repo(args), args.base, args.rules))
    except RuleConfigError as err:
        sys.stderr.write(f"mempr check: {args.rules}: {err}\n")
        return 2
    try:
        result = review(_repo(args), args.base, args.head, args.vault, rules)
    except gitutil.GitError as err:
        sys.stderr.write(f"mempr check: {err}\n")
        return 2
    if args.summary:
        summary = {
            "blocked": result.blocked,
            "problems": result.problem_count,
            "warnings": len(result.warnings),
            "added": len(result.added),
            "removed": len(result.removed),
        }
        print(json.dumps(summary))
        return 1 if result.blocked else 0
    if args.json:
        Path(args.json).write_text(json.dumps(result.to_dict(), indent=2) + "\n", "utf-8")
    text = render(result)
    if args.out:
        Path(args.out).write_text(text, "utf-8")
    else:
        try:
            sys.stdout.write(text)
        except UnicodeEncodeError:
            # A redirected stream may not support every character in a Git path.
            encoding = sys.stdout.encoding or "ascii"
            sys.stdout.write(text.encode(encoding, "backslashreplace").decode(encoding))
    return 1 if result.blocked else 0


def cmd_demo(args: argparse.Namespace) -> int:
    from .demo import DemoError, run_demo

    try:
        result = run_demo(_repo(args), args.scenario, args.keep)
    except DemoError as err:
        sys.stderr.write(f"mempr demo: {err}\n")
        return 2
    sys.stdout.write(result.output)
    return 0


def cmd_query(args: argparse.Namespace) -> int:
    with open_vault(_vault(args)) as conn:
        for row in rows(conn, args.cypher):
            print(json.dumps(row, default=str, ensure_ascii=False))
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    result = search.search(_vault(args), args.text)
    if args.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    print(search.format_search(result))
    return 0


def cmd_recall(args: argparse.Namespace) -> int:
    facts = memory.recall(_vault(args), args.entity)
    if args.as_json:
        print(json.dumps(facts, indent=2, ensure_ascii=False))
        return 0
    if not facts:
        print(f"No facts about {args.entity}. Do not guess: check the source and add one.")
        return 0
    for f in facts:
        sources = ", ".join(f["source_urls"] or f["sources"]) or "no source"
        agents = ", ".join(f["agents"]) or "unknown"
        print(f"{args.entity} {f['predicate']} = {f['value']}  [{sources}; by {agents}]")
    return 0


def _explain_links(items: list[dict]) -> str:
    if not items:
        return "none"
    return ", ".join(f"{item['fact']} ({item['status'] or 'missing'})" for item in items)


def _explain_text(fact: str, detail: dict) -> str:
    entities = ", ".join(detail["entities"]) or "(no entity)"
    status = detail["status"] or "missing"
    recalled = "yes" if detail["returned_by_recall"] else "no"
    sources = ", ".join(detail["source_urls"] or detail["sources"]) or "none"
    agents = ", ".join(detail["agents"]) or "unknown"
    return "\n".join(
        [
            fact,
            f"  claim:         {entities} {detail['predicate']} = {detail['value']}",
            f"  status:        {status} (returned by recall: {recalled})",
            f"  sources:       {sources}",
            f"  agents:        {agents}",
            f"  derived_from:  {_explain_links(detail['derived_from'])}",
            f"  used_by:       {_explain_links(detail['used_by'])}",
            f"  supersedes:    {_explain_links(detail['supersedes'])}",
            f"  superseded_by: {_explain_links(detail['superseded_by'])}",
        ]
    )


def cmd_explain(args: argparse.Namespace) -> int:
    vault = _vault(args)
    if not vault.is_dir():
        sys.stderr.write(f"mempr explain: no memory folder at {vault}\n")
        return 2
    detail = memory.explain_fact(vault, args.fact)
    if args.as_json:
        payload = {"fact": args.fact, "known": detail is not None, "detail": detail}
        print(json.dumps(payload, indent=2, default=str, ensure_ascii=False))
        return 0 if detail is not None else 1
    if detail is None:
        sys.stderr.write(f"mempr explain: unknown fact {args.fact!r}\n")
        return 1
    print(_explain_text(args.fact, detail))
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    name = memory.add_fact(
        _vault(args),
        entity=args.entity,
        predicate=args.predicate,
        value=args.value,
        agent=args.agent,
        source=args.source,
        statement=args.statement,
        supersedes=args.supersedes,
        derived_from=args.derived_from,
        preserve_value=args.preserve_value,
    )
    print(f"Fact/{name}")
    return 0


def cmd_retract(args: argparse.Namespace) -> int:
    memory.retract(_vault(args), args.fact)
    print(f"retracted Fact/{args.fact}")
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    from .mcp_server import Settings, serve

    serve(
        Settings(
            _repo(args),
            args.vault,
            args.base,
            args.rules,
            args.remote,
            args.read_ref,
            read_only=args.read_only,
        )
    )
    return 0


def _scan_text(result: dict) -> str:
    lines = [
        f"{result['repo']}: compared {result['old']['sha'][:7]} with {result['head']['sha'][:7]}",
        (
            f"learned {result['learned']} fact(s); {result['proposed']} newer value(s) "
            f"({len(result['changed'])} changed, "
            f"{result['proposed'] - len(result['changed'])} newly observed); "
            f"review {'blocked' if result['blocked'] else 'passed'} before supersession and "
            f"{'blocked' if result['fixed']['blocked'] else 'passed'} after"
        ),
    ]
    skipped_old = result["files_skipped"]["old"]
    skipped_head = result["files_skipped"]["head"]
    if skipped_old or skipped_head:
        lines.append(
            f"scan limit: skipped {skipped_old} eligible file(s) at the old commit "
            f"and {skipped_head} at head"
        )
    for change in result["changed"][:10]:
        lines.append(
            f"changed {change['entity']} {change['predicate']}: {change['old']} -> {change['new']}"
        )
    if len(result["changed"]) > 10:
        lines.append(f"... {len(result['changed']) - 10} more changed fact(s) in the JSON output")
    for fact in result["unconfirmed"][:5]:
        lines.append(
            f"unconfirmed {fact['entity']} {fact['predicate']}: {fact['old']} ({fact['reason']})"
        )
    if len(result["unconfirmed"]) > 5:
        lines.append(
            f"... {len(result['unconfirmed']) - 5} more unconfirmed fact(s) in the JSON output"
        )
    lines.append("Use --json for the complete graphs, reviews, source links, and timings.")
    return "\n".join(lines) + "\n"


def cmd_scan(args: argparse.Namespace) -> int:
    from .realrepo import RepoError, learn

    try:
        result = learn(
            args.repository,
            None if args.previous else args.months,
            load_rules(None),
            token=os.environ.get("GITHUB_TOKEN"),
            qualify=args.qualify,
        )
    except RepoError as err:
        sys.stderr.write(f"mempr scan: {err}\n")
        return 2
    if args.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        sys.stdout.write(_scan_text(result))
    return 0


def cmd_setup(args: argparse.Namespace) -> int:
    from .setup import AGENTS, SetupError, preview, setup

    agents = list(AGENTS) if not args.agent or "all" in args.agent else args.agent
    try:
        lines = (preview if args.dry_run else setup)(_repo(args), args.vault, agents)
    except SetupError as err:
        sys.stderr.write(f"mempr setup: {err}\n")
        return 2
    for line in lines:
        print(line)
    return 0


def cmd_hook(args: argparse.Namespace) -> int:
    # A hook must never stop the agent: any failure is silence.
    from .setup import recall_for_edit

    try:
        out = recall_for_edit(_vault(args), json.loads(sys.stdin.read() or "{}"))
    except Exception:  # noqa: BLE001
        return 0
    if out:
        print(json.dumps(out))
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    from .doctor import diagnose

    return diagnose(_repo(args), args.vault, args.base)


def cmd_serve(args: argparse.Namespace) -> int:
    from .serve import run

    return run(args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mempr", description="Pull requests for agent memory, checked with Relate."
    )
    parser.add_argument("--version", action="version", version=f"mempr {__version__}")
    parser.add_argument("--repo", default=".", help="git repository (default: current directory)")
    parser.add_argument("--vault", default="memory", help="vault folder inside the repository")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="browse and review a committed local vault")
    serve.add_argument("--ref", default="HEAD", help="local Git revision to snapshot")
    serve.add_argument("--port", type=int, default=8619, help="listen port, 0 to auto-select")
    serve.add_argument(
        "--host",
        default="127.0.0.1",
        choices=["127.0.0.1", "0.0.0.0"],
        help="use 0.0.0.0 only inside a network-isolated container",
    )
    serve.set_defaults(func=cmd_serve)

    check = sub.add_parser("check", help="review merging one revision into another")
    check.add_argument("--base", default="origin/main", help="branch the change merges into")
    check.add_argument("--head", default="HEAD", help="revision with the change")
    check.add_argument(
        "--rules", default="memory-rules.yaml", help="extra rules file, read from the base branch"
    )
    check.add_argument("--out", help="write the Markdown comment to this file")
    check.add_argument("--json", help="write the review as JSON to this file")
    check.add_argument(
        "--summary", action="store_true", help="print only the verdict and counts as JSON"
    )
    check.set_defaults(func=cmd_check)

    doctor = sub.add_parser(
        "doctor", help="check local review prerequisites without making changes"
    )
    doctor.add_argument(
        "--base", default="origin/main", help="base ref to check (default: origin/main)"
    )
    doctor.set_defaults(func=cmd_doctor)

    demo = sub.add_parser("demo", help="run one scripted memory change in a disposable clone")
    demo.add_argument("--scenario", default="stale-clone", choices=sorted(SCENARIOS))
    demo.add_argument("--keep", action="store_true", help="keep the disposable clone")
    demo.set_defaults(func=cmd_demo)

    query = sub.add_parser("query", help="run a Cypher query on the vault")
    query.add_argument("cypher")
    query.set_defaults(func=cmd_query)

    found = sub.add_parser(
        "search",
        help="keyword match plus facts up to 6 hops along DERIVED_FROM (no model, no key)",
    )
    found.add_argument("text")
    found.add_argument("--json", dest="as_json", action="store_true")
    found.set_defaults(func=cmd_search)

    recall = sub.add_parser("recall", help="current facts about an entity, with sources")
    recall.add_argument("entity")
    recall.add_argument("--json", dest="as_json", action="store_true")
    recall.set_defaults(func=cmd_recall)

    explain = sub.add_parser(
        "explain", help="show a fact's status, sources, and direct dependencies"
    )
    fact_help = "fact name or Fact/<name> as printed by add-fact"
    explain.add_argument("fact", metavar="FACT_ID", type=_fact_id, help=fact_help)
    explain.add_argument("--json", dest="as_json", action="store_true")
    explain.set_defaults(func=cmd_explain)

    add = sub.add_parser("add-fact", help="write a fact into the working tree")
    add.add_argument("--entity", required=True)
    add.add_argument("--predicate", required=True)
    add.add_argument("--value", required=True)
    add.add_argument("--agent", required=True)
    add.add_argument("--source", required=True)
    add.add_argument("--statement", default="")
    add.add_argument("--supersedes", action="append", metavar="FACT", type=_fact_id, help=fact_help)
    add.add_argument(
        "--derived-from", action="append", metavar="FACT", type=_fact_id, help=fact_help
    )
    add.add_argument("--preserve-value", action="store_true", help="copy the ancestor's value")
    add.set_defaults(func=cmd_add)

    retract = sub.add_parser("retract", help="mark a fact as retracted")
    retract.add_argument("fact", type=_fact_id, help=fact_help)
    retract.set_defaults(func=cmd_retract)
    export.add_parser(sub)

    scan = sub.add_parser(
        "scan", help="scan a public GitHub repository at two commits and review moved facts"
    )
    scan.add_argument("repository", metavar="owner/repo")
    scan_time = scan.add_mutually_exclusive_group()
    scan_time.add_argument(
        "--months",
        type=int,
        default=12,
        help="compare head with the first commit at least this many months old (default: 12)",
    )
    scan_time.add_argument(
        "--previous", action="store_true", help="compare head with its first parent instead"
    )
    scan.add_argument(
        "--qualify",
        action="store_true",
        help="qualify entity names with the repository so several scans can share one memory",
    )
    scan.add_argument(
        "--json", dest="as_json", action="store_true", help="print the full result as JSON"
    )
    scan.set_defaults(func=cmd_scan)

    mcp = sub.add_parser("mcp", help="serve the memory to an agent over MCP (stdio)")
    mcp.add_argument("--base", default="origin/main", help="base branch for reviews and proposals")
    mcp.add_argument("--read-ref", help="git ref to read by default instead of the working tree")
    mcp.add_argument("--rules", default="memory-rules.yaml", help="extra rules file on the base")
    mcp.add_argument("--remote", default="origin", help="remote that pull requests are pushed to")
    mcp.add_argument(
        "--read-only",
        action="store_true",
        help="expose only read and review tools",
    )
    mcp.set_defaults(func=cmd_mcp)

    setup = sub.add_parser("setup", help="add the memory to Claude Code, Cursor or Codex")
    setup.add_argument(
        "--agent",
        action="append",
        choices=["claude", "cursor", "codex", "all"],
        help="agent to set up (repeatable; default: all)",
    )
    setup.add_argument(
        "--dry-run",
        action="store_true",
        help="list the files setup would create or update, and change nothing",
    )
    setup.set_defaults(func=cmd_setup, agent=None)

    hook = sub.add_parser("hook", help="Claude Code PreToolUse hook: recall before an edit")
    hook.set_defaults(func=cmd_hook)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "summary", False) and (args.json or args.out):
        parser.error("--summary cannot be combined with --json or --out")
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
