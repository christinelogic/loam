#!/usr/bin/env python3
"""Carry an accepted outside pull request into Loam without executing PR code on the host.

Invariants:
- Zero contributed code executes on this box before merge (no test seal, no local
  rebase, no checkout of the PR branch, no working-tree touch before post-merge
  verification passes).
- Tests run on GitHub's runners (`.github/workflows/checks.yml`). Accept requires
  all checks green on the exact pinned head SHA.
- Simple refusals: any PR touching `.github/`, `.gitattributes`, a symlink
  (`120000`), a submodule (`160000`), targeting a branch other than `main`,
  missing green checks or DCO+CLA, or binary/oversized is refused outright.
- One squash commit on GitHub pinned to `expected_head_sha`, carrying verbatim
  verified `Signed-off-by:` and `Contributor-agreement:` trailers under the PR
  opener's name.
- Write-ahead hold: `.git/loam-sync-hold.json` is written and fsynced BEFORE
  calling GitHub merge and cleared ONLY after post-merge verification and the
  local `--ff-only` fast-forward both succeed. Any timeout, dropped connection,
  crash, or mismatch keeps the hold standing and alerts via `loam_attention.tell`.
- Remaining local git calls are inert object-database plumbing (plus the final
  `--ff-only` fast-forward after full verification) with hooks, fsmonitor,
  sshCommand, external diff, textconv, attributes, filters, and global/system
  config explicitly disabled.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import time
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import loam_engineer as eng
import loam_lock
import loam_pr_terms as pr_terms
import loam_worktree as wt

MAIN = wt.MAIN
DEFAULT_CONFIG_PATH = Path("/etc/loam/loam.toml")
DEFAULT_REQUIRED_CHECKS: tuple[str, ...] = (
    "Commit sign-off & CLA",
    "App tests (npm test)",
    "Runtime tests (tests/run-all)",
)
ALLOWED_FILE_MODES = frozenset({"100644", "100755"})
EMPTY_BLOB_SHA = "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
MAX_PR_FILES = 300
MAX_PR_PATCH_BYTES = 400 * 1024
GITHUB_TIMEOUT_S = 60
INERT_GIT_TIMEOUT_S = 60
MERGEABLE_POLL_ATTEMPTS = 4
MERGEABLE_POLL_SLEEP_S = 1.0

_HIDDEN_UNICODE_RE = re.compile(
    r"[\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\U000e0000-\U000e007f]"
)
_STRIP_GIT_ENV = (
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT",
    "GIT_CONFIG", "GIT_SSH", "GIT_SSH_COMMAND", "GIT_EXTERNAL_DIFF",
    "GIT_ATTR_SOURCE", "GIT_TEMPLATE_DIR", "GIT_EXEC_PATH",
)
_INERT_GIT_CONFIG_ARGS = (
    "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
    "-c", "core.sshCommand=/bin/false", "-c", "core.autocrlf=false",
    "-c", "core.attributesFile=/dev/null", "-c", "core.quotePath=false",
    "-c", "diff.external=", "-c", "diff.mnemonicPrefix=false",
    "-c", "protocol.ext.allow=never",
    "-c", "filter.lfs.smudge=", "-c", "filter.lfs.clean=", "-c", "filter.lfs.process=",
)


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def accept_enabled(*, config_path: Path | None = None) -> bool:
    """True iff `[feedback] accept_enabled = true` in `/etc/loam/loam.toml`.
    Ignores `LOAM_CONFIG` and all env vars (`config_path` is for tests only)."""
    cfg_path = config_path if config_path is not None else DEFAULT_CONFIG_PATH
    try:
        data = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return False
    fb = data.get("feedback")
    return isinstance(fb, dict) and fb.get("accept_enabled") is True


def is_github_path(path: str) -> bool:
    norm = str(path or "").replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    low = norm.lstrip("/").lower()
    return low == ".github" or low.startswith(".github/") or "/.github/" in low or low.endswith("/.github")


def is_gitattributes_path(path: str) -> bool:
    norm = str(path or "").replace("\\", "/").rstrip("/")
    return bool(norm) and norm.rsplit("/", 1)[-1].lower() == ".gitattributes"


def detect_hidden_unicode(text: str) -> list[str]:
    if not text:
        return []
    return sorted({f"U+{ord(ch):04X}" for ch in _HIDDEN_UNICODE_RE.findall(text)})


def _extract_patch_ops(patch: str) -> list[str]:
    ops: list[str] = []
    in_hunk = False
    for line in str(patch or "").splitlines():
        if line.startswith("@@ "):
            in_hunk = True
        elif line.startswith(("diff --git ", "--- ", "+++ ")):
            in_hunk = False
        elif in_hunk and line.startswith(("+", "-", "\\")):
            ops.append(line)
    return ops


def check_pr_files_and_modes(
    files: list[dict[str, Any]],
    head_tree: dict[str, dict[str, str]],
    base_tree: dict[str, dict[str, str]],
    *,
    max_files: int = MAX_PR_FILES,
    max_patch_bytes: int = MAX_PR_PATCH_BYTES,
) -> tuple[bool, str, str, dict[str, Any]]:
    """Validate touched files/modes and return canonical expected diff manifest."""
    if not files:
        return False, "empty_pr", "Pull request changes no files.", {}
    if len(files) > max_files:
        return False, "too_large", f"Pull request touches {len(files)} files (limit {max_files}).", {}

    total_patch_bytes = 0
    manifest_files: list[dict[str, Any]] = []
    added_or_mod: dict[str, dict[str, Any]] = {}
    deleted: set[str] = set()

    for f in files:
        fn = str(f.get("filename") or "")
        prev = str(f.get("previous_filename") or "")
        status = str(f.get("status") or "modified").lower()
        patch = f.get("patch")
        changes = int(f.get("changes") or (int(f.get("additions") or 0) + int(f.get("deletions") or 0)))

        if not fn:
            return False, "invalid_file_list", "Pull request file entry missing filename.", {}
        for p in (fn, prev):
            if not p:
                continue
            if any(ch in p for ch in ("\x00", "\r", "\n", "\t")):
                return False, "unsupported_filename", "Filename contains control characters.", {}
            if is_github_path(p):
                return False, "touches_github", f"Changes `{p}` under `.github/` — cannot be accepted here.", {}
            if is_gitattributes_path(p):
                return False, "touches_gitattributes", f"Changes `{p}` (`.gitattributes`) — cannot be accepted here.", {}
            for tmap in (head_tree, base_tree):
                mode = str((tmap.get(p) or {}).get("mode") or "")
                if mode == "120000":
                    return False, "touches_symlink", f"Adds or changes symlink `{p}` — cannot be accepted here.", {}
                if mode == "160000":
                    return False, "touches_submodule", f"Adds or changes submodule `{p}` — cannot be accepted here.", {}

        head_ent = head_tree.get(fn)
        base_ent = base_tree.get(prev or fn)
        head_mode, head_blob = str((head_ent or {}).get("mode") or ""), str((head_ent or {}).get("sha") or "")
        base_mode, base_blob = str((base_ent or {}).get("mode") or ""), str((base_ent or {}).get("sha") or "")

        if status != "removed":
            if not head_ent:
                return False, "tree_mismatch_preflight", f"File `{fn}` missing from head tree.", {}
            if head_mode not in ALLOWED_FILE_MODES:
                return False, "unsupported_file_mode", f"File `{fn}` has unsupported git mode `{head_mode}`.", {}

        if patch is None:
            ok_no_patch = (
                (status == "added" and changes == 0 and head_blob == EMPTY_BLOB_SHA)
                or (status == "removed" and changes == 0 and base_blob == EMPTY_BLOB_SHA)
                or (status in ("renamed", "modified") and changes == 0 and bool(head_blob) and head_blob == base_blob)
            )
            if not ok_no_patch:
                return False, "binary_or_incomplete", f"File `{fn}` is binary or truncated — cannot be accepted here.", {}
            patch_str = ""
        else:
            patch_str = str(patch)
            total_patch_bytes += len(patch_str.encode("utf-8", errors="replace"))
            if total_patch_bytes > max_patch_bytes:
                return False, "too_large", f"Diff exceeds {max_patch_bytes // 1024} KB — too large to accept here.", {}

        manifest_files.append({
            "filename": fn, "previous_filename": prev, "status": status,
            "head_mode": head_mode, "head_blob": head_blob,
            "base_mode": base_mode, "base_blob": base_blob,
            "patch_sha256": hashlib.sha256(patch_str.encode("utf-8")).hexdigest(),
        })
        if status == "removed":
            deleted.add(fn)
        else:
            if status == "renamed" and prev and prev != fn:
                deleted.add(prev)
            added_or_mod[fn] = {
                "status": status, "previous_filename": prev,
                "head_mode": head_mode, "head_blob": head_blob,
                "base_mode": base_mode, "base_blob": base_blob,
                "patch_ops": _extract_patch_ops(patch_str),
            }

    deleted -= set(added_or_mod.keys())
    manifest_files.sort(key=lambda r: (r["filename"], r["previous_filename"]))
    diff_sha256 = hashlib.sha256(
        json.dumps(manifest_files, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return True, "ok", "", {
        "diff_sha256": diff_sha256,
        "files": manifest_files,
        "added_or_mod": added_or_mod,
        "deleted": deleted,
        "all_paths": set(added_or_mod.keys()) | deleted,
        "total_patch_bytes": total_patch_bytes,
    }


# ---------------------------------------------------------------------------
# Inert local git plumbing (zero working-tree touch before full verification)
# ---------------------------------------------------------------------------

def _inert_git_env(*, allow_protocol: str = "") -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in _STRIP_GIT_ENV}
    env.update({
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "/bin/true",
        "GIT_ALLOW_PROTOCOL": allow_protocol,
        "LC_ALL": "C",
    })
    return env


def _inert_git(
    repo: Path, *args: str, check: bool = True, timeout: int = INERT_GIT_TIMEOUT_S
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *_INERT_GIT_CONFIG_ARGS, *args],
        capture_output=True, text=True, check=check, timeout=timeout,
        env=_inert_git_env(allow_protocol=""),
    )


def _inert_rev(repo: Path, ref: str) -> str | None:
    p = _inert_git(repo, "rev-parse", "--verify", "--quiet", ref, check=False)
    out = (p.stdout or "").strip().lower()
    return out if p.returncode == 0 and SHA_RE.fullmatch(out) else None


def _fetch_origin_main(repo: Path, *, timeout: int = INERT_GIT_TIMEOUT_S) -> None:
    """Fetch ONLY `refs/heads/main` from `origin` (never any PR ref)."""
    argv = [
        "git", "-C", str(repo),
        "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
        "-c", "core.sshCommand=/usr/bin/ssh", "-c", "core.attributesFile=/dev/null",
        "-c", "core.quotePath=false", "-c", "protocol.ext.allow=never",
        "-c", "credential.https://github.com.helper=",
        "-c", "credential.https://github.com.helper=!/usr/bin/gh auth git-credential",
        "fetch", "--quiet", "--no-tags", "--no-recurse-submodules",
        "origin", f"+refs/heads/{MAIN}:refs/remotes/origin/{MAIN}",
    ]
    p = subprocess.run(
        argv, capture_output=True, text=True, check=False, timeout=timeout,
        env=_inert_git_env(allow_protocol="https:ssh:file"),
    )
    if p.returncode != 0:
        raise RuntimeError(f"git fetch origin/{MAIN} failed: {(p.stderr or p.stdout).strip()}")


# ---------------------------------------------------------------------------
# GitHub API helpers
# ---------------------------------------------------------------------------

def _gh_api(
    endpoint: str, *, method: str = "GET", payload: dict[str, Any] | None = None,
    timeout: int = GITHUB_TIMEOUT_S,
) -> tuple[int, Any, str]:
    argv = ["gh", "api", "--include", "-X", method, endpoint]
    data_in = None
    if payload is not None:
        argv += ["--input", "-"]
        data_in = json.dumps(payload).encode("utf-8")
    p = subprocess.run(argv, input=data_in, capture_output=True, timeout=timeout, check=False)
    raw = (p.stdout or b"").decode("utf-8", errors="replace")
    err = (p.stderr or b"").decode("utf-8", errors="replace").strip()
    status, body = 0, raw
    while body.startswith("HTTP/"):
        sep = "\r\n\r\n" if "\r\n\r\n" in body else "\n\n"
        if sep not in body:
            break
        head, body = body.split(sep, 1)
        parts = head.splitlines()[0].split() if head.splitlines() else []
        if len(parts) >= 2 and parts[1].isdigit():
            status = int(parts[1])
        if status != 100:
            break
    parsed: Any = None
    if body.strip():
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            parsed = None
    if p.returncode != 0 and status == 0:
        return 0, parsed, err or body.strip() or f"gh api exited {p.returncode}"
    return status, parsed, err


def _gh_api_paginated(
    endpoint: str, *, list_key: str | None = None, max_pages: int = 10,
    timeout: int = GITHUB_TIMEOUT_S,
) -> tuple[list[dict[str, Any]], bool]:
    items: list[dict[str, Any]] = []
    sep = "&" if "?" in endpoint else "?"
    for page in range(1, max_pages + 1):
        url = f"{endpoint}{sep}per_page=100&page={page}"
        st, data, err = _gh_api(url, timeout=timeout)
        if st < 200 or st >= 300 or data is None:
            raise RuntimeError(f"GitHub API {url} failed (HTTP {st}): {err or data}")
        batch = data.get(list_key) if (list_key and isinstance(data, dict)) else data
        if not isinstance(batch, list):
            raise RuntimeError(f"GitHub API {url} returned unexpected shape")
        items.extend(x for x in batch if isinstance(x, dict))
        if len(batch) < 100:
            return items, False
    return items, True


def _fetch_tree_map(repo_slug: str, sha: str) -> tuple[dict[str, dict[str, str]], bool]:
    st, data, err = _gh_api(f"repos/{repo_slug}/git/trees/{sha}?recursive=1")
    if st < 200 or st >= 300 or not isinstance(data, dict):
        raise RuntimeError(f"GitHub git/trees/{sha} failed (HTTP {st}): {err or data}")
    out = {
        str(e["path"]): {"mode": str(e.get("mode") or ""), "type": str(e.get("type") or ""), "sha": str(e.get("sha") or "")}
        for e in (data.get("tree") or []) if isinstance(e, dict) and e.get("path")
    }
    return out, bool(data.get("truncated"))


def verify_github_checks(
    check_runs: list[dict[str, Any]],
    workflow_runs: list[dict[str, Any]],
    *,
    required_checks: tuple[str, ...] = DEFAULT_REQUIRED_CHECKS,
) -> tuple[bool, str, str]:
    for wr in workflow_runs:
        if str(wr.get("status") or "").lower() == "action_required":
            return False, "checks_waiting_approval", "GitHub checks are waiting for workflow approval."
    latest: dict[str, dict[str, Any]] = {}
    for cr in check_runs:
        name = str(cr.get("name") or "").strip()
        if name and (name not in latest or int(cr.get("id") or 0) >= int(latest[name].get("id") or 0)):
            latest[name] = cr

    pending, failed = [], []
    for req in required_checks:
        cr = latest.get(req)
        if not cr:
            pending.append(f"{req} (missing)")
        elif str(cr.get("status") or "").lower() != "completed":
            pending.append(f"{req} ({cr.get('status') or 'pending'})")
        elif str(cr.get("conclusion") or "").lower() != "success":
            failed.append(f"{req} ({cr.get('conclusion') or 'failed'})")
    for name, cr in latest.items():
        if name in required_checks:
            continue
        st = str(cr.get("status") or "").lower()
        concl = str(cr.get("conclusion") or "").lower()
        if st != "completed":
            pending.append(f"{name} ({st or 'pending'})")
        elif concl in {"failure", "timed_out", "cancelled", "action_required", "startup_failure"}:
            failed.append(f"{name} ({concl})")
    if failed:
        return False, "checks_failed", "GitHub checks did not pass: " + ", ".join(failed)
    if pending:
        return False, "checks_pending", "GitHub checks have not finished yet: " + ", ".join(pending)
    return True, "ok", f"All {len(required_checks)} required GitHub checks passed."


def verify_pr_commits_and_compose_message(
    *,
    pr_number: int, pr_title: str, opener_login: str, pr_author_association: str,
    base_repo: str, head_repo: str, gh_commits: list[dict[str, Any]], cla_text: str | None,
) -> tuple[bool, str, str, str, str, list[str]]:
    if not gh_commits:
        return False, "no_commits", f"Pull request #{pr_number} has no commits.", "", "", []
    meta = pr_terms.parse_cla_metadata(cla_text or "")
    cla_version = meta.get("version") or pr_terms.CLA_VERSION
    cla_owner_login = meta.get("owner_login") or ""

    commit_dicts: list[dict[str, Any]] = []
    verified_logins: dict[str, str] = {}
    for c in gh_commits:
        sha = str(c.get("sha") or "")
        info = c.get("commit") if isinstance(c.get("commit"), dict) else {}
        author = info.get("author") if isinstance(info.get("author"), dict) else {}
        msg = str(info.get("message") or "")
        commit_dicts.append({
            "sha": sha,
            "author_name": str(author.get("name") or ""),
            "author_email": str(author.get("email") or ""),
            "subject": msg.splitlines()[0] if msg else "",
            "body": msg,
        })
        if isinstance(c.get("author"), dict) and c["author"].get("login"):
            verified_logins[sha] = str(c["author"]["login"])

    terms = pr_terms.check_commits(
        commit_dicts, base_repo=base_repo, head_repo=head_repo,
        pr_user=opener_login, pr_author_association=pr_author_association,
        expected_version=cla_version, owner_login=cla_owner_login,
        verified_logins=verified_logins,
    )
    if not terms.get("ok"):
        return False, "terms_failed", pr_terms.format_check_report(terms), "", "", []

    seen_t: set[str] = set()
    trailers: list[str] = []
    co_authors: list[str] = []
    seen_co: set[str] = set()
    for cd in commit_dicts:
        for line in pr_terms.trailer_lines(cd["body"]):
            if pr_terms.DCO_PARSE_RE.match(line) or pr_terms.cla_re(cla_version).match(line):
                norm = " ".join(line.strip().split()).lower()
                if norm not in seen_t:
                    seen_t.add(norm)
                    trailers.append(line.strip())
        a_name, a_email = cd["author_name"].strip(), cd["author_email"].strip()
        if a_name and a_email:
            gh_login = (verified_logins.get(cd["sha"]) or "").lower()
            is_opener = (gh_login == opener_login.lower()) or pr_terms.is_noreply_for(a_email, opener_login)
            if not is_opener and a_email.lower() not in seen_co:
                seen_co.add(a_email.lower())
                co_authors.append(f"Co-authored-by: {a_name} <{a_email}>")

    clean_title = re.sub(r"[\x00-\x1f\x7f]", "", " ".join(str(pr_title or f"PR #{pr_number}").split())).strip()[:110]
    suffix = f" (#{pr_number})"
    commit_title = clean_title if clean_title.endswith(suffix) else f"{clean_title}{suffix}"
    lines = [f"Pull request #{pr_number} by @{opener_login}."]
    if co_authors or trailers:
        lines.extend(["", *(co_authors + trailers)])
    return True, "ok", "", commit_title, "\n".join(lines) + "\n", trailers


def _load_deny_patterns(canonical: Path, deny_override: list[str] | None) -> tuple[re.Pattern | None, list[tuple[str, re.Pattern]], list[str]]:
    if deny_override is not None:
        pats = [re.escape(w) for w in deny_override if w]
        return (re.compile("|".join(pats), re.IGNORECASE) if pats else None), [], []
    return wt.deny_rules(canonical)


def _scan_text_against_deny(
    *, commit_title: str, commit_message: str, paths: list[str],
    added_lines: list[tuple[str, str]],
    deny_rule: tuple[re.Pattern | None, list[tuple[str, re.Pattern]], list[str]] | list[str],
) -> list[str]:
    if isinstance(deny_rule, list):
        pats = [re.escape(w) for w in deny_rule if w]
        big, allows, problems = (re.compile("|".join(pats), re.IGNORECASE) if pats else None), [], []
    else:
        big, allows, problems = deny_rule
    hits: list[str] = list(problems)
    if big is None:
        return hits
    full_msg = f"{commit_title}\n{commit_message}"
    m = big.search(full_msg)
    if m:
        hits.append(f"commit message contains denied text {m.group(0)!r}")
    for p in paths:
        mp = big.search(p)
        if mp:
            hits.append(f"path {p!r} contains denied text {mp.group(0)!r}")
    for p, ln in added_lines:
        ml = big.search(ln)
        if ml and not any(ap == p and rx.search(ln) for ap, rx in allows):
            hits.append(f"added line in {p!r} contains denied text {ml.group(0)!r}")
    return hits


# ---------------------------------------------------------------------------
# Write-ahead sync hold + real loam_attention notification
# ---------------------------------------------------------------------------

def write_sync_hold(canonical: Path, payload: dict[str, Any]) -> Path:
    hold = wt.sync_hold_path(canonical)
    hold.parent.mkdir(parents=True, exist_ok=True)
    tmp = hold.with_name(f".{hold.name}.{os.getpid()}.tmp")
    data = (json.dumps({**payload, "updated_at": now_iso()}, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, hold)
    try:
        dfd = os.open(hold.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass
    return hold


def clear_sync_hold_file(canonical: Path) -> bool:
    hold = wt.sync_hold_path(canonical)
    if hold.is_file():
        hold.unlink()
        return True
    return False


def read_sync_hold(canonical: Path) -> dict[str, Any] | None:
    hold = wt.sync_hold_path(canonical)
    if not hold.is_file():
        return None
    try:
        data = json.loads(hold.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"raw": str(data)}
    except (OSError, ValueError):
        return {"code": "unreadable_hold", "message": "hold file present but unreadable"}


def _notify_hold(
    *, canonical: Path, repo_slug: str, pr_number: int, code: str,
    message: str, merge_sha: str = "", notify_agent: str | None = None,
) -> str:
    hold = wt.sync_hold_path(canonical)
    fact = (
        f"Loam main sync hold active after PR #{pr_number} ({code}): {message} "
        f"Inspect with `bin/loam-accept-pr --inspect-hold` before clearing."
    )
    detail = "\n".join(x for x in (
        f"Repository: {repo_slug}", f"PR: #{pr_number}", f"Code: {code}",
        f"Merge SHA: {merge_sha}" if merge_sha else "", f"Hold file: {hold}", f"Detail: {message}",
    ) if x)
    try:
        import loam_attention  # noqa: PLC0415
        return loam_attention.tell(
            fact, by="loam-accept-pr", key=f"sync-hold:{pr_number}:{code}",
            evidence=str(hold), detail=detail, to=notify_agent,
        )
    except Exception as exc:  # noqa: BLE001
        return f"failed: {exc}"


# ---------------------------------------------------------------------------
# Post-merge inert verification of the single squash commit
# ---------------------------------------------------------------------------

def _parse_raw_diff_tree_z(raw_bytes: bytes) -> list[dict[str, str]]:
    tokens = raw_bytes.split(b"\x00")
    entries: list[dict[str, str]] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if not tok or not tok.startswith(b":"):
            i += 1
            continue
        meta = tok[1:].decode("utf-8", errors="replace").split()
        if len(meta) < 5 or i + 1 >= len(tokens):
            raise ValueError(f"Malformed diff-tree --raw -z record: {tok!r}")
        entries.append({
            "old_mode": meta[0], "new_mode": meta[1],
            "old_blob": meta[2], "new_blob": meta[3],
            "status": meta[4][:1],
            "path": tokens[i + 1].decode("utf-8", errors="surrogateescape"),
        })
        i += 2
    return entries


def _parse_unified_diff_by_path(diff_text: str) -> dict[str, list[str]]:
    by_path: dict[str, list[str]] = {}
    cur: str | None = None
    in_hunk = False
    for line in diff_text.splitlines():
        if line.startswith("diff --git a/"):
            rest = line[len("diff --git "):]
            cur = None
            idx = rest.find(" b/")
            while idx != -1:
                if rest[2:idx] == rest[idx + 3:]:
                    cur = rest[2:idx]
                    break
                idx = rest.find(" b/", idx + 1)
            in_hunk = False
            if cur is not None:
                by_path.setdefault(cur, [])
        elif line.startswith("@@ "):
            in_hunk = True
        elif in_hunk and cur is not None and line.startswith(("+", "-", "\\")):
            by_path[cur].append(line)
    return by_path


def verify_squashed_merge(
    *,
    repo: Path, expected_main: str, merge_sha: str,
    pr_opener_login: str, repo_owner_login: str,
    expected_trailers: list[str], expected_manifest: dict[str, Any],
    gh_commit_author_login: str, deny: list[str],
) -> tuple[bool, str, str]:
    rev_list = _inert_git(
        repo, "rev-list", "--parents", "-n", "5", f"{expected_main}..refs/remotes/origin/{MAIN}"
    )
    lines = [ln.strip() for ln in (rev_list.stdout or "").splitlines() if ln.strip()]
    if len(lines) != 1:
        return False, "commit_count_mismatch", f"Expected 1 new commit above {expected_main[:10]}, found {len(lines)}."
    parts = lines[0].split()
    actual_sha, parents = parts[0].lower(), [p.lower() for p in parts[1:]]
    if actual_sha != merge_sha.lower():
        return False, "sha_mismatch", f"origin/{MAIN} landed at {actual_sha[:10]}, expected {merge_sha[:10]}."
    if parents != [expected_main.lower()]:
        return False, "parent_mismatch", f"Parents {parents} != [{expected_main[:10]}]."

    show = _inert_git(repo, "show", "--no-patch", "--format=%H%x00%P%x00%an%x00%ae%x00%B", actual_sha)
    fields = (show.stdout or "").split("\x00", 4)
    if len(fields) != 5:
        return False, "commit_parse_failed", f"Could not parse commit {actual_sha[:10]}."
    _, _, author_name, author_email, commit_body = fields
    if not author_name.strip() or not author_email.strip():
        return False, "author_missing", f"Commit {actual_sha[:10]} missing author name or email."
    if gh_commit_author_login.strip().lower() != pr_opener_login.strip().lower():
        return False, "author_mismatch", f"Author `{gh_commit_author_login}` != PR opener `{pr_opener_login}`."
    if (
        repo_owner_login
        and pr_opener_login.strip().lower() != repo_owner_login.strip().lower()
        and pr_terms.is_noreply_for(author_email, repo_owner_login)
    ):
        return False, "author_rewritten_to_owner", f"Author email `{author_email}` rewritten to owner `{repo_owner_login}`."

    actual_trailers = {" ".join(t.strip().split()).lower() for t in pr_terms.trailer_lines(commit_body)}
    for exp_t in expected_trailers:
        if " ".join(exp_t.strip().split()).lower() not in actual_trailers:
            return False, "trailer_missing", f"Merged commit missing verified trailer `{exp_t}`."

    raw_proc = subprocess.run(
        ["git", "-C", str(repo), *_INERT_GIT_CONFIG_ARGS, "diff-tree", "-r", "--no-renames",
         "--no-ext-diff", "--no-textconv", "--raw", "-z", expected_main, actual_sha],
        capture_output=True, check=True, timeout=INERT_GIT_TIMEOUT_S, env=_inert_git_env(allow_protocol=""),
    )
    actual_by_path: dict[str, dict[str, str]] = {}
    for ent in _parse_raw_diff_tree_z(raw_proc.stdout):
        p = ent["path"]
        if is_github_path(p) or is_gitattributes_path(p):
            return False, "forbidden_path_merged", f"Merged commit touched forbidden path `{p}`."
        if any(m != "000000" and m not in ALLOWED_FILE_MODES for m in (ent["old_mode"], ent["new_mode"])):
            return False, "forbidden_mode_merged", f"Merged commit has forbidden mode on `{p}`."
        actual_by_path[p] = ent

    expected_paths = set(expected_manifest.get("all_paths") or set())
    actual_paths = set(actual_by_path.keys())
    if actual_paths != expected_paths:
        return (
            False, "diff_paths_mismatch",
            f"Merged paths diverged from served diff (extra={sorted(actual_paths - expected_paths)[:5]}, "
            f"missing={sorted(expected_paths - actual_paths)[:5]}).",
        )

    diff_proc = _inert_git(
        repo, "diff-tree", "-r", "--no-renames", "--no-ext-diff", "--no-textconv",
        "-p", "-U3", "--no-color", "--src-prefix=a/", "--dst-prefix=b/", expected_main, actual_sha,
    )
    actual_ops_by_path = _parse_unified_diff_by_path(diff_proc.stdout or "")

    for p in (expected_manifest.get("deleted") or set()):
        ent = actual_by_path[p]
        if ent["new_mode"] != "000000" or ent["status"] != "D":
            return False, "diff_content_mismatch", f"Expected `{p}` deleted, got `{ent['status']}`."

    for p, exp in (expected_manifest.get("added_or_mod") or {}).items():
        ent = actual_by_path[p]
        if ent["new_mode"] != exp["head_mode"]:
            return False, "diff_mode_mismatch", f"Mode mismatch on `{p}`: `{ent['new_mode']}` != `{exp['head_mode']}`."
        unchanged_on_main = (
            ent["old_blob"] == exp["base_blob"]
            or (exp["status"] == "added" and ent["old_mode"] == "000000")
            or (exp["status"] == "renamed" and ent["old_mode"] == "000000" and bool(exp["head_blob"]))
        )
        if unchanged_on_main:
            if ent["new_blob"].lower() != exp["head_blob"].lower():
                return False, "diff_blob_mismatch", f"Blob mismatch on `{p}`: `{ent['new_blob'][:12]}` != `{exp['head_blob'][:12]}`."
        elif actual_ops_by_path.get(p) != (exp.get("patch_ops") or []):
            return False, "diff_hunk_mismatch", f"3-way merged diff on `{p}` diverged from served patch."

    # Scan every added line directly from diff output + NUL-delimited paths + commit message.
    added_lines: list[tuple[str, str]] = []
    cur_p, in_hunk = "<diff>", False
    for raw_ln in (diff_proc.stdout or "").splitlines():
        if raw_ln.startswith("diff --git "):
            cur_p, in_hunk = raw_ln[11:], False
        elif raw_ln.startswith("@@ "):
            in_hunk = True
        elif in_hunk and raw_ln.startswith("+"):
            added_lines.append((cur_p, raw_ln[1:]))
    subj = commit_body.splitlines()[0] if commit_body else ""
    rest = "\n".join(commit_body.splitlines()[1:]) if commit_body else ""
    deny_hits = _scan_text_against_deny(
        commit_title=subj, commit_message=rest,
        paths=sorted(actual_paths), added_lines=added_lines, deny_rule=deny,
    )
    if deny_hits:
        return False, "push_deny", "; ".join(deny_hits[:5])
    return True, "ok", ""


# ---------------------------------------------------------------------------
# Main carry-over orchestrator
# ---------------------------------------------------------------------------

def _default_repo_slug(canonical: Path) -> str:
    url = _inert_git(canonical, "remote", "get-url", "origin", check=False).stdout.strip()
    m = re.search(r"github\.com[:/]([^/]+/[^/\s]+?)(?:\.git)?$", url)
    return m.group(1) if m else "loamhq/loam"


def _read_mergeable_pr(
    repo_slug: str, pr_number: int, *, gh_api_fn: Callable[..., tuple[int, Any, str]] = _gh_api
) -> dict[str, Any]:
    pr: dict[str, Any] = {}
    for attempt in range(MERGEABLE_POLL_ATTEMPTS):
        st, data, err = gh_api_fn(f"repos/{repo_slug}/pulls/{pr_number}")
        if st < 200 or st >= 300 or not isinstance(data, dict):
            raise RuntimeError(f"Could not read PR #{pr_number} (HTTP {st}): {err or data}")
        pr = data
        if pr.get("state") != "open" or pr.get("mergeable") is not None:
            return pr
        if attempt + 1 < MERGEABLE_POLL_ATTEMPTS:
            time.sleep(MERGEABLE_POLL_SLEEP_S)
    return pr


def carry_over_pr(
    pr_number: int,
    *,
    expected_head_sha: str,
    expected_base: str = MAIN,
    expected_diff_sha256: str = "",
    project_name: str = "Loam",
    repo_slug: str = "",
    thanks_message: str = "",
    notify_agent: str | None = None,
    config_path: Path | None = None,
    canonical_override: Path | None = None,
    live_lock_override: Path | None = None,
    required_checks: tuple[str, ...] = DEFAULT_REQUIRED_CHECKS,
    gh_api_fn: Callable[..., tuple[int, Any, str]] = _gh_api,
    gh_paginated_fn: Callable[..., tuple[list[dict[str, Any]], bool]] = _gh_api_paginated,
    fetch_tree_fn: Callable[[str, str], tuple[dict[str, dict[str, str]], bool]] | None = None,
    notify_hold_fn: Callable[..., str] | None = None,
    deny_override: list[str] | None = None,
) -> dict[str, Any]:
    def _fail(code: str, msg: str, *, state: str = "failed", **extra: Any) -> dict[str, Any]:
        return {"ok": False, "state": state, "code": code, "message": msg, **extra}

    if not accept_enabled(config_path=config_path):
        return _fail(
            "accept_disabled",
            "Accepting outside contributions is not switched on yet "
            "(set `feedback.accept_enabled = true` in `/etc/loam/loam.toml` to enable).",
        )
    expected_head_sha = str(expected_head_sha or "").strip().lower()
    if not SHA_RE.fullmatch(expected_head_sha):
        return _fail("invalid_head_sha", "A 40-character expected head SHA is required.")
    if str(expected_base or "").strip() != MAIN:
        return _fail("base_not_main", f"Only pull requests targeting `{MAIN}` can be accepted.")

    if canonical_override is not None:
        canonical = canonical_override
        live_lock_name = str(live_lock_override or f"pr-accept-test-{os.getpid()}")
    else:
        project = eng.resolve_project(project_name)
        if project is None:
            return _fail("project_unknown", f"Unknown project {project_name!r}.")
        if project.pull_request:
            return _fail("project_unsupported", f"Project {project_name!r} uses pull-request landings; direct carry-over refused.")
        canonical = project.root
        live_lock_name = str(live_lock_override or project.live_lock)

    repo_slug = repo_slug or _default_repo_slug(canonical)
    repo_owner_login = repo_slug.split("/", 1)[0] if "/" in repo_slug else ""

    existing_hold = read_sync_hold(canonical)
    if existing_hold is not None:
        return _fail("sync_hold_active", f"Canonical {MAIN} sync hold is active; inspect and clear before accepting.", hold=existing_hold)

    # 1. Pure GitHub API pre-flight (zero local git on contributor objects)
    try:
        pr = _read_mergeable_pr(repo_slug, pr_number, gh_api_fn=gh_api_fn)
    except Exception as exc:  # noqa: BLE001
        return _fail("pr_fetch_failed", str(exc))

    if pr.get("state") != "open":
        return _fail("not_open", f"Pull request #{pr_number} is no longer open ({pr.get('state')}).")
    if pr.get("draft"):
        return _fail("draft", f"Pull request #{pr_number} is still a draft.")
    if pr.get("merged"):
        return _fail("already_merged", f"Pull request #{pr_number} is already merged.")

    base_info = pr.get("base") if isinstance(pr.get("base"), dict) else {}
    head_info = pr.get("head") if isinstance(pr.get("head"), dict) else {}
    base_ref = str(base_info.get("ref") or "")
    base_sha = str(base_info.get("sha") or "").lower()
    base_repo = str(((base_info.get("repo") or {}).get("full_name")) or repo_slug)
    head_sha = str(head_info.get("sha") or "").lower()
    head_repo = str(((head_info.get("repo") or {}).get("full_name")) or "")

    if base_ref != MAIN or base_repo.lower() != repo_slug.lower():
        return _fail("base_not_main", f"PR #{pr_number} targets `{base_repo}:{base_ref}`, not `{repo_slug}:{MAIN}`.")
    if head_sha != expected_head_sha:
        return _fail("head_moved", f"PR #{pr_number} moved (expected {expected_head_sha[:10]}, now {head_sha[:10]}).")

    user_info = pr.get("user") if isinstance(pr.get("user"), dict) else {}
    opener_login, opener_type = str(user_info.get("login") or "").strip(), str(user_info.get("type") or "").strip()
    if not opener_login or opener_type != "User" or opener_login.lower().endswith("[bot]"):
        return _fail("unsupported_author", f"PR #{pr_number} opener `{opener_login or '?'}` cannot be attributed via squash merge.")

    if pr.get("mergeable") is False or str(pr.get("mergeable_state") or "").lower() == "dirty":
        return _fail("conflict", "Loam changed in the same place. Send this pull request back to its author to update.", state="needs_update")

    tree_reader = fetch_tree_fn or _fetch_tree_map
    try:
        files, files_trunc = gh_paginated_fn(f"repos/{repo_slug}/pulls/{pr_number}/files")
        if files_trunc:
            return _fail("too_large", f"PR #{pr_number} file list truncated — too large to accept here.")
        head_tree, h_trunc = tree_reader(repo_slug, head_sha)
        base_tree, b_trunc = tree_reader(repo_slug, base_sha)
        if h_trunc or b_trunc:
            return _fail("tree_truncated", "GitHub git tree response truncated — refusing fail-closed.")
        gh_commits, c_trunc = gh_paginated_fn(f"repos/{repo_slug}/pulls/{pr_number}/commits")
        if c_trunc:
            return _fail("too_large", f"PR #{pr_number} commit list truncated — too large to accept here.")
        check_runs, cr_trunc = gh_paginated_fn(f"repos/{repo_slug}/commits/{head_sha}/check-runs", list_key="check_runs")
        wf_runs, wf_trunc = gh_paginated_fn(f"repos/{repo_slug}/actions/runs?head_sha={head_sha}&event=pull_request", list_key="workflow_runs")
        if cr_trunc or wf_trunc:
            return _fail("checks_truncated", "GitHub checks response truncated — refusing fail-closed.")
    except Exception as exc:  # noqa: BLE001
        return _fail("github_inspect_failed", str(exc))

    ok_files, f_code, f_msg, expected_manifest = check_pr_files_and_modes(files, head_tree, base_tree)
    if not ok_files:
        return _fail(f_code, f_msg)
    if expected_diff_sha256 and expected_manifest["diff_sha256"] != expected_diff_sha256.strip().lower():
        return _fail("diff_manifest_mismatch", f"Live PR #{pr_number} diff does not match served review diff.")

    ok_checks, c_code, c_msg = verify_github_checks(check_runs, wf_runs, required_checks=required_checks)
    if not ok_checks:
        return _fail(c_code, c_msg)

    cla_show = _inert_git(canonical, "show", f"refs/heads/{MAIN}:CLA.md", check=False)
    ok_terms, t_code, t_msg, commit_title, commit_message, expected_trailers = verify_pr_commits_and_compose_message(
        pr_number=pr_number, pr_title=str(pr.get("title") or ""), opener_login=opener_login,
        pr_author_association=str(pr.get("author_association") or ""),
        base_repo=base_repo, head_repo=head_repo, gh_commits=gh_commits,
        cla_text=cla_show.stdout if cla_show.returncode == 0 else None,
    )
    if not ok_terms:
        return _fail(t_code, t_msg)

    deny_rule = _load_deny_patterns(canonical, deny_override)
    pre_paths = [p for f in files for p in (str(f.get("filename") or ""), str(f.get("previous_filename") or "")) if p]
    pre_added = [(str(f.get("filename") or ""), ln[1:]) for f in files for ln in _extract_patch_ops(str(f.get("patch") or "")) if ln.startswith("+")]
    pre_deny = _scan_text_against_deny(commit_title=commit_title, commit_message=commit_message, paths=pre_paths, added_lines=pre_added, deny_rule=deny_rule)
    if pre_deny:
        return _fail("push_deny", "; ".join(pre_deny[:5]))

    # 2. Under live_lock: align main, re-read PR, re-check off-switch, write-ahead hold, merge
    notify_fn = notify_hold_fn or _notify_hold
    with loam_lock.live(live_lock_name, f"accept-pr:{pr_number}"):
        if read_sync_hold(canonical) is not None:
            return _fail("sync_hold_active", "Canonical sync hold became active while waiting for lock.")
        try:
            _fetch_origin_main(canonical)
        except Exception as exc:  # noqa: BLE001
            return _fail("fetch_main_failed", str(exc))

        local_main = _inert_rev(canonical, f"refs/heads/{MAIN}")
        origin_main = _inert_rev(canonical, f"refs/remotes/origin/{MAIN}")
        if not local_main or not origin_main:
            return _fail("main_ref_missing", f"Could not resolve local or origin {MAIN}.")
        if local_main != origin_main:
            anc = _inert_git(canonical, "merge-base", "--is-ancestor", local_main, origin_main, check=False)
            if anc.returncode != 0:
                return _fail("local_main_ahead", f"Local {MAIN} ({local_main[:10]}) has unpushed commits not on origin/{MAIN}.")
            ff_pre = _inert_git(canonical, "merge", "--ff-only", f"refs/remotes/origin/{MAIN}", check=False)
            if ff_pre.returncode != 0 or _inert_rev(canonical, f"refs/heads/{MAIN}") != origin_main:
                return _fail("local_main_sync_failed", f"Could not align local {MAIN} with origin/{MAIN}.")
        expected_main = origin_main

        try:
            lst, lpr, lerr = gh_api_fn(f"repos/{repo_slug}/pulls/{pr_number}")
            if lst < 200 or lst >= 300 or not isinstance(lpr, dict):
                return _fail("pr_recheck_failed", f"Pre-merge PR recheck failed (HTTP {lst}): {lerr}")
        except Exception as exc:  # noqa: BLE001
            return _fail("pr_recheck_failed", str(exc))

        if lpr.get("state") != "open" or lpr.get("draft") or lpr.get("merged"):
            return _fail("pr_changed_before_merge", f"PR #{pr_number} is no longer open/ready.")
        lb = lpr.get("base") if isinstance(lpr.get("base"), dict) else {}
        lh = lpr.get("head") if isinstance(lpr.get("head"), dict) else {}
        if str(lb.get("ref") or "") != MAIN or str(((lb.get("repo") or {}).get("full_name")) or repo_slug).lower() != repo_slug.lower():
            return _fail("base_moved", f"PR #{pr_number} base moved to `{lb.get('ref')}` before merge.")
        if str(lh.get("sha") or "").lower() != expected_head_sha:
            return _fail("head_moved", f"PR #{pr_number} head moved before merge.")
        if lpr.get("mergeable") is False or str(lpr.get("mergeable_state") or "").lower() == "dirty":
            return _fail("conflict", "Loam changed in the same place. Send this pull request back to its author to update.", state="needs_update")

        # Final off-switch check IMMEDIATELY before writing hold & calling GitHub merge.
        if not accept_enabled(config_path=config_path):
            return _fail("accept_disabled", "Accepting outside contributions was switched off before merge; nothing merged.")

        hold_base: dict[str, Any] = {
            "state": "merge_in_flight", "code": "merge_in_flight",
            "repo": repo_slug, "pr_number": pr_number,
            "expected_head_sha": expected_head_sha, "expected_main_sha": expected_main,
            "expected_opener": opener_login, "created_at": now_iso(),
            "message": f"PR #{pr_number} squash merge in flight; inspect origin/{MAIN} vs local {MAIN} before clearing.",
        }
        try:
            write_sync_hold(canonical, hold_base)
        except OSError as exc:
            return _fail("hold_write_failed", f"Could not write pre-merge sync hold ({exc}); merge was NOT called.")

        def _hold_and_fail(hold_state: str, code: str, msg: str, *, merge_sha: str = "", merged: bool = False) -> dict[str, Any]:
            rec = {**hold_base, "state": hold_state, "code": code, "message": msg}
            if merge_sha:
                rec["merge_sha"] = merge_sha
            try:
                write_sync_hold(canonical, rec)
            except OSError:
                pass
            told = notify_fn(
                canonical=canonical, repo_slug=repo_slug, pr_number=pr_number,
                code=code, message=msg, merge_sha=merge_sha, notify_agent=notify_agent,
            )
            return _fail(code, msg, state="merged_sync_failed", sha=merge_sha or None,
                         merged_on_github=merged, hold_written=True, told=told)

        try:
            m_st, m_data, m_err = gh_api_fn(
                f"repos/{repo_slug}/pulls/{pr_number}/merge",
                method="PUT",
                payload={"sha": expected_head_sha, "merge_method": "squash",
                         "commit_title": commit_title, "commit_message": commit_message},
            )
        except BaseException as exc:
            return _hold_and_fail("merge_uncertain", "merge_call_uncertain",
                                  f"GitHub merge call for PR #{pr_number} did not return cleanly ({type(exc).__name__}: {exc}).")

        if m_st < 200 or m_st >= 300 or not isinstance(m_data, dict) or not m_data.get("merged"):
            gh_msg = (str(m_data.get("message") or "") if isinstance(m_data, dict) else "") or m_err or f"HTTP {m_st}"
            safe_to_clear = False
            if m_st in (405, 409, 422):
                try:
                    cst, cpr, _ = gh_api_fn(f"repos/{repo_slug}/pulls/{pr_number}")
                    rst, rref, _ = gh_api_fn(f"repos/{repo_slug}/git/ref/heads/{MAIN}")
                    rmain = str(((rref or {}).get("object") or {}).get("sha") or "").lower()
                    safe_to_clear = (200 <= cst < 300 and isinstance(cpr, dict) and cpr.get("merged") is False
                                     and 200 <= rst < 300 and rmain == expected_main)
                except Exception:  # noqa: BLE001
                    safe_to_clear = False
            if safe_to_clear:
                clear_sync_hold_file(canonical)
                low = gh_msg.lower()
                if m_st == 409 or "head branch was modified" in low or "sha" in low:
                    return _fail("head_moved", f"GitHub refused merge because PR #{pr_number} moved: {gh_msg}")
                if m_st == 405 or "not mergeable" in low or "conflict" in low:
                    return _fail("conflict", "Loam changed in the same place. Send this pull request back to its author to update.", state="needs_update")
                return _fail("merge_refused", f"GitHub refused merge for PR #{pr_number}: {gh_msg}")
            return _hold_and_fail("merge_uncertain", "merge_call_uncertain",
                                  f"GitHub merge for PR #{pr_number} returned HTTP {m_st} ({gh_msg}) and could not be proven unmerged.")

        merge_sha = str(m_data.get("sha") or "").strip().lower()
        if not SHA_RE.fullmatch(merge_sha):
            return _hold_and_fail("verification_failed", "invalid_merge_sha",
                                  f"GitHub reported PR #{pr_number} merged without valid SHA ({merge_sha!r}).", merged=True)

        # 3. Post-merge verification & fast-forward (any failure keeps hold standing)
        try:
            _fetch_origin_main(canonical)
            cst, gh_commit, cerr = gh_api_fn(f"repos/{repo_slug}/commits/{merge_sha}")
            if cst < 200 or cst >= 300 or not isinstance(gh_commit, dict):
                raise RuntimeError(f"Could not read merged commit {merge_sha[:10]} from GitHub (HTTP {cst}): {cerr}")
            gh_author_login = str(((gh_commit.get("author") or {}).get("login")) or "")
            ok_v, v_code, v_msg = verify_squashed_merge(
                repo=canonical, expected_main=expected_main, merge_sha=merge_sha,
                pr_opener_login=opener_login, repo_owner_login=repo_owner_login,
                expected_trailers=expected_trailers, expected_manifest=expected_manifest,
                gh_commit_author_login=gh_author_login, deny=deny_rule,
            )
            if not ok_v:
                return _hold_and_fail("verification_failed", v_code, v_msg, merge_sha=merge_sha, merged=True)

            ff = _inert_git(canonical, "merge", "--ff-only", f"refs/remotes/origin/{MAIN}", check=False)
            if ff.returncode != 0 or _inert_rev(canonical, f"refs/heads/{MAIN}") != merge_sha:
                return _hold_and_fail("ff_failed", "merged_sync_failed",
                                      f"Merged PR #{pr_number} verified at {merge_sha[:10]}, but fast-forward failed: {(ff.stderr or ff.stdout).strip()}",
                                      merge_sha=merge_sha, merged=True)
            clear_sync_hold_file(canonical)
        except BaseException as exc:
            return _hold_and_fail("verification_error", "post_merge_error",
                                  f"Post-merge verification for PR #{pr_number} ({merge_sha[:10]}) raised {type(exc).__name__}: {exc}",
                                  merge_sha=merge_sha, merged=True)

    # 4. Best-effort thank-you comment as maintainer on GitHub
    comment_id, comment_error = None, ""
    if str(thanks_message or "").strip():
        try:
            cst, cdata, cerr = gh_api_fn(
                f"repos/{repo_slug}/issues/{pr_number}/comments",
                method="POST", payload={"body": str(thanks_message).strip()},
            )
            if 200 <= cst < 300 and isinstance(cdata, dict):
                comment_id = cdata.get("id")
            else:
                comment_error = cerr or f"HTTP {cst}"
        except Exception as exc:  # noqa: BLE001
            comment_error = str(exc)

    return {
        "ok": True, "state": "landed", "sha": merge_sha, "head_sha": expected_head_sha,
        "expected_main": expected_main, "pr_number": pr_number, "opener": opener_login,
        "diff_sha256": expected_manifest["diff_sha256"], "merged_on_github": True,
        "verified": True, "comment_id": comment_id, "comment_error": comment_error,
        "message": f"Added PR #{pr_number} on {MAIN} at {merge_sha[:10]}.",
    }


def _resolve_canonical(project_name: str, canonical_override: Path | None) -> Path:
    if canonical_override is not None:
        return canonical_override
    project = eng.resolve_project(project_name)
    if project is None:
        raise ValueError(f"Unknown project {project_name!r}")
    return project.root


def inspect_sync_hold(
    *, project_name: str = "Loam", repo_slug: str = "",
    canonical_override: Path | None = None,
    gh_api_fn: Callable[..., tuple[int, Any, str]] = _gh_api,
) -> dict[str, Any]:
    canonical = _resolve_canonical(project_name, canonical_override)
    hold = read_sync_hold(canonical)
    local_main = _inert_rev(canonical, f"refs/heads/{MAIN}") or ""
    fetch_error = ""
    try:
        _fetch_origin_main(canonical)
    except Exception as exc:  # noqa: BLE001
        fetch_error = str(exc)
    origin_main = _inert_rev(canonical, f"refs/remotes/origin/{MAIN}") or ""
    pr_state: dict[str, Any] | None = None
    if hold and hold.get("pr_number"):
        slug = repo_slug or str(hold.get("repo") or "") or _default_repo_slug(canonical)
        try:
            st, data, err = gh_api_fn(f"repos/{slug}/pulls/{int(hold['pr_number'])}")
            if 200 <= st < 300 and isinstance(data, dict):
                pr_state = {
                    "number": data.get("number"), "state": data.get("state"),
                    "merged": data.get("merged"), "merge_commit_sha": data.get("merge_commit_sha"),
                    "head_sha": ((data.get("head") or {}).get("sha")),
                    "base_ref": ((data.get("base") or {}).get("ref")),
                }
            else:
                pr_state = {"error": err or f"HTTP {st}"}
        except Exception as exc:  # noqa: BLE001
            pr_state = {"error": str(exc)}
    return {
        "ok": True, "hold_active": hold is not None, "hold_path": str(wt.sync_hold_path(canonical)),
        "hold": hold, "local_main": local_main, "origin_main": origin_main,
        "fetch_error": fetch_error, "pr_state": pr_state,
    }


def clear_sync_hold(
    *, confirm_origin_main: str, reason: str = "",
    project_name: str = "Loam", canonical_override: Path | None = None,
) -> dict[str, Any]:
    canonical = _resolve_canonical(project_name, canonical_override)
    hold = read_sync_hold(canonical)
    if hold is None:
        return {"ok": True, "cleared": False, "message": "No sync hold is active."}
    confirm = str(confirm_origin_main or "").strip().lower()
    if not SHA_RE.fullmatch(confirm):
        return {"ok": False, "code": "confirm_sha_required", "message": "Pass --confirm-origin-main <40-hex-sha>."}
    _fetch_origin_main(canonical)
    origin_main = _inert_rev(canonical, f"refs/remotes/origin/{MAIN}") or ""
    if origin_main != confirm:
        return {"ok": False, "code": "origin_main_mismatch",
                "message": f"origin/{MAIN} is {origin_main[:10]}, not {confirm[:10]}; re-inspect before clearing.",
                "origin_main": origin_main}
    clear_sync_hold_file(canonical)
    return {"ok": True, "cleared": True, "origin_main": origin_main,
            "reason": reason.strip(), "previous_hold": hold,
            "message": f"Cleared sync hold at origin/{MAIN} {origin_main[:10]}."}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="loam-accept-pr")
    ap.add_argument("--pr", type=int, default=0)
    ap.add_argument("--head-sha", default="")
    ap.add_argument("--base", default=MAIN)
    ap.add_argument("--diff-sha256", default="")
    ap.add_argument("--project", default="Loam")
    ap.add_argument("--repo", default="")
    ap.add_argument("--thanks", default="")
    ap.add_argument("--notify-agent", default="")
    ap.add_argument("--inspect-hold", action="store_true")
    ap.add_argument("--clear-hold", action="store_true")
    ap.add_argument("--confirm-origin-main", default="")
    ap.add_argument("--reason", default="")
    args = ap.parse_args(argv)

    if args.inspect_hold:
        res = inspect_sync_hold(project_name=args.project, repo_slug=args.repo)
    elif args.clear_hold:
        res = clear_sync_hold(confirm_origin_main=args.confirm_origin_main, reason=args.reason, project_name=args.project)
    elif args.pr <= 0:
        res = {"ok": False, "state": "failed", "code": "missing_pr", "message": "Pass --pr <n> --head-sha <40-hex>."}
    else:
        res = carry_over_pr(
            args.pr, expected_head_sha=args.head_sha, expected_base=args.base,
            expected_diff_sha256=args.diff_sha256, project_name=args.project,
            repo_slug=args.repo, thanks_message=args.thanks,
            notify_agent=args.notify_agent.strip() or None,
        )
    print(json.dumps(res, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
