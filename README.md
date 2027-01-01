# memory-pr

Review agent memory as pull requests and require evidence before accepting changes.

[![PyPI version](https://img.shields.io/pypi/v/mempr)](https://pypi.org/project/mempr/)
[![PyPI downloads per month](https://img.shields.io/pypi/dm/mempr)](https://pypi.org/project/mempr/)

[![CI](https://github.com/himanshu748/memory-pr/actions/workflows/ci.yml/badge.svg)](https://github.com/himanshu748/memory-pr/actions/workflows/ci.yml)
[Contribute](CONTRIBUTING.md) · [Good first issues](https://github.com/himanshu748/memory-pr/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22) · [Action setup](docs/action-setup.md) · [CLI guide](docs/usage.md)

Install the published CLI with `pip install mempr`, then [review a first change in your own local Git repository](docs/first-review.md). The published 0.1.3 release supports the terminal demo and core review; newer development commands such as `serve`, `explain` and `check --summary` require [installing from a checkout](#reproduce-from-a-checkout).

[Try the merge challenge](https://memory-pr.vercel.app/#walkthrough) ·
[Detailed walkthrough](JUDGES.md) · [Proof and limits](PROOF.md)

## Self-host the memory explorer

From this checkout, run `python -m pip install .` in a virtual environment and
start `mempr serve`. With Docker, use `docker compose up --build`.
Open [localhost:8619](http://127.0.0.1:8619) to explore the committed graph,
follow evidence and preview a fact without changing your files.

```sh
mempr --repo /path/to/your/checkout --vault memory serve --ref HEAD
```

For a single trusted operator on loopback. [Setup, API and verification](docs/self-hosting.md) ·
[Self-hosting roadmap](https://github.com/himanshu748/memory-pr/issues/170)

## Try it in 60 seconds

No account, API key, model or Docker. Pick one path:

- **Browser (0 installs):** open the [merge challenge](https://memory-pr.vercel.app/#walkthrough) and click **Check Git merge**, **Check the graph**, **Replay the repair**. Relate runs in the page (WebAssembly).
- **Terminal (Python 3.10+ and Git 2.38+, about a minute):**

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install mempr
mempr demo                 # git: "merge is clean"; graph review: blocked
```

Expected: `git: merge is clean`, then `Memory review: blocked`, with a report of the links and properties the merge would lose. From a clone, `mempr search postgres` returns the restore drill **2 hops** away along `DERIVED_FROM`, and `mempr query "MATCH (f:Fact)-[:ABOUT]->(e:Entity) RETURN e.name, f.predicate, f.value LIMIT 3"` reads the persistent [`memory/`](memory) store (Relate directory mode). More in the [detailed walkthrough](JUDGES.md).

## One edge changes the result

Relate finds the same two `postgres` keyword matches in both copies of the sample vault. With the restore drill's `DERIVED_FROM` edge to the nightly backup, the drill also appears two hops away in connected recall, and review blocks retracting the backup. Remove just that edge: the drill drops out of connected recall, and the identical retraction passes the default review.

[Run the one-edge check in your browser](https://memory-pr.vercel.app/#relationship-control), or run this from the repo root after [installing from the checkout](#reproduce-from-a-checkout):

```sh
python demo/ab/relationship_control.py
```

Removing the edge is the control, not a repair. The same replay shows how to retire an obsolete drill with its backup without erasing their dependency.

**Git calls the merge clean. The graph is not.**

[![Watch the 1:57 demo](docs/browser-view.png)](https://youtu.be/z1qjJQhkVJ0)

**[Inspect the blocked PR](https://github.com/himanshu748/memory-pr/pull/60)**

![Git says clean; the graph loses the fact's links; the check blocks the PR](docs/hero.gif)

## Use case

memory-pr is for teams running more than one coding agent on a shared repository. Agents edit the same Markdown vault, which Relate opens as a graph. A clean Git merge can still drop an evidence link or leave a downstream procedure resting on a retracted fact. Memory PR checks the proposed merge in Cypher before it lands, following `DERIVED_FROM` paths up to six hops. It checks recorded relationships, not whether the source still reflects production.

## How it uses Relate

- **Mode: directory.** Relate opens the [`memory/`](memory) folder as a Markdown vault (not in memory, not a single file).
- **Why this mode:** the git-tracked Markdown notes are the database. Because the store is plain files in the repository, a change to the graph is a commit, and a pull request can review the graph before it merges. An in-memory graph has no history to review, and a single file would not give git one note per fact to diff and merge.
- **What the graph models:** what a team of agents knows about a project. A `Fact` is `ABOUT` an `Entity`, `ASSERTED_BY` an `Agent`, backed by a `SOURCE`, and can `SUPERSEDES` or be `DERIVED_FROM` another fact. Those relationships are what the review checks. The full shape is in [The graph](docs/how-it-works.md#the-graph).

```mermaid
flowchart LR
  Fact["Fact {predicate, value, status}"]
  Entity["Entity"]
  Agent["Agent"]
  Source["Source {uri}"]
  Predicate["Predicate {cardinality}, optional"]
  Fact -->|ABOUT| Entity
  Fact -->|ASSERTED_BY| Agent
  Fact -->|SOURCE| Source
  Fact -->|SUPERSEDES| Fact
  Fact -->|DERIVED_FROM| Fact
```

- **Persistent store you can inspect:** the [`memory/`](memory) folder in this repository, one Markdown note per node. Print rows from that store:

```bash
mempr query "MATCH (f:Fact)-[:ABOUT]->(e:Entity) RETURN e.name, f.predicate, f.value LIMIT 3"
```

<details><summary>Output shape</summary>

```json
{"e.name": "checkout-web", "f.predicate": "runtime", "f.value": "node-22"}
{"e.name": "checkout-web", "f.predicate": "port", "f.value": "3000"}
{"e.name": "checkout-web", "f.predicate": "owner", "f.value": "team-storefront"}
```

</details>

| Relate feature | The user-visible thing it enables | Implementation |
| --- | --- | --- |
| Cypher over the Markdown vault | `mempr recall` / `mempr query` / `mempr check`: every read and every review rule is a Cypher query on the git-tracked notes | [`src/mempr/default_rules.yaml`](src/mempr/default_rules.yaml), [`src/mempr/check.py`](src/mempr/check.py) |
| Variable-length `DERIVED_FROM` paths | a fact resting on a replaced fact, a contradiction 1 to 6 hops away and a retracted source reached through that chain. The comment prints the Cypher | [`default_rules.yaml`](src/mempr/default_rules.yaml) |
| Keyword match plus those paths | `mempr search postgres` returns the database fact and the restore drill two hops away, which never says "postgres". No model, no key | [`src/mempr/search.py`](src/mempr/search.py), the search box on the page |
| WASM (`@relate/relate-wasm`) | the same rules plus a writable Cypher console run in the browser page, nothing leaves the tab | [`site/index.html`](site/index.html), [`site/app.js`](site/app.js) |
| Embedded Python (`relate-db`) | the CLI, the MCP server, the GitHub Action and the serverless backend all open the vault with the same engine | [`src/mempr/vault.py`](src/mempr/vault.py), [`api/`](api/) |
| MCP | agents can `recall`, `search`, `explain_fact`, `query`, or `review` on the Relate-backed memory. `propose_fact` and `retract_fact` write to a branch for review, never to `main` | [`src/mempr/mcp_server.py`](src/mempr/mcp_server.py), [docs/agents.md](docs/agents.md) |

Search uses Cypher `CONTAINS` plus graph traversal, not a full-text index or vector search. MCP is our agent interface to Relate, not a separate database.

## Setup and run

For the commands below, use Bash, Git 2.38+, and Python 3.10+ with `venv` and `pip`. Node.js 22+ is needed only for the JavaScript tests.

### Try the published CLI without cloning

From an empty directory:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install mempr
mempr demo
```

Look for `git: merge is clean` followed by `Memory review: blocked`. A blocked
merge is the expected result: the demo uses a disposable Git repository and
does not touch your branches.

### Reproduce from a checkout

Use the checkout's own code for the local replays and sample vault above,
rather than the published CLI used in step 1:

```sh
git clone https://github.com/himanshu748/memory-pr.git
cd memory-pr
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python demo/ab/relationship_control.py
```

The JSON shows `linked`: 2 hops, blocked; `detached`: no path, passed;
and `retired`: 2 hops, passed with the dependency preserved. The replay
uses the bundled vault and needs no API key, Docker, or model.

**Explore the graph locally.** From the checkout, run `./quickstart.sh` and
open [the local merge challenge](http://127.0.0.1:8619/#walkthrough). That
challenge replays a real Git merge and exported review; the one-edge control
runs Relate live in the tab. [Commit explorer](https://memory-pr.vercel.app/#history)
shows the eight snapshots and lets you inspect the CockroachDB proposal's
new source and stale downstream facts.

**Scan a public repository (network required).**

```bash
mempr scan GoogleCloudPlatform/microservices-demo --months 12
```

The scan compares two commits, prints which literal values moved, and shows the
review before and after explicit supersession. Add `--json` for graphs and
source links. If GitHub rate-limits unauthenticated requests, set
`GITHUB_TOKEN` to your own token before retrying. The demos above do not
need it.

### Check local setup before a review

```sh
mempr doctor --base origin/main
mempr --repo ./my-project --vault notes doctor --base main
```

The command checks Git, the working tree, the vault directory and whether the
base shares local history with HEAD. It prints a remedy for each failed check.
Exit code `0` means ready and `2` means a setup problem. It does not fetch,
open a database or print memory contents.

### Keep memory values out of CI logs

From this checkout, compare the current branch with a locally available base.
Use `--summary` to print a single JSON object instead of the detailed Markdown review.

```sh
mempr check --base origin/main --head HEAD --summary
```

For identical revisions, the result looks like this.

```json
{"blocked": false, "problems": 0, "warnings": 0, "added": 0, "removed": 0}
```

The last two counts measure graph triples. A warning alone passes. Exit codes are
0 for pass, 1 for blocked, and 2 for a usage or review setup error. Check the exit
code before parsing stdout. Errors on stderr can include paths or ref names.
Use a separate invocation for detailed artifacts (`--out` or `--json`), which may
contain facts, queries and source links. For machine consumers of `--json FILE`,
see the [detailed check report schema guide](docs/check-report-schema.md) and
[`schemas/check-report-v1.schema.json`](schemas/check-report-v1.schema.json).

### Run the tests

```bash
./test.sh
```

The script creates a Python virtualenv and runs the Python and JavaScript suites. The JavaScript suite can also run without npm dependencies:

```bash
node --test tests/js/*.test.mjs
```

### API keys (optional)

Nothing above needs a key, and memory-pr never calls an LLM at runtime. Two
optional environment variables exist; set them in your own shell and never
commit them:

- `GITHUB_TOKEN`: your own GitHub token, only if `mempr scan` hits GitHub's
  anonymous rate limit.
- `OPENAI_API_KEY`: only to re-run the recorded OpenAI evidence trials
  (`demo/ab/openai_repo_trial.py` and `demo/ab/openai_flask_trial.py`).
  Provider: OpenAI. Model: `gpt-5.4-mini-2026-03-17`. Both scripts accept
  `--dry-run`, which needs no key.

## What to look at

Git reports no merge conflicts for [demo PR #60](https://github.com/himanshu748/memory-pr/pull/60). The `memory-review` check reports 3 lost links and 4 lost properties. On `main`, the required check fails on the contradiction in [PR #15](https://github.com/himanshu748/memory-pr/pull/15) and passes on [PR #6](https://github.com/himanshu748/memory-pr/pull/6). Inspect the check, then reproduce the review in the [live playground](https://memory-pr.vercel.app/) without an account or API key.

[Live page](https://memory-pr.vercel.app/) ·
[Demo video](https://youtu.be/z1qjJQhkVJ0) ·
[Devpost](https://devpost.com/software/memory-pr-pull-requests-for-agent-memory) ·
Maintained by [Himanshu Kumar](https://github.com/himanshu748)

## Evidence

| Generated-PR simulation | Git alone | Git + Memory PR |
| --- | ---: | ---: |
| Wrong facts still active at the end, summed across five seeds | 21 | 1 |

300 generated PR attempts per arm across five seeds, using actual local Git merges. These are final-state totals, **not per-PR accuracy or independent agent runs**. [Raw comparison](https://github.com/himanshu748/memory-pr/blob/0610b9212543fa844a0566507c797d2ba9686f9d/docs/benchmark.json#L1-L40) · [Method and reproduction](docs/benchmarks.md#simulated-benchmark-300-pull-requests).

- **Real-source scan.** Across 50 public repositories, 154 of the 328 facts had changed values; reconstructed memory produced 154 blocking findings and passed after supersession. Run one scan with `mempr scan owner/repo --months 12`. [Replay](docs/benchmarks.md#measured-on-50-real-repositories)

  | | |
  | --- | --- |
  | Repositories read | 50 |
  | Wrong facts blocked, then 0 once superseded | 154 |

- **Held-out citation replays.** After recall began returning exact source URLs, two preregistered rounds each moved from 6/12 to 9/12 exact citations and from 6 to 3 direct reads. These are seeded deterministic replays, not independent agent behavior. [All three rounds](docs/EVIDENCE.md#held-out-replays-and-model-runs)
- **Independent OpenAI model check.** GPT‑5.4 mini scored 8/12 exact with historical memory and 10/12 with reviewed memory on locked Flask cases, a seeded-update comparison. [Protocol, raw results and cost](docs/EVIDENCE.md#independent-openai-model-run)
- **Agent trials and handoffs.** Recorded Devin and Codex runs, a four-session handoff replication and an end-to-end MCP test. [Details](docs/EVIDENCE.md#details-behind-the-readme-evidence)
- **Tests.** Current and historical pytest and JavaScript test counts are in the [evidence log](docs/EVIDENCE.md#test-count).

**Limits:** the original Devin A/B trial used one session for both arms; the 300-PR simulation uses generated proposals, not independent agent runs. Graph review checks links and recorded values; it cannot certify that external facts are true.

## Docs

- [How it works](docs/how-it-works.md): the vault schema, the review rules, why a text diff is not enough, Relate's `directory` mode
- [Check report JSON Schema](docs/check-report-schema.md): contract, forward-compatibility rules and local validation for `mempr check --json FILE`
- [Try it / backend](docs/usage.md): the browser playground, real repositories, the API and how a page draft becomes a real GitHub PR
- [Set up the GitHub Action](docs/action-setup.md) and require the memory review before merging
- [Use it from an agent](docs/agents.md): `mempr setup`, the MCP tools, the skill and the composite Action for your own repo, plus the evidence map
- [Benchmarks](docs/benchmarks.md) · [Evidence log](docs/EVIDENCE.md) · [Video script](docs/VIDEO.md)

## Optional: Neon Postgres review audit log

The hosted backend is stateless by default. It can optionally keep an audit log of hosted
review verdicts in [Neon](https://neon.com) Postgres. The memory itself stays Markdown in
git either way; Neon only records what the hosted review endpoints decided.

For `mempr serve`, see [local PostgreSQL history](docs/self-hosting.md#optional-postgresql-history).
The local server ignores the hosted settings below.

- **Off by default.** Nothing is stored unless `NEON_DATABASE_URL` (preferred) or
  `DATABASE_URL` is set in the deployment's environment. Without one, no database call is
  made and every endpoint answers as before.
- **Setup.** Create a Neon project, copy its connection string into the Vercel project's
  environment variables as `NEON_DATABASE_URL`, and redeploy. The backend creates the
  `review_logs` table on first use; [`sql/review_logs.sql`](sql/review_logs.sql) has the same
  schema if you prefer to create it yourself. It talks to Neon over Neon's HTTP SQL
  endpoint with the Python standard library, so no database driver is added.
- **What is logged.** After a successful `POST /api/review`, `GET /api/learn` or
  `POST /api/pull-requests`, one row with the endpoint, event type, verdict
  (`passed`/`blocked`), blocked and warning counts, the blocking rule ids, the time, and
  small metadata (how many earlier drafts were merged, the scanned `owner/repo`, or the
  playground pull request id). It does not store the draft, the request body, IP addresses
  or the connection string.
- **Best effort.** If Neon is slow or unreachable, the error is ignored and the review
  response is unchanged.
- **Reading the log.** `GET /api/reviews?limit=20` (1 to 100) returns the newest rows when
  Neon is configured, `{"configured": false, "reviews": []}` when it is not, and
  `configured: true` with an error message if the log cannot be read. The log is public to
  anyone who calls that endpoint.

## Disclosures

- Original project was built during the [Relate by Neo4j hackathon](https://relate.devpost.com/) (started Nov 20, 2026); no code reused from earlier projects. The original showcase and measured evidence remain available above.
- Built with AI assistance (Devin and OpenAI Codex). Separate Devin build sessions contributed the [MCP server](https://github.com/himanshu748/memory-pr/pull/4) and the [browser graph view](https://github.com/himanshu748/memory-pr/pull/5). The evidence includes recorded Devin and Codex agent runs. Third-party libraries and tools include Relate (`relate-db`, `@relate/relate-wasm`), PyYAML, the MCP Python SDK, Cytoscape.js, the Geist and Geist Mono fonts, pytest and ruff.
- The sample project is fictional. The scripted demo agents run without a model. The real-repository scan reads public files on request and stores nothing. The backend sets no cookies, has no accounts and keeps no state between requests, unless the optional Neon review audit log described above is configured.
- License: [MIT](LICENSE).
