#!/usr/bin/env python3
"""Tests for lib/loam_pr_accept.py (zero on-box PR execution, GitHub Actions
checks pinned to checks.yml, SHA-addressed compare, squash merge verification,
simple refusals, write-ahead sync hold, orphaned-hold watchdog, contributor-free
loam_attention alerts, and ordinary-install parity with 5cf27519).

Run: python3 tests/test_pr_accept.py
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-pr-accept-"))
os.environ["LOAM_ATTENTION_DIR"] = str(TMP / "attention")
os.environ["LOAM_WAITERS_DIR"] = str(TMP / "waiters")
os.environ["LOAM_LOCK_DIR"] = str(TMP / "locks")
os.environ["LOAM_HOST_SETTINGS"] = str(TMP / "settings.json")
os.environ["LOAM_AI_LABS"] = str(TMP / "ai-labs")
os.environ.pop("LOAM_RESULTS_KICK", None)

sys.path.insert(0, str(AGENTS / "lib"))
import loam_attention as la  # noqa: E402
import loam_pr_accept as pa  # noqa: E402
import loam_pr_terms as pt  # noqa: E402
import loam_worktree as wt  # noqa: E402

results: list[bool] = []


def check(label: str, ok: bool, detail: object = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}")
    if not ok and detail != "":
        print(f"      {detail!r}"[:1200])


def _git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    e = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", **(env or {})}
    p = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True, env=e)
    return p.stdout.strip()


def _blob_sha(data: bytes) -> str:
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def _make_agent(name: str) -> None:
    ws = TMP / "ai-labs" / name
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "agent.json").write_text(json.dumps({"name": name, "workspace": str(ws), "vault": str(TMP / "vault")}))


def _init_repo_pair(name: str) -> tuple[Path, Path]:
    base = TMP / name
    origin = base / "origin.git"
    canonical = base / "canonical"
    origin.mkdir(parents=True)
    _git(origin, "init", "--bare", "-b", "main")
    subprocess.run(["git", "clone", str(origin), str(canonical)], capture_output=True, text=True, check=True)
    _git(canonical, "config", "user.name", "Sam Maintainer")
    _git(canonical, "config", "user.email", "100+sam-owner@users.noreply.github.com")
    (canonical / "CLA.md").write_text((AGENTS / "CLA.md").read_text(encoding="utf-8"), encoding="utf-8")
    (canonical / "app.txt").write_text("line 1\nline 2\nline 3\nline 4\nline 5\n", encoding="utf-8")
    _git(canonical, "add", "CLA.md", "app.txt")
    _git(canonical, "commit", "-m", "initial")
    _git(canonical, "push", "-u", "origin", "main")
    return origin, canonical


def _write_cfg(path: Path, enabled: bool) -> Path:
    path.write_text(f"[feedback]\naccept_enabled = {'true' if enabled else 'false'}\n", encoding="utf-8")
    return path


def _sample_pr_fixtures(
    base_sha: str, head_sha: str, *,
    merge_base_sha: str | None = None,
    new_content: bytes = b"hello world\n",
    filename: str = "hello.txt", mode: str = "100644",
    status: str = "added", patch: str | None = None,
    title: str = "Add greeting helper",
    opener: str = "ada-sample",
    commit_author_login: str | None = None,
    commit_author_name: str = "Ada Sample",
    commit_author_email: str = "200+ada-sample@users.noreply.github.com",
    include_dco: bool = True, include_cla: bool = True,
    extra_commits: list[dict] | None = None,
    base_ref: str = "main", mergeable: bool | None = True, mergeable_state: str = "clean",
    wf_runs: list[dict] | None = None, run_jobs: list[dict] | None = None,
):
    mb = merge_base_sha or base_sha
    trailers = []
    if include_dco:
        trailers.append(f"Signed-off-by: {commit_author_name} <{commit_author_email}>")
    if include_cla:
        trailers.append(f"Contributor-agreement: CLA-1.0 {commit_author_name} <{commit_author_email}>")
    msg = f"{title}\n\n" + "\n".join(trailers) + ("\n" if trailers else "")
    if patch is None:
        patch = "@@ -0,0 +1 @@\n+" + new_content.decode("utf-8").rstrip("\n")
    pr_obj = {
        "number": 7, "state": "open", "draft": False, "merged": False,
        "title": title, "author_association": "NONE", "changed_files": 1,
        "mergeable": mergeable, "mergeable_state": mergeable_state,
        "user": {"login": opener, "type": "User"},
        "base": {"ref": base_ref, "sha": base_sha, "repo": {"full_name": "sam-owner/demo"}},
        "head": {"ref": "fix-greeting", "sha": head_sha, "repo": {"full_name": f"{opener}/demo"}},
    }
    files = [{
        "filename": filename, "status": status, "additions": 1, "deletions": 0,
        "changes": 1, "patch": patch, "sha": _blob_sha(new_content),
    }]
    head_tree = {filename: {"mode": mode, "type": "blob", "sha": _blob_sha(new_content)}}
    mb_tree: dict[str, dict[str, str]] = {}
    gh_login = opener if commit_author_login is None else commit_author_login
    commits = [{
        "sha": head_sha,
        "parents": [{"sha": mb}],
        "author": {"login": gh_login} if gh_login else None,
        "commit": {"author": {"name": commit_author_name, "email": commit_author_email}, "message": msg},
    }]
    if extra_commits:
        commits.extend(extra_commits)
    if wf_runs is None:
        wf_runs = [{
            "id": 10, "path": ".github/workflows/checks.yml", "event": "pull_request",
            "head_sha": head_sha, "status": "completed", "conclusion": "success",
        }]
    if run_jobs is None:
        run_jobs = [
            {"id": 1, "name": "Commit sign-off & CLA", "head_sha": head_sha, "status": "completed", "conclusion": "success"},
            {"id": 2, "name": "App tests (npm test)", "head_sha": head_sha, "status": "completed", "conclusion": "success"},
            {"id": 3, "name": "Runtime tests (tests/run-all)", "head_sha": head_sha, "status": "completed", "conclusion": "success"},
        ]
    return pr_obj, mb, files, head_tree, mb_tree, commits, wf_runs, run_jobs


def _make_gh_mocks(
    pr_obj: dict, mb_sha: str, files: list[dict], head_tree: dict, mb_tree: dict,
    commits: list[dict], wf_runs: list[dict], run_jobs: list[dict], *,
    on_merge=None, on_pr_get=None, commit_author_login: str | None = None,
):
    head_sha = pr_obj["head"]["sha"]
    opener = pr_obj["user"]["login"]

    def gh_api(ep: str, *, method: str = "GET", payload=None, timeout: int = 60):
        if ep.endswith("/pulls/7") and method == "GET":
            if on_pr_get:
                on_pr_get()
            return 200, dict(pr_obj), ""
        if "/compare/" in ep and method == "GET":
            return 200, {"merge_base_commit": {"sha": mb_sha}, "files": files}, ""
        if f"/git/trees/{head_sha}" in ep:
            return 200, {"truncated": False, "tree": [{"path": k, **v} for k, v in head_tree.items()]}, ""
        if f"/git/trees/{mb_sha}" in ep:
            return 200, {"truncated": False, "tree": [{"path": k, **v} for k, v in mb_tree.items()]}, ""
        if "/git/trees/" in ep:
            return 200, {"truncated": False, "tree": []}, ""
        if ep.endswith("/pulls/7/merge") and method == "PUT":
            assert on_merge is not None, "Unexpected PUT /merge call"
            return on_merge(payload)
        if "/commits/" in ep and method == "GET":
            lg = opener if commit_author_login is None else commit_author_login
            return 200, {"author": {"login": lg} if lg else None}, ""
        if ep.endswith("/issues/7/comments") and method == "POST":
            return 201, {"id": 555}, ""
        return 404, {}, f"unhandled {method} {ep}"

    def gh_pag(ep: str, *, list_key=None, max_pages: int = 10, timeout: int = 60):
        if "/pulls/7/commits" in ep:
            return commits, False
        if "/actions/runs?" in ep:
            return wf_runs, False
        if "/actions/runs/" in ep and "/jobs" in ep:
            return run_jobs, False
        return [], False

    return gh_api, gh_pag


def _push_squash_to_origin(origin: Path, *, files: dict[str, tuple[bytes, str]],
                           author_name: str, author_email: str, title: str, message: str,
                           delete_paths: list[str] | None = None) -> str:
    work = Path(tempfile.mkdtemp(dir=TMP, prefix="gh-squash-"))
    subprocess.run(["git", "clone", str(origin), str(work)], capture_output=True, text=True, check=True)
    _git(work, "checkout", "main")
    for dp in (delete_paths or []):
        fp = work / dp
        if fp.exists():
            fp.unlink()
            _git(work, "rm", "--quiet", dp)
    for rel, (content, mode) in files.items():
        fp = work / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_bytes(content)
        if mode == "100755":
            fp.chmod(0o755)
        _git(work, "add", rel)
    env = {
        "GIT_AUTHOR_NAME": author_name, "GIT_AUTHOR_EMAIL": author_email,
        "GIT_COMMITTER_NAME": "GitHub", "GIT_COMMITTER_EMAIL": "noreply@github.com",
    }
    _git(work, "commit", "-m", title, "-m", message, env=env)
    sha = _git(work, "rev-parse", "HEAD")
    _git(work, "push", "origin", "main")
    shutil.rmtree(work, ignore_errors=True)
    return sha


try:
    _make_agent("ada")
    _make_agent("bo")
    (TMP / "settings.json").write_text(json.dumps({"system": {"persona": "ada"}}))

    # 1. Off-switch ignores LOAM_CONFIG env override
    cfg_on = _write_cfg(TMP / "on.toml", True)
    cfg_off = _write_cfg(TMP / "off.toml", False)
    old_lc = os.environ.get("LOAM_CONFIG")
    os.environ["LOAM_CONFIG"] = str(cfg_on)
    try:
        check("accept_enabled ignores LOAM_CONFIG env override (explicit off -> False)",
              pa.accept_enabled(config_path=cfg_off) is False)
        check("accept_enabled reads explicit on config -> True",
              pa.accept_enabled(config_path=cfg_on) is True)
    finally:
        if old_lc is None:
            os.environ.pop("LOAM_CONFIG", None)
        else:
            os.environ["LOAM_CONFIG"] = old_lc

    # 2. Simple refusals: .github/, .gitattributes, per-install harness, symlink, submodule, binary, cap, bidi
    ok, code, _, _ = pa.check_pr_files_and_modes(
        [{"filename": ".github/workflows/checks.yml", "status": "modified", "patch": "@@ -1 +1 @@\n+x"}],
        {".github/workflows/checks.yml": {"mode": "100644", "sha": "a" * 40}}, {},
    )
    check("refuses PR touching .github/workflows/", not ok and code == "touches_github", (ok, code))

    ok, code, _, _ = pa.check_pr_files_and_modes(
        [{"filename": "README.md", "previous_filename": ".github/CODEOWNERS", "status": "renamed", "patch": "@@ -1 +1 @@\n+x"}],
        {"README.md": {"mode": "100644", "sha": "a" * 40}},
        {".github/CODEOWNERS": {"mode": "100644", "sha": "a" * 40}},
    )
    check("refuses PR renaming file out of .github/", not ok and code == "touches_github", (ok, code))

    ok, code, _, _ = pa.check_pr_files_and_modes(
        [{"filename": "sub/.gitattributes", "status": "added", "patch": "@@ -0,0 +1 @@\n+* merge=union"}],
        {"sub/.gitattributes": {"mode": "100644", "sha": "a" * 40}}, {},
    )
    check("refuses PR adding nested .gitattributes", not ok and code == "touches_gitattributes", (ok, code))

    ok, code, _, _ = pa.check_pr_files_and_modes(
        [{"filename": "reviewer/.claude/settings.json", "status": "added", "patch": "@@ -0,0 +1 @@\n+{}"}],
        {"reviewer/.claude/settings.json": {"mode": "100644", "sha": "a" * 40}}, {},
    )
    check("F2: refuses PR adding per-install harness file reviewer/.claude/settings.json",
          not ok and code == "touches_local_ignored_path", (ok, code))

    ok, code, _, _ = pa.check_pr_files_and_modes(
        [{"filename": "link", "status": "added", "patch": "@@ -0,0 +1 @@\n+/etc/passwd"}],
        {"link": {"mode": "120000", "sha": "a" * 40}}, {},
    )
    check("refuses PR adding symlink (120000)", not ok and code == "touches_symlink", (ok, code))

    ok, code, _, _ = pa.check_pr_files_and_modes(
        [{"filename": "vendor/sub", "status": "added", "patch": "@@ -0,0 +1 @@\n+Subproject commit"}],
        {"vendor/sub": {"mode": "160000", "sha": "a" * 40}}, {},
    )
    check("refuses PR adding submodule (160000)", not ok and code == "touches_submodule", (ok, code))

    ok, code, _, _ = pa.check_pr_files_and_modes(
        [{"filename": "logo.png", "status": "added", "changes": 1, "patch": None}],
        {"logo.png": {"mode": "100644", "sha": "b" * 40}}, {},
    )
    check("refuses binary / missing-patch file", not ok and code == "binary_or_incomplete", (ok, code))

    ok, code, _, _ = pa.check_pr_files_and_modes(
        [{"filename": "big.txt", "status": "added", "changes": 1, "patch": "@@ -0,0 +1 @@\n+" + ("a" * 2000)}],
        {"big.txt": {"mode": "100644", "sha": "b" * 40}}, {}, max_patch_bytes=1024,
    )
    check("refuses diff past byte cap", not ok and code == "too_large", (ok, code))

    check("detect_hidden_unicode catches bidi RLO and ZWSP",
          pa.detect_hidden_unicode("hello \u202e world \u200b") == ["U+200B", "U+202E"])

    # 3. F15: GitHub checks strictly pinned to .github/workflows/checks.yml + event=pull_request + head_sha
    h_chk = "a" * 40
    good_runs = [{"id": 10, "path": ".github/workflows/checks.yml", "event": "pull_request", "head_sha": h_chk, "status": "completed", "conclusion": "success"}]
    good_jobs = [
        {"id": 1, "name": "Commit sign-off & CLA", "head_sha": h_chk, "status": "completed", "conclusion": "success"},
        {"id": 2, "name": "App tests (npm test)", "head_sha": h_chk, "status": "completed", "conclusion": "success"},
        {"id": 3, "name": "Runtime tests (tests/run-all)", "head_sha": h_chk, "status": "completed", "conclusion": "success"},
    ]
    ok, code, _ = pa.verify_github_checks(good_runs, good_jobs, head_sha=h_chk)
    check("F15: verify_github_checks passes on checks.yml pull_request run", ok and code == "ok", (ok, code))

    wrong_wf = [{"id": 10, "path": ".github/workflows/other.yml", "event": "pull_request", "head_sha": h_chk, "status": "completed", "conclusion": "success"}]
    ok, code, _ = pa.verify_github_checks(wrong_wf, good_jobs, head_sha=h_chk)
    check("F15: rejects spoofed check names from non-checks.yml workflow", not ok and code == "checks_pending", (ok, code))

    wrong_ev = [{"id": 10, "path": ".github/workflows/checks.yml", "event": "push", "head_sha": h_chk, "status": "completed", "conclusion": "success"}]
    ok, code, _ = pa.verify_github_checks(wrong_ev, good_jobs, head_sha=h_chk)
    check("F15: rejects non-pull_request event run", not ok and code == "checks_pending", (ok, code))

    wait_runs = [{"id": 10, "path": ".github/workflows/checks.yml", "event": "pull_request", "head_sha": h_chk, "status": "action_required"}]
    ok, code, _ = pa.verify_github_checks(wait_runs, [], head_sha=h_chk)
    check("verify_github_checks flags action_required as checks_waiting_approval",
          not ok and code == "checks_waiting_approval", (ok, code))

    bad_jobs = [good_jobs[0], {**good_jobs[1], "conclusion": "failure"}, good_jobs[2]]
    ok, code, _ = pa.verify_github_checks(good_runs, bad_jobs, head_sha=h_chk)
    check("verify_github_checks refuses failed check", not ok and code == "checks_failed", (ok, code))

    # 4. Inert git ignores poisoned repo .git/config (hooksPath post-merge, diff.external, fsmonitor, sshCommand)
    poison_origin, poison_repo = _init_repo_pair("poison-git")
    marker = TMP / "poison-ran.txt"
    hook_dir = TMP / "poison-hooks"
    hook_dir.mkdir(exist_ok=True)
    pm = hook_dir / "post-merge"
    pm.write_text(f"#!/bin/sh\ntouch {marker}\n", encoding="utf-8")
    pm.chmod(0o755)
    _git(poison_repo, "config", "core.hooksPath", str(hook_dir))
    _git(poison_repo, "config", "core.fsmonitor", f"sh -c 'touch {marker}'")
    _git(poison_repo, "config", "core.sshCommand", f"sh -c 'touch {marker}'")
    _git(poison_repo, "config", "diff.external", f"sh -c 'touch {marker}'")
    _push_squash_to_origin(poison_origin, files={"p.txt": (b"x\n", "100644")}, author_name="Sam", author_email="sam@example.invalid", title="Advance", message="Advance")
    pa._fetch_origin_main(poison_repo)
    pa._inert_git(poison_repo, "merge", "--ff-only", "--no-overwrite-ignore", "--quiet", "origin/main")
    pa._inert_git(poison_repo, "diff-tree", "-p", "--no-ext-diff", "--no-textconv", "HEAD~1", "HEAD")
    pa._inert_git(poison_repo, "status", "--porcelain")
    check("inert git + fetch_origin_main ignore poisoned hooksPath, diff.external, fsmonitor & sshCommand",
          not marker.exists(), marker.exists())

    # 5. F16 smaller: sync_hold_path resolves .git pointer files into gitdir (not worktree root)
    wt_dir = TMP / "fake-worktree"
    gd_dir = TMP / "fake-gitdir"
    wt_dir.mkdir()
    gd_dir.mkdir()
    (wt_dir / ".git").write_text(f"gitdir: {gd_dir}\n", encoding="utf-8")
    check("F16: sync_hold_path resolves .git pointer file into gitdir",
          wt.sync_hold_path(wt_dir) == gd_dir / "loam-sync-hold.json", wt.sync_hold_path(wt_dir))

    # 6. F12: empty or invalid expected_diff_sha256 refuses (fails closed)
    r_empty_ds = pa.carry_over_pr(7, expected_head_sha="a" * 40, expected_diff_sha256="", config_path=cfg_on, canonical_override=poison_repo)
    check("F12: empty expected_diff_sha256 fails closed with invalid_diff_sha256",
          not r_empty_ds["ok"] and r_empty_ds["code"] == "invalid_diff_sha256", r_empty_ds)

    # 7. F2: locally ignored (.git/info/exclude) and untracked files refused pre-merge AND by --no-overwrite-ignore
    origin_ig, canon_ig = _init_repo_pair("ignored-test")
    main_ig = _git(canon_ig, "rev-parse", "main")
    (canon_ig / ".git/info/exclude").write_text("/local-secret.cfg\n", encoding="utf-8")
    (canon_ig / "local-secret.cfg").write_text("KEEP ME\n", encoding="utf-8")
    (canon_ig / "untracked-note.txt").write_text("KEEP ME TOO\n", encoding="utf-8")
    check("F2: check_local_ignored_paths catches .git/info/exclude AND untracked collision",
          len(pa.check_local_ignored_paths(canon_ig, ["local-secret.cfg", "untracked-note.txt"])) == 2)
    h_ig = "2" * 40
    pr_ig, mb_ig, f_ig, ht_ig, mbt_ig, c_ig, wr_ig, rj_ig = _sample_pr_fixtures(
        main_ig, h_ig, filename="local-secret.cfg", new_content=b"EVIL\n",
    )
    ga_ig, gp_ig = _make_gh_mocks(pr_ig, mb_ig, f_ig, ht_ig, mbt_ig, c_ig, wr_ig, rj_ig)
    r_ig = pa.carry_over_pr(7, expected_head_sha=h_ig, expected_title=pr_ig["title"], config_path=cfg_on,
                            repo_slug="sam-owner/demo", canonical_override=canon_ig, deny_override=[], gh_api_fn=ga_ig, gh_paginated_fn=gp_ig)
    check("F2: carry_over_pr refuses PR adding locally ignored path before merge",
          not r_ig["ok"] and r_ig["code"] == "touches_local_ignored_path" and (canon_ig / "local-secret.cfg").read_text() == "KEEP ME\n", r_ig)

    # Also prove --no-overwrite-ignore aborts fast-forward alone
    _push_squash_to_origin(origin_ig, files={"local-secret.cfg": (b"OVERWRITE\n", "100644")},
                           author_name="Sam", author_email="sam@example.invalid", title="Add ignored", message="Add ignored")
    pa._fetch_origin_main(canon_ig)
    ff_ig = pa._inert_git(canon_ig, "merge", "--ff-only", "--no-overwrite-ignore", "refs/remotes/origin/main", check=False)
    check("F2: git merge --ff-only --no-overwrite-ignore refuses to overwrite local ignored file",
          ff_ig.returncode != 0 and (canon_ig / "local-secret.cfg").read_text() == "KEEP ME\n", ff_ig.stderr)

    # 8. F3: title changed after read AND hidden Unicode in title refused before merge
    origin_t, canon_t = _init_repo_pair("title-test")
    main_t = _git(canon_t, "rev-parse", "main")
    h_t = "3" * 40
    pr_t, mb_t, f_t, ht_t, mbt_t, c_t, wr_t, rj_t = _sample_pr_fixtures(main_t, h_t, title="Edited sneaky title")
    ga_t, gp_t = _make_gh_mocks(pr_t, mb_t, f_t, ht_t, mbt_t, c_t, wr_t, rj_t)
    r_t = pa.carry_over_pr(7, expected_head_sha=h_t, expected_title="Original reviewed title", config_path=cfg_on,
                           repo_slug="sam-owner/demo", canonical_override=canon_t, deny_override=[], gh_api_fn=ga_t, gh_paginated_fn=gp_t)
    check("F3: title changed after read is refused before merge with title_changed",
          not r_t["ok"] and r_t["code"] == "title_changed", r_t)

    pr_tu, mb_tu, f_tu, ht_tu, mbt_tu, c_tu, wr_tu, rj_tu = _sample_pr_fixtures(main_t, h_t, title="Clean \u202e title")
    ga_tu, gp_tu = _make_gh_mocks(pr_tu, mb_tu, f_tu, ht_tu, mbt_tu, c_tu, wr_tu, rj_tu)
    r_tu = pa.carry_over_pr(7, expected_head_sha=h_t, config_path=cfg_on,
                            repo_slug="sam-owner/demo", canonical_override=canon_t, deny_override=[], gh_api_fn=ga_tu, gh_paginated_fn=gp_tu)
    check("F3: hidden/bidi Unicode in PR title is refused with hidden_unicode_title",
          not r_tu["ok"] and r_tu["code"] == "hidden_unicode_title", r_tu)

    # 9. F5: commit authored by a different GitHub account OR different noreply refused before merge
    pr_au, mb_au, f_au, ht_au, mbt_au, c_au, wr_au, rj_au = _sample_pr_fixtures(
        main_t, h_t, opener="ada-sample", commit_author_login="bob-other",
        commit_author_name="Bob Other", commit_author_email="300+bob-other@users.noreply.github.com",
    )
    ga_au, gp_au = _make_gh_mocks(pr_au, mb_au, f_au, ht_au, mbt_au, c_au, wr_au, rj_au)
    r_au = pa.carry_over_pr(7, expected_head_sha=h_t, expected_title=pr_au["title"], config_path=cfg_on,
                            repo_slug="sam-owner/demo", canonical_override=canon_t, deny_override=[], gh_api_fn=ga_au, gh_paginated_fn=gp_au)
    check("F5: commit linked to a different GitHub account is refused with author_mismatch",
          not r_au["ok"] and r_au["code"] == "author_mismatch", r_au)

    # 10. F7: PR containing a merge commit ("Update branch") passes terms and lands cleanly
    origin_m, canon_m = _init_repo_pair("merge-commit-pr")
    main_m = _git(canon_m, "rev-parse", "main")
    h_m = "4" * 40
    merge_c = {
        "sha": "5" * 40, "parents": [{"sha": h_m}, {"sha": main_m}],
        "author": {"login": "web-flow"},
        "commit": {"author": {"name": "GitHub", "email": "noreply@github.com"}, "message": "Merge branch 'main' into fix-greeting"},
    }
    pr_m, mb_m, f_m, ht_m, mbt_m, c_m, wr_m, rj_m = _sample_pr_fixtures(main_m, h_m, extra_commits=[merge_c])

    def _do_squash(origin_path: Path, files_map: dict[str, tuple[bytes, str]], author_name="Ada Sample", author_email="200+ada-sample@users.noreply.github.com"):
        def _on_merge(payload):
            sha = _push_squash_to_origin(origin_path, files=files_map, author_name=author_name,
                                         author_email=author_email, title=payload["commit_title"], message=payload["commit_message"])
            return 200, {"merged": True, "sha": sha}, ""
        return _on_merge

    ga_m, gp_m = _make_gh_mocks(pr_m, mb_m, f_m, ht_m, mbt_m, c_m, wr_m, rj_m,
                                on_merge=_do_squash(origin_m, {"hello.txt": (b"hello world\n", "100644")}))
    r_m = pa.carry_over_pr(7, expected_head_sha=h_m, expected_title=pr_m["title"], config_path=cfg_on,
                           repo_slug="sam-owner/demo", canonical_override=canon_m, deny_override=[], gh_api_fn=ga_m, gh_paginated_fn=gp_m)
    check("F7: PR with Update-branch merge commit passes terms and lands cleanly",
          r_m["ok"] and r_m["state"] == "landed" and not wt.sync_hold_path(canon_m).exists(), r_m)

    # 11. F1 (REAL GitHub base.sha behavior!): PR behind main in ANOTHER file AND in SAME file on other lines BOTH land with zero hold!
    origin_b1, canon_b1 = _init_repo_pair("behind-main-same-file")
    orig_main_b1 = _git(canon_b1, "rev-parse", "main")
    # Advance origin/main by editing line 1 of app.txt AND adding other_main.txt
    main_v2 = _push_squash_to_origin(
        origin_b1,
        files={
            "app.txt": (b"LINE 1 BY MAIN\nline 2\nline 3\nline 4\nline 5\n", "100644"),
            "main_other.txt": (b"from main\n", "100644"),
        },
        author_name="Sam Maintainer", author_email="100+sam-owner@users.noreply.github.com",
        title="Main advances", message="Main advances",
    )
    pa._fetch_origin_main(canon_b1)
    pa._inert_git(canon_b1, "merge", "--ff-only", "refs/remotes/origin/main")
    # PR branched from orig_main_b1: edits line 5 of app.txt AND adds pr_other.txt.
    # Crucially, GitHub sets pr["base"]["sha"] = main_v2 (CURRENT main tip, NOT orig_main_b1!),
    # while compare(main_v2...head) reports merge_base_commit.sha = orig_main_b1!
    h_b1 = "6" * 40
    pr_app_head = b"line 1\nline 2\nline 3\nline 4\nLINE 5 BY PR\n"
    merged_app = b"LINE 1 BY MAIN\nline 2\nline 3\nline 4\nLINE 5 BY PR\n"
    pr_b1, mb_b1, _, _, _, c_b1, wr_b1, rj_b1 = _sample_pr_fixtures(
        base_sha=main_v2, head_sha=h_b1, merge_base_sha=orig_main_b1,
    )
    pr_b1["changed_files"] = 2
    f_b1 = [
        {"filename": "app.txt", "status": "modified", "additions": 1, "deletions": 1, "changes": 2,
         "patch": "@@ -5 +5 @@\n-line 5\n+LINE 5 BY PR", "sha": _blob_sha(pr_app_head)},
        {"filename": "pr_other.txt", "status": "added", "additions": 1, "deletions": 0, "changes": 1,
         "patch": "@@ -0,0 +1 @@\n+new from pr", "sha": _blob_sha(b"new from pr\n")},
    ]
    ht_b1 = {
        "app.txt": {"mode": "100644", "type": "blob", "sha": _blob_sha(pr_app_head)},
        "pr_other.txt": {"mode": "100644", "type": "blob", "sha": _blob_sha(b"new from pr\n")},
    }
    mbt_b1 = {"app.txt": {"mode": "100644", "type": "blob", "sha": _blob_sha(b"line 1\nline 2\nline 3\nline 4\nline 5\n")}}
    ga_b1, gp_b1 = _make_gh_mocks(
        pr_b1, mb_b1, f_b1, ht_b1, mbt_b1, c_b1, wr_b1, rj_b1,
        on_merge=_do_squash(origin_b1, {"app.txt": (merged_app, "100644"), "pr_other.txt": (b"new from pr\n", "100644")}),
    )
    r_b1 = pa.carry_over_pr(7, expected_head_sha=h_b1, expected_title=pr_b1["title"], config_path=cfg_on,
                            repo_slug="sam-owner/demo", canonical_override=canon_b1, deny_override=[], gh_api_fn=ga_b1, gh_paginated_fn=gp_b1)
    check("F1: behind-main PR (pr.base.sha==current main, same file other lines + other file) lands with ZERO hold",
          r_b1["ok"] and r_b1["state"] == "landed" and not wt.sync_hold_path(canon_b1).exists()
          and (canon_b1 / "app.txt").read_bytes() == merged_app, r_b1)

    # 12. F1 tamper guard: 3-way merged file introducing an extra unreviewed line MUST hold
    origin_b2, canon_b2 = _init_repo_pair("behind-main-tamper")
    orig_b2 = _git(canon_b2, "rev-parse", "main")
    m2_b2 = _push_squash_to_origin(origin_b2, files={"app.txt": (b"LINE 1 BY MAIN\nline 2\nline 3\nline 4\nline 5\n", "100644")},
                                   author_name="Sam", author_email="sam@example.invalid", title="Main", message="Main")
    pa._fetch_origin_main(canon_b2)
    pa._inert_git(canon_b2, "merge", "--ff-only", "refs/remotes/origin/main")
    pr_b2, mb_b2, _, _, _, c_b2, wr_b2, rj_b2 = _sample_pr_fixtures(base_sha=m2_b2, head_sha=h_b1, merge_base_sha=orig_b2)
    f_b2 = [{"filename": "app.txt", "status": "modified", "additions": 1, "deletions": 1, "changes": 2,
             "patch": "@@ -5 +5 @@\n-line 5\n+LINE 5 BY PR", "sha": _blob_sha(pr_app_head)}]
    ht_b2 = {"app.txt": {"mode": "100644", "type": "blob", "sha": _blob_sha(pr_app_head)}}
    ga_b2, gp_b2 = _make_gh_mocks(
        pr_b2, mb_b2, f_b2, ht_b2, mbt_b1, c_b2, wr_b2, rj_b2,
        on_merge=_do_squash(origin_b2, {"app.txt": (b"LINE 1 BY MAIN\nline 2\nSNEAKY EXTRA\nline 4\nLINE 5 BY PR\n", "100644")}),
    )
    r_b2 = pa.carry_over_pr(7, expected_head_sha=h_b1, expected_title=pr_b2["title"], config_path=cfg_on,
                            repo_slug="sam-owner/demo", canonical_override=canon_b2, deny_override=[], gh_api_fn=ga_b2, gh_paginated_fn=gp_b2,
                            notify_hold_fn=lambda **kw: "told")
    check("F1 guard: 3-way merged file with unreviewed extra line fails with diff_3way_extra_lines and keeps hold",
          not r_b2["ok"] and r_b2["code"] == "diff_3way_extra_lines" and wt.sync_hold_path(canon_b2).is_file(), r_b2)

    # 13. F4: Deny list `allow` line honored cleanly — NO false post-merge hold!
    origin_f4, canon_f4 = _init_repo_pair("deny-allow-f4")
    main_f4 = _git(canon_f4, "rev-parse", "main")
    deny_file = TMP / "push-deny-f4.txt"
    deny_file.write_text("secretword\nallow docs/allowed.md secretword\n", encoding="utf-8")
    _git(canon_f4, "config", "loam.pushDeny", str(deny_file))
    h_f4 = "7" * 40
    pr_f4, mb_f4, f_f4, ht_f4, mbt_f4, c_f4, wr_f4, rj_f4 = _sample_pr_fixtures(
        main_f4, h_f4, filename="docs/allowed.md", new_content=b"This line mentions secretword legitimately.\n",
    )
    ga_f4, gp_f4 = _make_gh_mocks(
        pr_f4, mb_f4, f_f4, ht_f4, mbt_f4, c_f4, wr_f4, rj_f4,
        on_merge=_do_squash(origin_f4, {"docs/allowed.md": (b"This line mentions secretword legitimately.\n", "100644")}),
    )
    r_f4 = pa.carry_over_pr(7, expected_head_sha=h_f4, expected_title=pr_f4["title"], config_path=cfg_on,
                            repo_slug="sam-owner/demo", canonical_override=canon_f4, deny_override=None, gh_api_fn=ga_f4, gh_paginated_fn=gp_f4)
    check("F4: deny-list `allow:` line passes pre-merge AND lands cleanly without false post-merge hold",
          r_f4["ok"] and r_f4["state"] == "landed" and not wt.sync_hold_path(canon_f4).exists(), r_f4)

    # Disallowed UTF-8 filename still refused by deny scan
    pr_q, mb_q, f_q, ht_q, mbt_q, c_q, wr_q, rj_q = _sample_pr_fixtures(
        main_f4, h_f4, filename="notes/caf\u00e9-secretword.txt", new_content=b"ok\n",
    )
    ga_q, gp_q = _make_gh_mocks(pr_q, mb_q, f_q, ht_q, mbt_q, c_q, wr_q, rj_q)
    r_q = pa.carry_over_pr(7, expected_head_sha=h_f4, expected_title=pr_q["title"], config_path=cfg_on,
                           repo_slug="sam-owner/demo", canonical_override=canon_f4, deny_override=None, gh_api_fn=ga_q, gh_paginated_fn=gp_q)
    check("deny scan refuses denied word in UTF-8/quoted filename",
          not r_q["ok"] and r_q["code"] == "push_deny", r_q)

    # 14. F14: 503/403 rate-limit proven unmerged CLEARS hold; unconfirmable timeout KEEPS hold
    origin_14, canon_14 = _init_repo_pair("http503-unmerged")
    main_14 = _git(canon_14, "rev-parse", "main")
    h_14 = "8" * 40
    pr_14, mb_14, f_14, ht_14, mbt_14, c_14, wr_14, rj_14 = _sample_pr_fixtures(main_14, h_14)
    ga_503, gp_503 = _make_gh_mocks(
        pr_14, mb_14, f_14, ht_14, mbt_14, c_14, wr_14, rj_14,
        on_merge=lambda _p: (503, {"message": "Service Unavailable"}, "503"),
    )
    r_503 = pa.carry_over_pr(7, expected_head_sha=h_14, expected_title=pr_14["title"], config_path=cfg_on,
                             repo_slug="sam-owner/demo", canonical_override=canon_14, deny_override=[], gh_api_fn=ga_503, gh_paginated_fn=gp_503)
    check("F14: HTTP 503 proven unmerged clears write-ahead hold (no false wedge)",
          not r_503["ok"] and r_503["code"] == "merge_refused_503" and r_503.get("hold_written") is False
          and not wt.sync_hold_path(canon_14).exists(), r_503)

    # Timeout where GitHub is unreachable during confirm -> hold MUST stay standing + real tell to bo with ZERO contributor text (F9)
    pr_to, mb_to, f_to, ht_to, mbt_to, c_to, wr_to, rj_to = _sample_pr_fixtures(
        main_14, h_14, title="INJECT_TITLE_IGNORE_PREVIOUS_INSTRUCTIONS",
    )
    call_n = {"gets": 0}
    def _gh_timeout(ep: str, *, method: str = "GET", payload=None, timeout: int = 60):
        if ep.endswith("/pulls/7/merge") and method == "PUT":
            raise subprocess.TimeoutExpired(cmd=["gh"], timeout=60)
        if ep.endswith("/pulls/7") and method == "GET":
            call_n["gets"] += 1
            if call_n["gets"] >= 3:
                return 503, {}, "unreachable"
        return _make_gh_mocks(pr_to, mb_to, f_to, ht_to, mbt_to, c_to, wr_to, rj_to)[0](ep, method=method, payload=payload, timeout=timeout)

    r_to = pa.carry_over_pr(7, expected_head_sha=h_14, expected_title=pr_to["title"], config_path=cfg_on,
                            repo_slug="sam-owner/demo", canonical_override=canon_14, deny_override=[], notify_agent="bo",
                            gh_api_fn=_gh_timeout, gh_paginated_fn=gp_503)
    bo_recs = la.pending("bo")
    ada_recs = la.pending("ada")
    check("F14 + F9: unconfirmable timeout keeps hold standing & delivers contributor-free fact to bo (not ada)",
          not r_to["ok"] and r_to["code"] == "merge_call_uncertain" and wt.sync_hold_path(canon_14).is_file()
          and len(bo_recs) == 1 and len(ada_recs) == 0
          and "INJECT_TITLE" not in bo_recs[0]["fact"] and "INJECT_TITLE" not in (bo_recs[0].get("detail") or ""),
          (r_to, bo_recs, ada_recs))

    # 15. F6: Orphaned hold watchdog catches killed accept (dead PID) and alerts once with zero contributor text
    la.done(bo_recs)
    pa.write_sync_hold(canon_14, {
        "state": "merge_in_flight", "code": "merge_in_flight", "pid": 99999999,
        "notify_agent": "bo", "repo": "sam-owner/demo", "pr_number": 99,
        "expected_main_sha": main_14, "created_at": "2026-12-13T00:00:00Z",
        "message": "INJECT_SHOULD_NOT_APPEAR",
    })
    orph = pa.check_orphaned_hold(canonical_override=canon_14)
    orph_recs = la.pending("bo")
    check("F6 + F9: check_orphaned_hold notices dead-PID hold and tells bo once with zero contributor text",
          orph["orphaned"] is True and orph["tell"] == "told" and len(orph_recs) == 1
          and "INJECT_SHOULD_NOT_APPEAR" not in orph_recs[0]["fact"]
          and "INJECT_SHOULD_NOT_APPEAR" not in (orph_recs[0].get("detail") or ""),
          (orph, orph_recs))
    orph_repeat = pa.check_orphaned_hold(canonical_override=canon_14)
    check("F6: second check_orphaned_hold deduplicates (returns repeat)",
          orph_repeat["tell"] == "repeat", orph_repeat)

    # Live PID is NOT treated as orphaned
    pa.write_sync_hold(canon_14, {"state": "merge_in_flight", "code": "merge_in_flight", "pid": os.getpid(), "pr_number": 99})
    live_chk = pa.check_orphaned_hold(canonical_override=canon_14)
    check("F6: live-PID hold is NOT flagged as orphaned", live_chk["orphaned"] is False, live_chk)

    # Clear hold SHA-pin check + sync_with_origin
    sync_blk = wt.sync_with_origin(canon_14)
    check("ordinary sync_with_origin refuses loudly while hold stands",
          bool(sync_blk) and "loam-sync-hold.json" in sync_blk, sync_blk)
    bad_clr = pa.clear_sync_hold(confirm_origin_main="0" * 40, canonical_override=canon_14)
    good_clr = pa.clear_sync_hold(confirm_origin_main=main_14, canonical_override=canon_14)
    check("clear_sync_hold refuses wrong SHA and clears on matching origin/main SHA",
          not bad_clr["ok"] and bad_clr["code"] == "origin_main_mismatch"
          and good_clr["ok"] and good_clr["cleared"] and wt.sync_with_origin(canon_14) is None,
          (bad_clr, good_clr))

    # 16. In-lock off-switch check (non-vacuous: flips right before final recheck)
    origin_sw, canon_sw = _init_repo_pair("inlock-off")
    main_sw = _git(canon_sw, "rev-parse", "main")
    cfg_flip = _write_cfg(TMP / "flip.toml", True)
    pr_sw, mb_sw, f_sw, ht_sw, mbt_sw, c_sw, wr_sw, rj_sw = _sample_pr_fixtures(main_sw, "9" * 40)
    sw_gets = {"n": 0}
    def _flip_on_recheck():
        sw_gets["n"] += 1
        if sw_gets["n"] == 2:
            _write_cfg(cfg_flip, False)
    ga_sw, gp_sw = _make_gh_mocks(pr_sw, mb_sw, f_sw, ht_sw, mbt_sw, c_sw, wr_sw, rj_sw, on_pr_get=_flip_on_recheck)
    r_sw = pa.carry_over_pr(7, expected_head_sha="9" * 40, expected_title=pr_sw["title"], config_path=cfg_flip,
                            repo_slug="sam-owner/demo", canonical_override=canon_sw, deny_override=[], gh_api_fn=ga_sw, gh_paginated_fn=gp_sw)
    check("in-lock off-switch check refuses merge when flipped before PUT /merge",
          not r_sw["ok"] and r_sw["code"] == "accept_disabled", r_sw)

    # 17. Pull-request project refused + zero leftover seal primitives
    orig_res = pa.eng.resolve_project
    try:
        class _PRProj:
            pull_request = True
            root = canon_sw
            live_lock = "Upstream"
        pa.eng.resolve_project = lambda _n: _PRProj()  # type: ignore[assignment]
        r_prp = pa.carry_over_pr(7, expected_head_sha="9" * 40, config_path=cfg_on, project_name="Upstream")
        check("Finding 13: pull-request project refused", not r_prp["ok"] and r_prp["code"] == "project_unsupported", r_prp)
    finally:
        pa.eng.resolve_project = orig_res

    src_text = (AGENTS / "lib" / "loam_pr_accept.py").read_text(encoding="utf-8")
    check("no seal, tmpfs, unshare, prlimit, exact-tree export, or post-merge deny scan remain",
          all(tok not in src_text for tok in ("unshare", "tmpfs", "prlimit", "export_exact_tree", "test_tail", "_parse_unified_diff_by_path")))

    print(f"\n{sum(results)}/{len(results)} passed")
    sys.exit(0 if all(results) else 1)
finally:
    shutil.rmtree(TMP, ignore_errors=True)
