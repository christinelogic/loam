#!/usr/bin/env python3
"""Tests for Loam's contributor terms (DCO 1.1 + ICLA 1.0) trailer helpers,
CLA.md metadata, and pull-request verification script (`lib/loam_pr_terms.py`).

Run: python3 tests/test_pr_terms.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AGENTS / "lib"))

import loam_git_identity as git_id  # noqa: E402
import loam_pr_terms as terms  # noqa: E402

fails = 0


def check(label: str, cond: bool, detail: str = "") -> None:
    global fails  # noqa: PLW0603
    if cond:
        print(f"PASS  {label}")
    else:
        fails += 1
        print(f"FAIL  {label}" + (f"  | {detail}" if detail else ""))


def git(repo: Path, *args: str, env: dict | None = None, check_rc: bool = True) -> subprocess.CompletedProcess:
    run_env = dict(os.environ if env is None else env)
    run_env.setdefault("LC_ALL", "C")
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=run_env,
    )
    if check_rc and res.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {res.stderr or res.stdout}")
    return res


def main() -> int:
    # 1. Root CLA.md structure, metadata, and ASF CLA FAQ compliance
    cla_path = AGENTS / "CLA.md"
    check("root CLA.md exists", cla_path.is_file(), str(cla_path))
    if cla_path.is_file():
        cla_text = cla_path.read_text(encoding="utf-8")
        meta = terms.parse_cla_metadata(cla_text)
        check("CLA.md header parses current version and date",
              meta["version"] == terms.CLA_VERSION
              and meta["id"] == terms.CLA_ID
              and meta["date"] == terms.CLA_DATE,
              repr(meta))
        check("CLA.md names a valid GitHub login for the owner",
              bool(meta["owner_login"]) and len(meta["owner_login"]) >= 3,
              repr(meta))
        check("CLA.md includes copyright grant, patent grant, and successors/assigns",
              "Grant of Copyright License" in cla_text
              and "Grant of Patent License" in cla_text
              and "perpetual" in cla_text
              and "irrevocable" in cla_text
              and "sublicense" in cla_text
              and "successors and assigns" in cla_text
              and "reserve all right, title" in cla_text)
        body_after_note = "\n".join(cla_text.splitlines()[6:])
        leftovers = [
            tok for tok in ("apache", "foundation", "secretary", "nonprofit", "bylaws", "____", "please sign")
            if tok in body_after_note.lower()
        ]
        check("CLA.md has no leftover ASF/nonprofit/paper-form text outside derivation note",
              not leftovers, repr(leftovers))
        check("CLA.md includes ASF derivation note per ASF CLA FAQ",
              "Derived from and differs from" in "\n".join(cla_text.splitlines()[:6]))

    # 2. CONTRIBUTING.md and AGENTS.md truth checks
    contrib = " ".join((AGENTS / "CONTRIBUTING.md").read_text(encoding="utf-8").split())
    check("CONTRIBUTING.md removes old 'no contributor licence agreement' statement",
          "no contributor" not in contrib.lower())
    check("CONTRIBUTING.md states plain-words facts without promises either way",
          "keep ownership of your work" in contrib
          and "under the AGPL" in contrib
          and "other terms in the future" in contrib
          and "already published under the AGPL stays available under the AGPL" in contrib
          and "always be open" not in contrib.lower()
          and "Contributor-agreement: CLA-1.0" in contrib)
    agents_md = " ".join((AGENTS / "AGENTS.md").read_text(encoding="utf-8").split())
    check("AGENTS.md forbids agents from agreeing for a person and preserves local main carve-out",
          "never agree for a person" in agents_md.lower()
          and "Contributor-agreement: CLA-1.0" in agents_md
          and "own `main`" in agents_md)
    maint = (AGENTS / "docs" / "maintainers.md").read_text(encoding="utf-8")
    check("docs/maintainers.md explains reading agreement records and corporate CLA status",
          "Contributor-agreement" in maint and "corporate" in maint.lower())

    # 3. Synthetic identities (via git_id.noreply, no literal noreply addresses)
    ada_email = git_id.noreply(100001, "ada-sample")
    bob_email = git_id.noreply(200002, "bob-sample")
    owner_login = "owner-sample"
    owner_email = git_id.noreply(300003, owner_login)
    bot_email = git_id.noreply(400004, terms.BOT_LOGIN)
    eng_email = f"{terms.ENGINEER_EMAIL_LOCAL}@{terms.ENGINEER_EMAIL_DOMAIN}"

    # 4. Trailer formatting, stripping, appending, and paragraph scoping
    dco_ada = terms.format_signoff("Ada Sample", ada_email)
    cla_ada = terms.format_agreement("Ada Sample", ada_email)
    check("format_agreement yields canonical CLA-1.0 line",
          cla_ada == f"Contributor-agreement: CLA-1.0 Ada Sample <{ada_email}>", cla_ada)
    check("agreement_url points to CLA.md on base branch",
          terms.agreement_url("loamhq/loam", "main") == "https://github.com/loamhq/loam/blob/main/CLA.md")

    dirty_msg = (
        "Fix parser edge case\n\n"
        "Body details.\n\n"
        "Reviewed-by: Peer <peer@example.test>\n"
        "Signed-off-by: Early <early@example.test>\n"
        "Contributor-agreement: CLA-1.0 Early <early@example.test>\n"
    )
    stripped = terms.strip_terms_trailers(dirty_msg)
    check("strip_terms_trailers removes both trailers and keeps unrelated ones",
          "Signed-off-by:" not in stripped
          and "Contributor-agreement:" not in stripped
          and "Reviewed-by: Peer <peer@example.test>" in stripped,
          repr(stripped))

    appended = terms.append_trailers(stripped, [dco_ada, cla_ada])
    check("append_trailers joins existing trailer block cleanly without extra blank line",
          appended.endswith(
              f"Reviewed-by: Peer <peer@example.test>\n{dco_ada}\n{cla_ada}\n"
          ), repr(appended))

    plain_appended = terms.append_trailers("Fix one line\n\nWhy.\n", [dco_ada, cla_ada])
    check("append_trailers starts a trailer block after a blank line on prose",
          plain_appended == f"Fix one line\n\nWhy.\n\n{dco_ada}\n{cla_ada}\n",
          repr(plain_appended))

    # 5. check_commit_message cases
    ok_v = terms.check_commit_message(plain_appended, author_email=ada_email)
    check("valid DCO + CLA-1.0 passes", ok_v["ok"] is True and ok_v["has_dco"] and ok_v["has_cla"])

    case_msg = (
        "Fix casing\n\n"
        f"signed-off-by: Ada Sample <{ada_email.upper()}>\n"
        f"Contributor-Agreement: cla-1.0 Ada Sample <{ada_email.upper()}>\n"
    )
    check("case-insensitive trailer key, cla token, and email pass",
          terms.check_commit_message(case_msg, author_email=ada_email)["ok"] is True)

    dco_only_msg = f"Fix bug\n\n{dco_ada}\n"
    v_dco_only = terms.check_commit_message(dco_only_msg, author_email=ada_email)
    check("0.2.54 DCO-only commit fails with dco_only=True",
          not v_dco_only["ok"] and v_dco_only["has_dco"] and not v_dco_only["has_cla"] and v_dco_only["dco_only"])

    rep_0254 = terms.format_check_report(terms.check_commits([{
        "sha": "abcdef1234567890",
        "subject": "Fix on 0.2.54",
        "author_name": "Ada Sample",
        "author_email": ada_email,
        "body": dco_only_msg,
    }]))
    check("0.2.54 failure message mentions updating Loam, fresh card, and by-hand rebase command",
          "0.2.54" in rep_0254
          and "update Loam" in rep_0254
          and "git rebase --exec" in rep_0254
          and "AI agent must not agree" in rep_0254
          and "has Signed-off-by, missing Contributor-agreement: CLA-1.0" in rep_0254,
          rep_0254)

    neither_msg = "Fix with no trailers\n"
    rep_neither = terms.format_check_report(terms.check_commits([{
        "sha": "1111112222223333",
        "subject": "Fix with no trailers",
        "author_name": "Ada Sample",
        "author_email": ada_email,
        "body": neither_msg,
    }]))
    check("missing both trailers includes --signoff --exec command",
          "git rebase --signoff --exec" in rep_neither
          and "missing Signed-off-by:" in rep_neither
          and "missing Contributor-agreement: CLA-1.0" in rep_neither,
          rep_neither)

    cla_only_msg = f"Fix bug\n\n{cla_ada}\n"
    v_cla_only = terms.check_commit_message(cla_only_msg, author_email=ada_email)
    rep_cla_only = terms.format_check_report(terms.check_commits([{
        "sha": "2222223333334444",
        "subject": "CLA only",
        "author_name": "Ada Sample",
        "author_email": ada_email,
        "body": cla_only_msg,
    }]))
    check("CLA-only commit fails asking for DCO sign-off",
          not v_cla_only["ok"] and v_cla_only["cla_only"] and "git rebase --signoff origin/main" in rep_cla_only)

    wrong_ver_msg = f"Fix bug\n\n{dco_ada}\nContributor-agreement: CLA-0.9 Ada Sample <{ada_email}>\n"
    v_ver = terms.check_commit_message(wrong_ver_msg, author_email=ada_email)
    rep_ver = terms.format_check_report(terms.check_commits([{
        "sha": "3333334444445555",
        "subject": "Old CLA",
        "author_name": "Ada Sample",
        "author_email": ada_email,
        "body": wrong_ver_msg,
    }]))
    check("outdated CLA-0.9 version fails with exact version note",
          not v_ver["ok"] and v_ver["wrong_versions"] == ["CLA-0.9"]
          and "CLA-0.9" in rep_ver and "CLA-1.0" in rep_ver)

    wrong_email_msg = f"Fix bug\n\n{dco_ada}\nContributor-agreement: CLA-1.0 Bob Sample <{bob_email}>\n"
    v_email = terms.check_commit_message(wrong_email_msg, author_email=ada_email)
    check("mismatched author email in Contributor-agreement fails",
          not v_email["ok"] and v_email["wrong_emails"] == [bob_email])

    wrong_dco_msg = f"Fix bug\n\nSigned-off-by: Bob Sample <{bob_email}>\n{cla_ada}\n"
    v_dco_email = terms.check_commit_message(wrong_dco_msg, author_email=ada_email)
    check("F5: mismatched author email in Signed-off-by fails with dco_email_mismatch",
          not v_dco_email["ok"] and not v_dco_email["has_dco"]
          and "dco_email_mismatch" in v_dco_email["reasons"], repr(v_dco_email))

    # F7: merge commits skipped uniformly inside check_commits()
    res_merge_skip = terms.check_commits([
        {"sha": "aaa1", "subject": "Real change", "author_name": "Ada Sample",
         "author_email": ada_email, "body": plain_appended, "parents": [{"sha": "000"}]},
        {"sha": "bbb2", "subject": "Merge branch 'main' into feat", "author_name": "Ada Sample",
         "author_email": ada_email, "body": "Merge branch 'main' into feat\n",
         "parents": [{"sha": "aaa1"}, {"sha": "main0"}]},
    ])
    check("F7: check_commits skips merge commits uniformly",
          res_merge_skip["ok"] is True and res_merge_skip["total"] == 1
          and res_merge_skip["skipped_merges"] == 1, repr(res_merge_skip))

    bad_fmt_msg = f"Fix bug\n\n{dco_ada}\nContributor-agreement: yes\n"
    v_fmt = terms.check_commit_message(bad_fmt_msg, author_email=ada_email)
    check("malformed Contributor-agreement line fails",
          not v_fmt["ok"] and "cla_malformed" in v_fmt["reasons"])

    prose_msg = f"Fix bug\n\n{dco_ada}\n{cla_ada}\n\nMore prose after the quoted example.\n"
    check("trailers buried in middle prose do NOT pass",
          not terms.check_commit_message(prose_msg, author_email=ada_email)["ok"])

    subj_only = f"{cla_ada}\n"
    check("single-paragraph subject trailer does NOT pass",
          not terms.check_commit_message(subj_only, author_email=ada_email)["ok"])

    # 6. Maintainer exemptions and anti-spoofing matrix
    def bare_commit(name: str, email: str, sha: str = "aaaa000011112222") -> dict:
        return {"sha": sha, "subject": "Work", "author_name": name, "author_email": email, "body": "Work\n"}

    # Owner's own commit on owner-opened PR (noreply and verified non-noreply email)
    res_owner = terms.check_commits(
        [bare_commit("Owner Sample", owner_email)],
        owner_login=owner_login, pr_user=owner_login, pr_author_association="OWNER",
        base_repo="loamhq/loam", head_repo=f"{owner_login}/loam",
    )
    check("owner commit on owner-opened PR is exempt",
          res_owner["ok"] and len(res_owner["exempt"]) == 1 and res_owner["exempt"][0]["reason"] == "project owner")

    res_owner_verified = terms.check_commits(
        [bare_commit("Owner Sample", "owner@example.test", sha="bbbb000011112222")],
        owner_login=owner_login, pr_user=owner_login, pr_author_association="OWNER",
        base_repo="loamhq/loam", head_repo=f"{owner_login}/loam",
        verified_logins={"bbbb000011112222": owner_login},
    )
    check("owner verified non-noreply email on owner-opened PR is exempt",
          res_owner_verified["ok"] and res_owner_verified["exempt"][0]["reason"] == "project owner")

    # Maintainer install engineer & repository bot on trusted same-repo / owner PR
    res_eng = terms.check_commits(
        [bare_commit(terms.ENGINEER_NAME, eng_email)],
        owner_login=owner_login, pr_user=owner_login,
        base_repo="loamhq/loam", head_repo="loamhq/loam",
    )
    check("maintainer install engineer on same-repo PR is exempt",
          res_eng["ok"] and res_eng["exempt"][0]["reason"] == "maintainer install engineer")

    res_bot = terms.check_commits(
        [bare_commit(terms.BOT_LOGIN, bot_email)],
        owner_login=owner_login, pr_user=terms.BOT_LOGIN,
        base_repo="loamhq/loam", head_repo="loamhq/loam",
    )
    check("repository bot commit on same-repo PR is exempt",
          res_bot["ok"] and res_bot["exempt"][0]["reason"] == "repository bot")

    # Outside contributor on owner-opened PR MUST still have agreement
    res_ext_by_owner = terms.check_commits(
        [bare_commit("Ada Sample", ada_email)],
        owner_login=owner_login, pr_user=owner_login, pr_author_association="OWNER",
        base_repo="loamhq/loam", head_repo=f"{owner_login}/loam",
    )
    check("outside contributor commit on owner-opened PR is NOT exempt",
          not res_ext_by_owner["ok"] and len(res_ext_by_owner["failures"]) == 1)

    # Bot opening PR from outside contributor's fork (upcoming bot PR path)
    res_bot_ext_fail = terms.check_commits(
        [bare_commit("Ada Sample", ada_email)],
        owner_login=owner_login, pr_user=terms.BOT_LOGIN,
        base_repo="loamhq/loam", head_repo="ada-sample/loam",
    )
    res_bot_ext_ok = terms.check_commits(
        [{**bare_commit("Ada Sample", ada_email), "body": plain_appended}],
        owner_login=owner_login, pr_user=terms.BOT_LOGIN,
        base_repo="loamhq/loam", head_repo="ada-sample/loam",
    )
    check("bot-opened PR from contributor fork fails without agreement and passes with it",
          (not res_bot_ext_fail["ok"]) and res_bot_ext_ok["ok"] and len(res_bot_ext_ok["agreed"]) == 1)

    # Anti-spoofing: untrusted fork OR bot-opened PR from outsider fork forging owner/engineer/bot email
    for actor, label_actor in (("mallory", "outsider fork"), (terms.BOT_LOGIN, "bot-opened outsider fork")):
        for spoof_name, spoof_email, who_label in (
            ("Owner Sample", owner_email, "owner noreply"),
            (terms.ENGINEER_NAME, eng_email, "engineer local"),
            (terms.BOT_LOGIN, bot_email, "bot noreply"),
        ):
            r_spoof = terms.check_commits(
                [bare_commit(spoof_name, spoof_email)],
                owner_login=owner_login, pr_user=actor, pr_author_association="NONE",
                base_repo="loamhq/loam", head_repo="mallory/loam",
            )
            check(f"anti-spoof: {label_actor} forging {who_label} is NOT exempt",
                  not r_spoof["ok"] and not r_spoof["exempt"])

    # 7. Real git repo CLI test: base-commit CLA.md tamper resistance + documented git commands
    tmp = Path(tempfile.mkdtemp(prefix="loam-pr-terms-test-"))
    try:
        repo = tmp / "repo"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        git(repo, "config", "user.name", "Owner Sample")
        git(repo, "config", "user.email", owner_email)
        (repo / "CLA.md").write_text(
            '# Test CLA\n\nVersion 1.0 — 2026-12-06\n\n'
            f'Owned by Owner Sample (GitHub: {owner_login}), successors and assigns.\n',
            encoding="utf-8",
        )
        (repo / "app.txt").write_text("base\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "Initial commit")
        base_sha = git(repo, "rev-parse", "HEAD").stdout.strip()

        # Tamper test: fork edits CLA.md to declare mallory as owner without agreeing
        git(repo, "checkout", "-qb", "tamper")
        mallory_email = git_id.noreply(999999, "mallory")
        git(repo, "config", "user.name", "Mallory")
        git(repo, "config", "user.email", mallory_email)
        (repo / "CLA.md").write_text(
            "# Test CLA\n\nVersion 0.1 — 2026-12-06\n\n"
            "Owned by Mallory (GitHub: mallory).\n",
            encoding="utf-8",
        )
        git(repo, "add", "CLA.md")
        git(repo, "commit", "-qm", "Attempt to rewrite owner in CLA.md")
        tamper_sha = git(repo, "rev-parse", "HEAD").stdout.strip()
        cli_tamper = subprocess.run(
            [sys.executable, str(AGENTS / "lib" / "loam_pr_terms.py"), "check-pr",
             "--repo", str(repo), "--base", base_sha, "--head", tamper_sha,
             "--pr-user", "mallory", "--base-repo", "loamhq/loam", "--head-repo", "mallory/loam",
             "--offline"],
            capture_output=True, text=True, check=False,
        )
        check("CLI reads CLA.md strictly from BASE_SHA (head tamper cannot bypass check)",
              cli_tamper.returncode == 1 and "CLA-1.0" in cli_tamper.stdout,
              cli_tamper.stdout[:200])

        # Documented `git commit -s --trailer` command works verbatim
        git(repo, "checkout", "-qb", "by-hand", base_sha)
        git(repo, "config", "user.name", "Ada Sample")
        git(repo, "config", "user.email", ada_email)
        (repo / "app.txt").write_text("fixed\n", encoding="utf-8")
        git(repo, "add", "app.txt")
        subprocess.run(
            'git commit -qm "Fix by hand" -s --trailer "Contributor-agreement: CLA-1.0 $(git config user.name) <$(git config user.email)>"',
            shell=True, cwd=str(repo), check=True, capture_output=True, text=True,
        )
        hand_sha = git(repo, "rev-parse", "HEAD").stdout.strip()
        cli_hand = subprocess.run(
            [sys.executable, str(AGENTS / "lib" / "loam_pr_terms.py"), "check-pr",
             "--repo", str(repo), "--base", base_sha, "--head", hand_sha,
             "--pr-user", "ada-sample", "--base-repo", "loamhq/loam", "--head-repo", "ada-sample/loam",
             "--offline"],
            capture_output=True, text=True, check=False,
        )
        check("documented `git commit -s --trailer` passes CLI check",
              cli_hand.returncode == 0 and "1 with DCO 1.1 + CLA-1.0" in cli_hand.stdout,
              cli_hand.stdout + cli_hand.stderr)

        # Documented `git rebase --exec` upgrades a 0.2.54 DCO-only branch cleanly
        git(repo, "checkout", "-qb", "from-0254", base_sha)
        (repo / "app.txt").write_text("from 0.2.54\n", encoding="utf-8")
        git(repo, "add", "app.txt")
        git(repo, "commit", "-qsm", "Fix from 0.2.54")
        before_sha = git(repo, "rev-parse", "HEAD").stdout.strip()
        cli_before = subprocess.run(
            [sys.executable, str(AGENTS / "lib" / "loam_pr_terms.py"), "check-pr",
             "--repo", str(repo), "--base", base_sha, "--head", before_sha,
             "--pr-user", "ada-sample", "--base-repo", "loamhq/loam", "--head-repo", "ada-sample/loam",
             "--offline"],
            capture_output=True, text=True, check=False,
        )
        check("DCO-only commit fails CLI check with 0.2.54 guidance",
              cli_before.returncode == 1 and "0.2.54" in cli_before.stdout)

        subprocess.run(
            'git rebase --quiet --exec \'git commit --amend --no-edit --trailer "Contributor-agreement: CLA-1.0 $(git config user.name) <$(git config user.email)>"\' main',
            shell=True, cwd=str(repo), check=True, capture_output=True, text=True,
        )
        after_sha = git(repo, "rev-parse", "HEAD").stdout.strip()
        cli_after = subprocess.run(
            [sys.executable, str(AGENTS / "lib" / "loam_pr_terms.py"), "check-pr",
             "--repo", str(repo), "--base", base_sha, "--head", after_sha,
             "--pr-user", "ada-sample", "--base-repo", "loamhq/loam", "--head-repo", "ada-sample/loam",
             "--offline"],
            capture_output=True, text=True, check=False,
        )
        check("documented `git rebase --exec` command passes CLI check",
              cli_after.returncode == 0, cli_after.stdout + cli_after.stderr)

        # Documented maintainer audit query extracts who, version, timestamp, commit
        audit = git(
            repo, "log", "--grep=^Contributor-agreement:",
            "--format=%H %cI %an <%ae> | %(trailers:key=Contributor-agreement,valueonly,separator=%x2c%x20) | %s",
            f"{base_sha}..{after_sha}",
        ).stdout.strip()
        check("maintainer git log audit query records sha, timestamp, author, CLA-1.0, subject",
              after_sha in audit and f"CLA-1.0 Ada Sample <{ada_email}>" in audit and "Fix from 0.2.54" in audit,
              audit)

        # JSON output check
        cli_json = subprocess.run(
            [sys.executable, str(AGENTS / "lib" / "loam_pr_terms.py"), "check-pr",
             "--repo", str(repo), "--base", base_sha, "--head", after_sha,
             "--offline", "--json"],
            capture_output=True, text=True, check=False,
        )
        parsed = json.loads(cli_json.stdout)
        check("CLI --json output reports ok=True and agreed commit",
              cli_json.returncode == 0 and parsed["ok"] is True and len(parsed["agreed"]) == 1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n{'OK' if fails == 0 else 'FAILED'}: {fails} failure(s)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
