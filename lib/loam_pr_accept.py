#!/usr/bin/env python3
"""Carry an accepted outside PR into Loam via GitHub squash merge — zero on-box PR execution.

Invariants:
- No contributed code executes on this box before merge; all local git calls are inert.
- Checks are pinned to GitHub Actions `.github/workflows/checks.yml` (`pull_request` on `head_sha`).
- Pre-merge refusals: non-`main` base, `.github/`, `.gitattributes`, symlinks (`120000`),
  submodules (`160000`), locally ignored/excluded/untracked paths, binary/oversized/truncated
  diffs, moved head/title, hidden Unicode in title, non-opener commit author, missing DCO+CLA.
- Write-ahead `.git/loam-sync-hold.json` (`merge_in_flight` + `pid`) written before `PUT /merge`,
  cleared only after exact post-merge verification and `--ff-only --no-overwrite-ignore` succeed,
  or when a failed merge call is proven unmerged (`merged == False` and `origin/main == expected_main`).
"""

from __future__ import annotations

import argparse
from collections import Counter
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

import loam_config as lc
import loam_engineer as eng
import loam_lock
import loam_pr_terms as pr_terms
import loam_worktree as wt

MAIN = wt.MAIN
DEFAULT_CONFIG_PATH = Path("/etc/loam/loam.toml")
REQUIRED_WORKFLOW_PATH = ".github/workflows/checks.yml"
DEFAULT_REQUIRED_CHECKS: tuple[str, ...] = (
    "Commit sign-off & CLA", "App tests (npm test)", "Runtime tests (tests/run-all)",
)
ALLOWED_FILE_MODES = frozenset({"100644", "100755"})
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
NOREPLY_LOGIN_RE = re.compile(r"^(?:\d+\+)?([a-z0-9-]+)@users\.noreply\.github\.com$", re.IGNORECASE)
MAX_PR_FILES, MAX_PR_PATCH_BYTES = 300, 400 * 1024
GITHUB_TIMEOUT_S, INERT_GIT_TIMEOUT_S = 60, 60
MERGEABLE_POLL_ATTEMPTS, MERGEABLE_POLL_SLEEP_S = 4, 1.0

_HIDDEN_UNICODE_RE = re.compile(r"[\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\U000e0000-\U000e007f]")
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
    "-c", "diff.mnemonicPrefix=false", "-c", "protocol.ext.allow=never",
    "-c", "filter.lfs.smudge=", "-c", "filter.lfs.clean=", "-c", "filter.lfs.process=",
)
PER_INSTALL_HARNESS_PATHS: tuple[str, ...] = (
    *lc.ENGINEER_HARNESS, *lc.REVIEWER_HARNESS,
    "app/CLAUDE.md", "app/role.md", "app/project.md", "app/.claude",
)


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def accept_enabled(*, config_path: Path | None = None) -> bool:
    """True iff `[feedback] accept_enabled = true` in `/etc/loam/loam.toml` (ignores env vars)."""
    try:
        fb = tomllib.loads((config_path or DEFAULT_CONFIG_PATH).read_text(encoding="utf-8")).get("feedback")
        return isinstance(fb, dict) and fb.get("accept_enabled") is True
    except (OSError, tomllib.TOMLDecodeError):
        return False


def _norm_path(path: str) -> str:
    norm = str(path or "").replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.lstrip("/")


def is_github_path(path: str) -> bool:
    low = _norm_path(path).lower()
    return low == ".github" or low.startswith(".github/") or "/.github/" in low or low.endswith("/.github")


def is_gitattributes_path(path: str) -> bool:
    norm = _norm_path(path).rstrip("/")
    return bool(norm) and norm.rsplit("/", 1)[-1].lower() == ".gitattributes"


def is_per_install_harness_path(path: str) -> bool:
    norm = _norm_path(path).rstrip("/")
    return bool(norm) and any(norm == p.rstrip("/") or norm.startswith(p.rstrip("/") + "/") for p in PER_INSTALL_HARNESS_PATHS)


def detect_hidden_unicode(text: str) -> list[str]:
    return sorted({f"U+{ord(ch):04X}" for ch in _HIDDEN_UNICODE_RE.findall(text)}) if text else []


def _extract_added_lines(patch: str) -> list[str]:
    added, in_hunk = [], False
    for line in str(patch or "").splitlines():
        if line.startswith("@@ "):
            in_hunk = True
        elif line.startswith(("diff --git ", "--- ", "+++ ")):
            in_hunk = False
        elif in_hunk and line.startswith("+"):
            added.append(line[1:])
    return added


def check_pr_files_and_modes(
    files: list[dict[str, Any]], head_tree: dict[str, dict[str, str]], base_tree: dict[str, dict[str, str]],
    *, max_files: int = MAX_PR_FILES, max_patch_bytes: int = MAX_PR_PATCH_BYTES,
) -> tuple[bool, str, str, dict[str, Any]]:
    """Validate touched files/modes and return canonical expected diff manifest."""
    if not files:
        return False, "empty_pr", "Pull request changes no files.", {}
    if len(files) > max_files:
        return False, "too_large", f"Pull request touches {len(files)} files (limit {max_files}).", {}
    total_patch_bytes, manifest_files, added_or_mod, deleted, created_paths = 0, [], {}, set(), []
    for f in files:
        fn, prev = str(f.get("filename") or ""), str(f.get("previous_filename") or "")
        status, patch = str(f.get("status") or "modified").lower(), f.get("patch")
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
            if is_per_install_harness_path(p):
                return False, "touches_local_ignored_path", f"Touches per-install path `{p}` — cannot be accepted here.", {}
            for tmap in (head_tree, base_tree):
                mode = str((tmap.get(p) or {}).get("mode") or "")
                if mode == "120000":
                    return False, "touches_symlink", f"Adds or changes symlink `{p}` — cannot be accepted here.", {}
                if mode == "160000":
                    return False, "touches_submodule", f"Adds or changes submodule `{p}` — cannot be accepted here.", {}
        if patch is None and changes > 0:
            return False, "binary_or_incomplete", f"File `{fn}` has no text patch (binary or truncated).", {}
        patch_str = str(patch or "")
        total_patch_bytes += len(patch_str.encode("utf-8", errors="replace"))
        if total_patch_bytes > max_patch_bytes:
            return False, "too_large", f"Pull request diff exceeds {max_patch_bytes // 1024} KiB cap.", {}
        head_ent = head_tree.get(fn)
        head_mode, head_blob = str((head_ent or {}).get("mode") or ""), str((head_ent or {}).get("sha") or "")
        if status == "removed":
            if head_ent is not None:
                return False, "tree_mismatch", f"Removed file `{fn}` still exists in head tree.", {}
            deleted.add(fn)
        else:
            if not head_ent or head_mode not in ALLOWED_FILE_MODES or not SHA_RE.fullmatch(head_blob):
                return False, "unsupported_file_mode", f"File `{fn}` has unsupported mode `{head_mode or 'missing'}`.", {}
            if status == "added" or (status == "renamed" and prev and prev != fn):
                created_paths.append(fn)
            if status == "renamed" and prev and prev != fn:
                deleted.add(prev)
            added_or_mod[fn] = {
                "status": status, "previous_filename": prev, "head_mode": head_mode,
                "head_blob": head_blob, "added_lines": _extract_added_lines(patch_str),
            }
        manifest_files.append({"filename": fn, "previous_filename": prev, "status": status,
                               "head_mode": head_mode, "head_blob": head_blob, "patch": patch_str})
    deleted -= set(added_or_mod)
    manifest_files.sort(key=lambda r: (r["filename"], r["previous_filename"]))
    diff_sha256 = hashlib.sha256(json.dumps(manifest_files, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    return True, "ok", "", {
        "diff_sha256": diff_sha256, "files": manifest_files, "added_or_mod": added_or_mod,
        "deleted": deleted, "created_paths": sorted(set(created_paths)),
        "all_paths": set(added_or_mod) | deleted, "total_patch_bytes": total_patch_bytes,
    }


def _inert_git_env(*, allow_protocol: str = "") -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in _STRIP_GIT_ENV}
    env.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
                "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "/bin/true",
                "GIT_ALLOW_PROTOCOL": allow_protocol, "LC_ALL": "C"})
    return env


def _inert_git(repo: Path, *args: str, check: bool = True, timeout: int = INERT_GIT_TIMEOUT_S,
               input_bytes: bytes | None = None, text: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *_INERT_GIT_CONFIG_ARGS, *args],
        input=input_bytes, capture_output=True, text=text, check=check,
        timeout=timeout, env=_inert_git_env(allow_protocol=""),
    )


def _inert_rev(repo: Path, ref: str) -> str | None:
    p = _inert_git(repo, "rev-parse", "--verify", "--quiet", ref, check=False)
    out = (p.stdout or "").strip().lower()
    return out if p.returncode == 0 and SHA_RE.fullmatch(out) else None


def _fetch_origin_main(repo: Path, *, timeout: int = INERT_GIT_TIMEOUT_S) -> None:
    """Fetch ONLY `refs/heads/main` from `origin` (never any PR ref)."""
    argv = [
        "git", "-C", str(repo), "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
        "-c", "core.sshCommand=/usr/bin/ssh", "-c", "core.attributesFile=/dev/null",
        "-c", "core.quotePath=false", "-c", "protocol.ext.allow=never",
        "-c", "credential.https://github.com.helper=",
        "-c", "credential.https://github.com.helper=!/usr/bin/gh auth git-credential",
        "fetch", "--quiet", "--no-tags", "--no-recurse-submodules",
        "origin", f"+refs/heads/{MAIN}:refs/remotes/origin/{MAIN}",
    ]
    p = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=timeout,
                       env=_inert_git_env(allow_protocol="https:ssh:file"))
    if p.returncode != 0:
        raise RuntimeError(f"git fetch origin/{MAIN} failed: {(p.stderr or p.stdout).strip()}")


def check_local_ignored_paths(canonical: Path, paths: list[str]) -> list[str]:
    """Return any path ignored/excluded in canonical or colliding with an untracked file (F2)."""
    clean = [_norm_path(p) for p in paths if _norm_path(p)]
    if not clean:
        return []
    hits, seen = [], set()
    for p in clean:
        if is_per_install_harness_path(p) and p not in seen:
            hits.append(f"`{p}` (per-install harness path)"); seen.add(p)
    stdin_z = b"\x00".join(p.encode("utf-8", errors="surrogateescape") for p in clean) + b"\x00"
    ci = _inert_git(canonical, "check-ignore", "--no-index", "-z", "--stdin", check=False, input_bytes=stdin_z, text=False)
    if ci.returncode == 0 and ci.stdout:
        for raw in ci.stdout.split(b"\x00"):
            mp = _norm_path(raw.decode("utf-8", errors="surrogateescape")) if raw else ""
            if mp and mp not in seen:
                hits.append(f"`{mp}` (ignored/excluded in canonical)"); seen.add(mp)
    for p in clean:
        if p in seen:
            continue
        cand = canonical / p
        if (cand.is_symlink() or cand.exists()) and _inert_git(canonical, "ls-files", "--error-unmatch", "--", p, check=False).returncode != 0:
            hits.append(f"`{p}` (untracked file exists in canonical)"); seen.add(p)
    return hits


def _main_touched_paths(canonical: Path, merge_base_sha: str, expected_main: str, *,
                        mb_tree: dict[str, dict[str, str]] | None = None,
                        main_tree: dict[str, dict[str, str]] | None = None) -> set[str]:
    if not merge_base_sha or merge_base_sha == expected_main:
        return set()
    if _inert_rev(canonical, f"{merge_base_sha}^{{commit}}") == merge_base_sha:
        dt = _inert_git(canonical, "diff-tree", "-r", "--no-commit-id", "--name-only", "-z",
                        merge_base_sha, expected_main, check=False, text=False)
        if dt.returncode == 0:
            return {_norm_path(r.decode("utf-8", errors="surrogateescape")) for r in (dt.stdout or b"").split(b"\x00") if r}
    if mb_tree is not None and main_tree is not None:
        return {k for k in (set(mb_tree) | set(main_tree)) if mb_tree.get(k) != main_tree.get(k)}
    return set()


def _gh_api(endpoint: str, *, method: str = "GET", payload: dict[str, Any] | None = None,
            timeout: int = GITHUB_TIMEOUT_S) -> tuple[int, Any, str]:
    argv = ["gh", "api", "--include", "-X", method, endpoint] + (["--input", "-"] if payload is not None else [])
    data_in = json.dumps(payload).encode("utf-8") if payload is not None else None
    p = subprocess.run(argv, input=data_in, capture_output=True, timeout=timeout, check=False)
    body = (p.stdout or b"").decode("utf-8", errors="replace")
    err = (p.stderr or b"").decode("utf-8", errors="replace").strip()
    status = 0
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
    return (0, parsed, err or body.strip() or f"gh api exited {p.returncode}") if (p.returncode != 0 and status == 0) else (status, parsed, err)


def _gh_api_paginated(endpoint: str, *, list_key: str | None = None, max_pages: int = 10,
                      timeout: int = GITHUB_TIMEOUT_S) -> tuple[list[dict[str, Any]], bool]:
    items, sep = [], "&" if "?" in endpoint else "?"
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


def _fetch_git_tree_map(repo_slug: str, sha: str, *, gh_api_fn=_gh_api) -> dict[str, dict[str, str]]:
    st, data, err = gh_api_fn(f"repos/{repo_slug}/git/trees/{sha}?recursive=1")
    if st < 200 or st >= 300 or not isinstance(data, dict):
        raise RuntimeError(f"GitHub tree {sha[:10]} failed (HTTP {st}): {err or data}")
    if data.get("truncated"):
        raise RuntimeError(f"GitHub tree {sha[:10]} truncated; refusing to guess file modes.")
    return {str(e["path"]): {"mode": str(e.get("mode") or ""), "type": str(e.get("type") or ""), "sha": str(e.get("sha") or "")}
            for e in (data.get("tree") or []) if isinstance(e, dict) and e.get("path")}


def select_checks_workflow_run(workflow_runs: list[dict[str, Any]], *, head_sha: str,
                               workflow_path: str = REQUIRED_WORKFLOW_PATH) -> dict[str, Any] | None:
    """Newest GitHub Actions `pull_request` run for `workflow_path` on exact `head_sha` (F15)."""
    want_sha, want_path = head_sha.strip().lower(), workflow_path.strip().lower()
    matches = [
        wr for wr in workflow_runs
        if isinstance(wr, dict)
        and str(wr.get("path") or "").strip().lower() == want_path
        and str(wr.get("event") or "").strip().lower() == "pull_request"
        and (not want_sha or not wr.get("head_sha") or str(wr["head_sha"]).strip().lower() == want_sha)
    ]
    matches.sort(key=lambda r: (int(r.get("run_attempt") or 1), int(r.get("id") or 0)))
    return matches[-1] if matches else None


def verify_github_checks(workflow_runs: list[dict[str, Any]], run_jobs: list[dict[str, Any]], *,
                         head_sha: str, required_checks: tuple[str, ...] = DEFAULT_REQUIRED_CHECKS,
                         workflow_path: str = REQUIRED_WORKFLOW_PATH) -> tuple[bool, str, str]:
    """Verify required jobs passed in this repo's `checks.yml` `pull_request` run (F15)."""
    run = select_checks_workflow_run(workflow_runs, head_sha=head_sha, workflow_path=workflow_path)
    if run is None:
        return False, "checks_pending", f"No GitHub Actions `{workflow_path}` pull_request run found for `{head_sha[:10]}`."
    r_st, r_concl = str(run.get("status") or "").lower(), str(run.get("conclusion") or "").lower()
    if r_st == "action_required" or (r_st == "completed" and r_concl == "action_required"):
        return False, "checks_waiting_approval", "GitHub checks are waiting for workflow approval."
    want_sha, latest = head_sha.strip().lower(), {}
    for job in run_jobs:
        if not isinstance(job, dict) or (job.get("head_sha") and str(job["head_sha"]).strip().lower() != want_sha):
            continue
        name = str(job.get("name") or "").strip()
        if name and (name not in latest or int(job.get("id") or 0) >= int(latest[name].get("id") or 0)):
            latest[name] = job
    pending, failed = [], []
    for req in required_checks:
        j = latest.get(req)
        if not j:
            pending.append(f"{req} (missing)")
        elif str(j.get("status") or "").lower() != "completed":
            pending.append(f"{req} ({j.get('status') or 'pending'})")
        elif str(j.get("conclusion") or "").lower() != "success":
            failed.append(f"{req} ({j.get('conclusion') or 'failed'})")
    for name, j in latest.items():
        if name not in required_checks:
            st, concl = str(j.get("status") or "").lower(), str(j.get("conclusion") or "").lower()
            if st != "completed":
                pending.append(f"{name} ({st or 'pending'})")
            elif concl in {"failure", "timed_out", "cancelled", "action_required", "startup_failure"}:
                failed.append(f"{name} ({concl})")
    if failed:
        return False, "checks_failed", "GitHub checks did not pass: " + ", ".join(failed)
    if pending:
        return False, "checks_pending", "GitHub checks have not finished yet: " + ", ".join(pending)
    if r_st != "completed" or r_concl != "success":
        return False, "checks_pending", f"GitHub Actions run `{workflow_path}` status is `{r_st}` ({r_concl or 'pending'})."
    return True, "ok", f"All {len(required_checks)} required GitHub Actions checks passed."


def _email_noreply_login(email: str) -> str:
    m = NOREPLY_LOGIN_RE.match((email or "").strip())
    return m.group(1).lower() if m else ""


def verify_pr_commits_and_compose_message(
    *, pr_number: int, pr_title: str, opener_login: str, pr_author_association: str,
    base_repo: str, head_repo: str, commits_api: list[dict[str, Any]], cla_version: str, cla_owner_login: str | None,
) -> tuple[bool, str, str, str, str, list[str]]:
    """Verify opener authorship (F5), DCO+CLA skipping merges (F7), and compose bound squash message."""
    if not commits_api:
        return False, "empty_pr", "Pull request has no commits.", "", "", []
    if (uni := detect_hidden_unicode(pr_title)):
        return False, "hidden_unicode_title", f"PR title contains hidden Unicode ({', '.join(uni)}).", "", "", []
    opener_low, commit_dicts, verified_logins, mismatched = opener_login.strip().lower(), [], {}, []
    for c in commits_api:
        sha, cmeta = str(c.get("sha") or ""), c.get("commit") or {}
        ameta = cmeta.get("author") or {}
        msg, aname, aemail = str(cmeta.get("message") or ""), str(ameta.get("name") or ""), str(ameta.get("email") or "")
        gh_login = str(((c.get("author") or {}).get("login")) or "").strip()
        if sha and gh_login:
            verified_logins[sha] = gh_login
        entry = {"sha": sha, "subject": msg.splitlines()[0] if msg else "", "author_name": aname,
                 "author_email": aemail, "body": msg, "parents": c.get("parents") or []}
        commit_dicts.append(entry)
        if not pr_terms.is_merge_commit(entry):
            nr_login = _email_noreply_login(aemail)
            if (gh_login and gh_login.lower() != opener_low) or (nr_login and nr_login != opener_low):
                mismatched.append(f"{sha[:10]} ({'@' + gh_login if gh_login else '<' + aemail + '>'})")
    if mismatched:
        return False, "author_mismatch", f"Commit author does not match PR opener @{opener_login}: {', '.join(mismatched)}.", "", "", []
    terms = pr_terms.check_commits(
        commit_dicts, base_repo=base_repo, head_repo=head_repo, pr_user=opener_login,
        pr_author_association=pr_author_association, expected_version=cla_version,
        owner_login=cla_owner_login, verified_logins=verified_logins,
    )
    if terms["total"] == 0:
        return False, "empty_pr", "Pull request has no non-merge commits.", "", "", []
    if not terms.get("ok"):
        return False, "terms_failed", pr_terms.format_check_report(terms), "", "", []
    seen_t, trailers = set(), []
    for ag in terms.get("agreed") or []:
        for key in ("matched_dco", "matched_cla"):
            line = str(ag.get(key) or "").strip()
            norm = " ".join(line.split()).lower()
            if line and norm not in seen_t:
                seen_t.add(norm); trailers.append(line)
    clean_title = re.sub(r"[\x00-\x1f\x7f]", "", " ".join(str(pr_title or f"PR #{pr_number}").split())).strip()[:110]
    suffix = f" (#{pr_number})"
    commit_title = clean_title if clean_title.endswith(suffix) else f"{clean_title}{suffix}"
    lines = [f"Pull request #{pr_number} by @{opener_login}."] + (["", *trailers] if trailers else [])
    return True, "ok", "", commit_title, "\n".join(lines) + "\n", trailers


def _load_deny_patterns(canonical: Path, deny_override: list[str] | None):
    if deny_override is not None:
        pats = [re.escape(w) for w in deny_override if w]
        return (re.compile("|".join(pats), re.IGNORECASE) if pats else None), [], []
    return wt.deny_rules(canonical)


def _scan_text_against_deny(*, commit_title: str, commit_message: str, paths: list[str], added_lines: list[tuple[str, str]], deny_rule) -> list[str]:
    big, allows, problems = (
        (re.compile("|".join(re.escape(w) for w in deny_rule if w), re.IGNORECASE) if any(deny_rule) else None, [], [])
        if isinstance(deny_rule, list) else deny_rule
    )
    hits = list(problems)
    if big is None:
        return hits
    if (m := big.search(f"{commit_title}\n{commit_message}")):
        hits.append(f"commit message contains denied text {m.group(0)!r}")
    for p in paths:
        if (mp := big.search(p)):
            hits.append(f"path {p!r} contains denied text {mp.group(0)!r}")
    for p, ln in added_lines:
        if (ml := big.search(ln)) and not any(ap == p and rx.search(ln) for ap, rx in allows):
            hits.append(f"added line in {p!r} contains denied text {ml.group(0)!r}")
    return hits


def write_sync_hold(canonical: Path, payload: dict[str, Any]) -> Path:
    hold = wt.sync_hold_path(canonical)
    hold.parent.mkdir(parents=True, exist_ok=True)
    tmp = hold.with_name(f".{hold.name}.{os.getpid()}.tmp")
    data = (json.dumps({**payload, "updated_at": now_iso()}, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, data); os.fsync(fd)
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


def _notify_hold(*, canonical: Path, repo_slug: str, pr_number: int, code: str, expected_main: str = "",
                 merge_sha: str = "", notify_agent: str | None = None, key_suffix: str = "") -> str:
    """Alert via `loam_attention.tell` with ZERO contributor-authored text (F9)."""
    hold = wt.sync_hold_path(canonical)
    sc = re.sub(r"[^a-zA-Z0-9_.-]", "_", str(code or "unknown"))[:60]
    fact = f"Loam main sync hold active on {repo_slug or 'Loam'} for PR #{pr_number} ({sc}). Inspect with `bin/loam-accept-pr --inspect-hold` before clearing."
    detail = json.dumps({
        "repo": repo_slug, "pr_number": pr_number,
        "pr_url": f"https://github.com/{repo_slug}/pull/{pr_number}" if (repo_slug and pr_number) else "",
        "code": sc, "expected_main_sha": expected_main if SHA_RE.fullmatch(expected_main or "") else "",
        "merge_sha": merge_sha if SHA_RE.fullmatch(merge_sha or "") else "", "hold_file": str(hold),
    }, indent=2, sort_keys=True)
    key = f"sync-hold:{pr_number}:{sc}" + (f":{key_suffix}" if key_suffix else "")
    try:
        import loam_attention  # noqa: PLC0415
        return loam_attention.tell(fact, by="loam-accept-pr", key=key, evidence=str(hold), detail=detail, to=notify_agent)
    except Exception as exc:  # noqa: BLE001
        return f"failed: {exc}"


def _pid_alive(pid: Any) -> bool:
    try:
        p = int(pid)
        if p <= 0:
            return False
        os.kill(p, 0)
        return True
    except PermissionError:
        return True
    except (TypeError, ValueError, ProcessLookupError):
        return False


def check_orphaned_hold(*, project_name: str = "Loam", canonical_override: Path | None = None,
                        notify_agent: str | None = None, notify_hold_fn: Callable[..., str] | None = None) -> dict[str, Any]:
    """Notice a standing hold whose accept PID is dead (F6) and tell once with zero contributor text."""
    canonical = _resolve_canonical(project_name, canonical_override)
    hold = read_sync_hold(canonical)
    if hold is None:
        return {"ok": True, "hold_active": False, "orphaned": False}
    if hold.get("pid") is not None and _pid_alive(hold["pid"]):
        return {"ok": True, "hold_active": True, "orphaned": False, "pid": hold["pid"]}
    pr_num, code = int(hold.get("pr_number") or 0), str(hold.get("code") or hold.get("state") or "orphaned_hold")
    status = (notify_hold_fn or _notify_hold)(
        canonical=canonical, repo_slug=str(hold.get("repo") or ""), pr_number=pr_num, code=f"orphaned_{code}",
        expected_main=str(hold.get("expected_main_sha") or ""), merge_sha=str(hold.get("merge_sha") or ""),
        notify_agent=notify_agent or str(hold.get("notify_agent") or "") or None,
        key_suffix=str(hold.get("created_at") or "unknown"),
    )
    return {"ok": True, "hold_active": True, "orphaned": True, "pr_number": pr_num, "code": code, "tell": status}


def _parse_raw_diff_tree_z(raw_bytes: bytes) -> list[dict[str, str]]:
    tokens, entries, i = raw_bytes.split(b"\x00"), [], 0
    while i < len(tokens):
        tok = tokens[i]
        if not tok or not tok.startswith(b":"):
            i += 1; continue
        meta = tok[1:].decode("utf-8", errors="replace").split()
        if len(meta) < 5 or i + 1 >= len(tokens):
            raise ValueError(f"Malformed diff-tree --raw -z record: {tok!r}")
        entries.append({"old_mode": meta[0], "new_mode": meta[1], "old_blob": meta[2], "new_blob": meta[3],
                        "status": meta[4][:1], "path": tokens[i + 1].decode("utf-8", errors="surrogateescape")})
        i += 2
    return entries


def verify_squashed_merge(
    *, repo: Path, expected_main: str, merge_sha: str, expected_subject: str,
    pr_opener_login: str, repo_owner_login: str, expected_trailers: list[str],
    expected_manifest: dict[str, Any], main_touched_since_mb: set[str], gh_commit_author_login: str,
) -> tuple[bool, str, str]:
    """Verify ONLY exact post-merge facts on `origin/main` (F1, F4)."""
    shas = [ln.strip().lower() for ln in _inert_git(repo, "rev-list", "--max-count=5", f"{expected_main}..{merge_sha}").stdout.splitlines() if ln.strip()]
    if shas != [merge_sha]:
        return False, "commit_count_mismatch", f"Expected 1 new commit ({merge_sha[:10]}), found {len(shas)}."
    parts = _inert_git(repo, "show", "--no-patch", "--format=%H%x00%P%x00%an%x00%ae%x00%s%x00%B", merge_sha).stdout.split("\x00", 5)
    if len(parts) < 6:
        return False, "commit_read_failed", "Could not read merged commit metadata."
    got_sha, parents_str, aname, aemail, subject, body = (parts[0].strip().lower(), parts[1].strip(), parts[2].strip(), parts[3].strip(), parts[4].strip(), parts[5])
    if got_sha != merge_sha or [p.lower() for p in parents_str.split() if p] != [expected_main]:
        return False, "parent_mismatch", f"Merged commit parent is {parents_str!r}, expected {expected_main[:10]}."
    if subject != expected_subject:
        return False, "subject_mismatch", f"Merged subject {subject!r} != bound title {expected_subject!r}."
    opener_low = pr_opener_login.strip().lower()
    if opener_low:
        if gh_commit_author_login and gh_commit_author_login.lower() != opener_low:
            return False, "author_mismatch", f"Merged commit author @{gh_commit_author_login} != PR opener @{pr_opener_login}."
        if not gh_commit_author_login:
            if repo_owner_login and opener_low != repo_owner_login.lower() and pr_terms.is_noreply_for(aemail, repo_owner_login):
                return False, "author_mismatch", "Merged commit fell back to repo owner instead of PR opener."
            if "[bot]" in aemail.lower() or "[bot]" in aname.lower():
                return False, "author_mismatch", f"Merged commit author is a bot ({aname} <{aemail}>)."
    body_norm = {" ".join(ln.strip().split()).lower() for ln in body.splitlines() if ln.strip()}
    for t in expected_trailers:
        if " ".join(t.strip().split()).lower() not in body_norm:
            return False, "trailer_missing", f"Expected trailer missing from squashed commit: {t}"
    entries = _parse_raw_diff_tree_z(_inert_git(
        repo, "diff-tree", "-r", "--no-commit-id", "--no-renames", "--raw", "-z", expected_main, merge_sha, text=False,
    ).stdout)
    expected_am, expected_all = expected_manifest["added_or_mod"], expected_manifest["all_paths"]
    for ent in entries:
        p = ent["path"]
        if p not in expected_all:
            return False, "unexpected_path", f"Merged commit changed unreviewed path `{p}`."
        if ent["status"] == "D":
            continue
        exp = expected_am.get(p)
        if not exp:
            return False, "unexpected_write", f"Merged commit modified `{p}` which was expected deleted."
        if ent["new_mode"] != exp["head_mode"]:
            return False, "mode_mismatch", f"Mode mismatch on `{p}`: {ent['new_mode']} != {exp['head_mode']}."
        if p not in main_touched_since_mb:
            if ent["new_blob"] != exp["head_blob"]:
                return False, "diff_blob_mismatch", f"Blob mismatch on `{p}`: `{ent['new_blob'][:12]}` != `{exp['head_blob'][:12]}`."
        else:
            per_p = _inert_git(repo, "diff-tree", "-p", "--no-commit-id", "--no-renames", "--no-ext-diff", "--no-textconv", "-U0", expected_main, merge_sha, "--", p)
            if Counter(_extract_added_lines(per_p.stdout)) - Counter(exp.get("added_lines") or []):
                return False, "diff_3way_extra_lines", f"3-way merged file `{p}` introduced unreviewed added line(s)."
    return True, "ok", ""


def _resolve_canonical(project_name: str, canonical_override: Path | None) -> Path:
    return Path(canonical_override).resolve() if canonical_override is not None else Path(eng.resolve_project(project_name).root).resolve()


def _repo_slug(canonical: Path, explicit: str | None) -> str:
    if explicit and "/" in explicit:
        return explicit.strip()
    m = re.search(r"[:/]([^/:]+/[^/]+?)(?:\.git)?$", _inert_git(canonical, "remote", "get-url", "origin", check=False).stdout.strip())
    return m.group(1) if m else "loamhq/loam"


def _post_thanks(repo_slug: str, pr_number: int, message: str, *, gh_api_fn=_gh_api) -> tuple[int | None, str]:
    body = (message or "").strip()
    if not body:
        return None, ""
    st, data, err = gh_api_fn(f"repos/{repo_slug}/issues/{pr_number}/comments", method="POST", payload={"body": body})
    return (data.get("id"), "") if (200 <= st < 300 and isinstance(data, dict)) else (None, f"HTTP {st}: {err or data}")


def _validate_pr_snapshot(pr: dict[str, Any], *, pr_number: int, repo_slug: str, expected_head_sha: str,
                          expected_title: str | None, recheck: bool = False) -> tuple[bool, str, str, str]:
    if str(pr.get("state") or "").lower() != "open":
        return False, "not_open", f"PR #{pr_number} is no longer open ({pr.get('state')}).", "failed"
    if pr.get("draft"):
        return False, "draft", f"PR #{pr_number} is a draft.", "failed"
    base, head = pr.get("base") or {}, pr.get("head") or {}
    if str(base.get("ref") or "") != MAIN:
        return False, ("base_moved" if recheck else "base_not_main"), f"PR #{pr_number} targets `{base.get('ref')}`, not `{MAIN}`.", "failed"
    if str(((base.get("repo") or {}).get("full_name")) or repo_slug).lower() != repo_slug.lower():
        return False, "base_repo_mismatch", "PR base repository does not match target repository.", "failed"
    if str(head.get("sha") or "").strip().lower() != expected_head_sha:
        return False, "head_moved", f"PR #{pr_number} head moved (expected `{expected_head_sha[:10]}`).", "failed"
    live_title = str(pr.get("title") or "").strip()
    if expected_title is not None and live_title != expected_title:
        return False, "title_changed", f"PR #{pr_number} title changed since it was read — needs a fresh read.", "failed"
    if detect_hidden_unicode(live_title):
        return False, "hidden_unicode_title", f"PR #{pr_number} title contains hidden or bidirectional Unicode characters.", "failed"
    if pr.get("mergeable") is False or str(pr.get("mergeable_state") or "").lower() == "dirty":
        return False, "conflict", "Loam changed in the same place. Send this pull request back to its author to update.", "needs_update"
    return True, "ok", live_title, ""


def carry_over_pr(
    pr_number: int, *, expected_head_sha: str, expected_base: str = MAIN,
    expected_diff_sha256: str | None = None, expected_title: str | None = None,
    project_name: str = "Loam", repo_slug: str | None = None, thanks_message: str = "",
    notify_agent: str | None = None, required_checks: tuple[str, ...] = DEFAULT_REQUIRED_CHECKS,
    config_path: Path | None = None, canonical_override: Path | None = None, deny_override: list[str] | None = None,
    gh_api_fn: Callable[..., tuple[int, Any, str]] = _gh_api,
    gh_paginated_fn: Callable[..., tuple[list[dict[str, Any]], bool]] = _gh_api_paginated,
    notify_hold_fn: Callable[..., str] | None = None,
) -> dict[str, Any]:
    """Carry an accepted PR into Loam via GitHub squash merge with zero on-box PR execution."""
    def _fail(code: str, msg: str, *, state: str = "failed", **extra: Any) -> dict[str, Any]:
        return {"ok": False, "state": state, "code": code, "message": msg, **extra}

    if not accept_enabled(config_path=config_path):
        return _fail("accept_disabled", "Accepting outside contributions is not switched on yet (set `feedback.accept_enabled = true` in `/etc/loam/loam.toml` to enable).")
    expected_head_sha = (expected_head_sha or "").strip().lower()
    if not SHA_RE.fullmatch(expected_head_sha):
        return _fail("invalid_head_sha", "A valid 40-character --head-sha is required.")
    if expected_base != MAIN:
        return _fail("base_not_main", f"Only pull requests targeting `{MAIN}` can be accepted (got `{expected_base}`).")
    if expected_diff_sha256 is not None:
        expected_diff_sha256 = str(expected_diff_sha256).strip().lower()
        if not SHA256_RE.fullmatch(expected_diff_sha256):
            return _fail("invalid_diff_sha256", "Expected --diff-sha256 must be a valid 64-character SHA-256 hex digest (F12).")
    if expected_title is not None:
        expected_title = str(expected_title).strip()
        if not expected_title:
            return _fail("missing_expected_title", "Expected PR title must not be empty.")
        if detect_hidden_unicode(expected_title):
            return _fail("hidden_unicode_title", "Expected PR title contains hidden/bidirectional Unicode characters.")

    if canonical_override is None:
        project = eng.resolve_project(project_name)
        if project.pull_request:
            return _fail("project_unsupported", f"Project `{project_name}` lands via pull requests and is not supported here.")
        canonical, lock_name = Path(project.root).resolve(), project.live_lock
    else:
        canonical, lock_name = Path(canonical_override).resolve(), f"pr-accept-test-{Path(canonical_override).name}"
    repo_slug, notifier = _repo_slug(canonical, repo_slug), notify_hold_fn or _notify_hold
    if read_sync_hold(canonical) is not None:
        return _fail("sync_hold_active", "Canonical main sync hold is active; inspect with `bin/loam-accept-pr --inspect-hold` before accepting.")

    with loam_lock.live(lock_name, f"accept-pr:{pr_number}"):
        if read_sync_hold(canonical) is not None:
            return _fail("sync_hold_active", "Canonical main sync hold became active before merge.")
        try:
            _fetch_origin_main(canonical)
        except Exception as exc:  # noqa: BLE001
            return _fail("git_fetch_failed", f"Could not fetch origin/{MAIN}: {exc}")

        local_main, origin_main = _inert_rev(canonical, f"refs/heads/{MAIN}"), _inert_rev(canonical, f"refs/remotes/origin/{MAIN}")
        if not local_main or not origin_main:
            return _fail("main_missing", f"Could not resolve local or origin `{MAIN}`.")
        if local_main != origin_main:
            if _inert_git(canonical, "merge-base", "--is-ancestor", local_main, origin_main, check=False).returncode != 0:
                return _fail("main_diverged", f"Local {MAIN} ({local_main[:10]}) diverged from origin/{MAIN} ({origin_main[:10]}).")
            ff_pre = _inert_git(canonical, "merge", "--ff-only", "--no-overwrite-ignore", f"refs/remotes/origin/{MAIN}", check=False)
            if ff_pre.returncode != 0 or _inert_rev(canonical, f"refs/heads/{MAIN}") != origin_main:
                return _fail("pre_sync_failed", f"Could not fast-forward local {MAIN} to origin/{MAIN}: {(ff_pre.stderr or ff_pre.stdout).strip()}")
        expected_main = origin_main

        pr: dict[str, Any] = {}
        for attempt in range(MERGEABLE_POLL_ATTEMPTS):
            st, pr_data, err = gh_api_fn(f"repos/{repo_slug}/pulls/{pr_number}")
            if st < 200 or st >= 300 or not isinstance(pr_data, dict):
                return _fail("github_read_failed", f"Could not read PR #{pr_number} from GitHub (HTTP {st}): {err or pr_data}")
            pr = pr_data
            if pr.get("mergeable") is not None or attempt == MERGEABLE_POLL_ATTEMPTS - 1:
                break
            time.sleep(MERGEABLE_POLL_SLEEP_S)

        ok_s, s_code, s_msg_or_title, s_state = _validate_pr_snapshot(
            pr, pr_number=pr_number, repo_slug=repo_slug, expected_head_sha=expected_head_sha, expected_title=expected_title)
        if not ok_s:
            return _fail(s_code, s_msg_or_title, state=s_state or "failed")
        live_title = s_msg_or_title
        user = pr.get("user") or {}
        opener_login = str(user.get("login") or "").strip()
        if not opener_login or str(user.get("type") or "").lower() == "bot" or opener_login.endswith("[bot]"):
            return _fail("bot_opener", f"PR #{pr_number} opener `{opener_login or '?'}` is not a human GitHub account.")

        # SHA-addressed Compare API: true merge_base_commit + exact files (F1, F13).
        st_cmp, cmp_data, err_cmp = gh_api_fn(f"repos/{repo_slug}/compare/{expected_main}...{expected_head_sha}")
        if st_cmp < 200 or st_cmp >= 300 or not isinstance(cmp_data, dict):
            return _fail("github_read_failed", f"Could not compare `{expected_main[:10]}...{expected_head_sha[:10]}` (HTTP {st_cmp}): {err_cmp or cmp_data}")
        merge_base_sha = str(((cmp_data.get("merge_base_commit") or {}).get("sha")) or "").strip().lower()
        if not SHA_RE.fullmatch(merge_base_sha):
            return _fail("github_read_failed", "GitHub compare did not return a valid merge_base_commit SHA.")
        files = [f for f in (cmp_data.get("files") or []) if isinstance(f, dict)]
        reported_count = int(pr.get("changed_files") or len(files))
        if reported_count >= MAX_PR_FILES or len(files) >= MAX_PR_FILES or (pr.get("changed_files") is not None and len(files) != reported_count):
            return _fail("too_large", f"PR #{pr_number} file list ({len(files)}/{reported_count}) exceeds or disagrees with cap ({MAX_PR_FILES}).")

        try:
            commits_api, commits_trunc = gh_paginated_fn(f"repos/{repo_slug}/pulls/{pr_number}/commits")
            if commits_trunc:
                return _fail("too_large", f"PR #{pr_number} has too many commits to verify completely.")
            head_tree = _fetch_git_tree_map(repo_slug, expected_head_sha, gh_api_fn=gh_api_fn)
            mb_tree = _fetch_git_tree_map(repo_slug, merge_base_sha, gh_api_fn=gh_api_fn)
            wf_runs, wf_trunc = gh_paginated_fn(f"repos/{repo_slug}/actions/runs?head_sha={expected_head_sha}&event=pull_request", list_key="workflow_runs")
            if wf_trunc:
                return _fail("github_read_failed", "GitHub workflow runs response was truncated.")
            sel_run = select_checks_workflow_run(wf_runs, head_sha=expected_head_sha)
            run_jobs: list[dict[str, Any]] = []
            if sel_run and sel_run.get("id"):
                run_jobs, jobs_trunc = gh_paginated_fn(f"repos/{repo_slug}/actions/runs/{int(sel_run['id'])}/jobs", list_key="jobs")
                if jobs_trunc:
                    return _fail("github_read_failed", "GitHub workflow jobs response was truncated.")
        except Exception as exc:  # noqa: BLE001
            return _fail("github_read_failed", f"Could not inspect PR #{pr_number} metadata/checks on GitHub: {exc}")

        ok_f, f_code, f_msg, manifest = check_pr_files_and_modes(files, head_tree, mb_tree)
        if not ok_f:
            return _fail(f_code, f_msg)
        if expected_diff_sha256 and manifest["diff_sha256"] != expected_diff_sha256:
            return _fail("diff_mismatch", "Live PR diff digest does not match the diff served to the reader.")
        if (ignored_hits := check_local_ignored_paths(canonical, manifest["created_paths"])):
            return _fail("touches_local_ignored_path", f"PR #{pr_number} would overwrite locally ignored/untracked path(s): {'; '.join(ignored_hits[:5])}.")
        ok_chk, chk_code, chk_msg = verify_github_checks(wf_runs, run_jobs, head_sha=expected_head_sha, required_checks=required_checks)
        if not ok_chk:
            return _fail(chk_code, chk_msg)

        cla_show = _inert_git(canonical, "show", f"refs/heads/{MAIN}:CLA.md", check=False)
        cla_meta = pr_terms.parse_cla_metadata(cla_show.stdout if cla_show.returncode == 0 else "")
        cla_ver, cla_owner = cla_meta.get("version") or pr_terms.CLA_VERSION, cla_meta.get("owner_login")
        ok_t, t_code, t_msg, commit_title, commit_msg, expected_trailers = verify_pr_commits_and_compose_message(
            pr_number=pr_number, pr_title=live_title, opener_login=opener_login,
            pr_author_association=str(pr.get("author_association") or ""),
            base_repo=repo_slug, head_repo=str((((pr.get("head") or {}).get("repo")) or {}).get("full_name") or ""),
            commits_api=commits_api, cla_version=cla_ver, cla_owner_login=cla_owner,
        )
        if not ok_t:
            return _fail(t_code, t_msg)
        pre_added = [(p, ln) for p, meta in manifest["added_or_mod"].items() for ln in (meta.get("added_lines") or [])]
        if (deny_hits := _scan_text_against_deny(
            commit_title=commit_title, commit_message=commit_msg, paths=sorted(manifest["all_paths"]),
            added_lines=pre_added, deny_rule=_load_deny_patterns(canonical, deny_override),
        )):
            return _fail("push_deny", "Refused by push deny list: " + "; ".join(deny_hits[:5]))

        st_l, lpr, err_l = gh_api_fn(f"repos/{repo_slug}/pulls/{pr_number}")
        if st_l < 200 or st_l >= 300 or not isinstance(lpr, dict):
            return _fail("github_read_failed", f"Could not recheck PR #{pr_number} before merge (HTTP {st_l}): {err_l}")
        ok_l, l_code, l_msg, l_state = _validate_pr_snapshot(
            lpr, pr_number=pr_number, repo_slug=repo_slug, expected_head_sha=expected_head_sha, expected_title=live_title, recheck=True)
        if not ok_l:
            return _fail(l_code, l_msg, state=l_state or "failed")
        if not accept_enabled(config_path=config_path):
            return _fail("accept_disabled", "Accepting outside contributions was switched off before merge; nothing merged.")

        hold_base: dict[str, Any] = {
            "state": "merge_in_flight", "code": "merge_in_flight", "pid": os.getpid(),
            "notify_agent": notify_agent or "", "repo": repo_slug, "pr_number": pr_number,
            "expected_head_sha": expected_head_sha, "expected_main_sha": expected_main,
            "expected_opener": opener_login, "created_at": now_iso(),
            "message": f"PR #{pr_number} squash merge in flight; inspect origin/{MAIN} vs local {MAIN} before clearing.",
        }
        try:
            write_sync_hold(canonical, hold_base)
        except OSError as exc:
            return _fail("hold_write_failed", f"Could not write pre-merge sync hold ({exc}); merge was NOT called.")

        def _hold_and_fail(hold_state: str, code: str, msg: str, *, merge_sha: str = "", merged: bool = False) -> dict[str, Any]:
            try:
                write_sync_hold(canonical, {**hold_base, "state": hold_state, "code": code, "message": msg,
                                            **({"merge_sha": merge_sha} if merge_sha else {})})
            except OSError:
                pass
            tell_status = notifier(canonical=canonical, repo_slug=repo_slug, pr_number=pr_number, code=code,
                                   expected_main=expected_main, merge_sha=merge_sha, notify_agent=notify_agent)
            return _fail(code, msg, state="merged_sync_failed", hold_written=True, merged_on_github=merged, sha=merge_sha, tell_status=tell_status)

        def _confirm_unmerged() -> tuple[bool, dict[str, Any] | None]:
            try:
                st_c, pr_now, _ = gh_api_fn(f"repos/{repo_slug}/pulls/{pr_number}")
                if not (200 <= st_c < 300 and isinstance(pr_now, dict)) or pr_now.get("merged") is not False:
                    return False, pr_now if isinstance(pr_now, dict) else None
                _fetch_origin_main(canonical)
                return _inert_rev(canonical, f"refs/remotes/origin/{MAIN}") == expected_main, pr_now
            except Exception:  # noqa: BLE001
                return False, None

        try:
            st_m, m_data, m_err = gh_api_fn(
                f"repos/{repo_slug}/pulls/{pr_number}/merge", method="PUT",
                payload={"merge_method": "squash", "sha": expected_head_sha, "commit_title": commit_title, "commit_message": commit_msg},
            )
        except Exception as exc:  # noqa: BLE001
            unmerged, _ = _confirm_unmerged()
            if unmerged:
                clear_sync_hold_file(canonical)
                return _fail("merge_call_unmerged", f"GitHub merge call failed ({type(exc).__name__}), confirmed unmerged; nothing changed.", hold_written=False)
            return _hold_and_fail("merge_uncertain", "merge_call_uncertain", f"GitHub merge call did not complete cleanly ({type(exc).__name__}); hold kept standing.")

        if not (200 <= st_m < 300 and isinstance(m_data, dict) and m_data.get("merged")):
            unmerged, pr_now = _confirm_unmerged()
            if unmerged:
                clear_sync_hold_file(canonical)
                if st_m in (405, 409) or (isinstance(pr_now, dict) and (pr_now.get("mergeable") is False or str(pr_now.get("mergeable_state") or "").lower() == "dirty")):
                    return _fail("conflict", "Loam changed in the same place. Send this pull request back to its author to update.", state="needs_update", hold_written=False)
                return _fail(f"merge_refused_{st_m}", f"GitHub refused merge (HTTP {st_m}), confirmed unmerged: {m_err or m_data}", hold_written=False)
            return _hold_and_fail("merge_uncertain", f"merge_http_{st_m}", f"GitHub returned HTTP {st_m} and unmerged state could not be confirmed; hold kept standing.")

        merge_sha = str(m_data.get("sha") or "").strip().lower()
        if not SHA_RE.fullmatch(merge_sha):
            return _hold_and_fail("post_merge_error", "missing_merge_sha", "GitHub reported merged without a valid commit SHA.", merged=True)

        try:
            _fetch_origin_main(canonical)
            if _inert_rev(canonical, f"refs/remotes/origin/{MAIN}") != merge_sha:
                return _hold_and_fail("post_merge_mismatch", "merge_not_on_main", f"origin/{MAIN} did not advance to `{merge_sha[:10]}`.", merge_sha=merge_sha, merged=True)
            st_mc, mc_data, _ = gh_api_fn(f"repos/{repo_slug}/commits/{merge_sha}")
            gh_author_login = str(((mc_data.get("author") or {}).get("login")) or "") if (200 <= st_mc < 300 and isinstance(mc_data, dict)) else ""
            main_tree = _fetch_git_tree_map(repo_slug, expected_main, gh_api_fn=gh_api_fn) if _inert_rev(canonical, f"{merge_base_sha}^{{commit}}") != merge_base_sha else None
            main_touched = _main_touched_paths(canonical, merge_base_sha, expected_main, mb_tree=mb_tree, main_tree=main_tree)
            ok_v, v_code, v_msg = verify_squashed_merge(
                repo=canonical, expected_main=expected_main, merge_sha=merge_sha, expected_subject=commit_title,
                pr_opener_login=opener_login, repo_owner_login=cla_owner or "", expected_trailers=expected_trailers,
                expected_manifest=manifest, main_touched_since_mb=main_touched, gh_commit_author_login=gh_author_login,
            )
            if not ok_v:
                return _hold_and_fail("post_merge_mismatch", v_code, v_msg, merge_sha=merge_sha, merged=True)
            ff = _inert_git(canonical, "merge", "--ff-only", "--no-overwrite-ignore", f"refs/remotes/origin/{MAIN}", check=False)
            if ff.returncode != 0 or _inert_rev(canonical, f"refs/heads/{MAIN}") != merge_sha:
                return _hold_and_fail("ff_failed", "merged_sync_failed", f"Fast-forward to `{merge_sha[:10]}` refused: {(ff.stderr or ff.stdout).strip()}", merge_sha=merge_sha, merged=True)
        except Exception as exc:  # noqa: BLE001
            return _hold_and_fail("post_merge_exception", "post_merge_exception", f"Post-merge verification interrupted ({type(exc).__name__}); hold kept standing.", merge_sha=merge_sha, merged=True)

        clear_sync_hold_file(canonical)

    comment_id, comment_err = _post_thanks(repo_slug, pr_number, thanks_message, gh_api_fn=gh_api_fn)
    return {
        "ok": True, "state": "landed", "sha": merge_sha, "head_sha": expected_head_sha,
        "expected_main": expected_main, "merge_base_sha": merge_base_sha, "pr_number": pr_number,
        "opener": opener_login, "diff_sha256": manifest["diff_sha256"], "merged_on_github": True,
        "verified": True, "comment_id": comment_id, "comment_error": comment_err,
        "message": f"Added PR #{pr_number} on {MAIN} at {merge_sha[:10]}.",
    }


def inspect_sync_hold(*, project_name: str = "Loam", canonical_override: Path | None = None,
                      repo_slug: str | None = None, gh_api_fn: Callable[..., tuple[int, Any, str]] = _gh_api) -> dict[str, Any]:
    canonical = _resolve_canonical(project_name, canonical_override)
    hold, local_main, fetch_err = read_sync_hold(canonical), _inert_rev(canonical, f"refs/heads/{MAIN}") or "", ""
    try:
        _fetch_origin_main(canonical)
    except Exception as exc:  # noqa: BLE001
        fetch_err = str(exc)
    origin_main = _inert_rev(canonical, f"refs/remotes/origin/{MAIN}") or ""
    slug, pr_state, pr_num = _repo_slug(canonical, repo_slug or (hold or {}).get("repo")), None, (hold or {}).get("pr_number")
    if pr_num:
        st, data, err = gh_api_fn(f"repos/{slug}/pulls/{int(pr_num)}")
        pr_state = (
            {"number": int(pr_num), "state": data.get("state"), "merged": bool(data.get("merged")),
             "merge_commit_sha": data.get("merge_commit_sha"), "base_ref": (data.get("base") or {}).get("ref"),
             "head_sha": (data.get("head") or {}).get("sha")}
            if (200 <= st < 300 and isinstance(data, dict)) else {"number": int(pr_num), "error": f"HTTP {st}: {err or data}"}
        )
    return {"ok": True, "hold_active": hold is not None, "hold_path": str(wt.sync_hold_path(canonical)),
            "hold": hold, "local_main": local_main, "origin_main": origin_main,
            "in_sync": bool(local_main and local_main == origin_main), "fetch_error": fetch_err, "pr_state": pr_state}


def clear_sync_hold(*, confirm_origin_main: str, reason: str = "", project_name: str = "Loam",
                    canonical_override: Path | None = None) -> dict[str, Any]:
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
        return {"ok": False, "code": "origin_main_mismatch", "message": f"origin/{MAIN} is {origin_main[:10]}, not {confirm[:10]}; re-inspect before clearing.", "origin_main": origin_main}
    clear_sync_hold_file(canonical)
    return {"ok": True, "cleared": True, "origin_main": origin_main, "reason": reason.strip(),
            "previous_hold": hold, "message": f"Cleared sync hold at origin/{MAIN} {origin_main[:10]}."}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Carry an accepted outside PR into Loam via GitHub squash merge.")
    for fl in ("--head-sha", "--confirm-origin-main", "--reason", "--thanks"):
        ap.add_argument(fl, default="")
    for fl in ("--diff-sha256", "--expected-title", "--repo", "--notify-agent"):
        ap.add_argument(fl, default=None)
    ap.add_argument("--pr", type=int)
    ap.add_argument("--base", default=MAIN)
    ap.add_argument("--project", default="Loam")
    for fl in ("--inspect-hold", "--check-hold", "--clear-hold"):
        ap.add_argument(fl, action="store_true")
    args = ap.parse_args(argv)

    if args.inspect_hold:
        res = inspect_sync_hold(project_name=args.project, repo_slug=args.repo)
    elif args.check_hold:
        res = check_orphaned_hold(project_name=args.project, notify_agent=args.notify_agent)
    elif args.clear_hold:
        res = clear_sync_hold(confirm_origin_main=args.confirm_origin_main, reason=args.reason, project_name=args.project)
    elif args.pr:
        res = carry_over_pr(
            args.pr, expected_head_sha=args.head_sha, expected_base=args.base,
            expected_diff_sha256="" if args.diff_sha256 is None else args.diff_sha256,
            expected_title="" if args.expected_title is None else args.expected_title,
            project_name=args.project, repo_slug=args.repo, thanks_message=args.thanks, notify_agent=args.notify_agent,
        )
    else:
        ap.error("Specify --pr <N> --head-sha <SHA> --diff-sha256 <SHA256> --expected-title <TITLE>, --inspect-hold, --check-hold, or --clear-hold.")
        return 2
    print(json.dumps(res, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
