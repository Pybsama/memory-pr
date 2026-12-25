"""Single-operator HTTP service for a pinned, local Git snapshot."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import metadata, resources
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import agentapi, gitutil, playground
from .check import review_vaults
from .export import graph_dict
from .rules import Rule, load_rules
from .search import search
from .vault import load, note_files
from .web import HttpError, read_json

ASSETS = {
    "/": ("index.html", "text/html"),
    "/local.js": ("local.js", "text/javascript"),
    "/local.css": ("local.css", "text/css"),
}


@dataclass(frozen=True)
class Snapshot:
    directory: Path
    revision: str
    vault: str
    rules: list[Rule]
    graph: dict


@contextmanager
def snapshot(repo: Path, vault: str, ref: str = "HEAD") -> Iterator[Snapshot]:
    if (
        not vault
        or vault.startswith(("-", ":"))
        or any(part in ("", ".", "..") for part in vault.split("/"))
        or Path(vault).is_absolute()
        or any(c in vault for c in "\\*?[]")
    ):
        raise ValueError("vault must be a literal directory relative to the repository root")
    if not ref or ref.startswith("-"):
        raise ValueError("provide a local Git ref")
    sha = gitutil.rev_parse(repo, ref)
    if not gitutil.has_directory(repo, sha, vault):
        raise ValueError(f"no committed vault at {vault!r} in {sha[:12]}")
    entries = gitutil.git(repo, "ls-tree", "-r", "-z", sha, "--", vault, "memory-rules.yaml")
    if any(line.startswith(("120000 ", "160000 ")) for line in entries.stdout.split("\0")):
        raise ValueError(
            "use regular files for vault notes and rules, without symlinks or submodules"
        )
    rules = load_rules(gitutil.read_file(repo, sha, "memory-rules.yaml"))
    with tempfile.TemporaryDirectory(prefix="mempr-serve-") as tmp:
        path = gitutil.export_tree(repo, sha, vault, Path(tmp))
        if not path.is_dir():
            raise ValueError("vault missing from Git archive, check export-ignore attributes")
        graph = graph_dict(load(path), {})
        yield Snapshot(path, sha, vault, rules, graph)


def _stage_notes(before: Path, after: Path, left: Path, right: Path) -> None:
    """Stage changed Markdown only, preserving the exact bytes git apply needs."""
    left.mkdir(parents=True)
    right.mkdir(parents=True)
    paths = {note.relative_to(tree) for tree in (before, after) for note in note_files(tree)}
    for rel in paths:
        old = (before / rel).read_bytes() if (before / rel).is_file() else None
        new = (after / rel).read_bytes() if (after / rel).is_file() else None
        # Relate can normalize CRLF or add a final newline to an untouched note.
        if old == new or (
            old is not None and new is not None and old.splitlines() == new.splitlines()
        ):
            continue
        for directory, data in ((left, old), (right, new)):
            if data is not None:
                (directory / rel).parent.mkdir(parents=True, exist_ok=True)
                (directory / rel).write_bytes(data)


def _patch(state: Snapshot, body: object) -> dict:
    """Diff only the reviewed notes. Git sees only the two temporary directories."""
    if isinstance(body, dict) and body.get("merged"):
        raise playground.BadDraft("patches must start at the displayed revision")
    with playground.draft_vaults(body, state.directory) as (before, after):
        review = review_vaults(before, after, state.rules)
        with tempfile.TemporaryDirectory(prefix="mempr-patch-") as tmp:
            root = Path(tmp)
            # These names supply the two prefixes stripped by git apply. Exclude Relate indexes.
            _stage_notes(before, after, root / "a" / state.vault, root / "b" / state.vault)
            diff = subprocess.run(
                [
                    "git",
                    "diff",
                    "--no-index",
                    "--no-prefix",
                    "--no-renames",
                    "--no-ext-diff",
                    "--no-textconv",
                    "--",
                    "a",
                    "b",
                ],
                cwd=root,
                capture_output=True,
                env={
                    "PATH": os.environ["PATH"],
                    "HOME": tmp,
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_CONFIG_GLOBAL": os.devnull,
                    "GIT_ATTR_NOSYSTEM": "1",
                    "GIT_CEILING_DIRECTORIES": str(root.parent),
                },
            )
    if diff.returncode == 0:
        raise playground.BadDraft("this draft makes no Markdown changes")
    if diff.returncode != 1 or not diff.stdout:
        raise gitutil.GitError("could not generate the patch")
    verdict = "BLOCKED" if review.blocked else "PASSED"
    header = (
        f"# memory-pr {verdict} against {state.revision}\n# Run mempr check before merging.\n\n"
    )
    return {
        "patch": header + diff.stdout.decode("utf-8"),
        "blocked": review.blocked,
        "problems": review.problem_count,
    }


def make_server(state: Snapshot, host: str, port: int) -> ThreadingHTTPServer:
    # Relate's Markdown context temporarily sets a process-wide environment variable.
    engine = threading.Lock()
    info = {"revision": state.revision, "vault": state.vault}
    health = dict(
        info,
        ok=True,
        relate=metadata.version("relate-db"),
        notes=len(state.graph["nodes"]),
        facts=sum(n["label"] == "Fact" for n in state.graph["nodes"]),
    )

    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def log_message(self, *args):
            pass  # request URLs can contain private entity names

        def respond(self, status, value, mime="application/json"):
            data = value if isinstance(value, bytes) else json.dumps(value).encode()
            self.send_response(status)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; frame-ancestors 'none'; base-uri 'none'",
            )
            self.end_headers()
            self.wfile.write(data)

        def dispatch(self):
            authority = self.headers.get("Host", "")
            if (
                authority.split(":")[0] not in ("127.0.0.1", "localhost")
                or self.headers.get("Origin", "http://" + authority) != "http://" + authority
            ):
                raise HttpError(403, "local requests only")
            url = urlsplit(self.path)
            path = url.path
            if self.command == "POST":
                if path not in ("/api/review", "/api/patch"):
                    raise HttpError(404, "unknown endpoint")
                if self.headers.get_content_type() != "application/json":
                    raise HttpError(415, "send application/json")
                if path == "/api/patch" and "If-Match" not in self.headers:
                    raise HttpError(428, "send the displayed revision in If-Match")
                if self.headers.get("If-Match", state.revision) != state.revision:
                    raise HttpError(412, "revision changed, reload the page")
                body = read_json(self.headers, self.rfile)
                with engine:
                    if path == "/api/patch":
                        result = _patch(state, body)
                    else:
                        result = playground.review_request(body, state.directory, state.rules)
                return self.respond(200, {**result, **info})
            if path in ASSETS:
                name, mime = ASSETS[path]
                return self.respond(
                    200,
                    resources.files("mempr").joinpath("local").joinpath(name).read_bytes(),
                    mime,
                )
            if path == "/api/health":
                return self.respond(200, health)
            if path == "/api/graph":
                return self.respond(200, {**state.graph, **info})
            params = parse_qs(url.query)
            with engine:
                if path == "/api/recall":
                    result = agentapi.recall_entity(
                        state.directory, params.get("entity", [None])[0]
                    )
                elif path == "/api/search":
                    result = search(state.directory, params.get("q", [""])[0])
                else:
                    raise HttpError(404, "unknown endpoint")
            self.respond(200, {**result, **info})

        def do_GET(self):
            try:
                self.dispatch()
            except (HttpError, agentapi.BadRequest) as exc:
                self.respond(exc.status, {"error": str(exc)})
            except playground.BadDraft as exc:
                self.respond(422, {"error": str(exc)})
            except (ConnectionError, TimeoutError):
                return
            except Exception:
                self.respond(500, {"error": "could not process local memory"})

        do_POST = do_GET

    class Server(ThreadingHTTPServer):
        daemon_threads = False  # finish active requests before snapshot cleanup

    return Server((host, port), Handler)


def run(args) -> int:
    if not 0 <= args.port <= 65535:
        print("mempr serve: port must be in 0..65535", file=sys.stderr)
        return 2

    def stop(*_):
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGTERM, stop)
    try:
        with snapshot(Path(args.repo).resolve(), args.vault, args.ref) as state:
            with make_server(state, args.host, args.port) as server:
                print(
                    f"Serving {state.vault} at {state.revision[:12]} on "
                    f"http://{args.host}:{server.server_port}",
                    flush=True,
                )
                server.serve_forever()
    except KeyboardInterrupt:
        return 0
    except (ValueError, OSError, gitutil.GitError) as exc:
        print(f"mempr serve: {exc}", file=sys.stderr)
        return 2
    finally:
        signal.signal(signal.SIGTERM, previous)
    return 0
