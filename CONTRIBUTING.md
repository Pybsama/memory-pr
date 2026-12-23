# Contributing to memory-pr

Start with [open issues](https://github.com/himanshu748/memory-pr/issues).
The [good first issue list](https://github.com/himanshu748/memory-pr/issues?q=is%3Aopen+label%3A%22good+first+issue%22) has small changes with testable outcomes.
Check linked pull requests and recent comments before starting. For a larger change, describe the behavior and how you will test it so others can spot overlap.

## Run a first review

Fork the repository, clone your fork, and run the following from its root.
Use Python 3.10 or later, Git, and Node.js 22 or later. Installing dependencies needs internet access. No model key, GitHub token or database is needed for the local tests.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
mempr check --base HEAD --head HEAD --summary
pytest -q tests/test_summary.py
```

The first check should pass with zero changes. To see a blocked change, run
`mempr demo`. It uses a disposable clone. If Git cannot find a base ref,
verify it with `git rev-parse --verify origin/main` and fetch the missing history.

## Find the code

| Change | Start here | Focused check |
| --- | --- | --- |
| Merge behavior or rules | `src/mempr/check.py`, `src/mempr/rules.py` | `pytest -q tests/test_check.py` |
| Review formatting | `src/mempr/report.py`, `src/mempr/cli.py` | `pytest -q tests/test_summary.py tests/test_check.py` |
| Hosted drafts and audit log | `api/`, `src/mempr/playground_pr.py` | `pytest -q tests/test_api_pull_requests.py tests/test_review_log.py` |
| Browser replay | `site/`, `tests/js/` | `node --test tests/js/*.test.mjs` |

Use the temporary Git repository in `tests/conftest.py` for graph tests.
For a regression, show the failing assertion on the original code and the passing result after the fix. Keep base-branch rule selection intact. Use synthetic facts, stub remote services and avoid sending drafts to live workflows.

## Before opening a pull request

```sh
ruff check .
ruff format --check .
pytest -q
node --test tests/js/*.test.mjs
git diff --check
```

Link the issue, describe the observable behavior and include commands and outcomes.
Use `Refs #123` for partial work and `Closes #123` only when the whole issue is complete.
Mention changes to CLI exit codes, JSON fields, graph semantics or stored data.
Remove tokens, database URLs, private vault content and real user traces from examples and logs.
