# Your first review in a local Git repository

[Back to README](../README.md) · [GitHub Action setup](action-setup.md)

Try the complete workflow before you add a GitHub Action or configure an agent.
You'll make a disposable repository representing a service, record its runtime
as memory, review an uncorrected upgrade, and then fix the memory. Nothing is
uploaded, and none of these commands touches an existing project's branches.

Use Python 3.10+, Git 2.38+ and a POSIX shell (for example Bash or zsh). The
commands below were exercised with the published `mempr` 0.1.3 release. Only
installation needs internet access; the review and recall need no model key,
GitHub token, Docker, or remote database. The example facts are synthetic.

## 1. Create an isolated workspace and seed the memory

```sh
workspace=$(mktemp -d)
cd "$workspace"
python3 -m venv .venv
. .venv/bin/activate
python -m pip install mempr==0.1.3
mempr --version

mkdir sample-project
cd sample-project
git init -b main
git config user.name 'Memory tutorial'
git config user.email tutorial@example.invalid
cat > .gitignore <<'IGNORE'
/memory/**/.relate/
/memory/**/.relate.lock
/memory/**/.relate.writer
/memory/**/.cypherlite.*
/memory/**/index.md
/memory/log.md
IGNORE
printf 'runtime=python-3.11\n' > service.conf
git add .gitignore service.conf
git commit -m 'Seed config'
mempr add-fact --entity example-service --predicate runtime --value python-3.11 \
  --agent tutorial --source "git:$(git rev-parse HEAD):service.conf"
git add memory/
git diff --cached --name-only
git commit -m 'Seed reviewed memory'
```

The staged list should contain four graph notes under `memory/`: an agent, an
entity, a fact, and a source. The `.gitignore` excludes Relate's engine state,
locks and regenerated index/log views, not the graph notes. For an existing repo,
append the ignore lines instead of overwriting its file. If a generated file is
already tracked, ignoring it won't untrack it. Review the staged list.

Here `git:<commit>:service.conf` records the exact committed local file; it is a
source identifier, not a remote URL. In a shared repo you can instead use the
actual GitHub URL at its immutable commit.

```sh
mempr check --base main --head HEAD
mempr recall example-service
```

Expect `Memory review: passed` and a current runtime of `python-3.11`, with the
source identifier and author. Reviews inspect commits (not unstaged changes).

## 2. Propose a change without declaring what it replaces

```sh
git switch -c agent/upgrade-runtime
printf 'runtime=python-3.12\n' > service.conf
git add service.conf
git commit -m 'Upgrade runtime'
new_source="git:$(git rev-parse HEAD):service.conf"
mempr add-fact --entity example-service --predicate runtime --value python-3.12 \
  --agent tutorial --source "$new_source"
git add memory/
git commit -m 'Propose new runtime fact'
mempr check --base main --head HEAD
```

Expect `Memory review: blocked (1 problem)` and a finding describing the two
active runtime values. This is intentional: the review exits with status `1`.
If you run the blocks from a shell or script using `set -e`, run this expected
failing check separately. Exit `2` indicates a setup error, not a graph finding.

## 3. Keep the evidence, supersede the obsolete fact

```sh
mempr add-fact --entity example-service --predicate runtime --value python-3.12 \
  --agent tutorial --source "$new_source" \
  --supersedes example-service--runtime--python-3-11
git add memory/
git commit -m 'Supersede old runtime fact'
mempr check --base main --head HEAD
mempr recall example-service
git status --short
```

Expect `Memory review: passed` (exit `0`), recall of only the new `python-3.12`
value with its new source, and a clean working tree. The old note is still
tracked, so the replacement and its history remain inspectable. The `main`
branch has not moved; no remote is configured and no pull request was opened.

## Next steps

- For a real project, use the actual values and source files, preserve your Git
  identity and repository settings, and use a branch for proposed memory changes.
- [Enable a required review in GitHub](action-setup.md) once you can reproduce
  the expected passing and blocked reviews on your own repository.
- [Connect a coding agent](agents.md) when you are ready to make reviewed memory
  part of its workflow.
- Some commands in the other docs are from the development branch (for example
  `serve`, `explain`, `check --summary`). For those, install a current checkout
  rather than assuming that the same version number on PyPI includes them.
