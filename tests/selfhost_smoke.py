"""Run against an installed wheel or the Compose image, using a separate Git repository."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ["mempr", "--vault", "notes"]
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def command(*args, **kw):
    return subprocess.check_output(args, text=True, timeout=120, **kw).strip()


def request(url, path, draft=None):
    body = json.dumps({"draft": draft}).encode() if draft else None
    req = urllib.request.Request(
        url + path, data=body, headers={"Content-Type": "application/json"}
    )
    with HTTP.open(req, timeout=10) as reply:
        return reply.read()


@contextmanager
def running(repo, compose):
    env = dict(
        os.environ, MEMPR_REPO=str(repo), MEMPR_VAULT="notes", MEMPR_PORT="0", MEMPR_REF="HEAD"
    )
    env.pop("MEMPR_REVIEW_POSTGRES_URL", None)
    docker = [
        "docker",
        "compose",
        "-p",
        f"mempr-test-{os.getpid()}",
        "-f",
        str(ROOT / "compose.yaml"),
    ]
    proc = None
    try:
        if compose:
            command(*docker, "up", "-d", "--no-build", "--wait", "--wait-timeout", "90", env=env)
            port = command(*docker, "port", "memory-pr", "8619", env=env).rsplit(":", 1)[1]
            url = "http://127.0.0.1:" + port
        else:
            log = repo.parent / "service.log"
            with log.open("w") as output:
                proc = subprocess.Popen(
                    [*CLI, "serve", "--port", "0"], cwd=repo, stdout=output, env=env
                )
                for _ in range(200):
                    if proc.poll() is not None:
                        raise RuntimeError("server exited during startup")
                    if "http://" in log.read_text():
                        break
                    time.sleep(0.1)
                else:
                    raise TimeoutError("server did not start")
                url = log.read_text().strip().split()[-1]
        yield url
    finally:
        if compose:
            command(*docker, "down", "--timeout", "10", env=env)
        elif proc:
            proc.terminate()
            try:
                proc.wait(timeout=12)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                raise


def browser_check(url):
    from playwright.sync_api import expect, sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page()
        external = []

        def local_only(route):
            if route.request.url.startswith(url + "/"):
                route.continue_()
            else:
                external.append(route.request.url)
                route.abort()

        page.route("**/*", local_only)
        page.goto(url)
        page.fill("#term", "orchid")
        page.click("#search button")
        expect(page.locator("#details")).to_contain_text("orchid--database--sqlite")
        page.locator("#details button").filter(has_text="SOURCE").first.click()
        expect(page.locator("#details")).to_contain_text("design.md")
        page.click("#new")
        for key, value in {
            "entity": "orchid",
            "predicate": "database",
            "value": "mysql",
            "source": "design.md",
        }.items():
            page.fill(f'[name="{key}"]', value)
        page.click("#submit")
        expect(page.locator("#verdict")).to_contain_text("Blocked")
        download = page.locator("#download-patch")
        expect(download).to_contain_text("blocked")
        with page.expect_download() as event:
            download.click()
        assert "blocked" in event.value.suggested_filename
        assert b"BLOCKED" in event.value.path().read_bytes()
        page.fill('[name="predicate"]', "owner")
        expect(download).to_be_hidden()
        page.click("#submit")
        expect(page.locator("#verdict")).to_contain_text("Passed")
        page.click("#close")
        page.set_viewport_size({"width": 375, "height": 730})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.route("**/api/graph", lambda route: route.abort())
        page.reload()
        expect(page.locator("#error")).to_be_visible()
        assert not external
        browser.close()


def verify(repo, compose, browser):
    def git(*args):
        return command("git", *args, cwd=repo)

    def add(predicate, value, *extra):
        return command(
            *CLI,
            "add-fact",
            "--entity",
            "orchid",
            "--predicate",
            predicate,
            "--value",
            value,
            "--source",
            "design.md",
            "--agent",
            "local",
            *extra,
            cwd=repo,
        )

    def commit(message):
        git("add", ".")
        git("commit", "-qm", message)

    git("init", "-q", "-b", "main")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    (repo / "memory-rules.yaml").write_text("""- id: local-rule
  severity: block
  title: Local rule
  message: Rejected by local policy
  cypher: "MATCH (f:Fact) WHERE f.value = 'restricted' RETURN f.name AS fact"
""")
    add("database", "sqlite")
    add("backup", "nightly", "--derived-from", "orchid--database--sqlite")
    commit("seed")
    cases = [("database", "mysql", 1), ("owner", "team", 0), ("region", "restricted", 1)]
    for predicate, value, expected in cases:
        git("checkout", "-qb", predicate, "main")
        add(predicate, value)
        commit("proposal")
        check = subprocess.run(
            [*CLI, "check", "--base", "main", "--summary"],
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert check.returncode == expected, check.stderr
        assert json.loads(check.stdout)["blocked"] == bool(expected)
        git("checkout", "-q", "main")
    for attempt in range(2):
        if attempt:
            add("runtime", "second-revision")
            commit("advance main")
        revision = git("rev-parse", "HEAD")
        with running(repo, compose) as url:
            assert json.loads(request(url, "/api/health"))["revision"] == revision
            graph = request(url, "/api/graph")
            assert (b"second-revision" in graph) == bool(attempt)
            assert b"payments-api" not in graph
            assert b"orchid--database--sqlite" in request(url, "/api/recall?entity=orchid")
            assert b"orchid--backup--nightly" in request(url, "/api/search?q=sqlite")
            assert b"Memory explorer" in request(url, "/")
            for predicate, value, expected in cases:
                draft = dict(
                    entity="orchid",
                    predicate=predicate,
                    value=value,
                    agent="local",
                    source="design.md",
                )
                result = json.loads(request(url, "/api/review", draft))
                assert result["blocked"] == bool(expected)
                if value == "restricted":
                    assert "local-rule" in result["rules"]
            if browser and not attempt:
                browser_check(url)
        assert git("status", "--porcelain") == ""
        assert git("rev-parse", "HEAD") == revision
    print("Self-hosting checks passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--compose", action="store_true")
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp) / "fixture"
        repo.mkdir()
        verify(repo, args.compose, args.browser)
