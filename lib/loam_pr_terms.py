#!/usr/bin/env python3
"""Contributor terms (DCO 1.1 + Loam ICLA) helpers and pull-request checker.

Pure standard-library module so `.github/workflows/checks.yml` can execute it
directly with system Python alongside `lib/loam_pr_contribution.py` and the
runtime test suite — one source of truth for the trailer format, version,
exemption rules, and contributor-facing check messages.

Record format stored inside each commit's final trailer paragraph:

    Signed-off-by: <Name> <<email>>
    Contributor-agreement: CLA-1.0 <Name> <<email>>

Keeping the agreement inside each git commit makes the record self-contained
(no third-party CLA service) and independent of which account opens the pull
request (e.g. when a bot opens a pull request from an owner's pushed branch).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

CLA_FILENAME = "CLA.md"
CLA_VERSION = "1.0"
CLA_DATE = "2026-12-06"
CLA_ID = f"CLA-{CLA_VERSION}"
CLA_TRAILER_KEY = "Contributor-agreement"
DCO_TRAILER_KEY = "Signed-off-by"
DCO_VERSION = "1.1"
LICENCE_SPDX = "AGPL-3.0-only"

NOREPLY_SUFFIX = "@users.noreply.github.com"
BOT_LOGIN = "loam-for-loamhq[bot]"
ENGINEER_NAME = "Loam engineer"
ENGINEER_EMAIL_LOCAL = "engineer+loam"
ENGINEER_EMAIL_DOMAIN = "noreply.local"

# Shared trailer patterns (no literal noreply addresses anywhere).
DCO_RE = re.compile(r"^Signed-off-by:\s+\S.+\s+<[^<>\s]+@[^<>\s]+>\s*$", re.MULTILINE)
DCO_PARSE_RE = re.compile(
    r"^Signed-off-by:\s+(\S.*?)\s+<([^<>\s]+@[^<>\s]+)>\s*$",
    re.IGNORECASE,
)
SIGNOFF_LINE_RE = re.compile(r"^\s*signed-off-by\s*:", re.IGNORECASE)

CLA_LINE_RE = re.compile(r"^\s*contributor-agreement\s*:", re.IGNORECASE)
CLA_PARSE_RE = re.compile(
    r"^Contributor-agreement:\s+(CLA-([0-9]+(?:\.[0-9]+)*))\s+"
    r"(\S.*?)\s+<([^<>\s]+@[^<>\s]+)>\s*$",
    re.IGNORECASE,
)
TRAILER_LINE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]*:\s+\S")

CLA_VERSION_HEADER_RE = re.compile(
    r"^Version\s+([0-9]+(?:\.[0-9]+)*)\s+[—-]\s+(\d{4}-\d{2}-\d{2})\s*$",
    re.MULTILINE,
)
CLA_OWNER_LOGIN_RE = re.compile(
    r"\(GitHub:\s*([A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?)\)"
)

SIGN_OFF_NOTE = (
    f"Certifies under DCO {DCO_VERSION} that this change is yours to submit "
    f"and agrees to Loam’s Individual Contributor License Agreement "
    f"(CLA {CLA_VERSION}, {CLA_DATE}): you keep ownership of your work, it "
    f"ships under {LICENCE_SPDX}, and you grant Loam’s owner the right to "
    f"license it under other terms later."
)

AGREEMENT_NOTE = SIGN_OFF_NOTE


def cla_id(version: str = CLA_VERSION) -> str:
    v = str(version or CLA_VERSION).strip()
    if v.upper().startswith("CLA-"):
        v = v[4:]
    return f"CLA-{v}"


def cla_re(version: str = CLA_VERSION) -> re.Pattern[str]:
    cid = re.escape(cla_id(version))
    return re.compile(
        rf"^Contributor-agreement:\s+{cid}\s+\S.+\s+<[^<>\s]+@[^<>\s]+>\s*$",
        re.MULTILINE | re.IGNORECASE,
    )


CLA_RE = cla_re(CLA_VERSION)


def format_signoff(name: str, email: str) -> str:
    return f"{DCO_TRAILER_KEY}: {name} <{email}>"


def format_agreement(name: str, email: str, version: str = CLA_VERSION) -> str:
    return f"{CLA_TRAILER_KEY}: {cla_id(version)} {name} <{email}>"


def agreement_url(repository: str, base_branch: str = "main",
                  web_base: str = "https://github.com") -> str:
    repo = (repository or "loamhq/loam").strip().strip("/")
    branch = (base_branch or "main").strip().removeprefix("refs/heads/")
    return f"{web_base.rstrip('/')}/{repo}/blob/{branch}/{CLA_FILENAME}"


def parse_cla_metadata(text: str) -> dict[str, str | None]:
    """Extract version, date, and project owner's GitHub login from `CLA.md`."""
    raw = text or ""
    vm = CLA_VERSION_HEADER_RE.search(raw)
    om = CLA_OWNER_LOGIN_RE.search(raw)
    ver = vm.group(1) if vm else None
    dt = vm.group(2) if vm else None
    login = om.group(1) if om else None
    return {
        "version": ver,
        "id": cla_id(ver) if ver else None,
        "date": dt,
        "owner_login": login,
    }


def load_cla_text(root: Path | None) -> str | None:
    if not root:
        return None
    p = Path(root) / CLA_FILENAME
    try:
        if p.is_file():
            return p.read_text(encoding="utf-8")
    except OSError:
        return None
    return None


def trailer_lines(message: str) -> list[str]:
    """Return lines in the commit message's final non-empty paragraph, provided
    it is separated from an earlier non-empty line (the subject) by at least
    one blank line. Prevents quoted examples in prose or subjects from counting
    as real commit trailers."""
    if not message:
        return []
    lines = message.replace("\r\n", "\n").split("\n")
    end = len(lines)
    while end > 0 and not lines[end - 1].strip():
        end -= 1
    if end == 0:
        return []
    start = end
    while start > 0 and lines[start - 1].strip():
        start -= 1
    if start == 0 or not any(ln.strip() for ln in lines[:start]):
        return []
    return lines[start:end]


def strip_signoff(message: str) -> str:
    """Remove any ``Signed-off-by:`` line from ``message``."""
    lines = (message or "").replace("\r\n", "\n").split("\n")
    kept = [ln for ln in lines if not SIGNOFF_LINE_RE.match(ln)]
    while kept and not kept[-1].strip():
        kept.pop()
    return ("\n".join(kept) + "\n") if kept else ""


def strip_agreement(message: str) -> str:
    """Remove any ``Contributor-agreement:`` line from ``message``."""
    lines = (message or "").replace("\r\n", "\n").split("\n")
    kept = [ln for ln in lines if not CLA_LINE_RE.match(ln)]
    while kept and not kept[-1].strip():
        kept.pop()
    return ("\n".join(kept) + "\n") if kept else ""


def strip_terms_trailers(message: str) -> str:
    """Remove both ``Signed-off-by:`` and ``Contributor-agreement:`` lines so
    no prepared commit carries either before the owner explicitly agrees."""
    lines = (message or "").replace("\r\n", "\n").split("\n")
    kept = [
        ln for ln in lines
        if not SIGNOFF_LINE_RE.match(ln) and not CLA_LINE_RE.match(ln)
    ]
    while kept and not kept[-1].strip():
        kept.pop()
    return ("\n".join(kept) + "\n") if kept else ""


def append_trailers(message: str, trailers: list[str]) -> str:
    """Append git trailer lines to the message's final trailer block (creating
    one after a blank line when the final paragraph is not already trailers)."""
    items = [t.strip() for t in trailers if t and t.strip()]
    clean = (message or "").replace("\r\n", "\n").rstrip("\n")
    block = "\n".join(items)
    if not block:
        return (clean + "\n") if clean else ""
    if not clean:
        return block + "\n"
    paragraphs = clean.split("\n\n")
    last_lines = [ln for ln in paragraphs[-1].splitlines() if ln.strip()]
    if (
        len(paragraphs) > 1
        and last_lines
        and all(TRAILER_LINE_RE.match(ln) for ln in last_lines)
    ):
        return f"{clean}\n{block}\n"
    return f"{clean}\n\n{block}\n"


def is_noreply_for(email: str, login: str) -> bool:
    """True when ``email`` is GitHub's no-reply address for ``login``."""
    addr = (email or "").strip().lower()
    want = (login or "").strip().lower()
    if not addr or not want or not addr.endswith(NOREPLY_SUFFIX):
        return False
    local = addr[: -len(NOREPLY_SUFFIX)]
    if local == want:
        return True
    uid, sep, tail = local.partition("+")
    return bool(sep and uid.isdigit() and tail == want)


def is_maintainer_engineer(author_name: str, author_email: str) -> bool:
    """True for the maintainers' checkout default engineer identity."""
    if (author_name or "").strip() != ENGINEER_NAME:
        return False
    local, sep, domain = (author_email or "").strip().lower().partition("@")
    return bool(sep and local == ENGINEER_EMAIL_LOCAL and domain == ENGINEER_EMAIL_DOMAIN)


def exempt_reason(
    author_name: str,
    author_email: str,
    *,
    owner_login: str | None = None,
    bot_login: str = BOT_LOGIN,
    pr_user: str = "",
    pr_author_association: str = "",
    base_repo: str = "",
    head_repo: str = "",
    verified_author_login: str = "",
) -> str | None:
    """Return why a commit is exempt from outside-contributor terms, or None.

    Exemptions apply ONLY when the pull request context itself is trusted
    (opened by the project owner named in base `CLA.md`, or pushed to a branch
    inside the base repository itself). That stops an untrusted fork from
    bypassing the check by spoofing commit author metadata, and ensures a pull
    request opened by Loam's bot from an outside contributor's fork branch is
    always checked strictly for that contributor's agreement.
    """
    owner = (owner_login or "").strip()
    bot = (bot_login or "").strip()
    actor = (pr_user or "").strip().lower()
    assoc = (pr_author_association or "").strip().upper()
    vlogin = (verified_author_login or "").strip().lower()
    same_repo = bool(base_repo and head_repo and base_repo.strip().lower() == head_repo.strip().lower())
    owner_opened = bool(owner and actor == owner.lower())

    trusted_for_owner = owner_opened or (same_repo and assoc in ("OWNER", "MEMBER"))
    trusted_for_internal = same_repo or owner_opened

    if owner and trusted_for_owner:
        if is_noreply_for(author_email, owner) or (vlogin and vlogin == owner.lower()):
            return "project owner"
    if trusted_for_internal:
        if is_maintainer_engineer(author_name, author_email):
            return "maintainer install engineer"
        if bot and (is_noreply_for(author_email, bot) or (vlogin and vlogin == bot.lower())):
            return "repository bot"
    return None


def is_merge_commit(commit: dict) -> bool:
    """True when ``commit`` represents a merge commit (>1 parent).

    One rule shared by CI (``check-pr``), the contributions plugin, and
    ``lib/loam_pr_accept``: merge commits (such as GitHub's Update branch)
    are skipped when checking contributor trailers because squash merges
    discard them and their parent history is already on ``main``.
    """
    if commit.get("is_merge"):
        return True
    parents = commit.get("parents")
    if isinstance(parents, (list, tuple)) and len(parents) > 1:
        return True
    try:
        if int(commit.get("parent_count") or 0) > 1:
            return True
    except (TypeError, ValueError):
        pass
    return False


def check_commit_message(
    message: str,
    *,
    author_email: str,
    expected_version: str = CLA_VERSION,
) -> dict:
    """Validate DCO 1.1 `Signed-off-by:` and `Contributor-agreement: CLA-<v>`
    trailers in the final trailer paragraph of ``message``."""
    want_ver = str(expected_version or CLA_VERSION).strip()
    if want_ver.upper().startswith("CLA-"):
        want_ver = want_ver[4:]
    want_id = cla_id(want_ver)
    want_email = (author_email or "").strip().lower()

    block = trailer_lines(message)
    dco_matches: list[tuple[str, str]] = []
    cla_matches: list[tuple[str, str, str, str]] = []
    malformed_cla: list[str] = []

    for ln in block:
        dm = DCO_PARSE_RE.match(ln)
        if dm:
            dco_matches.append((dm.group(1).strip(), dm.group(2).strip()))
            continue
        if CLA_LINE_RE.match(ln):
            cm = CLA_PARSE_RE.match(ln)
            if cm:
                cla_matches.append((
                    cm.group(1).upper(),
                    cm.group(2).strip(),
                    cm.group(3).strip(),
                    cm.group(4).strip(),
                ))
            else:
                malformed_cla.append(ln.strip())

    valid_dco = [
        item for item in dco_matches
        if not want_email or item[1].lower() == want_email
    ]
    wrong_dco_emails = sorted({
        item[1] for item in dco_matches
        if want_email and item[1].lower() != want_email
    })
    has_dco = bool(valid_dco)
    valid_cla = [
        item for item in cla_matches
        if item[1] == want_ver and (not want_email or item[3].lower() == want_email)
    ]
    wrong_versions = sorted({
        item[0] for item in cla_matches
        if item[1] != want_ver and (not want_email or item[3].lower() == want_email)
    })
    if not wrong_versions:
        wrong_versions = sorted({item[0] for item in cla_matches if item[1] != want_ver})
    wrong_emails = sorted({
        item[3] for item in cla_matches
        if item[1] == want_ver and want_email and item[3].lower() != want_email
    })

    has_cla = bool(valid_cla)
    reasons: list[str] = []
    if not has_dco:
        reasons.append("dco_email_mismatch" if wrong_dco_emails else "missing_dco")
    if not has_cla:
        if wrong_emails:
            reasons.append("cla_email_mismatch")
        elif wrong_versions:
            reasons.append("cla_wrong_version")
        elif malformed_cla:
            reasons.append("cla_malformed")
        else:
            reasons.append("missing_cla")

    return {
        "ok": has_dco and has_cla,
        "expected_id": want_id,
        "expected_version": want_ver,
        "has_dco": has_dco,
        "has_cla": has_cla,
        "dco_only": has_dco and not has_cla and not cla_matches and not malformed_cla,
        "cla_only": has_cla and not has_dco,
        "wrong_versions": wrong_versions,
        "wrong_emails": wrong_emails,
        "wrong_dco_emails": wrong_dco_emails,
        "malformed_cla": malformed_cla,
        "reasons": reasons,
        "matched_dco": (
            f"{DCO_TRAILER_KEY}: {valid_dco[0][0]} <{valid_dco[0][1]}>"
            if valid_dco else None
        ),
        "matched_cla": (
            f"{CLA_TRAILER_KEY}: {valid_cla[0][0]} {valid_cla[0][2]} <{valid_cla[0][3]}>"
            if valid_cla else None
        ),
    }


def check_commits(
    commits: list[dict],
    *,
    expected_version: str = CLA_VERSION,
    owner_login: str | None = None,
    bot_login: str = BOT_LOGIN,
    pr_user: str = "",
    pr_author_association: str = "",
    base_repo: str = "",
    head_repo: str = "",
    verified_logins: dict[str, str] | None = None,
) -> dict:
    """Check a list of commit dicts (`sha`, `subject`, `author_name`,
    `author_email`, `body`, optional `parents`/`is_merge`). Merge commits are
    skipped uniformly here so CI, plugin, and engine follow one rule."""
    want_id = cla_id(expected_version)
    vmap = verified_logins or {}
    agreed: list[dict] = []
    exempt: list[dict] = []
    failures: list[dict] = []
    skipped_merges = 0

    for c in commits:
        if is_merge_commit(c):
            skipped_merges += 1
            continue
        sha = str(c.get("sha") or "")
        short = sha[:12]
        subject = str(c.get("subject") or "").strip()
        aname = str(c.get("author_name") or "").strip()
        aemail = str(c.get("author_email") or "").strip()
        body = str(c.get("body") or "")

        verdict = check_commit_message(
            body,
            author_email=aemail,
            expected_version=expected_version,
        )
        if verdict["ok"]:
            agreed.append({
                "sha": sha,
                "short": short,
                "subject": subject,
                "author_name": aname,
                "author_email": aemail,
                "matched_dco": verdict["matched_dco"],
                "matched_cla": verdict["matched_cla"],
            })
            continue

        ex = exempt_reason(
            aname,
            aemail,
            owner_login=owner_login,
            bot_login=bot_login,
            pr_user=pr_user,
            pr_author_association=pr_author_association,
            base_repo=base_repo,
            head_repo=head_repo,
            verified_author_login=vmap.get(sha, ""),
        )
        if ex:
            exempt.append({
                "sha": sha,
                "short": short,
                "subject": subject,
                "author_name": aname,
                "author_email": aemail,
                "reason": ex,
            })
            continue

        failures.append({
            "sha": sha,
            "short": short,
            "subject": subject,
            "author_name": aname,
            "author_email": aemail,
            **verdict,
        })

    return {
        "ok": not failures,
        "expected_id": want_id,
        "expected_version": expected_version,
        "total": len(agreed) + len(exempt) + len(failures),
        "skipped_merges": skipped_merges,
        "agreed": agreed,
        "exempt": exempt,
        "failures": failures,
    }


def _describe_failure(item: dict) -> str:
    want_id = item["expected_id"]
    aname = item["author_name"] or "Your Name"
    aemail = item["author_email"] or "you@example.com"
    parts: list[str] = []
    if not item["has_dco"]:
        parts.append(f"missing Signed-off-by: {aname} <{aemail}>")
    if not item["has_cla"]:
        if item["wrong_emails"]:
            got = ", ".join(f"<{e}>" for e in item["wrong_emails"])
            parts.append(
                f"Contributor-agreement email {got} does not match commit author <{aemail}>"
            )
        elif item["wrong_versions"]:
            got = ", ".join(item["wrong_versions"])
            parts.append(
                f"Contributor-agreement names {got}, current version is {want_id}"
            )
        elif item["malformed_cla"]:
            parts.append(
                f"Contributor-agreement line is not formatted as "
                f"`{CLA_TRAILER_KEY}: {want_id} {aname} <{aemail}>`"
            )
        elif item["has_dco"]:
            parts.append(
                f"has Signed-off-by, missing {CLA_TRAILER_KEY}: {want_id} {aname} <{aemail}>"
            )
        else:
            parts.append(f"missing {CLA_TRAILER_KEY}: {want_id} {aname} <{aemail}>")
    return "; ".join(parts)


def format_check_report(result: dict) -> str:
    """Render a kind, exact, human-readable check log."""
    want_id = result["expected_id"]
    want_ver = result["expected_version"]
    total = result["total"]
    agreed = result["agreed"]
    exempt = result["exempt"]
    failures = result["failures"]

    if result["ok"]:
        if total == 0:
            return "OK: 0 non-merge commit(s) to check."
        bits: list[str] = []
        if agreed:
            bits.append(f"{len(agreed)} with DCO {DCO_VERSION} + {want_id}")
        if exempt:
            bits.append(f"{len(exempt)} exempt")
        lines = [f"OK: {total} commit(s) checked ({', '.join(bits)})."]
        for ex in exempt:
            lines.append(f"  exempt ({ex['reason']}): {ex['short']}  {ex['subject']}")
        return "\n".join(lines)

    any_missing_cla = any(not f["has_cla"] for f in failures)
    any_missing_dco = any(not f["has_dco"] for f in failures)
    any_dco_only = any(f["dco_only"] for f in failures)
    any_email_mismatch = any(f["wrong_emails"] for f in failures)
    any_wrong_version = any(f["wrong_versions"] for f in failures)

    lines = ["Thanks for contributing to Loam!", ""]
    if any_missing_cla and any_missing_dco:
        lines.extend([
            "Every pull request needs each commit to carry two trailers from its author:",
            f"  1. DCO {DCO_VERSION} sign-off (`Signed-off-by:`), confirming you have the right to submit the work.",
            f"  2. Loam's Individual Contributor License Agreement (`{CLA_FILENAME}`, version {want_ver}):",
            f"     you keep ownership of your work, it ships under {LICENCE_SPDX}, and you grant",
            "     Loam's owner the right to license it under other terms later without asking again.",
        ])
    elif any_missing_cla:
        lines.extend([
            f"Every pull request needs each commit's author to agree to Loam's Individual",
            f"Contributor License Agreement ({CLA_FILENAME}, version {want_ver}) in addition to the",
            f"DCO {DCO_VERSION} sign-off. You keep ownership of your work; it ships under {LICENCE_SPDX},",
            "and you grant Loam's owner the right to license it under other terms later.",
        ])
    else:
        lines.extend([
            f"Every commit in a pull request needs a DCO {DCO_VERSION} `Signed-off-by:` line",
            "confirming you have the right to submit the work (see DCO and CONTRIBUTING.md).",
        ])

    lines.extend(["", "Commit(s) that still need attention:"])
    for item in failures:
        who = f"{item['author_name']} <{item['author_email']}>".strip()
        lines.append(f"  - {item['short']}  {item['subject']}  (author: {who})")
        lines.append(f"    {_describe_failure(item)}")

    if any_dco_only or any_wrong_version:
        lines.extend([
            "",
            "If you sent this from a Loam install (for example Loam 0.2.54):",
            "  Earlier versions of Loam's offer card added only the DCO sign-off (or an",
            "  older agreement version). The shortest way through is to update Loam",
            "  (Settings › About Loam, or `loam update apply`), ask your agent for a",
            "  fresh offer card, and tap Send again.",
        ])

    if any_email_mismatch:
        lines.extend([
            "",
            "Note on author emails:",
            "  Each commit's `Contributor-agreement:` email must match that commit's author",
            "  email. If a commit was authored by another person, that author must add their",
            "  own agreement line.",
        ])

    trailer_arg = f'{CLA_TRAILER_KEY}: {want_id} $(git config user.name) <$(git config user.email)>'
    lines.extend(["", "If you are using git by hand (or updating this branch directly):"])
    if any_missing_cla:
        lines.append(f"  1. Read {CLA_FILENAME} (version {want_ver}) in this repository.")
        step = "2."
    else:
        step = "1."

    if any_missing_cla and any_missing_dco:
        lines.extend([
            f"  {step} Re-apply your commits with both trailers (as the commit author):",
            "",
            f"       git rebase --signoff --exec 'git commit --amend --no-edit --trailer \"{trailer_arg}\"' origin/main",
            "       git push --force-with-lease",
            "",
            "  For a new commit:",
            f"       git commit -s --trailer \"{trailer_arg}\"",
        ])
    elif any_missing_cla:
        lines.extend([
            f"  {step} Add the agreement trailer to your commits (as the commit author):",
            "",
            f"       git rebase --exec 'git commit --amend --no-edit --trailer \"{trailer_arg}\"' origin/main",
            "       git push --force-with-lease",
            "",
            "  For a new commit:",
            f"       git commit -s --trailer \"{trailer_arg}\"",
        ])
    else:
        lines.extend([
            f"  {step} Add the DCO sign-off to your commits:",
            "",
            "       git rebase --signoff origin/main",
            "       git push --force-with-lease",
        ])

    lines.extend([
        "",
        "Note: An AI agent must not agree for a person — only the contributor may choose",
        f"to add these lines. See CONTRIBUTING.md, {CLA_FILENAME}, and DCO for details.",
    ])
    return "\n".join(lines)


def _git_log_commits(repo: Path, base_sha: str, head_sha: str) -> list[dict]:
    """Read commits in ``base_sha..head_sha`` without injectable text separators.

    Enumerates commit SHAs via ``git rev-list`` first (one 40-hex SHA per line)
    and inspects each commit with NUL (``%x00``) field delimiters — git rejects
    NUL bytes inside commit metadata and messages, so no control byte in a
    commit message (such as ``\\x1e`` or ``\\x1f``) can split or forge entries.
    """
    rev_out = subprocess.check_output(
        [
            "git", "-C", str(repo), "rev-list", "--no-merges", "--reverse",
            f"{base_sha}..{head_sha}",
        ],
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    shas = [line.strip() for line in rev_out.splitlines() if line.strip()]
    commits: list[dict] = []
    for sha in shas:
        raw = subprocess.check_output(
            [
                "git", "-C", str(repo), "show", "-s",
                "--format=%H%x00%an%x00%ae%x00%s%x00%B",
                sha,
            ],
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        parts = raw.split("\x00", 4)
        if len(parts) < 5:
            continue
        got_sha, aname, aemail, subject, body = parts
        commits.append({
            "sha": got_sha.strip(),
            "author_name": aname.strip(),
            "author_email": aemail.strip(),
            "subject": subject.strip(),
            "body": body,
        })
    return commits


def _read_base_cla_metadata(repo: Path, base_sha: str) -> dict[str, str | None]:
    """Read `CLA.md` strictly from ``base_sha`` so an untrusted pull request
    cannot edit `CLA.md` to spoof the owner login or downgrade the version."""
    res = subprocess.run(
        ["git", "-C", str(repo), "show", f"{base_sha}:{CLA_FILENAME}"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if res.returncode != 0:
        return {"version": None, "id": None, "date": None, "owner_login": None}
    return parse_cla_metadata(res.stdout)


def _fetch_verified_pr_logins(
    base_repo: str,
    pr_number: str,
    token: str,
    api_url: str = "https://api.github.com",
) -> dict[str, str]:
    """Best-effort read of GitHub-linked commit author logins for a pull request
    so the project owner's verified non-noreply email works on their own PRs.
    Returns ``{}`` on any network/API error."""
    if not base_repo or not pr_number or not str(pr_number).isdigit():
        return {}
    out: dict[str, str] = {}
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "loam-pr-terms-check",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    base = api_url.rstrip("/")
    page = 1
    while page <= 10:
        url = f"{base}/repos/{base_repo}/pulls/{pr_number}/commits?per_page=100&page={page}"
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            break
        if not isinstance(data, list) or not data:
            break
        for row in data:
            if not isinstance(row, dict):
                continue
            sha = str(row.get("sha") or "")
            author = row.get("author")
            login = str(author.get("login") or "") if isinstance(author, dict) else ""
            if sha and login:
                out[sha] = login
        if len(data) < 100:
            break
        page += 1
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Check Loam pull-request DCO + CLA trailers.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    cp = sub.add_parser("check-pr", help="Check commits in BASE_SHA..HEAD_SHA.")
    cp.add_argument("--repo", default=".", help="Path to git repository (default: .)")
    cp.add_argument("--base", default=os.environ.get("BASE_SHA", ""))
    cp.add_argument("--head", default=os.environ.get("HEAD_SHA", ""))
    cp.add_argument("--pr-user", default=os.environ.get("PR_USER", ""))
    cp.add_argument("--pr-association", default=os.environ.get("PR_AUTHOR_ASSOCIATION", ""))
    cp.add_argument("--base-repo", default=os.environ.get("BASE_REPO", ""))
    cp.add_argument("--head-repo", default=os.environ.get("HEAD_REPO", ""))
    cp.add_argument("--pr-number", default=os.environ.get("PR_NUMBER", ""))
    cp.add_argument("--version", default="", help="Override expected CLA version")
    cp.add_argument("--owner-login", default="", help="Override owner login (for tests)")
    cp.add_argument("--offline", action="store_true", help="Skip optional GitHub API login lookup")
    cp.add_argument("--json", action="store_true", dest="as_json")

    args = ap.parse_args(argv)
    if args.cmd == "check-pr":
        if not args.base or not args.head:
            print("ERROR: --base/BASE_SHA and --head/HEAD_SHA are required.", file=sys.stderr)
            return 2
        repo = Path(args.repo).resolve()
        meta = _read_base_cla_metadata(repo, args.base)
        expected_ver = args.version or meta.get("version") or CLA_VERSION
        owner_login = args.owner_login or meta.get("owner_login")
        commits = _git_log_commits(repo, args.base, args.head)
        verified: dict[str, str] = {}
        # Only query GitHub API when PR actor could be eligible for owner/internal exemption.
        same_repo = bool(
            args.base_repo and args.head_repo
            and args.base_repo.strip().lower() == args.head_repo.strip().lower()
        )
        owner_opened = bool(
            owner_login and args.pr_user
            and args.pr_user.strip().lower() == owner_login.strip().lower()
        )
        if not args.offline and (same_repo or owner_opened) and args.base_repo and args.pr_number:
            verified = _fetch_verified_pr_logins(
                args.base_repo,
                args.pr_number,
                os.environ.get("GITHUB_TOKEN", ""),
                os.environ.get("GITHUB_API_URL", "https://api.github.com"),
            )
        result = check_commits(
            commits,
            expected_version=expected_ver,
            owner_login=owner_login,
            pr_user=args.pr_user,
            pr_author_association=args.pr_association,
            base_repo=args.base_repo,
            head_repo=args.head_repo,
            verified_logins=verified,
        )
        if args.as_json:
            print(json.dumps(result, indent=2))
        else:
            print(format_check_report(result))
        return 0 if result["ok"] else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
