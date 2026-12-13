#!/usr/bin/env python3
"""Tests for lib/loam_pr_accept.py on the real call path (no canonical_override).

Exercises:
- Real platform project shape (`Project("Loam", repo / "engineer", ..., platform=True)`)
  and real CLI subprocess with scratch LOAM_CONFIG (`wt.canonical(project)` == repo root).
- Test-merge tree `T` pre-merge verification (no 3-way merges) + single post-merge tree check.
- Self-finishing hold journal (`resolve_hold`): definite 405/409/422/403-ratelimit clear,
  502-but-merged auto-completion, 502-never-merged bounded release, killed-after-merge
  auto-completion, PID+start_ticks (N9), no double-tell, zero contributor text (N6/N7).
- N5 hunk-counting & LF-only patch parser, N8 local readiness + copied ignored path,
  N10 binary zero-change refusal, `.gitignore`, skip-CI, `(id, run_attempt)` run sort, Busy.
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
import loam_engineer as eng  # noqa: E402
import loam_lock  # noqa: E402
import loam_pr_accept as pa  # noqa: E402
import loam_worktree as wt  # noqa: E402

results: list[bool] = []


def check(label: str, ok: bool, detail: object = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}")
    if not ok and detail != "":
        print(f"      {detail!r}"[:1200])


def _git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    e = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", **(env or {})}
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True, env=e).stdout.strip()


def _blob_sha(data: bytes) -> str:
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def _make_agent(name: str) -> None:
    ws = TMP / "ai-labs" / name
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "agent.json").write_text(json.dumps({"name": name, "workspace": str(ws), "vault": str(TMP / "vault")}))


def _init_loam_pair(name: str) -> tuple[Path, Path, eng.Project]:
    """Create bare origin + canonical checkout with an `engineer/` subdir + real platform Project."""
    base = TMP / name
    origin, canonical = base / "origin.git", base / "canonical"
    origin.mkdir(parents=True)
    _git(origin, "init", "--bare", "-b", "main")
    subprocess.run(["git", "clone", str(origin), str(canonical)], capture_output=True, text=True, check=True)
    _git(canonical, "config", "user.name", "Sam Maintainer")
    _git(canonical, "config", "user.email", "100+sam-owner@users.noreply.github.com")
    (canonical / "engineer").mkdir(exist_ok=True)
    (canonical / "engineer" / "README.txt").write_text("harness dir\n", encoding="utf-8")
    (canonical / "CLA.md").write_text((AGENTS / "CLA.md").read_text(encoding="utf-8"), encoding="utf-8")
    (canonical / "app.txt").write_text("line 1\nline 2\nline 3\nline 4\nline 5\n", encoding="utf-8")
    _git(canonical, "add", "CLA.md", "app.txt", "engineer/README.txt")
    _git(canonical, "commit", "-m", "initial")
    _git(canonical, "push", "-u", "origin", "main")
    proj = eng.Project(name=f"Loam-{name}", root=canonical / "engineer", jobs=TMP / "jobs", platform=True)
    return origin, canonical, proj


def _tree_map_from_repo(repo: Path, ref: str = "HEAD") -> dict[str, dict[str, str]]:
    out = _git(repo, "ls-tree", "-r", ref)
    m: dict[str, dict[str, str]] = {}
    for ln in out.splitlines():
        meta, path = ln.split("\t", 1)
        mode, typ, sha = meta.split()
        m[path] = {"mode": mode, "type": typ, "sha": sha}
    return m


def _write_cfg(path: Path, enabled: bool) -> Path:
    path.write_text(f"[feedback]\naccept_enabled = {'true' if enabled else 'false'}\n", encoding="utf-8")
    return path


def _push_commit_to_origin(origin: Path, *, files: dict[str, tuple[bytes, str]],
                           author_name: str = "Ada Sample", author_email: str = "200+ada-sample@users.noreply.github.com",
                           title: str = "Commit", message: str = "Body", delete_paths: list[str] | None = None) -> tuple[str, str]:
    work = Path(tempfile.mkdtemp(dir=TMP, prefix="gh-squash-"))
    subprocess.run(["git", "clone", str(origin), str(work)], capture_output=True, text=True, check=True)
    _git(work, "checkout", "main")
    for dp in (delete_paths or []):
        if (work / dp).exists():
            _git(work, "rm", "--quiet", dp)
    for rel, (content, mode) in files.items():
        fp = work / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_bytes(content)
        if mode == "100755":
            fp.chmod(0o755)
        _git(work, "add", rel)
    env = {"GIT_AUTHOR_NAME": author_name, "GIT_AUTHOR_EMAIL": author_email,
           "GIT_COMMITTER_NAME": "GitHub", "GIT_COMMITTER_EMAIL": "noreply@github.com"}
    _git(work, "commit", "-m", title, "-m", message, env=env)
    sha, tree = _git(work, "rev-parse", "HEAD"), _git(work, "rev-parse", "HEAD^{tree}")
    _git(work, "push", "origin", "main")
    shutil.rmtree(work, ignore_errors=True)
    return sha, tree


def _compute_expected_tree_sha(origin: Path, *, files: dict[str, tuple[bytes, str]], delete_paths: list[str] | None = None) -> tuple[str, dict[str, dict[str, str]]]:
    """Compute exact git tree SHA + tree map for applying `files`/`delete_paths` onto origin/main."""
    work = Path(tempfile.mkdtemp(dir=TMP, prefix="tree-calc-"))
    subprocess.run(["git", "clone", str(origin), str(work)], capture_output=True, text=True, check=True)
    _git(work, "checkout", "main")
    for dp in (delete_paths or []):
        if (work / dp).exists():
            _git(work, "rm", "--quiet", dp)
    for rel, (content, mode) in files.items():
        fp = work / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_bytes(content)
        if mode == "100755":
            fp.chmod(0o755)
        _git(work, "add", rel)
    tsha = _git(work, "write-tree")
    _git(work, "commit", "-m", "preview", env={"GIT_AUTHOR_NAME": "x", "GIT_AUTHOR_EMAIL": "x@x", "GIT_COMMITTER_NAME": "x", "GIT_COMMITTER_EMAIL": "x@x"})
    tmap = _tree_map_from_repo(work, "HEAD")
    shutil.rmtree(work, ignore_errors=True)
    return tsha, tmap


def _sample_pr(
    canonical: Path, origin: Path, *, head_sha: str, merge_base_sha: str | None = None,
    files_add: dict[str, tuple[bytes, str]] | None = None, delete_paths: list[str] | None = None,
    compare_files: list[dict] | None = None,
    title: str = "Add greeting helper", opener: str = "ada-sample",
    commit_author_login: str | None = None,
    commit_author_name: str = "Ada Sample",
    commit_author_email: str = "200+ada-sample@users.noreply.github.com",
    include_dco: bool = True, include_cla: bool = True,
    extra_commits: list[dict] | None = None,
    test_merge_parents: list[str] | None = None,
    expected_tree_override: tuple[str, dict[str, dict[str, str]]] | None = None,
    head_tree_override: dict[str, dict[str, str]] | None = None,
    mb_tree_override: dict[str, dict[str, str]] | None = None,
    wf_runs: list[dict] | None = None, run_jobs: list[dict] | None = None,
):
    main_sha = _git(canonical, "rev-parse", "main")
    mb = merge_base_sha or main_sha
    f_add = {"hello.txt": (b"hello world\n", "100644")} if files_add is None else files_add
    del_p = delete_paths or []
    main_tree = _tree_map_from_repo(canonical, "main")
    mb_tree = mb_tree_override if mb_tree_override is not None else _tree_map_from_repo(canonical, mb)
    if head_tree_override is not None:
        head_tree = head_tree_override
    else:
        head_tree = dict(mb_tree)
        for dp in del_p:
            head_tree.pop(dp, None)
        for p, (data, mode) in f_add.items():
            head_tree[p] = {"mode": mode, "type": "blob", "sha": _blob_sha(data)}
    if expected_tree_override is not None:
        exp_tree_sha, exp_tree_map = expected_tree_override
    else:
        exp_tree_sha, exp_tree_map = _compute_expected_tree_sha(origin, files=f_add, delete_paths=del_p)

    if compare_files is None:
        compare_files = []
        for p, (data, _) in f_add.items():
            st = "modified" if p in mb_tree else "added"
            patch = "@@ -0,0 +1 @@\n+" + data.decode("utf-8", errors="replace").rstrip("\n")
            compare_files.append({"filename": p, "status": st, "additions": 1, "deletions": 0, "changes": 1, "patch": patch, "sha": _blob_sha(data)})
        for dp in del_p:
            compare_files.append({"filename": dp, "status": "removed", "additions": 0, "deletions": 1, "changes": 1, "patch": "@@ -1 +0,0 @@\n-old"})

    tm_sha = "c" * 40
    tm_parents = test_merge_parents if test_merge_parents is not None else [main_sha, head_sha]
    trailers = []
    if include_dco:
        trailers.append(f"Signed-off-by: {commit_author_name} <{commit_author_email}>")
    if include_cla:
        trailers.append(f"Contributor-agreement: CLA-1.0 {commit_author_name} <{commit_author_email}>")
    msg = f"{title}\n\n" + "\n".join(trailers) + ("\n" if trailers else "")
    pr_obj = {
        "number": 7, "state": "open", "draft": False, "merged": False,
        "title": title, "author_association": "NONE", "changed_files": len(compare_files),
        "mergeable": True, "mergeable_state": "clean", "merge_commit_sha": tm_sha,
        "user": {"login": opener, "type": "User"},
        "base": {"ref": "main", "sha": main_sha, "repo": {"full_name": "sam-owner/demo"}},
        "head": {"ref": "fix-greeting", "sha": head_sha, "repo": {"full_name": f"{opener}/demo"}},
    }
    gh_login = opener if commit_author_login is None else commit_author_login
    commits = [{
        "sha": head_sha, "parents": [{"sha": mb}],
        "author": {"login": gh_login} if gh_login else None,
        "commit": {"author": {"name": commit_author_name, "email": commit_author_email}, "message": msg},
    }] + list(extra_commits or [])
    if wf_runs is None:
        wf_runs = [{"id": 10, "run_attempt": 1, "path": ".github/workflows/checks.yml", "event": "pull_request",
                    "head_sha": head_sha, "status": "completed", "conclusion": "success"}]
    if run_jobs is None:
        run_jobs = [
            {"id": 1, "name": "Commit sign-off & CLA", "head_sha": head_sha, "status": "completed", "conclusion": "success"},
            {"id": 2, "name": "App tests (npm test)", "head_sha": head_sha, "status": "completed", "conclusion": "success"},
            {"id": 3, "name": "Runtime tests (tests/run-all)", "head_sha": head_sha, "status": "completed", "conclusion": "success"},
        ]
    trees = {head_sha: head_tree, mb: mb_tree, main_sha: main_tree, exp_tree_sha: exp_tree_map}
    return {
        "pr": pr_obj, "mb": mb, "files": compare_files, "trees": trees, "commits": commits,
        "wf_runs": wf_runs, "run_jobs": run_jobs, "tm_sha": tm_sha,
        "tm_parents": tm_parents, "exp_tree_sha": exp_tree_sha,
    }


def _make_gh(fx: dict, *, on_merge=None, on_pr_get=None, squash_author_login: str | None = None,
             thanks_log: list[str] | None = None):
    pr_obj = fx["pr"]
    opener = pr_obj["user"]["login"]

    def gh_api(ep: str, *, method: str = "GET", payload=None, timeout: int = 60):
        if ep.endswith("/pulls/7") and method == "GET":
            if on_pr_get:
                on_pr_get()
            return 200, dict(pr_obj), ""
        if f"/git/commits/{fx['tm_sha']}" in ep and method == "GET":
            return 200, {"sha": fx["tm_sha"], "parents": [{"sha": p} for p in fx["tm_parents"]],
                         "tree": {"sha": fx["exp_tree_sha"]}}, ""
        if "/compare/" in ep and method == "GET":
            return 200, {"merge_base_commit": {"sha": fx["mb"]}, "files": fx["files"]}, ""
        if "/git/trees/" in ep and method == "GET":
            sha = ep.split("/git/trees/", 1)[1].split("?", 1)[0]
            if sha in fx["trees"]:
                t = [{"path": k, **v} for k, v in fx["trees"][sha].items()]
                # Include a synthetic directory tree entry to prove tree-entries are filtered out!
                t.append({"path": "engineer", "mode": "040000", "type": "tree", "sha": "e" * 40})
                return 200, {"truncated": False, "tree": t}, ""
            return 404, {}, "tree missing"
        if ep.endswith("/pulls/7/merge") and method == "PUT":
            assert on_merge is not None, "Unexpected PUT /merge call"
            return on_merge(payload)
        if "/commits/" in ep and method == "GET":
            lg = opener if squash_author_login is None else squash_author_login
            return 200, {"author": {"login": lg} if lg else None}, ""
        if ep.endswith("/issues/7/comments") and method == "POST":
            if thanks_log is not None:
                thanks_log.append(str((payload or {}).get("body") or ""))
            return 201, {"id": 555}, ""
        return 404, {}, f"unhandled {method} {ep}"

    def gh_pag(ep: str, *, list_key=None, max_pages: int = 10, timeout: int = 60):
        if "/pulls/7/commits" in ep:
            return fx["commits"], False
        if "/actions/runs?" in ep:
            return fx["wf_runs"], False
        if "/actions/runs/" in ep and "/jobs" in ep:
            return fx["run_jobs"], False
        return [], False

    return gh_api, gh_pag


def _do_squash(origin: Path, files: dict[str, tuple[bytes, str]], *, delete_paths: list[str] | None = None,
               author_name: str = "Ada Sample", author_email: str = "200+ada-sample@users.noreply.github.com"):
    def _on_merge(payload):
        sha, _ = _push_commit_to_origin(origin, files=files, delete_paths=delete_paths,
                                        author_name=author_name, author_email=author_email,
                                        title=payload["commit_title"], message=payload["commit_message"])
        return 200, {"merged": True, "sha": sha}, ""
    return _on_merge


try:
    _make_agent("ada")
    _make_agent("bo")
    (TMP / "settings.json").write_text(json.dumps({"system": {"persona": "ada"}}))
    cfg_on = _write_cfg(TMP / "on.toml", True)
    cfg_off = _write_cfg(TMP / "off.toml", False)

    # 0. Zero canonical_override anywhere in lib/loam_pr_accept.py
    src_text = (AGENTS / "lib" / "loam_pr_accept.py").read_text(encoding="utf-8")
    check("no canonical_override, seal, tmpfs, or post-merge 3-way multiset remain in engine",
          all(tok not in src_text for tok in (
              "canonical_override", "unshare", "tmpfs", "prlimit", "export_exact_tree",
              "_main_touched_paths", "_parse_raw_diff_tree_z", "verify_squashed_merge",
          )))

    # 1. N1 + N3 + N6 + N7: Real platform project shape + real CLI subprocess with scratch LOAM_CONFIG
    o_n1, c_n1, p_n1 = _init_loam_pair("n1-real-path")
    check("N1: platform Project.root is engineer/ while wt.canonical(proj) is repo root",
          p_n1.root == c_n1 / "engineer" and wt.canonical(p_n1) == c_n1)
    check("N3: wt.sync_hold_path returns None on engineer/ (no .git), never a working-tree path",
          wt.sync_hold_path(p_n1.root) is None and wt.sync_hold_path(c_n1) == c_n1 / ".git" / "loam-sync-hold.json")

    wt_dir, gd_dir = TMP / "wt-ptr", TMP / "gd-ptr"
    wt_dir.mkdir(); gd_dir.mkdir()
    (wt_dir / ".git").write_text(f"gitdir: {gd_dir}\n", encoding="utf-8")
    check("N3: sync_hold_path resolves valid .git pointer and returns None for dangling pointer",
          wt.sync_hold_path(wt_dir) == gd_dir / "loam-sync-hold.json" and wt.sync_hold_path(TMP / "no-git") is None)

    # Engine writes hold -> landing's wt.canonical_ready refuses with ZERO contributor text (N1 + N6)
    pa.write_sync_hold(wt.canonical(p_n1), {
        "state": "post_merge_mismatch", "code": "tree_mismatch", "pr_number": 7,
        "repo": "sam-owner/demo", "message": "INJECT_PATH_OR_TITLE_SECRET",
    })
    r_ready: dict = {}
    ok_cr = wt.canonical_ready(wt.canonical(p_n1), r_ready)
    check("N1 + N6: hold written by engine blocks wt.canonical_ready with zero contributor text",
          not ok_cr and "loam-sync-hold.json" in r_ready.get("detail", "")
          and "tree_mismatch" in r_ready.get("detail", "")
          and "INJECT_PATH_OR_TITLE_SECRET" not in r_ready.get("detail", "")
          and not (p_n1.root / "loam-sync-hold.json").exists(), r_ready)
    # Also test wt.sync_with_origin directly when raw hold file on disk carries an untrusted "message" field!
    wt.sync_hold_path(c_n1).write_text(json.dumps({
        "state": "post_merge_mismatch", "code": "tree_mismatch", "pr_number": 7,
        "message": "RAW_ON_DISK_CONTRIBUTOR_SECRET",
    }), encoding="utf-8")
    raw_refusal = wt.sync_with_origin(c_n1) or ""
    check("N6 direct: wt.sync_with_origin ignores raw on-disk hold 'message' field",
          "tree_mismatch" in raw_refusal and "RAW_ON_DISK_CONTRIBUTOR_SECRET" not in raw_refusal, raw_refusal)

    # Real CLI subprocess with scratch LOAM_CONFIG pointing paths.root = c_n1!
    scratch_loam_toml = TMP / "scratch-loam.toml"
    scratch_loam_toml.write_text(
        f'[paths]\nhome = "{TMP}"\nroot = "{c_n1}"\n[feedback]\naccept_enabled = false\n', encoding="utf-8"
    )
    cli_env = {**os.environ, "LOAM_CONFIG": str(scratch_loam_toml)}
    cli_p = subprocess.run([sys.executable, str(AGENTS / "bin" / "loam-accept-pr"), "--inspect-hold"],
                           capture_output=True, text=True, env=cli_env, check=False)
    cli_out = json.loads(cli_p.stdout)
    check("N1 real CLI path: bin/loam-accept-pr --inspect-hold finds .git/loam-sync-hold.json via scratch LOAM_CONFIG",
          cli_p.returncode == 0 and cli_out["hold_active"] is True
          and cli_out["hold_path"] == str(c_n1 / ".git" / "loam-sync-hold.json"), (cli_out, cli_p.stderr))
    pa.clear_sync_hold_file(c_n1)

    # N7: bad repo slug refused
    r_bad_slug = pa.carry_over_pr(7, expected_head_sha="a" * 40, config_path=cfg_on, project=p_n1, repo_slug="../evil/slug")
    check("N7: invalid repo_slug refused before lock/network",
          not r_bad_slug["ok"] and r_bad_slug["code"] == "invalid_repo_slug", r_bad_slug)

    # Off-switch ignores LOAM_CONFIG env override
    old_lc = os.environ.get("LOAM_CONFIG")
    os.environ["LOAM_CONFIG"] = str(cfg_on)
    try:
        check("accept_enabled ignores LOAM_CONFIG env override",
              pa.accept_enabled(config_path=cfg_off) is False and pa.accept_enabled(config_path=cfg_on) is True)
    finally:
        if old_lc is None: os.environ.pop("LOAM_CONFIG", None)
        else: os.environ["LOAM_CONFIG"] = old_lc

    # 2. N5 hunk-counting + LF-only patch parser; N10 binary zero-change; .gitignore; skip-CI; (id, run_attempt) sort
    hunk_patch = "@@ -1,2 +1,4 @@\n ctx\n+++ secret_token\n+ok\rhidden_cr_secret\n+ok\u2028hidden_ls_secret\n-old\n"
    added_lns = pa._extract_added_lines(hunk_patch)
    check("N5: _extract_added_lines keeps '++ secret_token' inside hunk and splits strictly on LF (keeps CR/U+2028)",
          "++ secret_token" in added_lns and any("hidden_cr_secret" in x for x in added_lns)
          and any("hidden_ls_secret" in x for x in added_lns), added_lns)

    ok_gi, c_gi, _, _ = pa.check_pr_files_and_modes(
        [{"filename": "sub/.gitignore", "status": "added", "patch": "@@ -0,0 +1 @@\n+!engineer/CLAUDE.md"}],
        {"sub/.gitignore": {"mode": "100644", "sha": "a" * 40}}, {},
    )
    check(".gitignore refused as touches_gitignore", not ok_gi and c_gi == "touches_gitignore", (ok_gi, c_gi))

    ok_bin, c_bin, _, _ = pa.check_pr_files_and_modes(
        [{"filename": "blob.bin", "status": "added", "changes": 0, "patch": None}],
        {"blob.bin": {"mode": "100644", "sha": _blob_sha(b"\x00\x01\x02")}}, {},
    )
    check("N10: binary file (patch=None, changes=0, non-empty blob) refused as binary_or_incomplete",
          not ok_bin and c_bin == "binary_or_incomplete", (ok_bin, c_bin))

    ok_empty, c_empty, _, _ = pa.check_pr_files_and_modes(
        [{"filename": "empty.txt", "status": "added", "changes": 0, "patch": None}],
        {"empty.txt": {"mode": "100644", "sha": pa.EMPTY_BLOB_SHA}}, {},
    )
    check("N10: truly empty 0-byte file (EMPTY_BLOB_SHA) still allowed", ok_empty and c_empty == "ok", (ok_empty, c_empty))

    ok_cp, _, _, m_cp = pa.check_pr_files_and_modes(
        [{"filename": "copied.cfg", "previous_filename": "app.txt", "status": "copied", "changes": 0, "patch": None}],
        {"copied.cfg": {"mode": "100644", "sha": "b" * 40}}, {"app.txt": {"mode": "100644", "sha": "b" * 40}},
    )
    check("N8: copied file included in created_paths for local ignored check",
          ok_cp and "copied.cfg" in m_cp["created_paths"], (ok_cp, m_cp))

    check("skip-CI directive detected across variants",
          all(pa.has_skip_ci(s) for s in ("[skip ci]", "Fix [CI SKIP]", "x [no ci]", "[skip actions]", "skip-checks: true"))
          and not pa.has_skip_ci("Fix normal title"))

    # Checks run sort by (id, run_attempt)
    h_chk = "a" * 40
    runs_sort = [
        {"id": 100, "run_attempt": 1, "path": ".github/workflows/checks.yml", "event": "pull_request", "head_sha": h_chk, "status": "completed", "conclusion": "success"},
        {"id": 100, "run_attempt": 2, "path": ".github/workflows/checks.yml", "event": "pull_request", "head_sha": h_chk, "status": "completed", "conclusion": "failure"},
        {"id": 99, "run_attempt": 5, "path": ".github/workflows/checks.yml", "event": "pull_request", "head_sha": h_chk, "status": "completed", "conclusion": "success"},
    ]
    sel = pa.select_checks_workflow_run(runs_sort, head_sha=h_chk)
    check("checks run selects highest (id, run_attempt) so latest rerun failure overrides old success",
          sel is not None and sel["id"] == 100 and sel["run_attempt"] == 2 and sel["conclusion"] == "failure", sel)

    # 3. N8: local readiness (dirty, non-main, local_main_ahead vs main_diverged) + copied ignored path at repo root
    o_n8, c_n8, p_n8 = _init_loam_pair("n8-ready")
    (c_n8 / "app.txt").write_text("dirty edit\n", encoding="utf-8")
    r_dirty = pa.carry_over_pr(7, expected_head_sha="1" * 40, config_path=cfg_on, project=p_n8, repo_slug="sam-owner/demo")
    check("N8: dirty canonical tree refused as canonical_dirty", not r_dirty["ok"] and r_dirty["code"] == "canonical_dirty", r_dirty)
    _git(c_n8, "checkout", "--", "app.txt")

    _git(c_n8, "checkout", "-b", "side")
    r_side = pa.carry_over_pr(7, expected_head_sha="1" * 40, config_path=cfg_on, project=p_n8, repo_slug="sam-owner/demo")
    check("N8: non-main HEAD refused via wt.canonical_ready as canonical_not_on_main",
          not r_side["ok"] and r_side["code"] == "canonical_not_on_main", r_side)
    _git(c_n8, "checkout", "main")

    # Local 1 commit ahead -> local_main_ahead (NOT main_diverged)
    (c_n8 / "local_only.txt").write_text("ahead\n", encoding="utf-8")
    _git(c_n8, "add", "local_only.txt"); _git(c_n8, "commit", "-m", "local ahead")
    r_ahead = pa.carry_over_pr(7, expected_head_sha="1" * 40, config_path=cfg_on, project=p_n8, repo_slug="sam-owner/demo")
    check("N8: local main ahead of origin/main reports local_main_ahead (not main_diverged)",
          not r_ahead["ok"] and r_ahead["code"] == "local_main_ahead", r_ahead)
    _git(c_n8, "reset", "--hard", "origin/main")

    # Ignored file at repo root (NOT engineer/) blocks PR even with status="copied"
    (c_n8 / ".git/info/exclude").write_text("/local-secret.cfg\n", encoding="utf-8")
    (c_n8 / "local-secret.cfg").write_text("KEEP\n", encoding="utf-8")
    app_bytes = (c_n8 / "app.txt").read_bytes()
    fx_ig = _sample_pr(
        c_n8, o_n8, head_sha="2" * 40, files_add={"local-secret.cfg": (app_bytes, "100644")},
        compare_files=[{"filename": "local-secret.cfg", "previous_filename": "app.txt", "status": "copied", "changes": 0, "patch": None}],
    )
    ga_ig, gp_ig = _make_gh(fx_ig)
    r_ig = pa.carry_over_pr(7, expected_head_sha="2" * 40, expected_title=fx_ig["pr"]["title"], config_path=cfg_on,
                            project=p_n8, repo_slug="sam-owner/demo", deny_override=[], gh_api_fn=ga_ig, gh_paginated_fn=gp_ig)
    check("N1 + N8: copied file targeting root .git/info/exclude path refused before merge",
          not r_ig["ok"] and r_ig["code"] == "touches_local_ignored_path" and (c_n8 / "local-secret.cfg").read_text() == "KEEP\n", r_ig)

    # 4. Move 1: Behind main in ANOTHER file lands cleanly with tree == T; behind main in SAME file, rename over main-edited file,
    #    and file added under renamed dir are ALL refused pre-merge as needs_update with ZERO PUT /merge!
    o_m1, c_m1, p_m1 = _init_loam_pair("m1-trees")
    orig_main = _git(c_m1, "rev-parse", "main")
    _push_commit_to_origin(o_m1, files={"app.txt": (b"LINE 1 BY MAIN\nline 2\nline 3\nline 4\nline 5\n", "100644"),
                                        "main_other.txt": (b"main\n", "100644")}, title="Main move", message="Main move")
    pa._fetch_origin_main(c_m1); pa._inert_git(c_m1, "merge", "--ff-only", "refs/remotes/origin/main")

    # 4a. Behind main in ANOTHER file -> lands cleanly!
    thanks_m1: list[str] = []
    fx_ok = _sample_pr(c_m1, o_m1, head_sha="3" * 40, merge_base_sha=orig_main, files_add={"pr_new.txt": (b"new\n", "100644")})
    ga_ok, gp_ok = _make_gh(fx_ok, on_merge=_do_squash(o_m1, {"pr_new.txt": (b"new\n", "100644")}), thanks_log=thanks_m1)
    r_ok = pa.carry_over_pr(7, expected_head_sha="3" * 40, expected_title=fx_ok["pr"]["title"], config_path=cfg_on,
                            project=p_m1, repo_slug="sam-owner/demo", thanks_message="Thanks!", deny_override=[],
                            gh_api_fn=ga_ok, gh_paginated_fn=gp_ok)
    check("Move 1: behind-main PR in another file lands with zero hold, tree == T, and posts thanks",
          r_ok["ok"] and r_ok["state"] == "landed" and not wt.sync_hold_path(c_m1).exists()
          and _git(c_m1, "rev-parse", "main^{tree}") == fx_ok["exp_tree_sha"] and thanks_m1 == ["Thanks!"], r_ok)

    # 4b. Behind main in SAME file (3-way merge produces new blob != head_blob) -> refused pre-merge as needs_update!
    pr_app = b"line 1\nline 2\nline 3\nline 4\nLINE 5 BY PR\n"
    merged_3way = b"LINE 1 BY MAIN\nline 2\nline 3\nline 4\nLINE 5 BY PR\n"
    t3_sha, t3_map = _compute_expected_tree_sha(o_m1, files={"app.txt": (merged_3way, "100644")})
    fx_3w = _sample_pr(
        c_m1, o_m1, head_sha="4" * 40, merge_base_sha=orig_main,
        files_add={"app.txt": (pr_app, "100644")},
        compare_files=[{"filename": "app.txt", "status": "modified", "changes": 2, "patch": "@@ -5 +5 @@\n-line 5\n+LINE 5 BY PR"}],
        expected_tree_override=(t3_sha, t3_map),
    )
    ga_3w, gp_3w = _make_gh(fx_3w, on_merge=None)  # asserts PUT /merge is NEVER called!
    r_3w = pa.carry_over_pr(7, expected_head_sha="4" * 40, expected_title=fx_3w["pr"]["title"], config_path=cfg_on,
                            project=p_m1, repo_slug="sam-owner/demo", deny_override=[], gh_api_fn=ga_3w, gh_paginated_fn=gp_3w)
    check("Move 1 (N2/F16): behind-main 3-way merge in same file refused pre-merge as needs_update (zero PUT /merge)",
          not r_3w["ok"] and r_3w["state"] == "needs_update" and r_3w["code"] == "needs_update"
          and not wt.sync_hold_path(c_m1).exists(), r_3w)

    # 4c. Rename over file main edited -> T has main's edit at new name (!= head_blob) -> refused pre-merge!
    t_ren_sha, t_ren_map = _compute_expected_tree_sha(o_m1, files={"app_renamed.txt": (b"LINE 1 BY MAIN\nline 2\nline 3\nline 4\nline 5\n", "100644")}, delete_paths=["app.txt"])
    orig_app = b"line 1\nline 2\nline 3\nline 4\nline 5\n"
    fx_ren = _sample_pr(
        c_m1, o_m1, head_sha="5" * 40, merge_base_sha=orig_main,
        files_add={"app_renamed.txt": (orig_app, "100644")}, delete_paths=["app.txt"],
        compare_files=[{"filename": "app_renamed.txt", "previous_filename": "app.txt", "status": "renamed", "changes": 0, "patch": None}],
        expected_tree_override=(t_ren_sha, t_ren_map),
    )
    ga_ren, gp_ren = _make_gh(fx_ren, on_merge=None)
    r_ren = pa.carry_over_pr(7, expected_head_sha="5" * 40, expected_title=fx_ren["pr"]["title"], config_path=cfg_on,
                             project=p_m1, repo_slug="sam-owner/demo", deny_override=[], gh_api_fn=ga_ren, gh_paginated_fn=gp_ren)
    check("Move 1: rename over file main edited refused pre-merge as needs_update",
          not r_ren["ok"] and r_ren["state"] == "needs_update", r_ren)

    # 4d. File added under directory main renamed -> refused whether GitHub moves it to dirB/ OR resurrects dirA/!
    t_dir_sha, t_dir_map = _compute_expected_tree_sha(o_m1, files={"dirB/new.txt": (b"hi\n", "100644")})
    fx_dir = _sample_pr(
        c_m1, o_m1, head_sha="6" * 40, merge_base_sha=orig_main,
        files_add={"dirA/new.txt": (b"hi\n", "100644")}, expected_tree_override=(t_dir_sha, t_dir_map),
    )
    ga_dir, gp_dir = _make_gh(fx_dir, on_merge=None)
    r_dir = pa.carry_over_pr(7, expected_head_sha="6" * 40, expected_title=fx_dir["pr"]["title"], config_path=cfg_on,
                             project=p_m1, repo_slug="sam-owner/demo", deny_override=[], gh_api_fn=ga_dir, gh_paginated_fn=gp_dir)
    check("Move 1: file moved by directory rename refused pre-merge as needs_update",
          not r_dir["ok"] and r_dir["state"] == "needs_update", r_dir)

    # 4d2. Empirical GitHub behavior: GitHub does NOT move olddir/new.txt -> newdir/; vanished-dir guard STILL refuses pre-merge!
    mb_vd = {"olddir/a.txt": {"mode": "100644", "type": "blob", "sha": "1" * 40}}
    main_vd = {"newdir/a.txt": {"mode": "100644", "type": "blob", "sha": "1" * 40}}
    exp_vd = {**main_vd, "olddir/new.txt": {"mode": "100644", "type": "blob", "sha": "2" * 40}}
    ok_vd, code_vd, _ = pa.verify_expected_tree_matches_manifest(
        main_vd, exp_vd,
        {"added_or_mod": {"olddir/new.txt": {"head_mode": "100644", "head_blob": "2" * 40}},
         "deleted": set(), "all_paths": {"olddir/new.txt"}},
        mb_tree=mb_vd,
    )
    check("Move 1: file resurrecting vanished/renamed directory (olddir/ -> newdir/) refused pre-merge as needs_update",
          not ok_vd and code_vd == "needs_update", (ok_vd, code_vd))

    # 4e. Stale test merge commit parents -> refused pre-merge as merge_preview_stale!
    old_poll = pa.MERGEABLE_POLL_ATTEMPTS
    pa.MERGEABLE_POLL_ATTEMPTS = 1
    try:
        fx_st = _sample_pr(c_m1, o_m1, head_sha="7" * 40, test_merge_parents=[orig_main, "7" * 40])
        ga_st, gp_st = _make_gh(fx_st, on_merge=None)
        r_st = pa.carry_over_pr(7, expected_head_sha="7" * 40, expected_title=fx_st["pr"]["title"], config_path=cfg_on,
                                project=p_m1, repo_slug="sam-owner/demo", deny_override=[], gh_api_fn=ga_st, gh_paginated_fn=gp_st)
        check("Move 1: stale test merge commit (parents != [expected_main, head]) refused as merge_preview_stale",
              not r_st["ok"] and r_st["code"] == "merge_preview_stale", r_st)
    finally:
        pa.MERGEABLE_POLL_ATTEMPTS = old_poll

    # 4f. Post-merge tree tamper caught by single tree SHA equality -> holds & tells bo once; second resolve_hold does NOT re-tell!
    o_tm, c_tm, p_tm = _init_loam_pair("m1-tamper")
    fx_tm = _sample_pr(c_tm, o_tm, head_sha="8" * 40, files_add={"ok.txt": (b"clean\n", "100644")})
    ga_tm, gp_tm = _make_gh(fx_tm, on_merge=_do_squash(o_tm, {"ok.txt": (b"TAMPERED\n", "100644")}))
    la.done(la.pending("bo"))
    r_tm = pa.carry_over_pr(7, expected_head_sha="8" * 40, expected_title=fx_tm["pr"]["title"], config_path=cfg_on,
                            project=p_tm, repo_slug="sam-owner/demo", notify_agent="bo", deny_override=[],
                            gh_api_fn=ga_tm, gh_paginated_fn=gp_tm)
    bo_after_tm = la.pending("bo")
    res_again = pa.resolve_hold(project=p_tm, notify_agent="bo", gh_api_fn=ga_tm)
    check("Move 1 + N9: post-merge tree mismatch holds, tells bo once, and resolve_hold does NOT re-tell as orphaned",
          not r_tm["ok"] and r_tm["code"] == "tree_mismatch" and wt.sync_hold_path(c_tm).is_file()
          and len(bo_after_tm) == 1 and res_again.get("already_told") is True and len(la.pending("bo")) == 1,
          (r_tm, res_again, bo_after_tm))

    # 4g. Post-merge metadata drift (squash author != opener) does NOT hold — absorbs and tells bo once by code!
    o_md, c_md, p_md = _init_loam_pair("m2-metadata")
    la.done(la.pending("bo"))
    fx_md = _sample_pr(c_md, o_md, head_sha="9" * 40, files_add={"meta.txt": (b"ok\n", "100644")})
    ga_md, gp_md = _make_gh(fx_md, on_merge=_do_squash(o_md, {"meta.txt": (b"ok\n", "100644")}), squash_author_login="someone-else")
    r_md = pa.carry_over_pr(7, expected_head_sha="9" * 40, expected_title=fx_md["pr"]["title"], config_path=cfg_on,
                            project=p_md, repo_slug="sam-owner/demo", notify_agent="bo", deny_override=[],
                            gh_api_fn=ga_md, gh_paginated_fn=gp_md)
    bo_md = la.pending("bo")
    check("Move 2: unexpected squash author metadata absorbs without hold and notifies once by code",
          r_md["ok"] and r_md["state"] == "landed" and not wt.sync_hold_path(c_md).exists()
          and r_md["metadata_note"] == "squash_author_unexpected" and len(bo_md) == 1, (r_md, bo_md))

    # 5. Move 2 (N4): Definite 409 / rate-limit 403 clear immediately; 502-but-merged completed by resolve_hold;
    #    502-never-merged released after bound & told once; killed-after-merge completed by resolve_hold!
    o_n4, c_n4, p_n4 = _init_loam_pair("n4-holds")
    fx_409 = _sample_pr(c_n4, o_n4, head_sha="a" * 40, files_add={"f.txt": (b"x\n", "100644")})
    ga_409, gp_409 = _make_gh(fx_409, on_merge=lambda _p: (409, {"message": "Head branch was modified"}, "409"))
    r_409 = pa.carry_over_pr(7, expected_head_sha="a" * 40, expected_title=fx_409["pr"]["title"], config_path=cfg_on,
                             project=p_n4, repo_slug="sam-owner/demo", deny_override=[], gh_api_fn=ga_409, gh_paginated_fn=gp_409)
    check("N4: HTTP 409 proven unmerged clears hold immediately (needs_update)",
          not r_409["ok"] and r_409["state"] == "needs_update" and not wt.sync_hold_path(c_n4).exists(), r_409)

    ga_403, gp_403 = _make_gh(fx_409, on_merge=lambda _p: (403, {"message": "API rate limit exceeded"}, "403"))
    r_403 = pa.carry_over_pr(7, expected_head_sha="a" * 40, expected_title=fx_409["pr"]["title"], config_path=cfg_on,
                             project=p_n4, repo_slug="sam-owner/demo", deny_override=[], gh_api_fn=ga_403, gh_paginated_fn=gp_403)
    check("N4: rate-limit HTTP 403 proven unmerged clears hold immediately",
          not r_403["ok"] and r_403["code"] == "merge_refused_403" and not wt.sync_hold_path(c_n4).exists(), r_403)

    # 5b. 502 while real merge goes through -> hold stays -> resolve_hold verifies, fast-forwards, posts thanks, writes result_file!
    res_502_path = TMP / "res-502-merged.json"
    thanks_502: list[str] = []
    merged_sha_holder: dict[str, str] = {}
    def _merge_502_but_succeeds(payload):
        sha, _ = _push_commit_to_origin(o_n4, files={"f.txt": (b"x\n", "100644")},
                                        title=payload["commit_title"], message=payload["commit_message"])
        merged_sha_holder["sha"] = sha
        fx_409["pr"]["merged"] = True
        fx_409["pr"]["state"] = "closed"
        fx_409["pr"]["merge_commit_sha"] = sha
        return 502, {"message": "Bad Gateway"}, "502"

    ga_502, gp_502 = _make_gh(fx_409, on_merge=_merge_502_but_succeeds, thanks_log=thanks_502)
    r_502 = pa.carry_over_pr(7, expected_head_sha="a" * 40, expected_title=fx_409["pr"]["title"], config_path=cfg_on,
                             project=p_n4, repo_slug="sam-owner/demo", thanks_message="Thanks via resolver!",
                             result_file=str(res_502_path), deny_override=[], gh_api_fn=ga_502, gh_paginated_fn=gp_502)
    hold_mid = pa.read_sync_hold(c_n4)
    # Simulate the worker having exited so resolver sees dead writer
    pa.write_sync_hold(c_n4, {**hold_mid, "pid": 99999999, "pid_start_ticks": 1})
    r_res = pa.resolve_hold(project=p_n4, gh_api_fn=ga_502)
    rf_data = json.loads(res_502_path.read_text(encoding="utf-8"))
    check("N4: 502-but-merged keeps hold; resolve_hold verifies tree, fast-forwards, clears hold, posts thanks & writes result",
          not r_502["ok"] and r_502["state"] == "merge_uncertain" and hold_mid is not None
          and r_res["resolved"] and r_res["completed"] and not wt.sync_hold_path(c_n4).exists()
          and _git(c_n4, "rev-parse", "main") == merged_sha_holder["sha"]
          and thanks_502 == ["Thanks via resolver!"] and rf_data["state"] == "landed",
          (r_502, r_res, rf_data))

    # 5c. 502 where nothing ever merges -> waiting before bound -> released after bound, told once!
    o_un, c_un, p_un = _init_loam_pair("n4-never-merged")
    la.done(la.pending("bo"))
    res_un_path = TMP / "res-unmerged.json"
    fx_un = _sample_pr(c_un, o_un, head_sha="b" * 40, files_add={"u.txt": (b"u\n", "100644")})
    ga_un, gp_un = _make_gh(fx_un, on_merge=lambda _p: (502, {"message": "Bad Gateway"}, "502"))
    r_un = pa.carry_over_pr(7, expected_head_sha="b" * 40, expected_title=fx_un["pr"]["title"], config_path=cfg_on,
                            project=p_un, repo_slug="sam-owner/demo", notify_agent="bo", result_file=str(res_un_path),
                            deny_override=[], gh_api_fn=ga_un, gh_paginated_fn=gp_un, bound_s=600)
    h_un = pa.read_sync_hold(c_un)
    pa.write_sync_hold(c_un, {**h_un, "pid": 99999999, "pid_start_ticks": 1})
    r_wait = pa.resolve_hold(project=p_un, gh_api_fn=ga_un, now_fn=lambda: h_un["created_epoch"] + 60)
    r_rel = pa.resolve_hold(project=p_un, gh_api_fn=ga_un, now_fn=lambda: h_un["resolve_deadline_epoch"] + 1)
    bo_un = la.pending("bo")
    check("N4: ambiguous 502 never-merged stays held before bound, then releases at bound & tells bo once",
          r_un["state"] == "merge_uncertain" and r_wait.get("waiting") is True and wt.sync_hold_path(c_un).is_file() is False
          and r_rel.get("released_unresolved") is True and len(bo_un) == 1
          and "merge_unresolved_released" in bo_un[0]["fact"]
          and json.loads(res_un_path.read_text())["code"] == "merge_unresolved_released",
          (r_wait, r_rel, bo_un))

    # 5d. N9 PID + start_ticks: live PID with wrong start_ticks is NOT active; live PID with matching ticks IS active!
    pa.write_sync_hold(c_un, {"state": "merge_in_flight", "code": "merge_in_flight",
                              "pid": os.getpid(), "pid_start_ticks": pa._pid_start_ticks(os.getpid())})
    check("N9: live PID with matching start_ticks is treated as active writer",
          pa.resolve_hold(project=p_un).get("active_writer") is True)
    pa.write_sync_hold(c_un, {"state": "merge_in_flight", "code": "merge_in_flight",
                              "pid": os.getpid(), "pid_start_ticks": 0})
    check("N9: live PID with mismatched start_ticks (PID reuse) is NOT treated as active writer",
          pa.resolve_hold(project=p_un, notify_hold_fn=lambda **kw: "told").get("orphaned") is True)
    pa.clear_sync_hold_file(c_un)

    # 5e. Busy lock returns code="busy" cleanly (held by a separate process so re-entrancy does not bypass it)
    lock_ready = TMP / "lock-ready"
    holder_script = (
        f"import sys, time, pathlib\n"
        f"sys.path.insert(0, {str(AGENTS / 'lib')!r})\n"
        f"import loam_lock\n"
        f"with loam_lock.live({p_un.live_lock!r}, 'other-landing', wait_seconds=5):\n"
        f"    pathlib.Path({str(lock_ready)!r}).write_text('1')\n"
        f"    time.sleep(15)\n"
    )
    holder = subprocess.Popen([sys.executable, "-c", holder_script], env=cli_env)
    try:
        for _ in range(100):
            if lock_ready.exists():
                break
            import time as _t; _t.sleep(0.05)
        r_busy = pa.carry_over_pr(7, expected_head_sha="b" * 40, config_path=cfg_on, project=p_un,
                                  repo_slug="sam-owner/demo", lock_wait_s=0)
    finally:
        holder.terminate(); holder.wait(timeout=5)
    check("loam_lock.Busy handled cleanly as code='busy'", not r_busy["ok"] and r_busy["code"] == "busy", r_busy)

    # 5f. Skip-CI in PR title refused before merge
    fx_sc = _sample_pr(c_un, o_un, head_sha="b" * 40, title="Small fix [skip ci]")
    ga_sc, gp_sc = _make_gh(fx_sc, on_merge=None)
    r_sc = pa.carry_over_pr(7, expected_head_sha="b" * 40, expected_title=fx_sc["pr"]["title"], config_path=cfg_on,
                            project=p_un, repo_slug="sam-owner/demo", deny_override=[], gh_api_fn=ga_sc, gh_paginated_fn=gp_sc)
    check("skip-CI directive in PR title refused as skip_ci_directive",
          not r_sc["ok"] and r_sc["code"] == "skip_ci_directive", r_sc)

    # 5g. test_no_tracked_harness.py skips gracefully on a copy without .git
    snap = TMP / "no-git-snap"
    (snap / "tests").mkdir(parents=True)
    os.symlink(AGENTS / "lib", snap / "lib")
    os.symlink(AGENTS / "bin", snap / "bin")
    shutil.copy2(AGENTS / "tests" / "test_no_tracked_harness.py", snap / "tests" / "test_no_tracked_harness.py")
    p_snap = subprocess.run([sys.executable, str(snap / "tests" / "test_no_tracked_harness.py")],
                            capture_output=True, text=True, env=cli_env, check=False)
    check("test_no_tracked_harness.py skips cleanly on a tree without .git",
          p_snap.returncode == 0 and "SKIP" in p_snap.stdout, (p_snap.returncode, p_snap.stdout, p_snap.stderr))

    # 6. Regression suite: inert git, N5 +++ deny + allow, F5 author mismatch, F7 merge commit,
    #    killed-after-merge auto-completion, in-lock off-switch, clear_sync_hold, pull_request project
    o_p, c_p, p_p = _init_loam_pair("poison-git")
    marker, hdir = TMP / "poison-ran.txt", TMP / "poison-hooks"
    hdir.mkdir(exist_ok=True)
    pm = hdir / "post-merge"; pm.write_text(f"#!/bin/sh\ntouch {marker}\n", encoding="utf-8"); pm.chmod(0o755)
    for k, v in (("core.hooksPath", str(hdir)), ("core.fsmonitor", f"sh -c 'touch {marker}'"),
                 ("core.sshCommand", f"sh -c 'touch {marker}'"), ("diff.external", f"sh -c 'touch {marker}'")):
        _git(c_p, "config", k, v)
    _push_commit_to_origin(o_p, files={"p.txt": (b"x\n", "100644")}, title="Adv", message="Adv")
    pa._fetch_origin_main(c_p)
    pa._inert_git(c_p, "merge", "--ff-only", "--no-overwrite-ignore", "--quiet", "origin/main")
    check("inert git ignores poisoned hooksPath/fsmonitor/sshCommand/diff.external", not marker.exists())

    # N5 full-path: '++ secretword' inside hunk refused by push_deny; allow-listed line lands cleanly!
    deny_file = TMP / "push-deny.txt"
    deny_file.write_text("secretword\nallow docs/allowed.md secretword\n", encoding="utf-8")
    _git(c_p, "config", "loam.pushDeny", str(deny_file))
    fx_n5 = _sample_pr(
        c_p, o_p, head_sha="d" * 40, files_add={"note.txt": (b"++ secretword\n", "100644")},
        compare_files=[{"filename": "note.txt", "status": "added", "changes": 1, "patch": "@@ -0,0 +1 @@\n+++ secretword"}],
    )
    ga_n5, gp_n5 = _make_gh(fx_n5, on_merge=None)
    r_n5 = pa.carry_over_pr(7, expected_head_sha="d" * 40, expected_title=fx_n5["pr"]["title"], config_path=cfg_on,
                            project=p_p, repo_slug="sam-owner/demo", deny_override=None, gh_api_fn=ga_n5, gh_paginated_fn=gp_n5)
    check("N5 full path: '+++ secretword' (added '++ secretword') caught by push_deny",
          not r_n5["ok"] and r_n5["code"] == "push_deny", r_n5)

    fx_al = _sample_pr(c_p, o_p, head_sha="d" * 40, files_add={"docs/allowed.md": (b"mentions secretword ok\n", "100644")})
    ga_al, gp_al = _make_gh(fx_al, on_merge=_do_squash(o_p, {"docs/allowed.md": (b"mentions secretword ok\n", "100644")}))
    r_al = pa.carry_over_pr(7, expected_head_sha="d" * 40, expected_title=fx_al["pr"]["title"], config_path=cfg_on,
                            project=p_p, repo_slug="sam-owner/demo", deny_override=None, gh_api_fn=ga_al, gh_paginated_fn=gp_al)
    check("F4: deny-list allow line lands cleanly with zero hold",
          r_al["ok"] and r_al["state"] == "landed" and not wt.sync_hold_path(c_p).exists(), r_al)

    # F5 author mismatch + F7 update-branch merge commit
    fx_f5 = _sample_pr(c_p, o_p, head_sha="e" * 40, opener="ada-sample", commit_author_login="bob-other",
                       commit_author_name="Bob", commit_author_email="300+bob-other@users.noreply.github.com")
    ga_f5, gp_f5 = _make_gh(fx_f5, on_merge=None)
    r_f5 = pa.carry_over_pr(7, expected_head_sha="e" * 40, expected_title=fx_f5["pr"]["title"], config_path=cfg_on,
                            project=p_p, repo_slug="sam-owner/demo", deny_override=[], gh_api_fn=ga_f5, gh_paginated_fn=gp_f5)
    check("F5: commit author mismatch refused", not r_f5["ok"] and r_f5["code"] == "author_mismatch", r_f5)

    cur_p = _git(c_p, "rev-parse", "main")
    mc = {"sha": "f" * 40, "parents": [{"sha": "e" * 40}, {"sha": cur_p}], "author": {"login": "web-flow"},
          "commit": {"author": {"name": "GitHub", "email": "noreply@github.com"}, "message": "Merge branch 'main' into fix"}}
    fx_f7 = _sample_pr(c_p, o_p, head_sha="e" * 40, extra_commits=[mc], files_add={"f7.txt": (b"ok\n", "100644")})
    ga_f7, gp_f7 = _make_gh(fx_f7, on_merge=_do_squash(o_p, {"f7.txt": (b"ok\n", "100644")}))
    r_f7 = pa.carry_over_pr(7, expected_head_sha="e" * 40, expected_title=fx_f7["pr"]["title"], config_path=cfg_on,
                            project=p_p, repo_slug="sam-owner/demo", deny_override=[], gh_api_fn=ga_f7, gh_paginated_fn=gp_f7)
    check("F7: PR with Update-branch merge commit lands cleanly", r_f7["ok"] and r_f7["state"] == "landed", r_f7)

    # Killed right after PUT /merge (merge_in_flight + dead PID, GitHub shows merged=True) -> resolve_hold completes automatically!
    o_k, c_k, p_k = _init_loam_pair("killed-after-merge")
    main_k = _git(c_k, "rev-parse", "main")
    fx_k = _sample_pr(c_k, o_k, head_sha="1" * 40, files_add={"after_kill.txt": (b"survived\n", "100644")})
    squash_k, _ = _push_commit_to_origin(o_k, files={"after_kill.txt": (b"survived\n", "100644")}, title="Add (#7)", message="Body")
    fx_k["pr"]["merged"] = True; fx_k["pr"]["state"] = "closed"; fx_k["pr"]["merge_commit_sha"] = squash_k
    rf_k = TMP / "killed-res.json"
    thanks_k: list[str] = []
    pa.write_sync_hold(c_k, {
        "state": "merge_in_flight", "code": "merge_in_flight", "pid": 99999999, "pid_start_ticks": 1,
        "repo": "sam-owner/demo", "pr_number": 7, "expected_head_sha": "1" * 40,
        "expected_main_sha": main_k, "expected_tree_sha": fx_k["exp_tree_sha"],
        "expected_opener": "ada-sample", "thanks_message": "Completed after kill!",
        "result_file": str(rf_k), "created_at": "2026-12-13T00:00:00Z", "created_epoch": 1, "told_codes": [],
    })
    ga_k, _ = _make_gh(fx_k, thanks_log=thanks_k)
    r_k = pa.resolve_hold(project=p_k, gh_api_fn=ga_k)
    check("Move 2: accept killed right after merge call is auto-completed by resolve_hold without manual clear",
          r_k["resolved"] and r_k["completed"] and not wt.sync_hold_path(c_k).exists()
          and _git(c_k, "rev-parse", "main") == squash_k and thanks_k == ["Completed after kill!"]
          and json.loads(rf_k.read_text())["state"] == "landed", r_k)

    # In-lock off-switch flip before PUT /merge
    cfg_flip = _write_cfg(TMP / "flip.toml", True)
    fx_sw = _sample_pr(c_k, o_k, head_sha="2" * 40, files_add={"sw.txt": (b"x\n", "100644")})
    n_gets = {"n": 0}
    def _flip():
        n_gets["n"] += 1
        if n_gets["n"] == 2:
            _write_cfg(cfg_flip, False)
    ga_sw, gp_sw = _make_gh(fx_sw, on_merge=None, on_pr_get=_flip)
    r_sw = pa.carry_over_pr(7, expected_head_sha="2" * 40, expected_title=fx_sw["pr"]["title"], config_path=cfg_flip,
                            project=p_k, repo_slug="sam-owner/demo", deny_override=[], gh_api_fn=ga_sw, gh_paginated_fn=gp_sw)
    check("in-lock off-switch refuses before PUT /merge", not r_sw["ok"] and r_sw["code"] == "accept_disabled", r_sw)

    # clear_sync_hold pins origin/main SHA + pull_request project refused
    pa.write_sync_hold(c_k, {"state": "post_merge_mismatch", "code": "tree_mismatch", "pr_number": 7})
    cur_k = _git(c_k, "rev-parse", "main")
    bad_clr = pa.clear_sync_hold(confirm_origin_main="0" * 40, project=p_k)
    good_clr = pa.clear_sync_hold(confirm_origin_main=cur_k, project=p_k)
    check("clear_sync_hold refuses wrong SHA and clears on matching origin/main SHA",
          not bad_clr["ok"] and bad_clr["code"] == "origin_main_mismatch" and good_clr["ok"] and good_clr["cleared"])

    pr_proj = eng.Project(name="Upstream", root=c_k, jobs=TMP / "jobs", platform=False, record={"landing": "pull_request"})
    r_prp = pa.carry_over_pr(7, expected_head_sha="2" * 40, config_path=cfg_on, project=pr_proj)
    check("pull-request project refused", not r_prp["ok"] and r_prp["code"] == "project_unsupported", r_prp)

    print(f"\n{sum(results)}/{len(results)} passed")
    sys.exit(0 if all(results) else 1)
finally:
    shutil.rmtree(TMP, ignore_errors=True)
