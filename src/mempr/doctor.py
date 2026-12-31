"""Read-only checks for the prerequisites of a local memory review."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from . import gitutil


def _git_version() -> bool:
    try:
        version = gitutil.git(Path.cwd(), "--version").stdout
    except (OSError, gitutil.GitError):
        return False
    match = re.search(r"(\d+)\.(\d+)", version)
    return bool(match and (int(match[1]), int(match[2])) >= (2, 38))


def diagnose(repo: Path, vault: str, base: str) -> int:
    """Print one outcome per check, without printing paths, Git errors or vault data."""
    ready = True

    def report(name: str, ok: bool, detail: str, remedy: str) -> None:
        nonlocal ready
        print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}")
        if not ok:
            print(f"  Remedy: {remedy}")
            ready = False

    def probe(*args: str) -> str:
        # Don't let object lookups populate a partial clone, or expose Git diagnostics.
        try:
            result = subprocess.run(
                ["git", "-C", str(repo), *args],
                capture_output=True,
                env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"},
            )
        except OSError:
            return ""
        return (
            result.stdout.decode("ascii", errors="ignore").strip() if result.returncode == 0 else ""
        )

    git_ok = _git_version()
    report("git", git_ok, "Git 2.38 or newer", "Install Git 2.38+ and make git available on PATH.")
    checkout = git_ok and probe("rev-parse", "--is-inside-work-tree") == "true"
    report("repo", checkout, "Git working tree", "Use --repo to select a local Git checkout.")

    path = repo / vault
    try:
        readable = path.is_dir() and os.access(path, os.R_OK | os.X_OK)
    except OSError:
        readable = False
    report(
        "vault", readable, "Readable vault directory", "Use --vault to select an existing folder."
    )

    common = False
    remedy = "Pass a locally available commit that shares history with HEAD using --base REF."
    if checkout:
        commit = probe("rev-parse", "--verify", "--end-of-options", f"{base}^{{commit}}")
        common = bool(commit and probe("merge-base", commit, "HEAD"))
        if not common and probe("rev-parse", "--is-shallow-repository") == "true":
            remedy = "This clone is shallow. Use a full checkout or select a local --base REF."
    else:
        remedy = "Check Git and --repo first, then retry with --base REF."
    report("base", common, "Base ref shares history with HEAD", remedy)
    return 0 if ready else 2
