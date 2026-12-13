#!/usr/bin/env python3
"""Carry accepted outside pull requests into Loam under their author's name.

This module implements the narrow accepted-contribution carve-out for gated
repositories (`loam.pushGate = true`) and the end-to-end carry-over workflow
used by a project maintainer when accepting an outside pull request:

1. Verify preconditions before executing any contributed code:
   - The pull request is open, non-draft, unmerged, and targets `main`.
   - On GitHub, the `"Commit sign-off & CLA"` check run has passed on the
     exact pull-request head SHA (unless explicitly disabled in offline/scratch
     tests via `require_github_check=False`).
   - Every non-merge commit in `base_sha..head_sha` passes
     `lib/loam_pr_terms.check_commits()` locally against `main:CLA.md` with
     zero exemptions for untrusted forks.
2. Mint a narrow, PR-bound acceptance grant stored outside the checkout under
   `<state>/accepted-contributions/<grant_id>.json` (`0600`).
3. Rebase onto current `main` in an isolated clone, keeping the contributor as
   commit author and preserving their exact commit message and DCO/CLA trailers
   (content-identical wherever there is no conflict). Run the push gate (with
   the narrow carve-out for this grant's exact authors and commit count, while
   keeping `loam.pushDeny` fully enforced) and the full test suite.
4. Land so GitHub marks the pull request as **merged** (never merely closed):
   - Clean rebase with no conflicts and no internal merge commits: merge via
     GitHub's `PUT /repos/<repo>/pulls/<n>/merge` (`merge_method="rebase"`,
     pinned to `sha=head_sha`) using the maintainer's own user account, verify
     the resulting `origin/main` tree matches the tested tree byte-for-byte,
     and fast-forward local `main`.
   - Conflicts (or when GitHub's rebase API cannot apply the branch): hand off
     to a threadless platform engineer job with a wall-protected read-only
     grant file. When `maintainer_can_modify` is false (typical for Device Flow
     fork PRs), the engineer resolves conflicts in a `--no-ff` merge commit
     whose second parent is the contributor's original `head_sha` so GitHub
     automatically marks the PR as **merged** on push while preserving the
     contributor's commits intact. When `maintainer_can_modify` is true, the
     rebased branch can also be pushed to the fork with `--force-with-lease`
     before merging, falling back to a `--no-ff` merge commit if fork push is
     unavailable.

Completely inert on every install that never invokes it: no timer, no UI, no
change to ordinary landings or `loam update`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import loam_config as lc
import loam_engineer as eng
import loam_lock
import loam_marketplace_pin as mp
import loam_offline
import loam_pr_terms as pr_terms
import loam_worktree as wt

GRANT_VERSION = 1
JOB_GRANT_FILE = "accepted-contribution.json"
TERMS_CHECK_NAME = "Commit sign-off & CLA"
ACCEPT_SWITCH_KEY = "feedback.accept_enabled"
DEFAULT_HANDOFF_POLL_S = 5.0
DEFAULT_HANDOFF_TIMEOUT_S = 7200.0


def accept_enabled(config_file: Path | None = None) -> bool:
    """Single switch gating outside-PR acceptance (default False).

    Reads `[feedback] accept_enabled` fresh from the root-owned install config
    (`/etc/loam/loam.toml`, or `LOAM_CONFIG` in isolated tests). Returns True
    only when explicitly set to boolean `true`; no environment-variable bypass.
    """
    path = config_file or Path(os.environ.get("LOAM_CONFIG") or str(lc.INSTALL_CONFIG_FILE))
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return False
    fb = raw.get("feedback")
    return isinstance(fb, dict) and fb.get("accept_enabled") is True


def require_accept_enabled() -> None:
    if not accept_enabled():
        raise AcceptError(
            f"Accepting outside contributions is not switched on yet "
            f"(set `{ACCEPT_SWITCH_KEY} = true` in `/etc/loam/loam.toml` to enable).",
            code="accept_disabled",
        )


class AcceptError(Exception):
    """Actionable refusal or carry-over failure with a stable error code."""

    def __init__(self, message: str, *, code: str = "accept_error", **detail: Any) -> None:
        super().__init__(message)
        self.code = code
        self.detail = detail


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def grants_dir() -> Path:
    override = os.environ.get("LOAM_ACCEPTED_CONTRIBUTIONS_DIR")
    return Path(override) if override else (lc.STATE / "accepted-contributions")


def _atomic_write_json(path: Path, payload: dict[str, Any], *, mode: int = 0o600) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def _write_status(status_file: Path | None, state: str, message: str, **extra: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "state": state,
        "message": message,
        "updated_at": now_iso(),
        **extra,
    }
    if status_file is not None:
        try:
            _atomic_write_json(status_file, doc, mode=0o600)
        except OSError:
            pass
    return doc


def _parse_person(value: str) -> tuple[str, str]:
    """Parse `'Name <email>'` into `(name, email)`."""
    text = (value or "").strip()
    if "<" in text and text.endswith(">"):
        name, _, rest = text.rpartition("<")
        return name.strip(), rest[:-1].strip()
    return text, ""


def _patch_id_of_diff(diff_text: str) -> str:
    if not (diff_text or "").strip():
        return ""
    res = subprocess.run(
        ["git", "patch-id", "--stable"],
        input=diff_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    if res.returncode != 0:
        return ""
    first = (res.stdout.strip().splitlines() or [""])[0]
    return first.split()[0] if first else ""


# ---------------------------------------------------------------------------
# Grant storage, validation, and narrow push-gate carve-out
# ---------------------------------------------------------------------------

def is_valid_grant(grant: Any) -> bool:
    if not isinstance(grant, dict):
        return False
    if grant.get("version") != GRANT_VERSION:
        return False
    if grant.get("terms_check_passed") is not True:
        return False
    if not isinstance(grant.get("grant_id"), str) or not re.fullmatch(r"[0-9a-f]{8,64}", grant["grant_id"]):
        return False
    if not isinstance(grant.get("pr_number"), int) or grant["pr_number"] <= 0:
        return False
    if not isinstance(grant.get("head_sha"), str) or not re.fullmatch(r"[0-9a-f]{40}", grant["head_sha"]):
        return False
    commits = grant.get("commits")
    if not isinstance(commits, list) or not commits:
        return False
    for c in commits:
        if not isinstance(c, dict):
            return False
        if not isinstance(c.get("sha"), str) or not re.fullmatch(r"[0-9a-f]{40}", c["sha"]):
            return False
        if not isinstance(c.get("author_name"), str) or not c["author_name"].strip():
            return False
        if not isinstance(c.get("author_email"), str) or "@" not in c["author_email"]:
            return False
    return True


def grant_path(grant_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{8,64}", str(grant_id or "")):
        raise AcceptError(f"invalid grant id: {grant_id!r}", code="bad_grant")
    return grants_dir() / f"{grant_id}.json"


def save_grant(grant: dict[str, Any]) -> Path:
    require_accept_enabled()
    if not is_valid_grant(grant):
        raise AcceptError("refused to save invalid acceptance grant", code="bad_grant")
    path = grant_path(grant["grant_id"])
    _atomic_write_json(path, grant, mode=0o600)
    return path


def load_grant(grant_id: str) -> dict[str, Any] | None:
    try:
        path = grant_path(grant_id)
        data = json.loads(path.read_text(encoding="utf-8"))
    except (AcceptError, OSError, ValueError):
        return None
    return data if is_valid_grant(data) else None


def clear_grant(grant_id: str | None) -> None:
    if not grant_id:
        return
    try:
        grant_path(grant_id).unlink(missing_ok=True)
    except (AcceptError, OSError):
        pass


def active_grants(repo_slug: str | None = None) -> list[dict[str, Any]]:
    folder = grants_dir()
    if not folder.is_dir():
        return []
    found: list[dict[str, Any]] = []
    want_slug = (repo_slug or "").strip().lower()
    for path in sorted(folder.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not is_valid_grant(data):
            continue
        if want_slug and (str(data.get("repo") or "").strip().lower() != want_slug):
            continue
        found.append(data)
    return found


def mark_grant_landed(grant_id: str, landed_sha: str) -> None:
    grant = load_grant(grant_id)
    if not grant:
        return
    grant["landed_sha"] = landed_sha
    grant["landed_at"] = now_iso()
    save_grant(grant)


def prune_landed_grants(repo: Path) -> int:
    """Remove persisted grants whose landed or head commits are already on `origin/main`."""
    remote_main = wt.rev(repo, f"origin/{wt.MAIN}")
    if not remote_main:
        return 0
    slug = mp.repo_slug(repo)
    removed = 0
    for grant in active_grants(slug):
        check_sha = grant.get("landed_sha") or grant.get("head_sha")
        if check_sha and wt.is_ancestor(repo, check_sha, remote_main):
            clear_grant(grant["grant_id"])
            removed += 1
    return removed


def grant_for_job(job_dir: Path) -> dict[str, Any] | None:
    """Return the verified acceptance grant attached to ``job_dir``, or None.

    Cross-checks `job_dir/accepted-contribution.json` against the authoritative
    store under `grants_dir()`, so an engineer job (whose own `job_dir` is
    writable unless explicitly protected) can never forge a grant.
    """
    marker = job_dir / JOB_GRANT_FILE
    if not marker.is_file():
        return None
    try:
        local = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not is_valid_grant(local):
        return None
    stored = load_grant(local["grant_id"])
    if not stored:
        return None
    for key in ("repo", "pr_number", "head_sha", "expected_cla_version", "terms_check_passed", "commits"):
        if local.get(key) != stored.get(key):
            return None
    return stored


def expected_cla_version_for(repo: Path, grant: dict[str, Any] | None = None) -> str:
    """Resolve expected CLA version from `repo`'s `main:CLA.md` (never PR head)."""
    main_sha = wt.rev(repo, wt.MAIN) or wt.rev(repo, "HEAD")
    if main_sha:
        meta = pr_terms._read_base_cla_metadata(repo, main_sha)
        if meta.get("version"):
            return str(meta["version"])
    if grant and grant.get("expected_cla_version"):
        return str(grant["expected_cla_version"])
    return pr_terms.CLA_VERSION


def _grant_commit_sets(grant: dict[str, Any]) -> tuple[set[str], set[tuple[str, str]]]:
    shas: set[str] = set()
    authors: set[tuple[str, str]] = set()
    for c in grant.get("commits") or []:
        if isinstance(c, dict):
            if c.get("sha"):
                shas.add(str(c["sha"]))
            an = str(c.get("author_name") or "").strip()
            ae = str(c.get("author_email") or "").strip().lower()
            if an and ae:
                authors.add((an, ae))
    return shas, authors


def check_commit_identity(
    sha: str,
    author: str,
    committer: str,
    body: str,
    expected_want: str,
    grant: dict[str, Any] | None,
    *,
    expected_cla_version: str = pr_terms.CLA_VERSION,
) -> tuple[bool, str]:
    """Check whether one commit's author/committer identity is allowed under
    ``grant``. Returns ``(allowed, mode_or_reason)``.

    Modes when allowed:
      - ``"expected"``: ordinary maintainer/engineer commit (`author == committer == expected_want`)
      - ``"accepted_original"``: exact original PR commit SHA from ``grant`` (verbatim, e.g. `--no-ff` merge)
      - ``"accepted_rebased"``: rebased/replayed PR commit with accepted contributor as author,
        ``expected_want`` as committer, and valid DCO 1.1 + CLA trailers matching author email.
    """
    if author == expected_want and committer == expected_want:
        return True, "expected"
    if not is_valid_grant(grant):
        return False, "not covered by an accepted contribution"
    assert grant is not None
    orig_shas, allowed_authors = _grant_commit_sets(grant)
    an, ae = _parse_person(author)
    if (an, ae.lower()) not in allowed_authors:
        return False, f"author {author!r} is not an accepted contributor on PR #{grant['pr_number']}"
    verdict = pr_terms.check_commit_message(
        body,
        author_email=ae,
        expected_version=expected_cla_version,
    )
    if not verdict["ok"]:
        why = ", ".join(verdict.get("reasons") or ["missing DCO/CLA"])
        return False, f"missing valid DCO 1.1 + CLA-{expected_cla_version} trailers ({why})"
    if sha in orig_shas:
        return True, "accepted_original"
    if committer == expected_want:
        return True, "accepted_rebased"
    return (
        False,
        f"committer is {committer!r}, expected {expected_want!r} for a rebased accepted contribution",
    )


def validate_accepted_range(
    repo: Path,
    commits_meta: list[dict[str, str]],
    expected_want: str,
    grants: dict[str, Any] | list[dict[str, Any]] | None,
) -> list[str]:
    """Validate identity for every commit in a push-gate range against narrow
    accepted-contribution grant(s).

    ``commits_meta`` items have keys ``sha``, ``author``, ``committer``, ``body``.
    Returns a list of problem strings (empty when every commit is valid).
    """
    if grants is None:
        grant_list: list[dict[str, Any]] = []
    elif isinstance(grants, dict):
        grant_list = [grants]
    else:
        grant_list = [g for g in grants if isinstance(g, dict)]

    valid_grants = [g for g in grant_list if is_valid_grant(g)]
    actual_slug = (mp.repo_slug(repo) or "").strip().lower()
    if actual_slug:
        valid_grants = [
            g for g in valid_grants
            if str(g.get("repo") or "").strip().lower() == actual_slug
        ]
    cla_ver = expected_cla_version_for(repo, valid_grants[0] if len(valid_grants) == 1 else None)
    problems: list[str] = []
    used_counts: dict[str, int] = {}

    for item in commits_meta:
        sha = item["sha"]
        author = item["author"]
        committer = item["committer"]
        body = item["body"]
        if author == expected_want and committer == expected_want:
            continue
        if not valid_grants:
            for role, who in (("author", author), ("committer", committer)):
                if who != expected_want:
                    problems.append(f"{sha[:7]}: {role} is {who!r}, expected {expected_want!r}")
            continue
        matched_grant: dict[str, Any] | None = None
        last_reason = "not covered by an accepted contribution"
        for g in valid_grants:
            g_ver = expected_cla_version_for(repo, g) or cla_ver
            ok, reason = check_commit_identity(
                sha, author, committer, body, expected_want, g,
                expected_cla_version=g_ver,
            )
            if ok:
                matched_grant = g
                break
            last_reason = reason
        if matched_grant is None:
            problems.append(f"{sha[:7]}: foreign identity refused ({last_reason})")
            continue
        gid = matched_grant["grant_id"]
        used_counts[gid] = used_counts.get(gid, 0) + 1
        limit = len(matched_grant["commits"])
        if used_counts[gid] > limit:
            problems.append(
                f"{sha[:7]}: exceeds accepted commit count ({limit}) for PR #{matched_grant['pr_number']}"
            )
    return problems


def commit_has_outside_cla(
    author: str,
    body: str,
    expected_want: str,
    *,
    expected_cla_version: str = pr_terms.CLA_VERSION,
) -> bool:
    """True when a commit has a foreign author carrying a valid DCO + CLA trailer.

    Used by `reauthor_landed()` so a network retry never silently erases an
    outside contributor's authorship (unaccepted commits are still held loudly
    by `push_gate()`).
    """
    if author == expected_want:
        return False
    _an, ae = _parse_person(author)
    if not ae:
        return False
    verdict = pr_terms.check_commit_message(
        body,
        author_email=ae,
        expected_version=expected_cla_version,
    )
    return bool(verdict.get("ok"))


# ---------------------------------------------------------------------------
# GitHub CLI helpers (user-attributed, never bot)
# ---------------------------------------------------------------------------

def _gh_run(args: list[str], *, input_text: str | None = None, timeout: int = 60) -> subprocess.CompletedProcess:
    if loam_offline.offline():
        raise AcceptError("GitHub access is disabled in offline mode", code="offline")
    gh_bin = shutil.which("gh") or "/usr/bin/gh"
    if not Path(gh_bin).exists():
        raise AcceptError("`gh` CLI is not installed on this host", code="no_gh")
    return subprocess.run(
        [gh_bin, *args],
        input=input_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def gh_api_json(path: str, *, method: str = "GET", body: dict[str, Any] | None = None,
                timeout: int = 60) -> tuple[int, Any]:
    """Call GitHub REST API via `gh api`, returning `(http_status, parsed_json_or_text)`."""
    cmd = ["api", "-i", "--method", method, path]
    raw_in: str | None = None
    if body is not None:
        cmd += ["--input", "-"]
        raw_in = json.dumps(body)
    res = _gh_run(cmd, input_text=raw_in, timeout=timeout)
    out = res.stdout or ""
    # Parse HTTP status line and body (handle optional 100 Continue / redirects).
    status = 0
    payload_text = out
    parts = out.split("\r\n\r\n")
    if len(parts) < 2:
        parts = out.split("\n\n")
    if len(parts) >= 2:
        header_idx = 0
        for i in range(len(parts) - 1):
            first_line = parts[i].splitlines()[0] if parts[i].splitlines() else ""
            if first_line.startswith("HTTP/"):
                header_idx = i
        head_lines = parts[header_idx].splitlines()
        if head_lines and head_lines[0].startswith("HTTP/"):
            toks = head_lines[0].split()
            if len(toks) >= 2 and toks[1].isdigit():
                status = int(toks[1])
        sep = "\r\n\r\n" if "\r\n\r\n" in out else "\n\n"
        payload_text = sep.join(parts[header_idx + 1:])
    if status == 0 and res.returncode != 0:
        err = (res.stderr or out).strip()
        m = re.search(r"HTTP\s+(\d{3})", err)
        status = int(m.group(1)) if m else 0
        return status, {"message": err[:500]}
    try:
        parsed = json.loads(payload_text) if payload_text.strip() else {}
    except ValueError:
        parsed = {"raw": payload_text[:500]}
    return status, parsed


def verify_gh_user(expected_login: str | None = None) -> dict[str, Any]:
    """Verify `gh` is signed in as a real GitHub User (never a Bot)."""
    status, data = gh_api_json("/user")
    if status != 200 or not isinstance(data, dict) or not data.get("login"):
        raise AcceptError(
            f"GitHub user authentication unavailable (HTTP {status}): "
            f"{(data or {}).get('message', 'check `gh auth status`')}",
            code="no_user_auth",
        )
    if str(data.get("type") or "").lower() != "user" or str(data.get("login") or "").endswith("[bot]"):
        raise AcceptError(
            f"Refusing to act on GitHub as non-user account {data.get('login')!r} ({data.get('type')}).",
            code="bot_account",
        )
    if expected_login and str(data["login"]).lower() != expected_login.strip().lower():
        raise AcceptError(
            f"GitHub is signed in as {data['login']!r}, expected {expected_login!r}.",
            code="wrong_user",
        )
    return data


def _default_github_get(path: str) -> Any:
    status, data = gh_api_json(path, method="GET")
    if status != 200:
        msg = data.get("message") if isinstance(data, dict) else str(data)
        raise AcceptError(f"GitHub GET {path} returned HTTP {status}: {msg}", code="github_error")
    return data


def check_github_terms_status(
    gh_repo: str,
    head_sha: str,
    *,
    github_get: Callable[[str], Any] = _default_github_get,
) -> dict[str, Any]:
    """Check whether the `"Commit sign-off & CLA"` check run passed on ``head_sha``."""
    data = github_get(f"/repos/{gh_repo}/commits/{head_sha}/check-runs?per_page=100")
    runs = data.get("check_runs") if isinstance(data, dict) else None
    if not isinstance(runs, list):
        return {"ok": False, "state": "missing", "detail": "GitHub returned no check runs for this commit."}
    matching = [
        r for r in runs
        if isinstance(r, dict) and str(r.get("name") or "").strip().lower() == TERMS_CHECK_NAME.lower()
    ]
    if not matching:
        return {
            "ok": False,
            "state": "missing",
            "detail": f"The {TERMS_CHECK_NAME!r} check has not run on commit {head_sha[:10]}.",
        }
    # Take the newest run by id.
    latest = max(matching, key=lambda r: int(r.get("id") or 0))
    status = str(latest.get("status") or "").lower()
    conclusion = str(latest.get("conclusion") or "").lower()
    if status != "completed":
        return {
            "ok": False,
            "state": "pending",
            "detail": f"The {TERMS_CHECK_NAME!r} check is still {status or 'running'} on commit {head_sha[:10]}.",
        }
    if conclusion != "success":
        return {
            "ok": False,
            "state": conclusion or "failed",
            "detail": (
                f"The {TERMS_CHECK_NAME!r} check did not pass on commit {head_sha[:10]} "
                f"(conclusion: {conclusion or 'unknown'})."
            ),
        }
    return {"ok": True, "state": "success", "detail": f"{TERMS_CHECK_NAME} passed on {head_sha[:10]}."}


# ---------------------------------------------------------------------------
# Precondition verification (read-only on git objects, never executes PR code)
# ---------------------------------------------------------------------------

def _git_commits_detail(repo: Path, base_sha: str, head_sha: str) -> tuple[list[dict[str, Any]], bool]:
    """Read non-merge commits in ``base_sha..head_sha`` and whether any merge
    commits exist in that range."""
    merges = wt.git(repo, "rev-list", "--merges", f"{base_sha}..{head_sha}", check=False).stdout.split()
    has_merges = bool(merges)
    raw_commits = pr_terms._git_log_commits(repo, base_sha, head_sha)
    enriched: list[dict[str, Any]] = []
    for c in raw_commits:
        sha = c["sha"]
        diff_txt = wt.git(repo, "diff", "--no-color", "--no-ext-diff", f"{sha}^", sha, check=False).stdout
        enriched.append({
            **c,
            "patch_id": _patch_id_of_diff(diff_txt),
            "diff_sha256": hashlib.sha256(diff_txt.encode("utf-8", "replace")).hexdigest(),
        })
    return enriched, has_merges


def verify_pr_preconditions(
    repo: Path,
    pr_number: int,
    *,
    gh_repo: str | None = None,
    accepted_by: str = "",
    require_github_check: bool = True,
    github_get: Callable[[str], Any] | None = None,
    fetch_remote: str = "origin",
    pr_ref: str | None = None,
    scratch_objects: Path | None = None,
) -> dict[str, Any]:
    """Verify PR state, GitHub DCO+CLA check run, and local commit trailers
    without checking out or executing any contributed code.

    Returns a validated acceptance grant dict (not yet saved to disk).
    Raises `AcceptError` with a plain-English refusal message on any failure.
    """
    slug = (gh_repo or mp.repo_slug(repo) or "").strip()
    if not slug:
        raise AcceptError("Could not determine the GitHub repository for this checkout.", code="no_repo")

    get_fn = github_get or _default_github_get
    pr = get_fn(f"/repos/{slug}/pulls/{int(pr_number)}")
    if not isinstance(pr, dict) or int(pr.get("number") or 0) != int(pr_number):
        raise AcceptError(f"Pull request #{pr_number} could not be read from {slug}.", code="pr_not_found")
    if pr.get("merged") or pr.get("merged_at"):
        raise AcceptError(f"Pull request #{pr_number} is already merged.", code="already_merged")
    if str(pr.get("state") or "").lower() != "open":
        raise AcceptError(f"Pull request #{pr_number} is {pr.get('state') or 'closed'}, not open.", code="not_open")
    if pr.get("draft"):
        raise AcceptError(f"Pull request #{pr_number} is still a draft.", code="draft")

    base_info = pr.get("base") or {}
    head_info = pr.get("head") or {}
    base_ref = str(base_info.get("ref") or "")
    base_sha = str(base_info.get("sha") or "")
    head_sha = str(head_info.get("sha") or "")
    head_ref = str(head_info.get("ref") or "")
    head_repo = str(((head_info.get("repo") or {}).get("full_name")) or "")
    pr_user = str(((pr.get("user") or {}).get("login")) or "")
    pr_assoc = str(pr.get("author_association") or "")
    maintainer_can_modify = bool(pr.get("maintainer_can_modify"))

    if base_ref != wt.MAIN:
        raise AcceptError(
            f"Pull request #{pr_number} targets branch {base_ref!r}, not {wt.MAIN!r}.",
            code="wrong_base",
        )
    if not re.fullmatch(r"[0-9a-f]{40}", head_sha):
        raise AcceptError(f"Pull request #{pr_number} has an invalid head SHA.", code="bad_head")

    # 1. Verify GitHub's "Commit sign-off & CLA" check passed on exact head_sha.
    if require_github_check:
        chk = check_github_terms_status(slug, head_sha, github_get=get_fn)
        if not chk["ok"]:
            raise AcceptError(
                f"Refused before carrying over #{pr_number}: {chk['detail']}",
                code="terms_check_failed",
                check=chk,
            )

    # 2. Fetch PR commits into an isolated object store (never touching canonical refs or working tree).
    own_scratch = scratch_objects is None
    obj_repo = scratch_objects or Path(tempfile.mkdtemp(prefix="loam-pr-verify-"))
    try:
        if own_scratch:
            wt.git(repo.parent, "clone", "--quiet", "--shared", "--bare", str(repo), str(obj_repo))
        ref_spec = pr_ref or f"refs/pull/{int(pr_number)}/head"
        tmp_ref = f"refs/loam/verify-pr-{int(pr_number)}"
        # Ensure base_sha & head_sha objects are present in obj_repo.
        if wt.rev(obj_repo, head_sha) != head_sha:
            remote_target = fetch_remote
            if own_scratch:
                # Copy real origin URL from canonical repo so bare clone fetches from GitHub/origin.
                origin_url = wt.git(repo, "remote", "get-url", fetch_remote, check=False).stdout.strip()
                if origin_url:
                    remote_target = origin_url
            fetched = wt.git(obj_repo, "fetch", "--quiet", "--no-tags", remote_target,
                             f"+{ref_spec}:{tmp_ref}", check=False, timeout=180)
            if fetched.returncode != 0:
                raise AcceptError(
                    f"Could not fetch pull request #{pr_number} commits: "
                    f"{(fetched.stderr or fetched.stdout).strip()[:300]}",
                    code="fetch_failed",
                )
            fetched_head = wt.rev(obj_repo, tmp_ref)
            if fetched_head != head_sha:
                raise AcceptError(
                    f"Pull request #{pr_number} moved while reading it "
                    f"(expected {head_sha[:10]}, fetched {(fetched_head or '?')[:10]}). Refresh and review again.",
                    code="pr_moved",
                )
        main_sha = wt.rev(repo, wt.MAIN) or wt.rev(obj_repo, wt.MAIN)
        if not main_sha:
            raise AcceptError("Could not resolve local `main` commit.", code="no_main")
        # Compute merge-base against base_sha (or main_sha if base_sha isn't fetched yet).
        effective_base = base_sha if wt.rev(obj_repo, base_sha) else main_sha
        mb = wt.git(obj_repo, "merge-base", effective_base, head_sha, check=False).stdout.strip()
        if not mb:
            mb = wt.git(obj_repo, "merge-base", main_sha, head_sha, check=False).stdout.strip()
        if not mb:
            raise AcceptError(
                f"Pull request #{pr_number} shares no common git history with `{wt.MAIN}`.",
                code="no_common_history",
            )

        commits, has_merges = _git_commits_detail(obj_repo, mb, head_sha)
        if not commits:
            raise AcceptError(f"Pull request #{pr_number} has no commits to bring in.", code="empty_pr")

        # 3. Verify every commit's DCO 1.1 + CLA trailers locally against main:CLA.md.
        cla_meta = pr_terms._read_base_cla_metadata(repo, main_sha)
        expected_ver = cla_meta.get("version") or pr_terms.CLA_VERSION
        owner_login = cla_meta.get("owner_login")
        terms_result = pr_terms.check_commits(
            commits,
            expected_version=expected_ver,
            owner_login=owner_login,
            pr_user=pr_user,
            pr_author_association=pr_assoc,
            base_repo=slug,
            head_repo=head_repo,
        )
        if not terms_result["ok"]:
            reasons = [
                f"{f['short']} ({f['author_name']} <{f['author_email']}>): {pr_terms._describe_failure(f)}"
                for f in terms_result["failures"][:5]
            ]
            raise AcceptError(
                f"Refused before carrying over #{pr_number}: DCO sign-off and CLA-{expected_ver} "
                f"check failed — {'; '.join(reasons)}",
                code="terms_failed",
                terms=terms_result,
            )

        grant = {
            "version": GRANT_VERSION,
            "grant_id": secrets.token_hex(12),
            "repo": slug,
            "pr_number": int(pr_number),
            "pr_url": str(pr.get("html_url") or f"https://github.com/{slug}/pull/{int(pr_number)}"),
            "pr_title": str(pr.get("title") or f"Pull request #{pr_number}"),
            "pr_user": pr_user,
            "base_ref": base_ref,
            "base_sha": mb,
            "head_sha": head_sha,
            "head_ref": head_ref,
            "head_repo": head_repo,
            "maintainer_can_modify": maintainer_can_modify,
            "accepted_by": accepted_by or (owner_login or "owner"),
            "accepted_at": now_iso(),
            "expected_cla_version": expected_ver,
            "terms_check_passed": True,
            "has_internal_merges": has_merges,
            "commits": [
                {
                    "sha": c["sha"],
                    "author_name": c["author_name"],
                    "author_email": c["author_email"],
                    "subject": c["subject"],
                    "patch_id": c["patch_id"],
                    "diff_sha256": c["diff_sha256"],
                }
                for c in commits
            ],
        }
        return grant
    finally:
        if own_scratch:
            shutil.rmtree(obj_repo, ignore_errors=True)


# ---------------------------------------------------------------------------
# Rebase helper (preserving contributor author, date, and verbatim trailers)
# ---------------------------------------------------------------------------

def rebase_pr_commits(
    tree: Path,
    onto_sha: str,
    commits: list[dict[str, Any]],
    *,
    committer_name: str,
    committer_email: str,
) -> dict[str, Any]:
    """Replay ``commits`` (oldest first) onto ``onto_sha`` inside ``tree``.

    Preserves each commit's exact author name, author email, author date, and
    verbatim message/trailers, while setting committer to
    ``(committer_name, committer_email)``.

    Returns:
      - ``{"ok": True, "head": <sha>, "rebased": [...], "content_identical": bool}``
      - ``{"ok": False, "conflict": True, "commit": <sha>, "files": [...], "detail": "..."}``
    """
    wt.git(tree, "checkout", "--quiet", "--detach", onto_sha)
    rebased: list[dict[str, Any]] = []
    all_identical = True

    for item in commits:
        sha = item["sha"]
        # Read exact author metadata & verbatim message from original commit.
        raw_meta = wt.git(tree, "show", "-s", "--format=%an%x00%ae%x00%aI%x00%B", sha).stdout
        parts = raw_meta.split("\x00", 3)
        if len(parts) < 4:
            raise AcceptError(f"Could not read metadata for commit {sha[:10]}.", code="git_error")
        an, ae, ad, body = parts

        pick_env = {
            **os.environ,
            "GIT_AUTHOR_NAME": an,
            "GIT_AUTHOR_EMAIL": ae,
            "GIT_AUTHOR_DATE": ad,
            "GIT_COMMITTER_NAME": committer_name,
            "GIT_COMMITTER_EMAIL": committer_email,
        }
        pick = subprocess.run(
            ["git", "-C", str(tree), "cherry-pick", "--no-commit", sha],
            capture_output=True, text=True, errors="replace", env=pick_env, timeout=300, check=False,
        )
        if pick.returncode != 0:
            conflicts = wt.git(tree, "diff", "--name-only", "--diff-filter=U", check=False).stdout.split()
            wt.git(tree, "cherry-pick", "--abort", check=False)
            wt.git(tree, "reset", "--hard", "--quiet", onto_sha, check=False)
            return {
                "ok": False,
                "conflict": True,
                "commit": sha,
                "files": conflicts,
                "detail": ((pick.stderr or pick.stdout).strip()[-500:] or f"cherry-pick failed on {sha[:10]}"),
            }
        # Commit verbatim (no-verify so commit-msg hook cannot alter contributor's message).
        committed = subprocess.run(
            ["git", "-C", str(tree), "commit", "--quiet", "--no-verify", "--allow-empty", "-F", "-"],
            input=body,
            capture_output=True, text=True, errors="replace", env=pick_env, timeout=120, check=False,
        )
        if committed.returncode != 0:
            wt.git(tree, "reset", "--hard", "--quiet", onto_sha, check=False)
            raise AcceptError(
                f"Failed committing rebased {sha[:10]}: {(committed.stderr or committed.stdout).strip()[:400]}",
                code="git_error",
            )
        new_sha = wt.rev(tree, "HEAD") or ""
        new_diff = wt.git(tree, "diff", "--no-color", "--no-ext-diff", f"{new_sha}^", new_sha, check=False).stdout
        new_pid = _patch_id_of_diff(new_diff)
        orig_pid = item.get("patch_id") or ""
        identical = bool(new_pid and orig_pid and new_pid == orig_pid)
        if not identical:
            all_identical = False
        rebased.append({
            "original": sha,
            "sha": new_sha,
            "author": f"{an} <{ae}>",
            "content_identical": identical,
        })

    return {
        "ok": True,
        "head": wt.rev(tree, "HEAD") or onto_sha,
        "rebased": rebased,
        "content_identical": all_identical,
    }


# ---------------------------------------------------------------------------
# GitHub merge callback (marks PR `merged: true` on GitHub)
# ---------------------------------------------------------------------------

def github_rebase_merge(
    repo: Path,
    gh_repo: str,
    pr_number: int,
    head_sha: str,
    expected_tree: str,
    *,
    api_fn: Callable[..., tuple[int, Any]] = gh_api_json,
) -> dict[str, Any]:
    """Merge an open, conflict-free PR via GitHub's rebase merge API, then sync
    canonical ``main`` to ``origin/main`` and verify the resulting tree OID.

    Runs while the caller holds the project's live lock and has already verified
    tests + push_gate on ``expected_tree``.
    """
    status, data = api_fn(
        f"/repos/{gh_repo}/pulls/{int(pr_number)}/merge",
        method="PUT",
        body={"merge_method": "rebase", "sha": head_sha},
        timeout=90,
    )
    if status != 200 or not isinstance(data, dict) or not data.get("merged"):
        msg = data.get("message") if isinstance(data, dict) else str(data)
        return {
            "ok": False,
            "status": status,
            "detail": f"GitHub rebase merge returned HTTP {status}: {msg}",
        }
    fetched = wt.git(repo, "fetch", "--quiet", "--no-tags", "origin", wt.MAIN, check=False, timeout=120)
    if fetched.returncode != 0:
        return {
            "ok": False,
            "status": status,
            "merged_on_github": True,
            "detail": f"Merged on GitHub, but `git fetch origin main` failed: {(fetched.stderr or '').strip()[:300]}",
        }
    remote_main = wt.rev(repo, f"origin/{wt.MAIN}")
    if not remote_main:
        return {"ok": False, "status": status, "merged_on_github": True, "detail": "origin/main missing after fetch"}
    remote_tree = wt.git(repo, "rev-parse", f"{remote_main}^{{tree}}", check=False).stdout.strip()
    ff = wt.git(repo, "merge", "--quiet", "--ff-only", remote_main, check=False)
    if ff.returncode != 0:
        return {
            "ok": False,
            "status": status,
            "merged_on_github": True,
            "sha": remote_main,
            "detail": f"Merged on GitHub at {remote_main[:10]}, but local fast-forward failed: {(ff.stderr or '').strip()[:300]}",
        }
    return {
        "ok": True,
        "merged_on_github": True,
        "merge_method": "rebase",
        "sha": remote_main,
        "tree_matched": (remote_tree == expected_tree),
    }


def post_github_comment(
    gh_repo: str,
    number: int,
    body: str,
    *,
    api_fn: Callable[..., tuple[int, Any]] = gh_api_json,
) -> dict[str, Any]:
    text = (body or "").strip()
    if not text:
        return {"posted": False, "reason": "empty"}
    status, data = api_fn(
        f"/repos/{gh_repo}/issues/{int(number)}/comments",
        method="POST",
        body={"body": text},
        timeout=60,
    )
    if status == 201 and isinstance(data, dict):
        return {
            "posted": True,
            "url": data.get("html_url"),
            "id": data.get("id"),
            "author": ((data.get("user") or {}).get("login")),
        }
    msg = data.get("message") if isinstance(data, dict) else str(data)
    return {"posted": False, "status": status, "detail": f"HTTP {status}: {msg}"}


# ---------------------------------------------------------------------------
# Conflict / test-failure handoff to a threadless platform engineer job
# ---------------------------------------------------------------------------

def _handoff_brief_text(
    grant: dict[str, Any],
    *,
    reason: str,
    conflict_files: list[str] | None = None,
    detail: str = "",
) -> str:
    num = grant["pr_number"]
    repo_slug = grant["repo"]
    head_sha = grant["head_sha"]
    can_mod = bool(grant.get("maintainer_can_modify"))
    authors = sorted({f"{c['author_name']} <{c['author_email']}>" for c in grant["commits"]})
    files_line = ", ".join(f"`{f}`" for f in (conflict_files or [])) or "(see details below)"

    if can_mod:
        strategy = (
            f"This pull request allows maintainer edits (`maintainer_can_modify: true`), "
            f"or you can merge with `--no-ff`. Recommended path to guarantee GitHub marks "
            f"PR #{num} as **merged** (never closed) while preserving contributor authorship:\n"
            f"1. Fetch the exact PR commits in your job clone:\n"
            f"   `git fetch <origin_url> refs/pull/{num}/head:refs/loam/pr-{num}`\n"
            f"   Verify `git rev-parse refs/loam/pr-{num}` equals `{head_sha}`.\n"
            f"2. Merge with `git merge --no-ff refs/loam/pr-{num}` (resolving conflicts cleanly "
            f"in the merge commit, so the contributor's original commit(s) stay intact with "
            f"their exact author, SHA, and DCO/CLA trailers — GitHub then marks PR #{num} as "
            f"**merged** automatically when `main` is pushed!).\n"
            f"   Do NOT rewrite or squash the contributor's commits into your own name."
        )
    else:
        strategy = (
            f"This pull request has `maintainer_can_modify: false` (cannot push to the "
            f"contributor's fork branch). To guarantee GitHub marks PR #{num} as **merged** "
            f"(not closed) while keeping the contributor's commit(s) intact under their name:\n"
            f"1. Fetch the exact PR commits in your job clone:\n"
            f"   `git fetch <origin_url> refs/pull/{num}/head:refs/loam/pr-{num}`\n"
            f"   Verify `git rev-parse refs/loam/pr-{num}` equals `{head_sha}`.\n"
            f"2. Run `git merge --no-ff refs/loam/pr-{num}` onto your branch (branched from `main`).\n"
            f"3. Resolve the conflicts cleanly so both `main`'s recent changes and the "
            f"contributor's change survive, keeping the contributor's original commit(s) "
            f"untouched (author, SHA, `Signed-off-by:`, and `Contributor-agreement:` trailers intact).\n"
            f"4. Run the full tests (`python3 tests/run-all` and `cd app && npm test` if `app/` changed) "
            f"and commit the merge resolution. Do not push and do not touch `main`; the launcher "
            f"carries the verified acceptance grant (`accepted-contribution.json`, read-only in your "
            f"job directory) and pushes `main`, which marks PR #{num} as **merged** on GitHub."
        )

    return (
        f"The project owner accepted pull request #{num} on `{repo_slug}` "
        f"({grant['pr_url']}), titled \"{grant.get('pr_title') or f'#{num}'}\", "
        f"authored by {', '.join(authors)} (head `{head_sha[:12]}`).\n\n"
        f"Automatic clean rebase stopped because: **{reason}**.\n"
        + (f"Conflicting files: {files_line}.\n" if conflict_files else "")
        + (f"\nDetails:\n```\n{detail[:1500]}\n```\n\n" if detail else "\n")
        + "## What to do\n\n"
        + strategy
        + "\n\n## Hard rules\n\n"
        + "- Keep the contributor's commits authored by them with their exact `Signed-off-by:` "
        + "and `Contributor-agreement:` trailers intact.\n"
        + "- Do not invent or add extra foreign-authored commits (the push gate allows only the "
        + f"exact commits from PR #{num}).\n"
        + "- If the PR has a real defect or cannot safely merge without asking the contributor, "
        + "do not force a broken merge — leave the branch unmerged and explain plainly in your receipt."
    )


def _default_briefed_by() -> str:
    try:
        import loam_attention  # noqa: PLC0415
        return str(loam_attention.persona() or "").strip() or "iris"
    except Exception:  # noqa: BLE001
        return "iris"


def launch_conflict_engineer_job(
    project: eng.Project,
    grant: dict[str, Any],
    *,
    reason: str,
    conflict_files: list[str] | None = None,
    detail: str = "",
    briefed_by: str = "",
) -> tuple[str, Path]:
    """Start a threadless platform engineer job with the wall-protected
    acceptance grant attached. Returns ``(job_id, job_dir)``."""
    briefed_by = (briefed_by or "").strip() or _default_briefed_by()
    job_id, jdir = eng.claim_job_dir(project)
    # Write authoritative grant copy into job_dir BEFORE launching unit;
    # bin/engineer-job bind-mounts it read-only inside the wall and verifies
    # it against grants_dir() at landing time.
    _atomic_write_json(jdir / JOB_GRANT_FILE, grant, mode=0o600)

    num = grant["pr_number"]
    title = f"Carry accepted pull request #{num}: {grant.get('pr_title') or f'PR #{num}'}"
    title = " ".join(title.split())[:140]
    involvement = (
        f"Owner tapped Accept on PR #{num} ({grant['accepted_at']}); "
        f"carry over under contributor authorship with no thread post."
    )
    body = _handoff_brief_text(grant, reason=reason, conflict_files=conflict_files, detail=detail)
    (jdir / "brief.md").write_text(
        "---\n"
        f"project: {project.name}\n"
        f"title: {title}\n"
        f"briefed_by: {briefed_by}\n"
        f"involvement: {involvement}\n"
        "max_minutes: none\n"
        "tier: standard\n"
        f"accepted_grant: {grant['grant_id']}\n"
        f"created: {now_iso()}\n"
        "---\n\n"
        + body + "\n",
        encoding="utf-8",
    )

    launcher = lc.ROOT / "bin" / "engineer-job"
    res = subprocess.run(
        [sys.executable, str(launcher), project.name, job_id],
        capture_output=True, text=True, check=False, timeout=60,
    )
    if res.returncode != 0:
        raise AcceptError(
            f"Could not launch conflict-resolution engineer job {job_id}: "
            f"{(res.stderr or res.stdout).strip()[:400]}",
            code="handoff_launch_failed",
        )
    return job_id, jdir


def wait_for_engineer_job(
    jdir: Path,
    *,
    poll_s: float = DEFAULT_HANDOFF_POLL_S,
    timeout_s: float = DEFAULT_HANDOFF_TIMEOUT_S,
) -> dict[str, Any]:
    """Wait until ``jdir/result.json`` appears and return its parsed payload."""
    result_path = jdir / "result.json"
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if result_path.is_file():
            try:
                return json.loads(result_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
        time.sleep(poll_s)
    raise AcceptError(f"Timed out waiting for engineer job {jdir.name}", code="handoff_timeout")


# ---------------------------------------------------------------------------
# End-to-end PR carry-over orchestrator
# ---------------------------------------------------------------------------

def _reconcile_after_platform_land(project: eng.Project, say: Callable[[str], None]) -> None:
    if not project.platform or loam_offline.offline():
        return
    try:
        import loam_units  # noqa: PLC0415
        if loam_units.split_marker().exists():
            proc = subprocess.run(
                [sys.executable, str(lc.ROOT / "bin" / "session-services"), "reconcile", "--eager-api"],
                capture_output=True, text=True, check=False, timeout=60,
            )
            say(f"session-services: {(proc.stdout + proc.stderr).strip()[:300] or f'exit {proc.returncode}'}")
    except Exception:  # noqa: BLE001
        pass


def carry_over_pr(
    project: eng.Project,
    pr_number: int,
    *,
    gh_repo: str | None = None,
    accepted_by: str = "",
    thanks: str = "",
    require_github_check: bool = True,
    github_mode: bool = True,
    allow_engineer_handoff: bool = True,
    briefed_by: str = "",
    status_file: Path | None = None,
    github_get: Callable[[str], Any] | None = None,
    github_api: Callable[..., tuple[int, Any]] | None = None,
    pr_ref: str | None = None,
    say: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Carry accepted PR ``#pr_number`` into ``project``'s ``main`` under its
    contributor's author name and ensure GitHub shows it as **merged**.

    Returns a structured outcome dict (also persisted to ``status_file`` as each
    phase progresses). Never raises on expected refusals; returns ``ok=False``
    with a plain-English ``message`` and ``code``.
    """
    log = say or (lambda _msg: None)
    repo = wt.canonical(project)
    slug = (gh_repo or mp.repo_slug(repo) or "").strip()
    api_fn = github_api or gh_api_json
    get_fn = github_get or (
        (lambda path: _api_get_with(api_fn, path)) if github_api is not None else _default_github_get
    )
    grant: dict[str, Any] | None = None
    landed_locally = False
    clone_dir: Path | None = None
    job_id = eng.new_job_id()
    job_dir = Path(tempfile.mkdtemp(prefix=f"loam-accept-pr-{pr_number}-"))

    try:
        require_accept_enabled()
        _write_status(status_file, "checking", "Checking sign-off, contributor agreement, and pull request…",
                      pr_number=pr_number)
        if github_mode and github_api is None:
            user_info = verify_gh_user(accepted_by or None)
            if not accepted_by:
                accepted_by = str(user_info["login"])

        # 1. Sync canonical main with origin/main under live lock if available.
        with loam_lock.live(project.live_lock, f"sync before accept PR #{pr_number}", poll=wt.LAND_POLL_S):
            diverged = wt.sync_with_origin(repo)
            if diverged:
                raise AcceptError(f"Could not sync main before accepting #{pr_number}: {diverged}", code="diverged")

        # 2. Verify preconditions (PR open, GitHub DCO+CLA check, local DCO+CLA against main:CLA.md).
        grant = verify_pr_preconditions(
            repo,
            pr_number,
            gh_repo=slug,
            accepted_by=accepted_by,
            require_github_check=require_github_check,
            github_get=get_fn,
            pr_ref=pr_ref,
        )
        save_grant(grant)

        want = wt.job_identity(project, repo)
        fallback_name, fallback_email = wt.identity(repo)
        committer_name = (want.get("name") or fallback_name or "").strip()
        committer_email = (want.get("email") or fallback_email or "").strip()
        if not committer_name or not committer_email:
            raise AcceptError(
                "Could not resolve committer git identity from project or checkout config.",
                code="no_identity",
            )

        _write_status(status_file, "rebasing", "Rebasing onto Loam and checking diff…",
                      pr_number=pr_number, grant_id=grant["grant_id"])

        # 3. Create an isolated clone and fetch PR head into it ONLY.
        branch = f"accept-pr-{pr_number}-{job_id}"
        clone_dir = job_dir / "tree"
        wt.make_clone(repo, clone_dir, branch, identity={"name": committer_name, "email": committer_email})

        origin_url = wt.git(repo, "remote", "get-url", "origin", check=False).stdout.strip()
        fetch_src = origin_url if origin_url else str(repo)
        ref_spec = pr_ref or f"refs/pull/{int(pr_number)}/head"
        pr_local_ref = f"refs/loam/pr-{int(pr_number)}"
        fetched = wt.git(clone_dir, "fetch", "--quiet", "--no-tags", fetch_src,
                         f"+{ref_spec}:{pr_local_ref}", check=False, timeout=180)
        if fetched.returncode != 0:
            raise AcceptError(
                f"Could not fetch PR #{pr_number} into isolated workspace: "
                f"{(fetched.stderr or fetched.stdout).strip()[:300]}",
                code="fetch_failed",
            )
        if wt.rev(clone_dir, pr_local_ref) != grant["head_sha"]:
            raise AcceptError(
                f"PR #{pr_number} changed while preparing to bring it in. Refresh and review the new commits first.",
                code="pr_moved",
            )

        main_sha = wt.rev(clone_dir, wt.MAIN) or ""
        rebased = rebase_pr_commits(
            clone_dir,
            main_sha,
            grant["commits"],
            committer_name=committer_name,
            committer_email=committer_email,
        )

        # 4a. Conflict path (or internal merge commits that GitHub rebase API cannot replay):
        if not rebased["ok"] or grant.get("has_internal_merges"):
            reason = (
                "Rebasing onto current main hit merge conflicts"
                if not rebased["ok"]
                else "Pull request contains internal merge commits"
            )
            conflict_files = rebased.get("files") if not rebased["ok"] else []
            detail = rebased.get("detail", "") if not rebased["ok"] else ""
            if not allow_engineer_handoff:
                raise AcceptError(
                    f"{reason}" + (f" in {', '.join(conflict_files)}" if conflict_files else ""),
                    code="conflict" if not rebased["ok"] else "internal_merges",
                    files=conflict_files,
                    detail=detail,
                )
            return _handoff_and_finish(
                project, grant, slug,
                reason=reason,
                conflict_files=conflict_files,
                detail=detail,
                briefed_by=briefed_by,
                thanks=thanks,
                github_mode=github_mode,
                api_fn=api_fn,
                get_fn=get_fn,
                status_file=status_file,
            )

        # Move branch ref to rebased head.
        wt.git(clone_dir, "checkout", "--quiet", "-B", branch, rebased["head"])
        record = {
            "project": project.name,
            "job": job_id,
            "root_job": job_id,
            "path": str(clone_dir),
            "kind": "clone",
            "branch": branch,
            "base": main_sha,
            "canonical": str(repo),
            "opened": "new",
            "seeded": [],
        }

        _write_status(status_file, "testing", "Running the full test suite before landing…",
                      pr_number=pr_number, grant_id=grant["grant_id"])

        # Prepare GitHub rebase-merge callback when targeting a real GitHub repo.
        gh_merge_cb = None
        if github_mode:
            def _do_gh_merge(canon_repo: Path, _main_sha: str, merged_sha: str, _grant: dict) -> dict[str, Any]:
                # Recheck PR head hasn't moved before calling GitHub merge API.
                fresh_pr = get_fn(f"/repos/{slug}/pulls/{int(pr_number)}")
                fresh_head = str(((fresh_pr.get("head") or {}).get("sha")) or "")
                if fresh_head != grant["head_sha"]:
                    return {"ok": False, "detail": f"PR #{pr_number} moved to {fresh_head[:10]} during testing."}
                expected_tree = wt.git(clone_dir, "rev-parse", f"{merged_sha}^{{tree}}").stdout.strip()
                return github_rebase_merge(
                    canon_repo, slug, pr_number, grant["head_sha"], expected_tree, api_fn=api_fn,
                )
            gh_merge_cb = _do_gh_merge

        landing = wt.land(
            project,
            record,
            f"Carry pull request #{pr_number}: {grant.get('pr_title') or ''}".strip(),
            keep_tree=False,
            say=log,
            accepted=grant,
            github_merge=gh_merge_cb,
        )

        # If tests failed on merged tree (e.g. main changed an interface), optionally hand off to engineer.
        if landing.get("state") == "not_landed" and landing.get("reason") in ("conflict", "merged_tests"):
            if allow_engineer_handoff:
                return _handoff_and_finish(
                    project, grant, slug,
                    reason=wt.REASONS.get(landing["reason"], landing["reason"]),
                    conflict_files=landing.get("files") or [],
                    detail=(landing.get("detail") or (landing.get("test") or {}).get("tail") or ""),
                    briefed_by=briefed_by,
                    thanks=thanks,
                    github_mode=github_mode,
                    api_fn=api_fn,
                    get_fn=get_fn,
                    status_file=status_file,
                )
            raise AcceptError(
                f"Could not land PR #{pr_number}: {wt.REASONS.get(landing['reason'], landing['reason'])}.",
                code=str(landing["reason"]),
                landing=landing,
            )

        if landing.get("state") != "landed" or landing.get("pushed") is not True:
            why = landing.get("detail") or wt.REASONS.get(landing.get("reason"), landing.get("reason") or "landing failed")
            if landing.get("state") == "landed" and isinstance(landing.get("pushed"), str):
                landed_locally = True
                mark_grant_landed(grant["grant_id"], str(landing.get("sha") or ""))
                why = landing["pushed"]
            raise AcceptError(f"Could not bring PR #{pr_number} into Loam: {why}", code=str(landing.get("reason") or "land_failed"), landing=landing)

        landed_sha = str(landing.get("sha") or "")
        mark_grant_landed(grant["grant_id"], landed_sha)
        _reconcile_after_platform_land(project, log)
        clear_grant(grant["grant_id"])

        comment_res = None
        if github_mode and thanks.strip():
            comment_res = post_github_comment(slug, pr_number, thanks, api_fn=api_fn)

        merged_on_gh = bool(landing.get("merged_on_github")) if github_mode else False
        return _write_status(
            status_file,
            "landed",
            "In Loam — going out with the next release.",
            ok=True,
            pr_number=pr_number,
            sha=landed_sha,
            content_identical=rebased["content_identical"],
            merge_method=landing.get("merge_method") or ("rebase" if github_mode else "local-rebase"),
            merged_on_github=merged_on_gh,
            comment=comment_res,
            authors=[f"{c['author_name']} <{c['author_email']}>" for c in grant["commits"]],
        )

    except AcceptError as exc:
        if grant and not landed_locally:
            clear_grant(grant["grant_id"])
        return _write_status(
            status_file,
            "failed",
            str(exc),
            ok=False,
            code=exc.code,
            pr_number=pr_number,
            detail=exc.detail,
        )
    except Exception as exc:  # noqa: BLE001
        if grant and not landed_locally:
            clear_grant(grant["grant_id"])
        return _write_status(
            status_file,
            "failed",
            f"Unexpected error carrying over PR #{pr_number}: {exc}",
            ok=False,
            code="unexpected_error",
            pr_number=pr_number,
        )
    finally:
        shutil.rmtree(job_dir, ignore_errors=True)


def _api_get_with(api_fn: Callable[..., tuple[int, Any]], path: str) -> Any:
    status, data = api_fn(path, method="GET")
    if status != 200:
        msg = data.get("message") if isinstance(data, dict) else str(data)
        raise AcceptError(f"GitHub GET {path} returned HTTP {status}: {msg}", code="github_error")
    return data


def _handoff_and_finish(
    project: eng.Project,
    grant: dict[str, Any],
    slug: str,
    *,
    reason: str,
    conflict_files: list[str],
    detail: str,
    briefed_by: str,
    thanks: str,
    github_mode: bool,
    api_fn: Callable[..., tuple[int, Any]],
    get_fn: Callable[[str], Any],
    status_file: Path | None,
) -> dict[str, Any]:
    num = grant["pr_number"]
    _write_status(
        status_file,
        "resolving",
        "Resolving conflicts with recent changes and running full tests…",
        pr_number=num,
        grant_id=grant["grant_id"],
        reason=reason,
    )
    job_id, jdir = launch_conflict_engineer_job(
        project, grant, reason=reason, conflict_files=conflict_files,
        detail=detail, briefed_by=briefed_by,
    )
    _write_status(
        status_file,
        "resolving",
        "Engineer is resolving conflicts and running full tests…",
        pr_number=num,
        grant_id=grant["grant_id"],
        job_id=job_id,
    )
    verdict = wait_for_engineer_job(jdir)
    if verdict.get("ok") and verdict.get("landing_state") in ("landed", "landed_earlier"):
        landed_sha = str(verdict.get("landed_sha") or "")
        merged_on_gh = False
        if github_mode:
            try:
                pr_after = get_fn(f"/repos/{slug}/pulls/{int(num)}")
                merged_on_gh = bool(pr_after.get("merged") or pr_after.get("merged_at"))
            except AcceptError:
                merged_on_gh = False
        clear_grant(grant["grant_id"])
        comment_res = post_github_comment(slug, num, thanks, api_fn=api_fn) if (github_mode and thanks.strip()) else None
        return _write_status(
            status_file,
            "landed",
            "In Loam — going out with the next release.",
            ok=True,
            pr_number=num,
            sha=landed_sha,
            job_id=job_id,
            merge_method="merge-commit",
            merged_on_github=merged_on_gh,
            comment=comment_res,
            authors=[f"{c['author_name']} <{c['author_email']}>" for c in grant["commits"]],
        )
    clear_grant(grant["grant_id"])
    why = verdict.get("landing_reason") or verdict.get("outcome") or "engineer job did not land"
    return _write_status(
        status_file,
        "failed",
        f"Could not bring PR #{num} into Loam automatically ({why}). Check job {job_id} or ask your advisor.",
        ok=False,
        code="handoff_failed",
        pr_number=num,
        job_id=job_id,
        verdict=verdict.get("outcome"),
    )


# ---------------------------------------------------------------------------
# CLI entry point (bin/loam-accept-pr)
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="loam-accept-pr",
        description="Carry an accepted outside pull request into Loam under its author's name.",
    )
    ap.add_argument("--pr", type=int, required=True, help="Pull request number to accept")
    ap.add_argument("--repo", default="", help="GitHub owner/repo (default: derived from origin)")
    ap.add_argument("--accepted-by", default="", help="GitHub login of the owner who accepted")
    ap.add_argument("--thanks", default="", help="Optional thank-you message to post after merge")
    ap.add_argument("--thanks-file", default="", help="Optional file containing thank-you message")
    ap.add_argument("--status-file", default="", help="Path to write live JSON status updates")
    ap.add_argument("--project", default="Loam", help="Engineer project name (default: Loam)")
    ap.add_argument("--briefed-by", default="", help="Persona name for conflict-resolution handoff (default: system persona)")
    ap.add_argument("--no-github-check", action="store_true",
                    help="Skip GitHub check-run lookup (for scratch repos without Actions; local DCO+CLA still runs)")
    ap.add_argument("--no-handoff", action="store_true",
                    help="Do not launch an engineer job on conflict/test failure")
    ap.add_argument("--local-only", action="store_true",
                    help="Local bare-remote test mode (skip GitHub API merge/comment)")
    args = ap.parse_args(argv)

    if not accept_enabled():
        print(json.dumps({
            "ok": False,
            "code": "accept_disabled",
            "message": (
                f"Accepting outside contributions is not switched on yet "
                f"(set `{ACCEPT_SWITCH_KEY} = true` in `/etc/loam/loam.toml` to enable)."
            ),
        }, indent=2))
        return 1

    project = eng.resolve_project(args.project)
    if project is None:
        print(json.dumps({"ok": False, "code": "unknown_project", "message": f"Unknown project {args.project!r}"}))
        return 2

    thanks = args.thanks
    if args.thanks_file:
        try:
            thanks = Path(args.thanks_file).read_text(encoding="utf-8")
        except OSError as exc:
            print(json.dumps({"ok": False, "code": "bad_thanks_file", "message": str(exc)}))
            return 2

    status_path = Path(args.status_file) if args.status_file else None
    outcome = carry_over_pr(
        project,
        args.pr,
        gh_repo=args.repo or None,
        accepted_by=args.accepted_by,
        thanks=thanks,
        require_github_check=not args.no_github_check,
        github_mode=not args.local_only,
        allow_engineer_handoff=not args.no_handoff,
        briefed_by=args.briefed_by,
        status_file=status_path,
        say=lambda msg: print(msg, file=sys.stderr),
    )
    print(json.dumps(outcome, indent=2, ensure_ascii=False))
    return 0 if outcome.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
