"""Verify accepted outside PR carry-over and the narrow push-gate carve-out."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
import loam_engineer as eng  # noqa: E402
import loam_lock  # noqa: E402
import loam_pr_accept as pr_accept  # noqa: E402
import loam_worktree as wt  # noqa: E402

fails = 0


def check(label: str, got, want) -> None:
    global fails
    ok = got == want
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label:68} {got!r}"
          + ("" if ok else f"\n      wanted {want!r}"))


def git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    merged = {**os.environ, **(env or {})}
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, env=merged, check=True,
    ).stdout.strip()


OWNER_NAME = "Sam Maintainer"
OWNER_EMAIL = "sam@example.invalid"
OWNER_WANT = f"{OWNER_NAME} <{OWNER_EMAIL}>"

CONTRIB_NAME = "Ada Sample"
CONTRIB_EMAIL = "1048576+ada-sample@users.noreply.github.com"
CONTRIB_WHO = f"{CONTRIB_NAME} <{CONTRIB_EMAIL}>"

OTHER_NAME = "Ben Outsider"
OTHER_EMAIL = "2097152+ben-outsider@users.noreply.github.com"
OTHER_WHO = f"{OTHER_NAME} <{OTHER_EMAIL}>"

SAMPLE_CLA = """# Contributor License Agreement

Version: CLA-1.0
Owner: sam-maintainer (Sam Maintainer)

Sample CLA text for unit testing.
"""

root = Path(tempfile.mkdtemp(prefix="loam-pr-accept-test-"))
saved_wt = wt.WORKTREES
saved_lock = loam_lock.LOCK_DIR
saved_grants_env = os.environ.get("LOAM_ACCEPTED_CONTRIBUTIONS_DIR")
saved_cfg_env = os.environ.get("LOAM_CONFIG")
wt.WORKTREES = root / "worktrees"
loam_lock.LOCK_DIR = root / "locks"
os.environ["LOAM_ACCEPTED_CONTRIBUTIONS_DIR"] = str(root / "grants")
os.environ.pop(loam_lock.LIVE_HELD_VAR, None)


def make_repo(name: str, *, deny_patterns: list[str] | None = None,
              test_cmd: str = "true") -> tuple[eng.Project, Path, Path]:
    origin = root / f"{name}.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    checkout = root / name
    subprocess.run(["git", "init", "-q", "-b", "main", str(checkout)], check=True)
    git(checkout, "config", "user.name", OWNER_NAME)
    git(checkout, "config", "user.email", OWNER_EMAIL)
    git(checkout, "config", "loam.pushGate", "true")
    if deny_patterns:
        deny_file = root / f"{name}-deny.txt"
        deny_file.write_text("\n".join(deny_patterns) + "\n", encoding="utf-8")
        git(checkout, "config", "loam.pushDeny", str(deny_file))
    (checkout / "CLA.md").write_text(SAMPLE_CLA, encoding="utf-8")
    (checkout / "app.txt").write_text("line 1\nline 2\nline 3\n", encoding="utf-8")
    (checkout / "other.txt").write_text("base\n", encoding="utf-8")
    git(checkout, "add", "-A")
    git(checkout, "commit", "-qm", "Initial commit")
    git(checkout, "remote", "add", "origin", str(origin))
    git(checkout, "push", "-q", "origin", "main")
    git(checkout, "fetch", "-q", "origin")
    project = eng.Project(
        name, checkout, root / f"{name}-jobs", platform=False,
        record={
            "name": name,
            "checkout": str(checkout),
            "test_command": test_cmd,
            "commit_identity": {
                "name": OWNER_NAME,
                "email": OWNER_EMAIL,
                "github_login": "sam-maintainer",
            },
        },
    )
    project.jobs.mkdir(parents=True, exist_ok=True)
    return project, checkout, origin


def commit_as(repo: Path, author_name: str, author_email: str,
              committer_name: str, committer_email: str, msg: str) -> str:
    env = {
        "GIT_AUTHOR_NAME": author_name,
        "GIT_AUTHOR_EMAIL": author_email,
        "GIT_COMMITTER_NAME": committer_name,
        "GIT_COMMITTER_EMAIL": committer_email,
    }
    git(repo, "commit", "-q", "--no-verify", "-m", msg, env=env)
    return git(repo, "rev-parse", "HEAD")


def signed_msg(subject: str, name: str = CONTRIB_NAME, email: str = CONTRIB_EMAIL,
               version: str = "1.0") -> str:
    return (
        f"{subject}\n\n"
        f"Signed-off-by: {name} <{email}>\n"
        f"Contributor-agreement: CLA-{version} {name} <{email}>\n"
    )


def make_pr_ref(origin: Path, base_repo: Path, pr_num: int,
                filename: str, content: str, msg: str, *,
                author_name: str = CONTRIB_NAME, author_email: str = CONTRIB_EMAIL) -> tuple[str, str]:
    """Create a synthetic outside PR commit on a scratch fork clone and push it
    to ``origin`` under ``refs/pull/<pr_num>/head`` (like GitHub)."""
    fork = root / f"fork-{origin.stem}-{pr_num}-{os.urandom(3).hex()}"
    subprocess.run(["git", "clone", "-q", str(origin), str(fork)], check=True)
    base_sha = git(fork, "rev-parse", "main")
    git(fork, "checkout", "-q", "-b", f"pr-{pr_num}")
    (fork / filename).write_text(content, encoding="utf-8")
    git(fork, "add", filename)
    head_sha = commit_as(fork, author_name, author_email, author_name, author_email, msg)
    git(fork, "push", "-q", "origin", f"HEAD:refs/pull/{pr_num}/head")
    return base_sha, head_sha


try:
    # -----------------------------------------------------------------------
    # 0. Accept switch is OFF by default and refuses both CLI/carry_over and save_grant
    # -----------------------------------------------------------------------
    check("accept_enabled() is False by default", pr_accept.accept_enabled(), False)
    proj0, _repo0, _origin0 = make_repo("disabled-check")
    dis_res = pr_accept.carry_over_pr(proj0, 1, gh_repo="example/loam", github_mode=False)
    check("carry_over_pr refuses when accept_enabled is False", dis_res.get("code"), "accept_disabled")
    check("CLI main() exits 1 when accept_enabled is False", pr_accept.main(["--pr", "1"]), 1)

    # Enable the switch in a scratch LOAM_CONFIG for the remaining carry-over tests.
    orig_cfg_text = Path(saved_cfg_env).read_text(encoding="utf-8") if saved_cfg_env and Path(saved_cfg_env).is_file() else ""
    enabled_cfg = root / "loam-accept-on.toml"
    enabled_cfg.write_text(orig_cfg_text + "\n[feedback]\naccept_enabled = true\n", encoding="utf-8")
    os.environ["LOAM_CONFIG"] = str(enabled_cfg)
    check("accept_enabled() is True when [feedback] accept_enabled = true", pr_accept.accept_enabled(), True)

    # -----------------------------------------------------------------------
    # 1. Unaccepted foreign author is ALWAYS refused, even with valid DCO+CLA
    # -----------------------------------------------------------------------
    proj1, repo1, origin1 = make_repo("unaccepted", deny_patterns=["SECRET_TOKEN"])
    base1 = git(repo1, "rev-parse", "main")
    (repo1 / "contrib.txt").write_text("from outside\n", encoding="utf-8")
    git(repo1, "add", "contrib.txt")
    c_unaccepted = commit_as(repo1, CONTRIB_NAME, CONTRIB_EMAIL, OWNER_NAME, OWNER_EMAIL,
                             signed_msg("Outside change without acceptance"))
    problems = wt.push_gate(repo1, base1, head=c_unaccepted, expected=(OWNER_NAME, OWNER_EMAIL))
    check("unaccepted foreign author with DCO+CLA is refused by push_gate", bool(problems), True)
    check("refusal names foreign author", any(CONTRIB_WHO in p for p in problems), True)
    # Also verify reauthor_landed refuses to silently erase outside CLA commit.
    reauth = wt.reauthor_landed(repo1, base1, expected=(OWNER_NAME, OWNER_EMAIL))
    check("reauthor_landed does not erase outside DCO+CLA commit", reauth, None)
    check("main still points to foreign commit for gate to refuse loudly",
          git(repo1, "rev-parse", "main"), c_unaccepted)

    # -----------------------------------------------------------------------
    # 2. Forged or tampered accepted-contribution.json in job_dir is refused
    # -----------------------------------------------------------------------
    jdir = root / "fake-job"
    jdir.mkdir()
    fake_grant = {
        "version": pr_accept.GRANT_VERSION,
        "grant_id": "deadbeef12345678",
        "repo": "example/loam",
        "pr_number": 99,
        "head_sha": "a" * 40,
        "expected_cla_version": "1.0",
        "terms_check_passed": True,
        "commits": [{
            "sha": "a" * 40,
            "author_name": CONTRIB_NAME,
            "author_email": CONTRIB_EMAIL,
        }],
    }
    (jdir / pr_accept.JOB_GRANT_FILE).write_text(json.dumps(fake_grant), encoding="utf-8")
    check("forged job_dir grant absent from grants_dir is refused",
          pr_accept.grant_for_job(jdir), None)

    pr_accept.save_grant(fake_grant)
    check("valid saved grant matching job_dir is accepted",
          (pr_accept.grant_for_job(jdir) or {}).get("grant_id"), "deadbeef12345678")

    # Tamper with local job_dir copy (add a second author) -> must be refused!
    tampered = json.loads(json.dumps(fake_grant))
    tampered["commits"].append({
        "sha": "b" * 40,
        "author_name": OTHER_NAME,
        "author_email": OTHER_EMAIL,
    })
    (jdir / pr_accept.JOB_GRANT_FILE).write_text(json.dumps(tampered), encoding="utf-8")
    check("tampered job_dir grant is refused", pr_accept.grant_for_job(jdir), None)
    pr_accept.clear_grant("deadbeef12345678")

    # -----------------------------------------------------------------------
    # 3. Preconditions: missing DCO/CLA, wrong CLA version, failed GH check
    # -----------------------------------------------------------------------
    proj_pre, repo_pre, origin_pre = make_repo("precond")
    b_bad1, h_bad1 = make_pr_ref(origin_pre, repo_pre, 10, "x.txt", "x\n",
                                 "Missing trailers completely\n")
    b_bad2, h_bad2 = make_pr_ref(origin_pre, repo_pre, 11, "x.txt", "x\n",
                                 signed_msg("Wrong CLA version", version="2.0"))
    b_good, h_good = make_pr_ref(origin_pre, repo_pre, 12, "x.txt", "good\n",
                                 signed_msg("Valid DCO and CLA"))

    def fake_gh_get(pr_map: dict, check_map: dict):
        def _get(path: str):
            for num, payload in pr_map.items():
                if path == f"/repos/example/loam/pulls/{num}":
                    return payload
            for sha, payload in check_map.items():
                if path.startswith(f"/repos/example/loam/commits/{sha}/check-runs"):
                    return payload
            raise pr_accept.AcceptError(f"unexpected path {path}", code="unexpected")
        return _get

    def pr_payload(num: int, base_sha: str, head_sha: str, *, state: str = "open",
                   draft: bool = False, base_ref: str = "main",
                   maintainer_can_modify: bool = False) -> dict:
        return {
            "number": num,
            "state": state,
            "draft": draft,
            "merged": False,
            "title": f"Fix #{num}",
            "html_url": f"https://github.com/example/loam/pull/{num}",
            "user": {"login": "ada-sample"},
            "author_association": "NONE",
            "maintainer_can_modify": maintainer_can_modify,
            "base": {"ref": base_ref, "sha": base_sha},
            "head": {"ref": f"pr-{num}", "sha": head_sha,
                     "repo": {"full_name": "ada-sample/loam"}},
        }

    def check_runs(conclusion: str = "success", status: str = "completed") -> dict:
        return {"check_runs": [{"id": 1, "name": pr_accept.TERMS_CHECK_NAME,
                                "status": status, "conclusion": conclusion}]}

    # 3a. Missing GitHub check run refused when require_github_check=True
    got_code = None
    try:
        pr_accept.verify_pr_preconditions(
            repo_pre, 12, gh_repo="example/loam", require_github_check=True,
            github_get=fake_gh_get({12: pr_payload(12, b_good, h_good)}, {h_good: {"check_runs": []}}),
        )
    except pr_accept.AcceptError as exc:
        got_code = exc.code
    check("missing GitHub DCO+CLA check run is refused", got_code, "terms_check_failed")

    # 3b. Failed GitHub check run refused
    got_code = None
    try:
        pr_accept.verify_pr_preconditions(
            repo_pre, 12, gh_repo="example/loam", require_github_check=True,
            github_get=fake_gh_get({12: pr_payload(12, b_good, h_good)},
                                   {h_good: check_runs("failure")}),
        )
    except pr_accept.AcceptError as exc:
        got_code = exc.code
    check("failed GitHub DCO+CLA check run is refused", got_code, "terms_check_failed")

    # 3c. Missing trailers refused locally even if GitHub check claimed success
    got_code = None
    try:
        pr_accept.verify_pr_preconditions(
            repo_pre, 10, gh_repo="example/loam", require_github_check=True,
            github_get=fake_gh_get({10: pr_payload(10, b_bad1, h_bad1)},
                                   {h_bad1: check_runs("success")}),
        )
    except pr_accept.AcceptError as exc:
        got_code = exc.code
    check("missing local DCO+CLA trailers refused even if GH check passes", got_code, "terms_failed")

    # 3d. Wrong CLA version refused locally
    got_code = None
    try:
        pr_accept.verify_pr_preconditions(
            repo_pre, 11, gh_repo="example/loam", require_github_check=False,
            github_get=fake_gh_get({11: pr_payload(11, b_bad2, h_bad2)}, {}),
        )
    except pr_accept.AcceptError as exc:
        got_code = exc.code
    check("wrong CLA version (2.0 vs main:CLA.md 1.0) is refused", got_code, "terms_failed")

    # 3e. Valid PR + passing check succeeds and returns narrow grant
    valid_grant = pr_accept.verify_pr_preconditions(
        repo_pre, 12, gh_repo="example/loam", require_github_check=True,
        github_get=fake_gh_get({12: pr_payload(12, b_good, h_good)},
                               {h_good: check_runs("success")}),
    )
    check("valid PR + passing check returns valid grant", pr_accept.is_valid_grant(valid_grant), True)
    check("grant captures exact contributor author",
          valid_grant["commits"][0]["author_email"], CONTRIB_EMAIL)

    # -----------------------------------------------------------------------
    # 4. Push-gate carve-out bounds: deny list, extra commits, wrong author
    # -----------------------------------------------------------------------
    proj_b, repo_b, origin_b = make_repo("bounds", deny_patterns=["FORBIDDEN_SECRET"])
    base_b = git(repo_b, "rev-parse", "main")

    # 4a. Accepted contributor commit hitting loam.pushDeny is STILL refused
    (repo_b / "leak.txt").write_text("value=FORBIDDEN_SECRET\n", encoding="utf-8")
    git(repo_b, "add", "leak.txt")
    c_leak = commit_as(repo_b, CONTRIB_NAME, CONTRIB_EMAIL, OWNER_NAME, OWNER_EMAIL,
                       signed_msg("Add config"))
    leak_grant = {
        **valid_grant,
        "grant_id": "1111222233334444",
        "commits": [{"sha": c_leak, "author_name": CONTRIB_NAME, "author_email": CONTRIB_EMAIL}],
    }
    p_leak = wt.push_gate(repo_b, base_b, head=c_leak, expected=(OWNER_NAME, OWNER_EMAIL),
                          accepted=leak_grant)
    check("accepted PR commit hitting loam.pushDeny is still refused",
          any("FORBIDDEN_SECRET" in p for p in p_leak), True)

    # Reset repo_b back to base_b for next subchecks
    git(repo_b, "reset", "--hard", base_b)

    # 4b. Extra spoofed commit exceeding len(grant['commits']) is refused
    (repo_b / "f1.txt").write_text("one\n", encoding="utf-8")
    git(repo_b, "add", "f1.txt")
    c_one = commit_as(repo_b, CONTRIB_NAME, CONTRIB_EMAIL, OWNER_NAME, OWNER_EMAIL,
                      signed_msg("First commit"))
    (repo_b / "f2.txt").write_text("two\n", encoding="utf-8")
    git(repo_b, "add", "f2.txt")
    c_two = commit_as(repo_b, CONTRIB_NAME, CONTRIB_EMAIL, OWNER_NAME, OWNER_EMAIL,
                      signed_msg("Second unaccepted commit"))
    one_grant = {
        **valid_grant,
        "grant_id": "2222333344445555",
        "commits": [{"sha": c_one, "author_name": CONTRIB_NAME, "author_email": CONTRIB_EMAIL}],
    }
    p_extra = wt.push_gate(repo_b, base_b, head=c_two, expected=(OWNER_NAME, OWNER_EMAIL),
                           accepted=one_grant)
    check("extra foreign commit exceeding grant commit count is refused",
          any("exceeds accepted commit count" in p for p in p_extra), True)

    # 4c. Different foreign author not in grant is refused
    git(repo_b, "reset", "--hard", base_b)
    (repo_b / "f3.txt").write_text("three\n", encoding="utf-8")
    git(repo_b, "add", "f3.txt")
    c_other = commit_as(repo_b, OTHER_NAME, OTHER_EMAIL, OWNER_NAME, OWNER_EMAIL,
                        signed_msg("Sneaky commit", name=OTHER_NAME, email=OTHER_EMAIL))
    p_other = wt.push_gate(repo_b, base_b, head=c_other, expected=(OWNER_NAME, OWNER_EMAIL),
                           accepted=one_grant)
    check("different foreign author not in grant is refused", bool(p_other), True)

    # -----------------------------------------------------------------------
    # 5. Clean rebase carry-over end-to-end (main moved + simulated GH rebase)
    # -----------------------------------------------------------------------
    proj_c, repo_c, origin_c = make_repo("clean-carry", deny_patterns=["TOP_SECRET"])
    pr_base_c, pr_head_c = make_pr_ref(
        origin_c, repo_c, 21, "feature.txt", "clean contribution\n",
        signed_msg("Add clean contribution"),
    )
    # Advance main on origin with an unrelated commit so rebase is real!
    (repo_c / "other.txt").write_text("base\nmain moved ahead\n", encoding="utf-8")
    git(repo_c, "add", "other.txt")
    main_moved = commit_as(repo_c, OWNER_NAME, OWNER_EMAIL, OWNER_NAME, OWNER_EMAIL,
                           "Main advances independently")
    git(repo_c, "push", "-q", "origin", "main")

    gh_merged_calls: list[dict] = []
    gh_comment_calls: list[dict] = []

    def sim_gh_api(path: str, *, method: str = "GET", body: dict | None = None, timeout: int = 60):
        if method == "GET" and path == "/repos/example/loam/pulls/21":
            return 200, pr_payload(21, pr_base_c, pr_head_c)
        if method == "GET" and path.startswith(f"/repos/example/loam/commits/{pr_head_c}/check-runs"):
            return 200, check_runs("success")
        if method == "PUT" and path == "/repos/example/loam/pulls/21/merge":
            gh_merged_calls.append({"path": path, "body": body})
            # Simulate GitHub's rebase merge on bare origin: replay pr_head_c onto origin/main
            # preserving author/date/message verbatim, with owner as committer.
            sim_clone = root / "sim-gh-rebase"
            subprocess.run(["git", "clone", "-q", str(origin_c), str(sim_clone)], check=True)
            git(sim_clone, "fetch", "-q", "origin", "refs/pull/21/head:refs/heads/pr-21")
            res = pr_accept.rebase_pr_commits(
                sim_clone, git(sim_clone, "rev-parse", "main"),
                [{"sha": pr_head_c, "patch_id": ""}],
                committer_name=OWNER_NAME, committer_email=OWNER_EMAIL,
            )
            assert res["ok"], res
            git(sim_clone, "push", "-q", "origin", f"{res['head']}:refs/heads/main")
            return 200, {"merged": True, "sha": res["head"], "message": "Pull Request successfully merged"}
        if method == "POST" and path == "/repos/example/loam/issues/21/comments":
            gh_comment_calls.append(body or {})
            return 201, {"id": 501, "html_url": "https://github.com/example/loam/pull/21#issuecomment-501",
                         "user": {"login": "sam-maintainer"}}
        return 404, {"message": f"unexpected {method} {path}"}

    status_c = root / "status-21.json"
    out_c = pr_accept.carry_over_pr(
        proj_c, 21,
        gh_repo="example/loam",
        accepted_by="sam-maintainer",
        thanks="Thanks — landed in Loam!",
        require_github_check=True,
        github_mode=True,
        allow_engineer_handoff=False,
        status_file=status_c,
        github_api=sim_gh_api,
    )
    check("clean carry-over succeeded", out_c.get("ok"), True)
    check("clean carry-over marked merged_on_github", out_c.get("merged_on_github"), True)
    check("clean carry-over content_identical", out_c.get("content_identical"), True)
    check("GitHub rebase merge API called with exact PR head SHA",
          gh_merged_calls[0]["body"], {"merge_method": "rebase", "sha": pr_head_c})
    check("thanks comment posted after merge", len(gh_comment_calls), 1)
    landed_author = git(repo_c, "show", "-s", "--format=%an <%ae>", "main")
    landed_committer = git(repo_c, "show", "-s", "--format=%cn <%ce>", "main")
    landed_body = git(repo_c, "show", "-s", "--format=%B", "main")
    check("landed commit keeps contributor as author", landed_author, CONTRIB_WHO)
    check("landed commit sets owner as committer", landed_committer, OWNER_WANT)
    check("landed commit keeps Signed-off-by verbatim",
          f"Signed-off-by: {CONTRIB_WHO}" in landed_body, True)
    check("landed commit keeps Contributor-agreement verbatim",
          f"Contributor-agreement: CLA-1.0 {CONTRIB_WHO}" in landed_body, True)
    check("landed commit is linear child of moved main",
          git(repo_c, "rev-parse", "main^"), main_moved)
    check("grant cleared after clean carry-over", pr_accept.active_grants(), [])

    # -----------------------------------------------------------------------
    # 6. Conflict carry-over via --no-ff merge commit through wt.land
    # -----------------------------------------------------------------------
    proj_m, repo_m, origin_m = make_repo("conflict-carry", deny_patterns=["TOP_SECRET"])
    pr_base_m, pr_head_m = make_pr_ref(
        origin_m, repo_m, 22, "app.txt", "line 1\nline 2 from contributor\nline 3\n",
        signed_msg("Improve line 2"),
    )
    # Advance main with a conflicting edit on line 2!
    (repo_m / "app.txt").write_text("line 1\nline 2 from main\nline 3\n", encoding="utf-8")
    git(repo_m, "add", "app.txt")
    commit_as(repo_m, OWNER_NAME, OWNER_EMAIL, OWNER_NAME, OWNER_EMAIL, "Edit line 2 on main")
    git(repo_m, "push", "-q", "origin", "main")

    # Verify automatic clean rebase detects the conflict and stops cleanly when handoff disabled.
    out_conflict = pr_accept.carry_over_pr(
        proj_m, 22,
        gh_repo="example/loam",
        accepted_by="sam-maintainer",
        require_github_check=False,
        github_mode=False,
        allow_engineer_handoff=False,
        github_get=fake_gh_get({22: pr_payload(22, pr_base_m, pr_head_m)}, {}),
    )
    check("conflicting PR reports code='conflict' without handoff",
          out_conflict.get("code"), "conflict")
    check("conflicting files reported", out_conflict.get("detail", {}).get("files"), ["app.txt"])

    # Now simulate the conflict-resolution engineer job resolving via --no-ff merge commit
    # carrying the verified grant, landing through wt.land(..., accepted=grant)!
    grant_m = pr_accept.verify_pr_preconditions(
        repo_m, 22, gh_repo="example/loam", require_github_check=False,
        github_get=fake_gh_get({22: pr_payload(22, pr_base_m, pr_head_m)}, {}),
    )
    pr_accept.save_grant(grant_m)
    job_m_dir = proj_m.jobs / "job-conflict-22"
    job_m_dir.mkdir(parents=True, exist_ok=True)
    (job_m_dir / pr_accept.JOB_GRANT_FILE).write_text(json.dumps(grant_m), encoding="utf-8")
    verified_m = pr_accept.grant_for_job(job_m_dir)
    check("conflict job grant verified", (verified_m or {}).get("grant_id"), grant_m["grant_id"])

    rec_m = wt.setup(proj_m, "job-conflict-22", job_m_dir, None)
    tree_m = Path(rec_m["path"])
    git(tree_m, "fetch", "-q", str(origin_m), "refs/pull/22/head:refs/loam/pr-22")
    merge_try = subprocess.run(
        ["git", "-C", str(tree_m), "merge", "--no-ff", "--no-commit", "refs/loam/pr-22"],
        capture_output=True, text=True, check=False,
    )
    check("git merge hits expected conflict", merge_try.returncode != 0, True)
    (tree_m / "app.txt").write_text("line 1\nline 2 from main + contributor\nline 3\n", encoding="utf-8")
    git(tree_m, "add", "app.txt")
    git(tree_m, "commit", "-q", "--no-verify", "-m", "Merge PR #22 resolving app.txt conflict")

    land_m = wt.land(
        proj_m, rec_m, "Carry PR #22",
        accepted=verified_m,
    )
    check("conflict --no-ff merge landed cleanly", land_m.get("state"), "landed")
    check("conflict --no-ff merge pushed cleanly through push_gate", land_m.get("pushed"), True)
    parents_m = git(repo_m, "show", "-s", "--format=%P", "main").split()
    check("landed merge commit keeps exact original PR head_sha as 2nd parent (GitHub marks merged!)",
          pr_head_m in parents_m, True)
    orig_author = git(repo_m, "show", "-s", "--format=%an <%ae>", pr_head_m)
    check("original contributor commit author untouched on origin/main", orig_author, CONTRIB_WHO)
    check("origin/main contains original PR head_sha",
          wt.is_ancestor(repo_m, pr_head_m, git(repo_m, "rev-parse", "origin/main")), True)
    check("grant pruned after conflict landing push", pr_accept.active_grants(), [])

    # -----------------------------------------------------------------------
    # 7. Ordinary landing without any grant stays untouched and still works
    # -----------------------------------------------------------------------
    job_ord_dir = proj_m.jobs / "job-ordinary-1"
    job_ord_dir.mkdir(parents=True, exist_ok=True)
    rec_ord = wt.setup(proj_m, "job-ordinary-1", job_ord_dir, None)
    tree_ord = Path(rec_ord["path"])
    (tree_ord / "ordinary.txt").write_text("ordinary owner change\n", encoding="utf-8")
    git(tree_ord, "add", "ordinary.txt")
    git(tree_ord, "commit", "-q", "-m", "Ordinary maintenance")
    land_ord = wt.land(proj_m, rec_ord, "Ordinary maintenance")
    check("ordinary landing after accepted contribution still lands", land_ord.get("state"), "landed")
    check("ordinary landing pushes cleanly", land_ord.get("pushed"), True)

finally:
    wt.WORKTREES = saved_wt
    loam_lock.LOCK_DIR = saved_lock
    if saved_grants_env is None:
        os.environ.pop("LOAM_ACCEPTED_CONTRIBUTIONS_DIR", None)
    else:
        os.environ["LOAM_ACCEPTED_CONTRIBUTIONS_DIR"] = saved_grants_env
    if saved_cfg_env is None:
        os.environ.pop("LOAM_CONFIG", None)
    else:
        os.environ["LOAM_CONFIG"] = saved_cfg_env
    shutil.rmtree(root, ignore_errors=True)

print(f"\n{'OK' if fails == 0 else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
