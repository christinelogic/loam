#!/usr/bin/env python3
"""Tests for lib/loam_pr_accept.py (zero on-box PR execution, GitHub checks,
squash merge verification, simple refusals, write-ahead sync hold, real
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
    """Create a bare `origin.git` and cloned `canonical` repo with CLA.md on main."""
    base = TMP / name
    origin = base / "origin.git"
    canonical = base / "canonical"
    origin.mkdir(parents=True)
    _git(origin, "init", "--bare", "-b", "main")
    subprocess.run(["git", "clone", str(origin), str(canonical)], capture_output=True, text=True, check=True)
    _git(canonical, "config", "user.name", "Sam Maintainer")
    _git(canonical, "config", "user.email", "100+sam-owner@users.noreply.github.com")
    cla = (AGENTS / "CLA.md").read_text(encoding="utf-8")
    (canonical / "CLA.md").write_text(cla, encoding="utf-8")
    (canonical / "app.txt").write_text("line 1\nline 2\nline 3\nline 4\nline 5\n", encoding="utf-8")
    _git(canonical, "add", "CLA.md", "app.txt")
    _git(canonical, "commit", "-m", "initial")
    _git(canonical, "push", "-u", "origin", "main")
    return origin, canonical


def _write_cfg(path: Path, enabled: bool) -> Path:
    path.write_text(f"[feedback]\naccept_enabled = {'true' if enabled else 'false'}\n", encoding="utf-8")
    return path


def _sample_pr_fixtures(base_sha: str, head_sha: str, *, new_content: bytes = b"hello world\n",
                        filename: str = "hello.txt", mode: str = "100644",
                        opener: str = "ada-sample",
                        commit_author_name: str = "Ada Sample",
                        commit_author_email: str = "200+ada-sample@users.noreply.github.com",
                        include_dco: bool = True, include_cla: bool = True,
                        base_ref: str = "main", mergeable: bool | None = True,
                        mergeable_state: str = "clean",
                        checks: list[dict] | None = None,
                        wf_runs: list[dict] | None = None):
    trailers = []
    if include_dco:
        trailers.append(f"Signed-off-by: {commit_author_name} <{commit_author_email}>")
    if include_cla:
        trailers.append(f"Contributor-agreement: CLA-1.0 {commit_author_name} <{commit_author_email}>")
    msg = "Add greeting helper\n\n" + "\n".join(trailers) + ("\n" if trailers else "")
    patch = "@@ -0,0 +1 @@\n+" + new_content.decode("utf-8").rstrip("\n")
    pr_obj = {
        "number": 7, "state": "open", "draft": False, "merged": False,
        "title": "Add greeting helper", "author_association": "NONE",
        "mergeable": mergeable, "mergeable_state": mergeable_state,
        "user": {"login": opener, "type": "User"},
        "base": {"ref": base_ref, "sha": base_sha, "repo": {"full_name": "sam-owner/demo"}},
        "head": {"ref": "fix-greeting", "sha": head_sha, "repo": {"full_name": f"{opener}/demo"}},
    }
    files = [{
        "filename": filename, "status": "added", "additions": 1, "deletions": 0,
        "changes": 1, "patch": patch, "sha": _blob_sha(new_content),
    }]
    head_tree = {filename: {"mode": mode, "type": "blob", "sha": _blob_sha(new_content)}}
    base_tree: dict[str, dict[str, str]] = {}
    commits = [{
        "sha": head_sha,
        "author": {"login": opener},
        "commit": {
            "author": {"name": commit_author_name, "email": commit_author_email},
            "message": msg,
        },
    }]
    if checks is None:
        checks = [
            {"id": 1, "name": "Commit sign-off & CLA", "status": "completed", "conclusion": "success"},
            {"id": 2, "name": "App tests (npm test)", "status": "completed", "conclusion": "success"},
            {"id": 3, "name": "Runtime tests (tests/run-all)", "status": "completed", "conclusion": "success"},
        ]
    if wf_runs is None:
        wf_runs = [{"id": 10, "status": "completed", "conclusion": "success"}]
    return pr_obj, files, head_tree, base_tree, commits, checks, wf_runs


def _push_squash_to_origin(origin: Path, base_sha: str, *, files: dict[str, tuple[bytes, str]],
                           author_name: str, author_email: str, title: str, message: str,
                           delete_paths: list[str] | None = None) -> str:
    """Simulate GitHub's squash merge directly onto bare `origin.git`'s main."""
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

    # 2. Simple refusals: .github/, .gitattributes, symlink, submodule, binary, size, hidden unicode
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

    bidi = pa.detect_hidden_unicode("hello \u202e world \u200b")
    check("detect_hidden_unicode catches bidi RLO and ZWSP",
          bidi == ["U+200B", "U+202E"], bidi)

    # 3. GitHub checks verification
    ok, code, _ = pa.verify_github_checks(
        [{"id": 1, "name": "Commit sign-off & CLA", "status": "completed", "conclusion": "success"},
         {"id": 2, "name": "App tests (npm test)", "status": "completed", "conclusion": "success"},
         {"id": 3, "name": "Runtime tests (tests/run-all)", "status": "completed", "conclusion": "success"}],
        [{"id": 10, "status": "completed", "conclusion": "success"}],
    )
    check("verify_github_checks passes when all 3 required checks succeeded", ok and code == "ok", (ok, code))

    ok, code, _ = pa.verify_github_checks([], [{"id": 10, "status": "action_required"}])
    check("verify_github_checks flags action_required as checks_waiting_approval",
          not ok and code == "checks_waiting_approval", (ok, code))

    ok, code, _ = pa.verify_github_checks(
        [{"id": 1, "name": "Commit sign-off & CLA", "status": "completed", "conclusion": "success"},
         {"id": 2, "name": "App tests (npm test)", "status": "completed", "conclusion": "failure"},
         {"id": 3, "name": "Runtime tests (tests/run-all)", "status": "completed", "conclusion": "success"}],
        [],
    )
    check("verify_github_checks refuses failed check", not ok and code == "checks_failed", (ok, code))

    ok, code, _ = pa.verify_github_checks(
        [{"id": 1, "name": "Commit sign-off & CLA", "status": "completed", "conclusion": "success"}], [],
    )
    check("verify_github_checks refuses missing/pending required check",
          not ok and code == "checks_pending", (ok, code))

    # 4. Inert git ignores poisoned repo .git/config (hooksPath post-merge, diff.external, fsmonitor, sshCommand)
    poison_origin, poison_repo = _init_repo_pair("poison-git")
    marker = TMP / "poison-ran.txt"
    hook_dir = TMP / "poison-hooks"
    hook_dir.mkdir(exist_ok=True)
    post_merge = hook_dir / "post-merge"
    post_merge.write_text(f"#!/bin/sh\ntouch {marker}\n", encoding="utf-8")
    post_merge.chmod(0o755)
    _git(poison_repo, "config", "core.hooksPath", str(hook_dir))
    _git(poison_repo, "config", "core.fsmonitor", f"sh -c 'touch {marker}'")
    _git(poison_repo, "config", "core.sshCommand", f"sh -c 'touch {marker}'")
    _git(poison_repo, "config", "diff.external", f"sh -c 'touch {marker}'")
    # Advance poison_origin/main by 1 commit so merge --ff-only actually fast-forwards
    # (which WOULD run the poisoned post-merge hook if core.hooksPath weren't overridden!)
    _push_squash_to_origin(
        poison_origin, _git(poison_repo, "rev-parse", "main"),
        files={"p.txt": (b"x\n", "100644")},
        author_name="Sam", author_email="sam@example.invalid",
        title="Advance", message="Advance",
    )
    pa._fetch_origin_main(poison_repo)
    pa._inert_git(poison_repo, "merge", "--ff-only", "--quiet", "origin/main")
    pa._inert_git(poison_repo, "diff-tree", "-p", "--no-ext-diff", "--no-textconv", "HEAD~1", "HEAD")
    pa._inert_git(poison_repo, "status", "--porcelain")
    check("inert git + fetch_origin_main ignore poisoned hooksPath, diff.external, fsmonitor & sshCommand",
          not marker.exists(), marker.exists())

    # 5. Pull-request project refused (Finding 13)
    orig_resolve = pa.eng.resolve_project
    try:
        class _FakeProj:
            pull_request = True
            root = poison_repo
            live_lock = "Upstream"
        pa.eng.resolve_project = lambda name: _FakeProj()  # type: ignore[assignment]
        r_pr = pa.carry_over_pr(7, expected_head_sha="a" * 40, config_path=cfg_on, project_name="Upstream")
        check("Finding 13: pull-request project refused by carry_over_pr",
              not r_pr["ok"] and r_pr["code"] == "project_unsupported", r_pr)
    finally:
        pa.eng.resolve_project = orig_resolve

    # 6. Non-vacuous in-lock off-switch test: flips config DURING pre-merge PR recheck
    origin6, canon6 = _init_repo_pair("inlock-off")
    main6 = _git(canon6, "rev-parse", "main")
    head6 = "1" * 40
    cfg_flip = _write_cfg(TMP / "flip.toml", True)
    pr6, files6, ht6, bt6, commits6, checks6, wf6 = _sample_pr_fixtures(main6, head6)
    pr_get_count = {"n": 0}
    merge_called = {"n": 0}

    def gh_api_flip(ep: str, *, method: str = "GET", payload=None, timeout: int = 60):
        if ep.endswith("/pulls/7") and method == "GET":
            pr_get_count["n"] += 1
            if pr_get_count["n"] == 2:
                # Flip switch OFF inside live_lock right after the pre-merge PR read!
                _write_cfg(cfg_flip, False)
            return 200, pr6, ""
        if ep.endswith("/pulls/7/merge") and method == "PUT":
            merge_called["n"] += 1
            return 200, {"merged": True, "sha": "2" * 40}, ""
        return 404, {}, "not found"

    def gh_pag_flip(ep: str, *, list_key=None, max_pages=10, timeout=60):
        if "/files" in ep:
            return files6, False
        if "/commits?" in ep or ep.endswith("/commits"):
            return commits6, False
        if "check-runs" in ep:
            return checks6, False
        if "actions/runs" in ep:
            return wf6, False
        return [], False

    res_flip = pa.carry_over_pr(
        7, expected_head_sha=head6, repo_slug="sam-owner/demo",
        config_path=cfg_flip, canonical_override=canon6,
        gh_api_fn=gh_api_flip, gh_paginated_fn=gh_pag_flip,
        fetch_tree_fn=lambda r, s: (ht6 if s == head6 else bt6, False),
    )
    check("in-lock off-switch check refuses merge when flipped before PUT /merge",
          not res_flip["ok"] and res_flip["code"] == "accept_disabled"
          and pr_get_count["n"] == 2 and merge_called["n"] == 0
          and not wt.sync_hold_path(canon6).exists(),
          (res_flip, pr_get_count, merge_called))

    # 7. Engine's own DCO + CLA refusal (even if GitHub check claimed green)
    _, canon7 = _init_repo_pair("terms-refuse")
    main7 = _git(canon7, "rev-parse", "main")
    head7 = "2" * 40
    pr7, files7, ht7, bt7, commits7, checks7, wf7 = _sample_pr_fixtures(main7, head7, include_cla=False)
    res_terms = pa.carry_over_pr(
        7, expected_head_sha=head7, repo_slug="sam-owner/demo",
        config_path=cfg_on, canonical_override=canon7,
        gh_api_fn=lambda ep, **kw: (200, pr7, ""),
        gh_paginated_fn=lambda ep, **kw: (
            files7 if "/files" in ep else commits7 if ep.endswith("/commits") else checks7 if "check-runs" in ep else wf7, False
        ),
        fetch_tree_fn=lambda r, s: (ht7 if s == head7 else bt7, False),
    )
    check("engine refuses PR missing Contributor-agreement CLA trailer",
          not res_terms["ok"] and res_terms["code"] == "terms_failed", res_terms)

    # 8. Pre-flight deny scan catches denied word in git-quoted (UTF-8/space) filename
    _, canon8 = _init_repo_pair("deny-quoted")
    main8 = _git(canon8, "rev-parse", "main")
    head8 = "3" * 40
    quoted_name = "notes/café secretname.txt"
    pr8, files8, ht8, bt8, commits8, checks8, wf8 = _sample_pr_fixtures(main8, head8, filename=quoted_name)
    res_deny = pa.carry_over_pr(
        7, expected_head_sha=head8, repo_slug="sam-owner/demo",
        config_path=cfg_on, canonical_override=canon8,
        deny_override=["secretname"],
        gh_api_fn=lambda ep, **kw: (200, pr8, ""),
        gh_paginated_fn=lambda ep, **kw: (
            files8 if "/files" in ep else commits8 if ep.endswith("/commits") else checks8 if "check-runs" in ep else wf8, False
        ),
        fetch_tree_fn=lambda r, s: (ht8 if s == head8 else bt8, False),
    )
    check("deny scan refuses denied word in UTF-8/quoted filename",
          not res_deny["ok"] and res_deny["code"] == "push_deny", res_deny)

    # 9. Base retarget right before merge (inside live_lock) refused
    _, canon9 = _init_repo_pair("retarget-inlock")
    main9 = _git(canon9, "rev-parse", "main")
    head9 = "4" * 40
    pr9, files9, ht9, bt9, commits9, checks9, wf9 = _sample_pr_fixtures(main9, head9)
    n9 = {"k": 0}

    def gh_api_retarget(ep: str, *, method: str = "GET", payload=None, timeout: int = 60):
        if ep.endswith("/pulls/7") and method == "GET":
            n9["k"] += 1
            if n9["k"] == 2:
                retargeted = json.loads(json.dumps(pr9))
                retargeted["base"]["ref"] = "other-branch"
                return 200, retargeted, ""
            return 200, pr9, ""
        raise AssertionError(f"unexpected call {method} {ep}")

    res_ret = pa.carry_over_pr(
        7, expected_head_sha=head9, repo_slug="sam-owner/demo",
        config_path=cfg_on, canonical_override=canon9,
        gh_api_fn=gh_api_retarget,
        gh_paginated_fn=lambda ep, **kw: (
            files9 if "/files" in ep else commits9 if ep.endswith("/commits") else checks9 if "check-runs" in ep else wf9, False
        ),
        fetch_tree_fn=lambda r, s: (ht9 if s == head9 else bt9, False),
    )
    check("base retarget before merge refused with base_moved (merge never called)",
          not res_ret["ok"] and res_ret["code"] == "base_moved", res_ret)

    # 10. Clean squash merge E2E + subsequent ordinary landing keeps contributor author
    origin10, canon10 = _init_repo_pair("clean-squash")
    main10 = _git(canon10, "rev-parse", "main")
    head10 = "5" * 40
    content10 = b"hello from ada\n"
    pr10, files10, ht10, bt10, commits10, checks10, wf10 = _sample_pr_fixtures(
        main10, head10, new_content=content10
    )
    squash_sha_box: dict[str, str] = {}
    comment_posted: list[str] = []

    def gh_api_clean(ep: str, *, method: str = "GET", payload=None, timeout: int = 60):
        if ep.endswith("/pulls/7") and method == "GET":
            return 200, pr10, ""
        if ep.endswith("/pulls/7/merge") and method == "PUT":
            # Verify write-ahead hold ALREADY exists on disk BEFORE GitHub responds!
            assert wt.sync_hold_path(canon10).is_file(), "write-ahead hold MUST exist before PUT /merge!"
            assert payload["merge_method"] == "squash" and payload["sha"] == head10
            msha = _push_squash_to_origin(
                origin10, main10,
                files={"hello.txt": (content10, "100644")},
                author_name="Ada Sample", author_email="200+ada-sample@users.noreply.github.com",
                title=payload["commit_title"], message=payload["commit_message"],
            )
            squash_sha_box["sha"] = msha
            return 200, {"merged": True, "sha": msha}, ""
        if ep.endswith(f"/commits/{squash_sha_box.get('sha', '')}") and method == "GET":
            return 200, {"sha": squash_sha_box["sha"], "author": {"login": "ada-sample"}}, ""
        if ep.endswith("/issues/7/comments") and method == "POST":
            comment_posted.append(payload["body"])
            return 201, {"id": 999}, ""
        return 404, {}, "not found"

    res_clean = pa.carry_over_pr(
        7, expected_head_sha=head10, repo_slug="sam-owner/demo",
        thanks_message="Thanks Ada!", config_path=cfg_on, canonical_override=canon10,
        deny_override=[],
        gh_api_fn=gh_api_clean,
        gh_paginated_fn=lambda ep, **kw: (
            files10 if "/files" in ep else commits10 if ep.endswith("/commits") else checks10 if "check-runs" in ep else wf10, False
        ),
        fetch_tree_fn=lambda r, s: (ht10 if s == head10 else bt10, False),
    )
    local_after = _git(canon10, "rev-parse", "main")
    author_after = _git(canon10, "show", "-s", "--format=%an <%ae>", local_after)
    msg_after = _git(canon10, "show", "-s", "--format=%B", local_after)
    check("clean squash merge lands, clears write-ahead hold, preserves author & DCO+CLA trailers",
          res_clean["ok"] and res_clean["state"] == "landed"
          and local_after == squash_sha_box["sha"]
          and not wt.sync_hold_path(canon10).exists()
          and author_after == "Ada Sample <200+ada-sample@users.noreply.github.com>"
          and "Signed-off-by: Ada Sample <200+ada-sample@users.noreply.github.com>" in msg_after
          and "Contributor-agreement: CLA-1.0 Ada Sample <200+ada-sample@users.noreply.github.com>" in msg_after
          and comment_posted == ["Thanks Ada!"],
          (res_clean, author_after, msg_after))

    # 11. Write-ahead hold on TimeoutExpired during PUT /merge + REAL loam_attention.tell to bo
    origin11, canon11 = _init_repo_pair("timeout-hold")
    main11 = _git(canon11, "rev-parse", "main")
    head11 = "6" * 40
    pr11, files11, ht11, bt11, commits11, checks11, wf11 = _sample_pr_fixtures(main11, head11)

    def gh_api_timeout(ep: str, *, method: str = "GET", payload=None, timeout: int = 60):
        if ep.endswith("/pulls/7") and method == "GET":
            return 200, pr11, ""
        if ep.endswith("/pulls/7/merge") and method == "PUT":
            raise subprocess.TimeoutExpired(cmd=["gh", "api"], timeout=60)
        return 404, {}, ""

    la.done(la.pending())
    res_to = pa.carry_over_pr(
        7, expected_head_sha=head11, repo_slug="sam-owner/demo",
        notify_agent="bo", config_path=cfg_on, canonical_override=canon11,
        deny_override=[],
        gh_api_fn=gh_api_timeout,
        gh_paginated_fn=lambda ep, **kw: (
            files11 if "/files" in ep else commits11 if ep.endswith("/commits") else checks11 if "check-runs" in ep else wf11, False
        ),
        fetch_tree_fn=lambda r, s: (ht11 if s == head11 else bt11, False),
    )
    bo_notices = la.pending("bo")
    ada_notices = la.pending("ada")
    sync_err = wt.sync_with_origin(canon11)
    check("Finding 3: TimeoutExpired on PUT /merge leaves write-ahead hold standing",
          not res_to["ok"] and res_to["code"] == "merge_call_uncertain"
          and res_to.get("hold_written") is True
          and wt.sync_hold_path(canon11).is_file(), res_to)
    check("real loam_attention.tell delivers hold notice specifically to bo (not system persona ada)",
          res_to.get("told") == "told" and len(bo_notices) == 1 and len(ada_notices) == 0
          and "PR #7" in bo_notices[0]["fact"], (res_to.get("told"), bo_notices, ada_notices))
    check("ordinary sync_with_origin refuses loudly while write-ahead hold stands",
          bool(sync_err) and "loam-sync-hold.json" in (sync_err or ""), sync_err)

    insp = pa.inspect_sync_hold(canonical_override=canon11, repo_slug="sam-owner/demo",
                                gh_api_fn=lambda ep, **kw: (200, pr11, ""))
    check("inspect_sync_hold reports active hold, local/origin main, and live PR state",
          insp["hold_active"] and insp["local_main"] == main11 and insp["pr_state"]["merged"] is False, insp)

    bad_clr = pa.clear_sync_hold(confirm_origin_main="0" * 40, canonical_override=canon11)
    check("clear_sync_hold refuses wrong origin/main SHA",
          not bad_clr["ok"] and bad_clr["code"] == "origin_main_mismatch"
          and wt.sync_hold_path(canon11).is_file(), bad_clr)

    ok_clr = pa.clear_sync_hold(confirm_origin_main=main11, reason="verified unmerged", canonical_override=canon11)
    check("clear_sync_hold clears hold on matching origin/main SHA and sync_with_origin resumes",
          ok_clr["ok"] and ok_clr["cleared"] and not wt.sync_hold_path(canon11).exists()
          and wt.sync_with_origin(canon11) is None, ok_clr)

    # 12. Clean 405 conflict clears write-ahead hold ONLY after confirming PR unmerged & main unchanged
    origin12, canon12 = _init_repo_pair("conflict-405")
    main12 = _git(canon12, "rev-parse", "main")
    head12 = "7" * 40
    pr12, files12, ht12, bt12, commits12, checks12, wf12 = _sample_pr_fixtures(main12, head12)

    def gh_api_405(ep: str, *, method: str = "GET", payload=None, timeout: int = 60):
        if ep.endswith("/pulls/7") and method == "GET":
            return 200, pr12, ""
        if ep.endswith("/pulls/7/merge") and method == "PUT":
            return 405, {"message": "Pull Request is not mergeable"}, ""
        if ep.endswith("/git/ref/heads/main") and method == "GET":
            return 200, {"object": {"sha": main12}}, ""
        return 404, {}, ""

    res_405 = pa.carry_over_pr(
        7, expected_head_sha=head12, repo_slug="sam-owner/demo",
        config_path=cfg_on, canonical_override=canon12, deny_override=[],
        gh_api_fn=gh_api_405,
        gh_paginated_fn=lambda ep, **kw: (
            files12 if "/files" in ep else commits12 if ep.endswith("/commits") else checks12 if "check-runs" in ep else wf12, False
        ),
        fetch_tree_fn=lambda r, s: (ht12 if s == head12 else bt12, False),
    )
    check("confirmed 405 conflict returns state=needs_update and clears write-ahead hold",
          not res_405["ok"] and res_405["state"] == "needs_update" and res_405["code"] == "conflict"
          and not wt.sync_hold_path(canon12).exists(), res_405)

    # 13. Post-merge verification refusals (blob mismatch, author mismatch, extra file, mode mismatch)
    origin13, canon13 = _init_repo_pair("verify-mismatch")
    main13 = _git(canon13, "rev-parse", "main")
    head13 = "8" * 40
    pr13, files13, ht13, bt13, commits13, checks13, wf13 = _sample_pr_fixtures(
        main13, head13, new_content=b"expected line\n"
    )
    tampered_sha_box: dict[str, str] = {}

    def gh_api_tampered(ep: str, *, method: str = "GET", payload=None, timeout: int = 60):
        if ep.endswith("/pulls/7") and method == "GET":
            return 200, pr13, ""
        if ep.endswith("/pulls/7/merge") and method == "PUT":
            # GitHub merges subtly different content (extra indentation!)
            msha = _push_squash_to_origin(
                origin13, main13,
                files={"hello.txt": (b"  expected line\n", "100644")},
                author_name="Ada Sample", author_email="200+ada-sample@users.noreply.github.com",
                title=payload["commit_title"], message=payload["commit_message"],
            )
            tampered_sha_box["sha"] = msha
            return 200, {"merged": True, "sha": msha}, ""
        if ep.endswith(f"/commits/{tampered_sha_box.get('sha', '')}"):
            return 200, {"sha": tampered_sha_box["sha"], "author": {"login": "ada-sample"}}, ""
        return 404, {}, ""

    res_tamp = pa.carry_over_pr(
        7, expected_head_sha=head13, repo_slug="sam-owner/demo",
        config_path=cfg_on, canonical_override=canon13, deny_override=[],
        gh_api_fn=gh_api_tampered,
        gh_paginated_fn=lambda ep, **kw: (
            files13 if "/files" in ep else commits13 if ep.endswith("/commits") else checks13 if "check-runs" in ep else wf13, False
        ),
        fetch_tree_fn=lambda r, s: (ht13 if s == head13 else bt13, False),
    )
    check("post-merge blob mismatch (indentation) refuses fast-forward and keeps hold standing",
          not res_tamp["ok"] and res_tamp["code"] == "diff_blob_mismatch"
          and _git(canon13, "rev-parse", "main") == main13
          and wt.sync_hold_path(canon13).is_file(), res_tamp)

    # 13b. Post-merge author mismatch refused
    origin13b, canon13b = _init_repo_pair("verify-author")
    main13b = _git(canon13b, "rev-parse", "main")
    head13b = "9" * 40
    pr13b, files13b, ht13b, bt13b, commits13b, checks13b, wf13b = _sample_pr_fixtures(
        main13b, head13b, new_content=b"ok\n"
    )
    sha13b_box: dict[str, str] = {}

    def gh_api_bad_author(ep: str, *, method: str = "GET", payload=None, timeout: int = 60):
        if ep.endswith("/pulls/7") and method == "GET":
            return 200, pr13b, ""
        if ep.endswith("/pulls/7/merge") and method == "PUT":
            msha = _push_squash_to_origin(
                origin13b, main13b, files={"hello.txt": (b"ok\n", "100644")},
                author_name="Sam Maintainer", author_email="100+sam-owner@users.noreply.github.com",
                title=payload["commit_title"], message=payload["commit_message"],
            )
            sha13b_box["sha"] = msha
            return 200, {"merged": True, "sha": msha}, ""
        if ep.endswith(f"/commits/{sha13b_box.get('sha', '')}"):
            return 200, {"sha": sha13b_box["sha"], "author": {"login": "sam-owner"}}, ""
        return 404, {}, ""

    res_ba = pa.carry_over_pr(
        7, expected_head_sha=head13b, repo_slug="sam-owner/demo",
        config_path=cfg_on, canonical_override=canon13b, deny_override=[],
        gh_api_fn=gh_api_bad_author,
        gh_paginated_fn=lambda ep, **kw: (
            files13b if "/files" in ep else commits13b if ep.endswith("/commits") else checks13b if "check-runs" in ep else wf13b, False
        ),
        fetch_tree_fn=lambda r, s: (ht13b if s == head13b else bt13b, False),
    )
    check("post-merge author mismatch keeps hold standing and leaves local main untouched",
          not res_ba["ok"] and res_ba["code"] == "author_mismatch"
          and _git(canon13b, "rev-parse", "main") == main13b
          and wt.sync_hold_path(canon13b).is_file(), res_ba)

    # 13c. Post-merge extra path, mode mismatch, missing trailer, and post-merge deny on quoted path
    origin13c, canon13c = _init_repo_pair("verify-extra")
    main13c = _git(canon13c, "rev-parse", "main")
    extra_sha = _push_squash_to_origin(
        origin13c, main13c,
        files={"hello.txt": (b"ok\n", "100644"), "sneaky.txt": (b"extra\n", "100644")},
        author_name="Ada Sample", author_email="200+ada-sample@users.noreply.github.com",
        title="Add (#7)", message="Pull request #7 by @ada-sample.\n\nSigned-off-by: Ada Sample <200+ada-sample@users.noreply.github.com>\nContributor-agreement: CLA-1.0 Ada Sample <200+ada-sample@users.noreply.github.com>\n",
    )
    pa._fetch_origin_main(canon13c)
    _, _, _, exp_man = pa.check_pr_files_and_modes(
        [{"filename": "hello.txt", "status": "added", "additions": 1, "deletions": 0, "changes": 1, "patch": "@@ -0,0 +1 @@\n+ok"}],
        {"hello.txt": {"mode": "100644", "sha": _blob_sha(b"ok\n")}}, {},
    )
    ok_ex, code_ex, _ = pa.verify_squashed_merge(
        repo=canon13c, expected_main=main13c, merge_sha=extra_sha,
        pr_opener_login="ada-sample", repo_owner_login="sam-owner",
        expected_trailers=["Signed-off-by: Ada Sample <200+ada-sample@users.noreply.github.com>"],
        expected_manifest=exp_man, gh_commit_author_login="ada-sample", deny=[],
    )
    check("verify_squashed_merge refuses extra unreviewed file on origin/main",
          not ok_ex and code_ex == "diff_paths_mismatch", (ok_ex, code_ex))

    origin13d, canon13d = _init_repo_pair("verify-mode")
    main13d = _git(canon13d, "rev-parse", "main")
    mode_sha = _push_squash_to_origin(
        origin13d, main13d, files={"hello.txt": (b"ok\n", "100755")},
        author_name="Ada Sample", author_email="200+ada-sample@users.noreply.github.com",
        title="Add (#7)", message="Pull request #7 by @ada-sample.\n\nSigned-off-by: Ada Sample <200+ada-sample@users.noreply.github.com>\n",
    )
    pa._fetch_origin_main(canon13d)
    ok_md, code_md, _ = pa.verify_squashed_merge(
        repo=canon13d, expected_main=main13d, merge_sha=mode_sha,
        pr_opener_login="ada-sample", repo_owner_login="sam-owner",
        expected_trailers=["Signed-off-by: Ada Sample <200+ada-sample@users.noreply.github.com>"],
        expected_manifest=exp_man, gh_commit_author_login="ada-sample", deny=[],
    )
    check("verify_squashed_merge refuses file mode escalation (100644 -> 100755)",
          not ok_md and code_md == "diff_mode_mismatch", (ok_md, code_md))

    ok_tr, code_tr, _ = pa.verify_squashed_merge(
        repo=canon13d, expected_main=main13d, merge_sha=mode_sha,
        pr_opener_login="ada-sample", repo_owner_login="sam-owner",
        expected_trailers=["Contributor-agreement: CLA-1.0 Ada Sample <200+ada-sample@users.noreply.github.com>"],
        expected_manifest=exp_man, gh_commit_author_login="ada-sample", deny=[],
    )
    check("verify_squashed_merge refuses missing Contributor-agreement trailer",
          not ok_tr and code_tr == "trailer_missing", (ok_tr, code_tr))

    # Post-merge deny scan on quoted (UTF-8 + spaces) filename
    origin13e, canon13e = _init_repo_pair("verify-quoted-deny")
    main13e = _git(canon13e, "rev-parse", "main")
    qpath = "docs/café secretpath.txt"
    qsha = _push_squash_to_origin(
        origin13e, main13e, files={qpath: (b"clean body\n", "100644")},
        author_name="Ada Sample", author_email="200+ada-sample@users.noreply.github.com",
        title="Add (#7)", message="Pull request #7 by @ada-sample.\n\nSigned-off-by: Ada Sample <200+ada-sample@users.noreply.github.com>\n",
    )
    pa._fetch_origin_main(canon13e)
    _, _, _, exp_qman = pa.check_pr_files_and_modes(
        [{"filename": qpath, "status": "added", "additions": 1, "deletions": 0, "changes": 1, "patch": "@@ -0,0 +1 @@\n+clean body"}],
        {qpath: {"mode": "100644", "sha": _blob_sha(b"clean body\n")}}, {},
    )
    ok_qd, code_qd, _ = pa.verify_squashed_merge(
        repo=canon13e, expected_main=main13e, merge_sha=qsha,
        pr_opener_login="ada-sample", repo_owner_login="sam-owner",
        expected_trailers=["Signed-off-by: Ada Sample <200+ada-sample@users.noreply.github.com>"],
        expected_manifest=exp_qman, gh_commit_author_login="ada-sample", deny=["secretpath"],
    )
    check("post-merge verify_squashed_merge deny scan catches git-quoted UTF-8 filename",
          not ok_qd and code_qd == "push_deny", (ok_qd, code_qd))

    # Post-merge TimeoutExpired during commit lookup keeps hold standing
    origin13f, canon13f = _init_repo_pair("post-merge-timeout")
    main13f = _git(canon13f, "rev-parse", "main")
    head13f = "b" * 40
    pr13f, files13f, ht13f, bt13f, commits13f, checks13f, wf13f = _sample_pr_fixtures(main13f, head13f, new_content=b"ok\n")
    sha13f_box: dict[str, str] = {}

    def gh_api_post_to(ep: str, *, method: str = "GET", payload=None, timeout: int = 60):
        if ep.endswith("/pulls/7") and method == "GET":
            return 200, pr13f, ""
        if ep.endswith("/pulls/7/merge") and method == "PUT":
            msha = _push_squash_to_origin(
                origin13f, main13f, files={"hello.txt": (b"ok\n", "100644")},
                author_name="Ada Sample", author_email="200+ada-sample@users.noreply.github.com",
                title=payload["commit_title"], message=payload["commit_message"],
            )
            sha13f_box["sha"] = msha
            return 200, {"merged": True, "sha": msha}, ""
        if "/commits/" in ep:
            raise subprocess.TimeoutExpired(cmd=["gh", "api"], timeout=60)
        return 404, {}, ""

    res_pto = pa.carry_over_pr(
        7, expected_head_sha=head13f, repo_slug="sam-owner/demo",
        notify_agent="bo", config_path=cfg_on, canonical_override=canon13f, deny_override=[],
        gh_api_fn=gh_api_post_to,
        gh_paginated_fn=lambda ep, **kw: (
            files13f if "/files" in ep else commits13f if ep.endswith("/commits") else checks13f if "check-runs" in ep else wf13f, False
        ),
        fetch_tree_fn=lambda r, s: (ht13f if s == head13f else bt13f, False),
    )
    check("Finding 3: post-merge TimeoutExpired keeps write-ahead hold standing and leaves local main untouched",
          not res_pto["ok"] and res_pto["code"] == "post_merge_error"
          and _git(canon13f, "rev-parse", "main") == main13f
          and wt.sync_hold_path(canon13f).is_file(), res_pto)

    # 14. Clean 3-way merge when main edited non-overlapping line of same file
    origin14, canon14 = _init_repo_pair("three-way")
    base14 = _git(canon14, "rev-parse", "main")
    orig_app = (canon14 / "app.txt").read_bytes()
    # Main advances with a non-overlapping change at line 1
    main_app = b"line 1 (from main)\nline 2\nline 3\nline 4\nline 5\n"
    main14 = _push_squash_to_origin(
        origin14, base14, files={"app.txt": (main_app, "100644")},
        author_name="Sam Maintainer", author_email="100+sam-owner@users.noreply.github.com",
        title="Main edits line 1", message="",
    )
    # PR (based on base14) edits line 5
    pr_app = b"line 1\nline 2\nline 3\nline 4\nline 5 (from ada)\n"
    merged_app = b"line 1 (from main)\nline 2\nline 3\nline 4\nline 5 (from ada)\n"
    head14 = "a" * 40
    pr14, _, _, _, commits14, checks14, wf14 = _sample_pr_fixtures(base14, head14)
    files14 = [{
        "filename": "app.txt", "status": "modified", "additions": 1, "deletions": 1, "changes": 2,
        "patch": "@@ -3,3 +3,3 @@\n line 3\n line 4\n-line 5\n+line 5 (from ada)",
        "sha": _blob_sha(pr_app),
    }]
    ht14 = {"app.txt": {"mode": "100644", "type": "blob", "sha": _blob_sha(pr_app)}}
    bt14 = {"app.txt": {"mode": "100644", "type": "blob", "sha": _blob_sha(orig_app)}}
    sha14_box: dict[str, str] = {}

    def gh_api_3way(ep: str, *, method: str = "GET", payload=None, timeout: int = 60):
        if ep.endswith("/pulls/7") and method == "GET":
            return 200, pr14, ""
        if ep.endswith("/pulls/7/merge") and method == "PUT":
            msha = _push_squash_to_origin(
                origin14, main14, files={"app.txt": (merged_app, "100644")},
                author_name="Ada Sample", author_email="200+ada-sample@users.noreply.github.com",
                title=payload["commit_title"], message=payload["commit_message"],
            )
            sha14_box["sha"] = msha
            return 200, {"merged": True, "sha": msha}, ""
        if ep.endswith(f"/commits/{sha14_box.get('sha', '')}"):
            return 200, {"sha": sha14_box["sha"], "author": {"login": "ada-sample"}}, ""
        return 404, {}, ""

    res_3way = pa.carry_over_pr(
        7, expected_head_sha=head14, repo_slug="sam-owner/demo",
        config_path=cfg_on, canonical_override=canon14, deny_override=[],
        gh_api_fn=gh_api_3way,
        gh_paginated_fn=lambda ep, **kw: (
            files14 if "/files" in ep else commits14 if ep.endswith("/commits") else checks14 if "check-runs" in ep else wf14, False
        ),
        fetch_tree_fn=lambda r, s: (ht14 if s == head14 else bt14, False),
    )
    check("clean non-overlapping 3-way squash merge passes exact hunk verification and lands",
          res_3way["ok"] and res_3way["state"] == "landed"
          and (canon14 / "app.txt").read_bytes() == merged_app
          and not wt.sync_hold_path(canon14).exists(), res_3way)

    # 15. Ordinary install parity with 5cf27519 + NUL commit parser
    fake_job_dir = TMP / "job-dir"
    fake_job_dir.mkdir()
    (fake_job_dir / "brief.md").write_text("brief\n")
    fake_wt = TMP / "wt-demo"
    fake_wt.mkdir()
    fake_proj = pa.eng.Project("demo", canon10, fake_job_dir.parent, platform=False)
    script = wt.wall_script(fake_proj, {"path": str(fake_wt)}, fake_job_dir)
    check("ordinary wall_script has zero tmpfs, accepted-contributions, or brief.md bind",
          "tmpfs" not in script and "accepted-contributions" not in script and "brief.md" not in script,
          script)

    # NUL-delimited parser immune to \x1e/\x1f in commit body
    _, nul_repo = _init_repo_pair("nul-parser")
    b_nul = _git(nul_repo, "rev-parse", "main")
    (nul_repo / "x.txt").write_text("x\n")
    _git(nul_repo, "add", "x.txt")
    _git(nul_repo, "commit", "-m", "title\n\nbody\x1e0000\x1fFake\x1ffake@x\x1fsub\x1fbody\n")
    h_nul = _git(nul_repo, "rev-parse", "HEAD")
    parsed = pt._git_log_commits(nul_repo, b_nul, h_nul)
    check("Finding 12: \\x1e/\\x1f in commit message yields exactly 1 parsed commit",
          len(parsed) == 1, len(parsed))

    # Zero seal / rebase symbols remain in loam_pr_accept
    src_pa = (AGENTS / "lib" / "loam_pr_accept.py").read_text(encoding="utf-8")
    check("no seal, tmpfs, unshare, prlimit, or exact-tree export remain in loam_pr_accept.py",
          all(tok not in src_pa for tok in ("unshare", "tmpfs", "prlimit", "export_exact_tree", "run_untrusted_tests")),
          "found removed symbol")

finally:
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
