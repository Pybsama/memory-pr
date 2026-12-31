# Use it from an agent

[Back to README](../README.md)

One command, run in the repository that holds `memory/`:

```bash
mempr setup            # or: --agent claude / cursor / codex
```

It adds the MCP server below to `.mcp.json` (Claude Code) and `.cursor/mcp.json` (Cursor),
copies the [skill](#a-skill-for-coding-agents) into `.claude/skills/`, prints the
`codex mcp add` line for Codex, and adds a Claude Code `PreToolUse` hook: before an agent
edits a file, `mempr hook` recalls what the memory knows about the entity the file belongs
to (`services/payments-api/db.go` gets the `payments-api` facts, each with its source) and
hands it to the agent as context. The hook never blocks an edit, and says nothing when
nothing is known. Existing entries in those files are kept; running it twice changes
nothing.

To see what it would touch first, add `--dry-run`. It lists each file as `create`,
`update` or `unchanged`, with its path relative to the repository, prints the Codex line,
and writes nothing. It never prints what is already in those files. If one of them is not
valid JSON, setup and the preview both stop with exit code 2 and name the file, without
changing any file.

To configure it by hand instead:

`mempr mcp` is an [MCP](https://modelcontextprotocol.io) server over stdio, so Claude Code,
Cursor, Devin or any other MCP client can use the memory while it works. Add it to the
client's MCP config (`.mcp.json` for Claude Code, `.cursor/mcp.json` for Cursor), with the
path of the repository that holds `memory/`:

```json
{
  "mcpServers": {
    "memory": {
      "command": "uvx",
      "args": [
        "mempr", "--repo", "/absolute/path/to/your/repo", "mcp"
      ]
    }
  }
}
```

With `mempr` already installed, the command is `mempr --repo /absolute/path/to/your/repo mcp`
(Claude Code: `claude mcp add memory -- mempr --repo "$PWD" mcp`).

### Read-only clients

For a mounted vault, append `"--read-only"` after `"mcp"` in the client's
`args` list. For example, to read a checked-out repository and review
proposals against its local `main` branch, run

```sh
mempr --repo /absolute/path/to/your/repo mcp --read-only --base main
```

The server offers `recall`, `search`, `explain_fact`, `query` and `review`.
It does not register `propose_fact` or `retract_fact`. Reads still use the
working tree unless you specify `--read-ref` or pass a tool-level `ref`.
Review uses temporary storage for Git merge objects. The referenced revisions
must be available locally. No remote credentials are needed.

### Default tools

| Tool | What the agent gets |
| --- | --- |
| `recall` | The current facts about an entity, each with its sources and authors. For an entity the memory does not know, the answer is "Nothing known ... Do not guess", not an empty list to fill in. |
| `search` | A keyword match (entity, predicate, value, statement, source path) plus the facts up to 6 hops along `DERIVED_FROM`. Use it when the entity name is not known. No model and no API key. The answer includes the Cypher. |
| `explain_fact` | The sources and authors of one exact fact ID, its recorded status, and its direct replacements and derivations in both directions. Includes facts omitted by recall. |
| `query` | The rows of a read-only Cypher query. Writing clauses are refused, and the query runs on a throwaway copy of the files. |
| `propose_fact` | One fact, written with `mempr.memory.add_fact` and committed on a new branch, plus the review of that branch. `open_pull_request: true` also pushes it and opens the pull request with `gh`. |
| `retract_fact` | The same for a retraction. |
| `review` | The review of any branch against a base: the result of `mempr check` as JSON, and the comment text. |

An agent cannot write to the memory directly. A proposal is committed on an `agent/*`
branch in a temporary git worktree, so the branch you have checked out, your working tree and `main` do not move.
When the review blocks a proposal, the agent reads why and sends the fix with the same
`branch`. With `open_pull_request: true`, the fix is pushed and the tool returns the
existing open pull request's URL. The fact becomes shared memory when the pull request
is merged.
`--base` sets the branch proposals start from and are reviewed against (default
`origin/main`).

### Read from the reviewed branch

Run the MCP server with `--read-ref origin/main` when agents work in feature
checkouts of a repository with a protected `main`:

```bash
mempr --repo /absolute/path/to/your/repo mcp --read-ref origin/main
```

`recall`, `search`, `explain_fact`, and `query` then read the reviewed ref by default, even when
the current checkout holds an open proposal. The server resolves the ref on
every call. Run `git fetch origin` as part of your usual update to pick up merges.
An explicit tool argument such as `ref: "agent/example"` previews a proposal.
A missing configured ref reports an error. Without `--read-ref`, those tools
read the current working tree by default.

Git-backed reads return `snapshot.ref` and `snapshot.commit`, including when
no facts match. To keep a multi-call investigation reproducible, record the first
result's `snapshot.commit` and pass that SHA as `ref` to later `recall`, `search`,
`explain_fact`, or `query` calls. The branch may advance, but those calls still read the same
vault. Working-tree reads do not include a snapshot SHA: uncommitted files can
differ from `HEAD`.

For example, when a review names an obsolete fact, call `explain_fact` with
that ID and the proposal's revision. `returned_by_recall` tells you whether the
fact is still current for recall; `superseded_by` and `used_by` show the direct
replacement and dependent facts, with their recorded statuses. This reads what
the graph records at that revision; it does not recheck any external source.

The [end-to-end MCP test](../tests/test_mcp.py) opens a contradictory proposal
and checks out its branch. A client reading the reviewed ref still sees the old
shared fact. The same client sees the new fact and source after the agent adds a
`SUPERSEDES` link, retracts the obsolete derivation, and the corrected branch is
merged. Run that test with `pytest -q tests/test_mcp.py -k reviewed_ref_controls`.

### A skill for coding agents

[`.claude/skills/memory-pr/SKILL.md`](../.claude/skills/memory-pr/SKILL.md) is an
[Agent Skill](https://agentskills.io) that teaches a coding agent the habit: recall before
assuming, never edit `memory/` on the main branch, propose every fact with its source on
a branch, and fix what the review blocks. It works with the MCP server or with the plain
`mempr` commands. Copy the folder into your repository's `.claude/skills/` (Claude Code)
or wherever your agent reads skills from.

## Use it in your own repository

The [GitHub Action setup guide](action-setup.md) has the workflow, the branch
protection steps, and the commands to run a first passing and blocked review.

## For judges

| Criterion | Where to see it |
| --- | --- |
| Relate and connected context (30) | The store is the Markdown vault [`memory/`](../memory/), opened by Relate in `directory` mode; facts link to the entity they are `ABOUT`, the agent they are `ASSERTED_BY`, their `SOURCE`, and the facts they `SUPERSEDES` or are `DERIVED_FROM`. Every review rule is Cypher ([`default_rules.yaml`](../src/mempr/default_rules.yaml)), including a 1–6 hop contradiction and a retracted-source chain, and the check comment prints the query. `mempr search` is a keyword match plus that same hop. The rules run in CI, on the server and in the page (WebAssembly). [`bench/real-memory/`](../bench/real-memory/) is a second store: 590 real facts from 50 public repositories. |
| Functionality and completeness (25) | A [required GitHub check](action-setup.md) that blocks pull requests [#15](https://github.com/himanshu748/memory-pr/pull/15) and passes [#6](https://github.com/himanshu748/memory-pr/pull/6), an [MCP server](#use-it-from-an-agent), a [backend](usage.md#backend), and the [live playground](https://memory-pr.vercel.app/). [Test runs](EVIDENCE.md#test-count). |
| Usefulness (20) | [On 50 popular public repositories](benchmarks.md#measured-on-50-real-repositories), 154 of the 328 facts learned a year ago had changed. The check blocks all 154 until superseded. The [sequential Devin trial](EVIDENCE.md#real-agent-run-ab) produced two different proposals. In the [independent Codex trial](EVIDENCE.md#fresh-independent-agent-trial), both agents checked the project and chose MongoDB despite recalling different facts. |
| Documentation and reproducibility (15) | [`./quickstart.sh`](../quickstart.sh) serves the playground with no install. [`./test.sh`](../test.sh) creates a virtualenv and runs the Python tests and `node --test tests/js/*.test.mjs` (no `npm install`, no Docker, no API key). Both measurements are rerun by one command each, and their raw numbers are committed in [`docs/`](.). |
| Creativity (10) | The thing under review is the merge git calls clean. A new note about a different entity can contradict a fact three hops back, and the comment shows the Cypher that caught it ([why a text diff is not enough](how-it-works.md#why-a-text-diff-is-not-enough)). |
