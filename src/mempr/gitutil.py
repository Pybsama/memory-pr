"""Thin wrappers around the git plumbing the check needs."""

from __future__ import annotations

import io
import os
import subprocess
import tarfile
from dataclasses import dataclass
from pathlib import Path


class GitError(RuntimeError):
    pass


def git(
    repo: Path,
    *args: str,
    check: bool = True,
    env: dict[str, str] | None = None,
    input: str | None = None,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, env=env, input=input
    )
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc


def rev_parse(repo: Path, rev: str) -> str:
    return git(repo, "rev-parse", "--verify", f"{rev}^{{commit}}").stdout.strip()


def merge_base(repo: Path, a: str, b: str) -> str:
    proc = git(repo, "merge-base", a, b, check=False)
    if proc.returncode != 0:
        message = f"no common ancestor between {a!r} and {b!r}"
        if proc.returncode == 1:
            shallow = git(repo, "rev-parse", "--is-shallow-repository", check=False)
            if shallow.stdout.strip() == "true":
                message += "; this checkout is shallow. Run git fetch --unshallow and try again."
        raise GitError(message)
    return proc.stdout.strip()


@dataclass(frozen=True)
class MergeResult:
    tree: str | None
    conflicts: tuple[str, ...]


def review_objects(repo: Path, directory: Path, base: str, head: str) -> dict[str, str]:
    """Keep a merge's writes in a temporary object store, including timestamp updates."""
    # Git can refresh loose objects even in alternate stores. Pack just the history
    # reachable from the two revisions, without sharing files with the source.
    pack = directory / "pack"
    pack.mkdir(parents=True)
    env = {
        **os.environ,
        "GIT_OBJECT_DIRECTORY": str(directory),
        "GIT_ALTERNATE_OBJECT_DIRECTORIES": "",
    }
    # Use a file for alternates so paths with the platform path separator work.
    objects = git(repo, "rev-parse", "--path-format=absolute", "--git-path", "objects")
    alternates = directory / "info" / "alternates"
    alternates.parent.mkdir()
    alternates.write_bytes(os.fsencode(objects.stdout))
    git(
        repo,
        "pack-objects",
        "--quiet",
        "--revs",
        str(pack / "pack"),
        env=env,
        input=f"{base}\n{head}\n",
    )
    alternates.unlink()
    return env


def _conflict_paths(paths: list[bytes], vault: str | None) -> tuple[str, ...]:
    if vault is not None:
        # Escaping a non-UTF-8 byte can make a different directory look like the vault.
        prefix = (vault + "/").encode("utf-8", "surrogateescape")
        paths = [path for path in paths if path.startswith(prefix)] or paths
    # Keep literal names unchanged if a byte and its escape would look identical.
    used = set(paths)
    labels = []
    for path in paths:
        name = path.decode("utf-8", "backslashreplace")
        if name.encode() != path:
            while name.encode() in used:
                name += " [non-UTF-8]"
            used.add(name.encode())
        labels.append(name)
    return tuple(labels)


def merge_tree(
    repo: Path,
    base: str,
    head: str,
    *,
    env: dict[str, str] | None = None,
    vault: str | None = None,
) -> MergeResult:
    """Merge `head` into `base` the way git would, without touching the work tree."""
    # Read literal paths, including embedded newlines, before filtering by the vault prefix.
    args = ["merge-tree", "--write-tree", "--name-only", "-z", "--no-messages", base, head]
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, env=env)
    tree, *paths = proc.stdout.rstrip(b"\0").split(b"\0")
    if proc.returncode == 0:
        return MergeResult(tree=tree.decode("ascii"), conflicts=())
    if proc.returncode == 1:
        return MergeResult(tree=None, conflicts=_conflict_paths(paths, vault))
    detail = proc.stderr.decode(errors="replace").strip()
    raise GitError(f"git merge-tree --write-tree failed (it needs git 2.38+): {detail}")


def has_directory(
    repo: Path, treeish: str, subdir: str, *, env: dict[str, str] | None = None
) -> bool:
    listing = git(
        repo, "ls-tree", "-d", "--name-only", treeish, "--", subdir, env=env
    ).stdout.strip()
    return bool(listing)


def export_tree(
    repo: Path, treeish: str, subdir: str, dest: Path, *, env: dict[str, str] | None = None
) -> Path:
    """Write `subdir` as it is at `treeish` into `dest`; returns the exported vault path."""
    out = dest / subdir
    if not has_directory(repo, treeish, subdir, env=env):
        out.mkdir(parents=True, exist_ok=True)
        return out
    proc = subprocess.run(
        ["git", "-C", str(repo), "archive", "--format=tar", treeish, subdir],
        capture_output=True,
        env=env,
    )
    if proc.returncode != 0:
        raise GitError(f"git archive {treeish} failed: {proc.stderr.decode().strip()}")
    with tarfile.open(fileobj=io.BytesIO(proc.stdout)) as tar:
        tar.extractall(dest, filter="data")
    return out


def read_file(repo: Path, rev: str, path: str) -> str | None:
    """The file's text at `rev`, or None when it does not exist there."""
    proc = git(repo, "show", f"{rev}:{path}", check=False)
    return proc.stdout if proc.returncode == 0 else None
