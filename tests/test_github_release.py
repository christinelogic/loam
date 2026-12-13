#!/usr/bin/env python3
"""Tests for publishing GitHub Releases automatically on every Loam release."""

from __future__ import annotations

import http.server
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="test-github-release-"))
os.environ["LOAM_ATTENTION_DIR"] = str(TMP / "attention")

sys.path.insert(0, str(ROOT / "lib"))
import loam_claim_start  # noqa: E402
import loam_engineer as eng  # noqa: E402
import loam_github_release as ghr  # noqa: E402
import loam_lock  # noqa: E402
import loam_marketplace_pin as pin  # noqa: E402
import loam_offline  # noqa: E402
import loam_signing as sg  # noqa: E402
import loam_worktree as wt  # noqa: E402

FAILURES = 0


def check(label: str, got, want) -> None:
    global FAILURES  # noqa: PLW0603
    ok = got == want
    FAILURES += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}"
          + ("" if ok else f"\n      got  {got!r}\n      want {want!r}"))


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=Ada Lovelace",
         "-c", "user.email=1815+ada@users.noreply.github.com", *args],
        capture_output=True, text=True, check=True,
    ).stdout.strip()


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def sample_notes(version: str, extra: str = "") -> str:
    return (
        f"# Loam {version}\n\n"
        "## For your agent\n\n"
        f"- **Small · Everyone.** **Release {version} change.** Plain note.{extra}\n\n"
        "## In the app\n\n"
        "### Small\n\n"
        f"- **Release {version} change** — Short app note.\n"
    )


class FakeGitHub:
    """In-memory mock of GitHub REST endpoints used by publish_release."""

    def __init__(self, *, tags: set[str] | None = None,
                 existing: dict[str, dict] | None = None,
                 user: dict | None = None,
                 user_error: str | None = None,
                 post_error: str | None = None,
                 race_422: bool = False):
        self.tags = set(tags or ())
        self.releases: dict[str, dict] = dict(existing or {})
        self.user = ({"id": 1815, "login": "ada", "type": "User", "name": "Ada Lovelace"}
                     if user is None else user)
        self.user_error = user_error
        self.post_error = post_error
        self.race_422 = race_422
        self.created_payloads: list[dict] = []
        self.calls: list[tuple[str, str]] = []

    def __call__(self, method: str, path: str, body=None, ok=(200, 201, 204)):
        self.calls.append((method, path))
        if method == "GET" and path == "/user":
            if self.user_error:
                raise ghr.ReleasePublishError(self.user_error)
            return 200, dict(self.user)
        if method == "GET" and "/releases/tags/" in path:
            tag = path.rsplit("/releases/tags/", 1)[1]
            if tag in self.releases:
                return 200, dict(self.releases[tag])
            if 404 in ok:
                return 404, {"message": "Not Found"}
            raise ghr.ReleasePublishError(f"404 release {tag}")
        if method == "GET" and "/git/ref/tags/" in path:
            tag = path.rsplit("/git/ref/tags/", 1)[1]
            if tag in self.tags:
                return 200, {"ref": f"refs/tags/{tag}"}
            if 404 in ok:
                return 404, {"message": "Not Found"}
            raise ghr.ReleasePublishError(f"404 ref {tag}")
        if method == "POST" and path.endswith("/releases"):
            if self.post_error:
                raise ghr.ReleasePublishError(self.post_error)
            self.created_payloads.append(dict(body))
            tag = body["tag_name"]
            if self.race_422:
                self.releases[tag] = {
                    "id": 99,
                    "tag_name": tag,
                    "name": f"Loam {tag}",
                    "html_url": f"https://github.com/loamhq/loam/releases/tag/{tag}",
                }
                return 422, {"message": "Validation Failed"}
            rel = {
                "id": 100 + len(self.releases),
                "tag_name": tag,
                "name": body["name"],
                "body": body["body"],
                "draft": body["draft"],
                "prerelease": body["prerelease"],
                "make_latest": body["make_latest"],
                "html_url": f"https://github.com/loamhq/loam/releases/tag/{tag}",
                "author": {"login": self.user.get("login", "ada")},
            }
            self.releases[tag] = rel
            return 201, dict(rel)
        raise AssertionError(f"unexpected call: {method} {path}")


def start_loopback_github(state: dict):
    """Run a loopback HTTP server standing in for api.github.com."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _send(self, code: int, payload: dict):
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _check_auth(self) -> bool:
            auth = self.headers.get("Authorization", "")
            state["auth_headers"].append(auth)
            if auth == f"Bearer {state['expired_token']}":
                self._send(401, {"message": "Bad credentials"})
                return False
            if auth not in {f"Bearer {t}" for t in state["valid_tokens"]}:
                self._send(401, {"message": "Bad credentials"})
                return False
            return True

        def do_GET(self):
            if not self._check_auth():
                return
            if self.path == "/user":
                self._send(200, {"id": 1815, "login": "ada", "type": "User", "name": "Ada Lovelace"})
                return
            if "/releases/tags/" in self.path:
                tag = self.path.rsplit("/releases/tags/", 1)[1]
                if tag in state["releases"]:
                    self._send(200, state["releases"][tag])
                else:
                    self._send(404, {"message": "Not Found"})
                return
            if "/git/ref/tags/" in self.path:
                tag = self.path.rsplit("/git/ref/tags/", 1)[1]
                if tag in state["tags"]:
                    self._send(200, {"ref": f"refs/tags/{tag}"})
                else:
                    self._send(404, {"message": "Not Found"})
                return
            self._send(404, {"message": "Not Found"})

        def do_POST(self):
            if not self._check_auth():
                return
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            if self.path.endswith("/releases"):
                tag = body["tag_name"]
                state["created"].append(body)
                rel = {
                    "id": 7,
                    "tag_name": tag,
                    "name": body["name"],
                    "body": body["body"],
                    "html_url": f"https://github.com/loamhq/loam/releases/tag/{tag}",
                    "author": {"login": "ada"},
                }
                state["releases"][tag] = rel
                self._send(201, rel)
                return
            self._send(404, {"message": "Not Found"})

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def load_sign_release_module():
    path = ROOT / "bin" / "sign-release"
    loader = importlib.machinery.SourceFileLoader("loam_sign_release_bin", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


saved_wt = (wt.WORKTREES, loam_lock.LOCK_DIR)
saved_api = ghr.API
wt.WORKTREES = TMP / "worktrees"
loam_lock.LOCK_DIR = TMP / "locks"
os.environ.pop(loam_lock.LIVE_HELD_VAR, None)

try:
    # -- Build a real local git repository with tagged release notes ----------------
    repo = TMP / "loam-repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    notes_at_tag = sample_notes("0.2.99", extra=" Exact tagged text.")
    write(repo / "manifest.json", json.dumps({"version": "0.2.99"}) + "\n")
    write(repo / "docs/releases/0.2.99.md", notes_at_tag)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Release 0.2.99")
    tag_sha = git(repo, "rev-parse", "HEAD")
    git(repo, "tag", "-a", "0.2.99", "-m", "Loam 0.2.99", tag_sha)

    # Mutate docs/releases/0.2.99.md both in a newer commit AND in the working tree
    # to prove publish_release reads strictly from the tagged commit, not HEAD or disk.
    write(repo / "docs/releases/0.2.99.md", "# Edited after tag\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Later unrelated commit")
    write(repo / "docs/releases/0.2.99.md", "# Uncommitted working tree edit\n")

    # -- 1. Happy path: exact body from tag, title "Loam <ver>", Latest set ---------
    fg_ok = FakeGitHub(tags={"0.2.99"})
    res_ok = ghr.publish_release(repo, "0.2.99", tag_sha, api=fg_ok)
    check("happy path publishes release with exact notes at tag and Latest set",
          (res_ok["state"], res_ok["title"], res_ok["author"],
           len(fg_ok.created_payloads),
           fg_ok.created_payloads[0]["tag_name"],
           fg_ok.created_payloads[0]["name"],
           fg_ok.created_payloads[0]["body"],
           fg_ok.created_payloads[0]["make_latest"],
           fg_ok.created_payloads[0]["draft"],
           fg_ok.created_payloads[0]["prerelease"]),
          ("published", "Loam 0.2.99", "ada", 1,
           "0.2.99", "Loam 0.2.99", notes_at_tag, "true", False, False))

    # -- 2. Idempotency: existing release is skipped cleanly with no POST -----------
    fg_exists = FakeGitHub(
        tags={"0.2.99"},
        existing={"0.2.99": {
            "id": 1, "tag_name": "0.2.99", "name": "Loam 0.2.99",
            "html_url": "https://github.com/loamhq/loam/releases/tag/0.2.99",
        }},
    )
    res_exists = ghr.publish_release(repo, "0.2.99", tag_sha, api=fg_exists)
    check("existing release is skipped without duplicating or failing",
          (res_exists["state"], res_exists["url"], len(fg_exists.created_payloads)),
          ("exists", "https://github.com/loamhq/loam/releases/tag/0.2.99", 0))

    # Concurrent 422 race resolves cleanly to exists too.
    fg_race = FakeGitHub(tags={"0.2.99"}, race_422=True)
    res_race = ghr.publish_release(repo, "0.2.99", tag_sha, api=fg_race)
    check("concurrent 422 race resolves idempotently to exists",
          res_race["state"], "exists")

    # -- 3. Remote tag verification (--verify-tag equivalent) -----------------------
    fg_notag = FakeGitHub(tags=set())
    res_notag = ghr.publish_release(repo, "0.2.99", tag_sha, api=fg_notag)
    check("missing remote tag refuses to create a release",
          (res_notag["state"], "not found" in res_notag["detail"], len(fg_notag.created_payloads)),
          ("failed", True, 0))

    # -- 4. Owner's name rule: bot/app tokens are refused ---------------------------
    fg_bot = FakeGitHub(tags={"0.2.99"}, user={"id": 1, "login": "loam-app[bot]", "type": "Bot"})
    res_bot = ghr.publish_release(repo, "0.2.99", tag_sha, api=fg_bot)
    check("bot account is refused before creating release",
          (res_bot["state"], "non-user account" in res_bot["detail"], len(fg_bot.created_payloads)),
          ("failed", True, 0))

    fg_inst = FakeGitHub(tags={"0.2.99"},
                         user_error="GitHub GET /user failed (403): Resource not accessible by integration")
    res_inst = ghr.publish_release(repo, "0.2.99", tag_sha, api=fg_inst)
    check("installation token failing /user is refused before creating release",
          (res_inst["state"], "403" in res_inst["detail"], len(fg_inst.created_payloads)),
          ("failed", True, 0))

    # -- 5. Validation & dry run ----------------------------------------------------
    check("invalid semver tag is rejected",
          ghr.publish_release(repo, "main", api=FakeGitHub())["state"], "failed")
    fg_dry = FakeGitHub(tags={"0.2.99"})
    res_dry = ghr.publish_release(repo, "0.2.99", tag_sha, dry_run=True, api=fg_dry)
    check("dry_run returns exact body and makes no POST",
          (res_dry["state"], res_dry["body"] == notes_at_tag, len(fg_dry.created_payloads)),
          ("dry_run", True, 0))

    # -- 6. Real loopback HTTP: app user token 401 refresh + mocked `gh` fallback ---
    state = {
        "expired_token": "tok-expired",
        "valid_tokens": {"tok-refreshed", "tok-from-gh"},
        "tags": {"0.2.99"},
        "releases": {},
        "created": [],
        "auth_headers": [],
    }
    srv, base_url = start_loopback_github(state)
    try:
        ghr.API = base_url

        # 6a. loam_github_app user token hits 401 once, refreshes, and publishes.
        app_calls = []

        def fake_app_token(repository, *, force_refresh=False):
            app_calls.append((repository, force_refresh))
            return ("tok-refreshed" if force_refresh else "tok-expired"), True

        with patch.object(ghr, "_app_user_token", side_effect=fake_app_token):
            res_refresh = ghr.publish_release(repo, "0.2.99", tag_sha)
        check("loopback HTTP: refreshes expired app user token on 401 and publishes",
              (res_refresh["state"], app_calls, len(state["created"]),
               state["created"][0]["body"] == notes_at_tag,
               state["created"][0]["make_latest"]),
              ("published", [("loamhq/loam", False), ("loamhq/loam", True)], 1, True, "true"))

        # 6b. No app user token -> falls back to mocked `gh auth token` (with GITHUB_TOKEN stripped).
        state["releases"].clear()
        state["created"].clear()
        fake_bin = TMP / "fake-bin"
        fake_bin.mkdir()
        gh_log = TMP / "gh-env.txt"
        gh_script = fake_bin / "gh"
        gh_script.write_text(
            "#!/bin/sh\n"
            f"printf '%s|%s\\n' \"$*\" \"${{GITHUB_TOKEN:-UNSET}}\" >> {gh_log}\n"
            "if [ \"$1\" = \"auth\" ] && [ \"$2\" = \"token\" ]; then\n"
            "  printf 'tok-from-gh\\n'\n"
            "  exit 0\n"
            "fi\n"
            "exit 1\n",
            encoding="utf-8",
        )
        gh_script.chmod(gh_script.stat().st_mode | stat.S_IXUSR)
        saved_env = (os.environ.get("PATH", ""), os.environ.get("GITHUB_TOKEN"))
        try:
            os.environ["PATH"] = f"{fake_bin}:{saved_env[0]}"
            os.environ["GITHUB_TOKEN"] = "ghs_bot_token_must_not_be_used"
            with patch.object(ghr, "_app_user_token", return_value=(None, False)):
                res_gh = ghr.publish_release(repo, "0.2.99", tag_sha)
        finally:
            os.environ["PATH"] = saved_env[0]
            if saved_env[1] is None:
                os.environ.pop("GITHUB_TOKEN", None)
            else:
                os.environ["GITHUB_TOKEN"] = saved_env[1]
        gh_seen = gh_log.read_text(encoding="utf-8").strip()
        check("loopback HTTP: falls back to mocked `gh auth token` with GITHUB_TOKEN stripped",
              (res_gh["state"], gh_seen, len(state["created"]),
               state["created"][0]["name"], state["created"][0]["make_latest"]),
              ("published", "auth token|UNSET", 1, "Loam 0.2.99", "true"))

        # 6c. No token anywhere fails cleanly.
        with patch.object(ghr, "_app_user_token", return_value=(None, False)), \
                patch.object(ghr, "_gh_cli_token", return_value=None):
            res_notok = ghr.publish_release(repo, "0.2.99", tag_sha)
        check("missing auth returns failed cleanly with guidance",
              (res_notok["state"], "no GitHub user token" in res_notok["detail"]),
              ("failed", True))
    finally:
        srv.shutdown()
        srv.server_close()
        ghr.API = saved_api

    # -- 7. Failure does not abort a landing release (`lib/loam_worktree.py`) -------
    origin = TMP / "loam-origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    seed = TMP / "loam-seed"
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)
    write(seed / "manifest.json", json.dumps({"version": "0.2.98"}) + "\n")
    write(seed / "engineer/CLAUDE.md", "# engineer\n")
    git(seed, "add", "-A")
    git(seed, "commit", "-qm", "0.2.98")
    git(seed, "remote", "add", "origin", str(origin))
    git(seed, "push", "-q", "origin", "main")
    checkout = TMP / "loam-checkout"
    subprocess.run(["git", "clone", "-q", str(origin), str(checkout)], check=True)
    git(checkout, "config", "user.name", "Ada Lovelace")
    git(checkout, "config", "user.email", "1815+ada@users.noreply.github.com")
    proj = eng.Project(
        "Loam", checkout / "engineer", TMP / "loam-jobs", platform=True,
        record={"name": "Loam", "checkout": str(checkout), "test_command": "true"},
    )
    job_id = "20261212-150000-aaaaaaaa"
    job_dir = proj.jobs / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    rec = wt.setup(proj, job_id, job_dir, None)
    tree = Path(rec["path"])
    write(tree / "manifest.json", json.dumps({"version": "0.2.99"}) + "\n")
    write(tree / "docs/releases/0.2.99.md", sample_notes("0.2.99"))
    git(tree, "add", "-A")
    git(tree, "commit", "-qm", "Release 0.2.99")
    land_sha = git(tree, "rev-parse", "HEAD")
    (job_dir / wt.RELEASE_FILE).write_text("0.2.99\n", encoding="utf-8")

    failed_gh = {
        "state": "failed", "tag": "0.2.99", "repository": "loamhq/loam",
        "title": "Loam 0.2.99", "detail": "GitHub POST /repos/loamhq/loam/releases error: network down",
    }
    pin_called = []

    def fake_pin(r, t, s, *, say=None):
        pin_called.append((t, s))
        return {"state": "current", "version": t, "commit": s, "detail": "already pinned"}

    say_lines = []
    with patch.object(loam_offline, "offline", return_value=False), \
            patch.object(loam_claim_start, "unclaimed", return_value=False), \
            patch.object(wt, "run_tests", return_value=(True, "true", "")), \
            patch.object(pin, "repo_slug", return_value="loamhq/loam"), \
            patch.object(ghr, "publish_release", return_value=failed_gh), \
            patch.object(wt, "_sync_marketplace_pin", side_effect=fake_pin):
        land_res = wt.land(proj, rec, "Land release 0.2.99", release="0.2.99", say=say_lines.append)

    origin_tag_sha = git(checkout, "ls-remote", "origin", "refs/tags/0.2.99").split()[0]
    landed_sha = land_res["sha"]
    receipt_line = wt.release_section(land_res.get("release"))
    attn_files = [p for p in (TMP / "attention").glob("*.json") if p.name != "seen.json"]
    check("landing: GitHub Release failure does not abort or roll back release tag",
          (land_res["state"], land_res["pushed"], land_res["release"]["state"],
           origin_tag_sha, land_res["release"]["github_release"]["state"],
           pin_called),
          ("landed", True, "pushed", landed_sha, "failed", [("0.2.99", landed_sha)]))
    check("landing: failure is loud in cut output, receipt, and attention queue",
          (any("WARNING:" in line and "GitHub Release failed" in line for line in say_lines),
           "**GitHub Release for `0.2.99` FAILED**" in receipt_line,
           "python3 lib/loam_github_release.py 0.2.99" in receipt_line,
           len(attn_files)),
          (True, True, True, 1))

    # Verify release_section formats published and exists states cleanly.
    pub_line = wt.release_section({
        "tag": "0.2.99", "state": "pushed", "sha": land_sha,
        "detail": "matches manifest.json",
        "github_release": {"state": "published", "detail": "published https://gh/0.2.99 as ada (Latest)"},
    })
    ex_line = wt.release_section({
        "tag": "0.2.99", "state": "pushed", "sha": land_sha,
        "detail": "matches manifest.json",
        "github_release": {"state": "exists", "detail": "already exists (https://gh/0.2.99)"},
    })
    check("release_section reports published and existing GitHub Releases",
          ("GitHub Release published (published https://gh/0.2.99 as ada (Latest))." in pub_line,
           "GitHub Release already existed (already exists (https://gh/0.2.99))." in ex_line),
          (True, True))

    # _publish_github_release skips non-loamhq/loam repos and offline runs.
    other_repo = TMP / "other-repo"
    other_repo.mkdir()
    subprocess.run(["git", "-C", str(other_repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(other_repo), "remote", "add", "origin",
                    "https://github.com/example/other.git"], check=True)
    with patch.object(loam_offline, "offline", return_value=False):
        check("_publish_github_release skips non-loamhq/loam repos",
              wt._publish_github_release(other_repo, "0.2.99", land_sha), None)
    with patch.object(loam_offline, "offline", return_value=True):
        check("_publish_github_release skips when offline",
              wt._publish_github_release(checkout, "0.2.99", land_sha), None)

    # -- 8. bin/sign-release publishes GitHub Release and survives failure loudly ---
    sign_mod = load_sign_release_module()
    key_path = TMP / "release_key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key_path)], check=True)
    pub_key = (key_path.with_suffix(".pub")).read_text(encoding="utf-8").strip()
    signer_line = f'loam-release namespaces="git" {pub_key}\n'

    s_origin = TMP / "sign-origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(s_origin)], check=True)
    s_dev = TMP / "sign-dev"
    subprocess.run(["git", "init", "-q", "-b", "main", str(s_dev)], check=True)
    git(s_dev, "config", "user.name", "Ada Lovelace")
    git(s_dev, "config", "user.email", "1815+ada@users.noreply.github.com")
    write(s_dev / sg.SIGNERS_FILE, signer_line)
    write(s_dev / "manifest.json", json.dumps({"version": "0.3.0"}) + "\n")
    write(s_dev / "docs/releases/0.3.0.md", sample_notes("0.3.0"))
    git(s_dev, "add", "-A")
    git(s_dev, "commit", "-qm", "Release 0.3.0")
    s_sha = git(s_dev, "rev-parse", "HEAD")
    git(s_dev, "remote", "add", "origin", str(s_origin))
    git(s_dev, "push", "-q", "origin", "main")

    # 8a. sign-release failure on GitHub Release does NOT roll back or abort sign-release.
    old_cwd = Path.cwd()
    os.chdir(s_dev)
    try:
        out_buf, err_buf = io.StringIO(), io.StringIO()
        seen_calls = []

        def fake_pub_fail(r, t, s, *, say=None):
            seen_calls.append(("pub", t, s))
            return {"state": "failed", "tag": t, "detail": "auth failed"}

        def fake_pin_ok(t, s, *, say=None):
            seen_calls.append(("pin", t, s))
            return {"state": "current", "version": t, "commit": s, "detail": "already pinned"}

        with patch.object(sys, "argv", ["sign-release", "0.3.0", "--key", str(key_path), "--yes"]), \
                patch.object(sign_mod.loam_offline, "offline", return_value=False), \
                patch.object(sign_mod.loam_marketplace_pin, "repo_slug", return_value="loamhq/loam"), \
                patch.object(sign_mod.loam_github_release, "publish_release", side_effect=fake_pub_fail), \
                patch.object(sign_mod.loam_marketplace_pin, "sync_pin", side_effect=fake_pin_ok), \
                redirect_stdout(out_buf), redirect_stderr(err_buf):
            rc = sign_mod.main()
        s_tag_on_origin = bool(git(s_dev, "ls-remote", "origin", "refs/tags/0.3.0"))
        check("sign-release: GitHub Release failure logs loudly, keeps signed tag, runs pin, exits 0",
              (rc, s_tag_on_origin, seen_calls,
               "Release 0.3.0 is signed and pushed." in out_buf.getvalue(),
               "WARNING:" in err_buf.getvalue() and "auth failed" in err_buf.getvalue()),
              (0, True, [("pub", "0.3.0", s_sha), ("pin", "0.3.0", s_sha)], True, True))

        # 8b. sign-release happy path for 0.3.1 publishes GitHub Release.
        write(s_dev / "manifest.json", json.dumps({"version": "0.3.1"}) + "\n")
        write(s_dev / "docs/releases/0.3.1.md", sample_notes("0.3.1"))
        git(s_dev, "add", "-A")
        git(s_dev, "commit", "-qm", "Release 0.3.1")
        s_sha2 = git(s_dev, "rev-parse", "HEAD")
        git(s_dev, "push", "-q", "origin", "main")
        out_buf2, err_buf2 = io.StringIO(), io.StringIO()
        fg_sign = FakeGitHub(tags={"0.3.1"})
        orig_publish = ghr.publish_release

        def real_pub_via_fake(r, t, s, *, say=None):
            return orig_publish(r, t, s, say=say, api=fg_sign)

        with patch.object(sys, "argv", ["sign-release", "0.3.1", "--key", str(key_path), "--yes",
                                        "--no-marketplace-pin"]), \
                patch.object(sign_mod.loam_offline, "offline", return_value=False), \
                patch.object(sign_mod.loam_marketplace_pin, "repo_slug", return_value="loamhq/loam"), \
                patch.object(sign_mod.loam_github_release, "publish_release", side_effect=real_pub_via_fake), \
                redirect_stdout(out_buf2), redirect_stderr(err_buf2):
            rc2 = sign_mod.main()
        check("sign-release: happy path publishes GitHub Release with notes at signed tag",
              (rc2, len(fg_sign.created_payloads),
               fg_sign.created_payloads[0]["name"],
               fg_sign.created_payloads[0]["body"] == sample_notes("0.3.1"),
               fg_sign.created_payloads[0]["make_latest"],
               "GitHub Release: published" in out_buf2.getvalue()),
              (0, 1, "Loam 0.3.1", True, "true", True))
    finally:
        os.chdir(old_cwd)

    print(f"\n{'FAILED' if FAILURES else 'OK'}: {FAILURES} failure(s)")
    sys.exit(1 if FAILURES else 0)
finally:
    wt.WORKTREES, loam_lock.LOCK_DIR = saved_wt
    ghr.API = saved_api
    shutil.rmtree(TMP, ignore_errors=True)
