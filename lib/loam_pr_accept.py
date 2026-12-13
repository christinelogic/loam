#!/usr/bin/env python3
"""Carry an accepted outside PR into Loam via GitHub squash merge — zero on-box PR execution.

- Canonical is always `wt.canonical(project)` (repo root, never `engineer/`); holds live
  only in the real gitdir (`wt.sync_hold_path`).
- No three-way merges: pre-merge verifies `main` touched neither any PR path nor any parent
  directory of PR files, self-checks `compute_tree_sha(main_tree) == expected_main^{tree}`,
  and deterministically computes exact post-squash tree SHA-1 `T` (immune to stale GitHub
  `merge_commit_sha` previews); post-merge checks `origin/main == merge_sha`, sole parent
  `expected_main`, and `merge_sha^{tree} == T`.
- Hold journal: definite refusals (405/409/422/rate-limit 403) proven unmerged clear at
  once; ambiguous errors (5xx/timeout/transport) or killed writers stay held and are
  finished by `resolve_hold()` (verify+ff+thanks if merged, or bounded release told once).
- Zero contributor-chosen text in holds, refusals, job messages, or facts — codes/numbers/SHAs only.
"""
from __future__ import annotations

import argparse, hashlib, json, os, re, subprocess, time, tomllib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import loam_config as lc, loam_engineer as eng, loam_lock, loam_pr_terms as pr_terms, loam_worktree as wt

MAIN = wt.MAIN
DEFAULT_CONFIG_PATH = Path("/etc/loam/loam.toml")
REQUIRED_WORKFLOW_PATH = ".github/workflows/checks.yml"
DEFAULT_REQUIRED_CHECKS: tuple[str, ...] = ("Commit sign-off & CLA", "App tests (npm test)", "Runtime tests (tests/run-all)")
ALLOWED_FILE_MODES = frozenset({"100644", "100755"})
EMPTY_BLOB_SHA = "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
SHA_RE, SHA256_RE = re.compile(r"^[0-9a-f]{40}$"), re.compile(r"^[0-9a-f]{64}$")
REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
LOGIN_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
NOREPLY_LOGIN_RE = re.compile(r"^(?:\d+\+)?([a-z0-9-]+)@users\.noreply\.github\.com$", re.IGNORECASE)
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
SKIP_CI_RE = re.compile(r"\[(?:skip ci|ci skip|no ci|skip actions|actions skip)\]|skip-checks\s*:\s*(?:true|yes)", re.IGNORECASE)
_HIDDEN_UNICODE_RE = re.compile(r"[\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\U000e0000-\U000e007f]")
MAX_PR_FILES, MAX_PR_PATCH_BYTES = 300, 400 * 1024
GITHUB_TIMEOUT_S, INERT_GIT_TIMEOUT_S, AMBIGUOUS_HOLD_BOUND_S = 60, 60, 600
_STRIP_GIT_ENV = (
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT", "GIT_CONFIG", "GIT_SSH", "GIT_SSH_COMMAND",
    "GIT_EXTERNAL_DIFF", "GIT_ATTR_SOURCE", "GIT_TEMPLATE_DIR", "GIT_EXEC_PATH",
)
_INERT_GIT_CONFIG_ARGS = (
    "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "core.sshCommand=/bin/false",
    "-c", "core.autocrlf=false", "-c", "core.attributesFile=/dev/null", "-c", "core.quotePath=false",
    "-c", "diff.mnemonicPrefix=false", "-c", "protocol.ext.allow=never",
    "-c", "filter.lfs.smudge=", "-c", "filter.lfs.clean=", "-c", "filter.lfs.process=",
)
PER_INSTALL_HARNESS_PATHS: tuple[str, ...] = (
    *lc.ENGINEER_HARNESS, *lc.REVIEWER_HARNESS, "app/CLAUDE.md", "app/role.md", "app/project.md", "app/.claude",
)

now_iso = lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
_safe_code = lambda c: re.sub(r"[^a-zA-Z0-9_.-]", "_", str(c or "unknown"))[:60] or "unknown"
_safe_repo_slug = lambda s: str(s or "").strip() if REPO_SLUG_RE.fullmatch(str(s or "").strip()) else ""
_safe_login = lambda s: str(s or "").strip() if LOGIN_RE.fullmatch(str(s or "").strip()) else ""
_pos_int = lambda v: v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0
detect_hidden_unicode = lambda text: sorted({f"U+{ord(ch):04X}" for ch in _HIDDEN_UNICODE_RE.findall(text)}) if text else []
has_skip_ci = lambda text: bool(text and SKIP_CI_RE.search(text))
_norm_path = lambda p: re.sub(r"^(?:\./)+", "", str(p or "").replace("\\", "/")).lstrip("/")
is_github_path = lambda p: (low := _norm_path(p).lower()) == ".github" or low.startswith(".github/") or "/.github/" in low or low.endswith("/.github")
is_gitattributes_path = lambda p: bool(n := _norm_path(p).rstrip("/")) and n.rsplit("/", 1)[-1].lower() == ".gitattributes"
is_gitignore_path = lambda p: bool(n := _norm_path(p).rstrip("/")) and n.rsplit("/", 1)[-1].lower() == ".gitignore"
is_per_install_harness_path = lambda p: bool(n := _norm_path(p).rstrip("/")) and any(n == h.rstrip("/") or n.startswith(h.rstrip("/") + "/") for h in PER_INSTALL_HARNESS_PATHS)


def accept_enabled(*, config_path: Path | None = None) -> bool:
    """True iff `[feedback] accept_enabled = true` in `/etc/loam/loam.toml` (ignores env vars)."""
    try:
        fb = tomllib.loads((config_path or DEFAULT_CONFIG_PATH).read_text(encoding="utf-8")).get("feedback")
        return isinstance(fb, dict) and fb.get("accept_enabled") is True
    except (OSError, tomllib.TOMLDecodeError):
        return False


def _extract_added_lines(patch: str) -> list[str]:
    """Count `@@ -a,b +c,d @@` hunk lines and split strictly on `\\n` (N5)."""
    added, old_rem, new_rem = [], 0, 0
    for line in str(patch or "").split("\n"):
        if old_rem == 0 and new_rem == 0:
            if (m := HUNK_RE.match(line)):
                old_rem, new_rem = (1 if m.group(2) is None else int(m.group(2))), (1 if m.group(4) is None else int(m.group(4)))
            continue
        if line.startswith("\\"):
            continue
        if line.startswith("+"):
            added.append(line[1:]); new_rem = max(0, new_rem - 1)
        elif line.startswith("-"):
            old_rem = max(0, old_rem - 1)
        elif line.startswith(" ") or line == "":
            old_rem, new_rem = max(0, old_rem - 1), max(0, new_rem - 1)
    return added


def check_pr_files_and_modes(
    files: list[dict[str, Any]], head_tree: dict[str, dict[str, str]], base_tree: dict[str, dict[str, str]],
    *, max_files: int = MAX_PR_FILES, max_patch_bytes: int = MAX_PR_PATCH_BYTES,
) -> tuple[bool, str, str, dict[str, Any]]:
    """Validate touched files/modes (N8, N10, `.gitignore`) and build expected diff manifest."""
    if not files: return False, "empty_pr", "Pull request changes no files.", {}
    if len(files) > max_files: return False, "too_large", f"Pull request exceeds {max_files}-file limit.", {}
    total_patch_bytes, manifest_files, added_or_mod, deleted, non_deleted = 0, [], {}, set(), []
    path_rules = (
        (is_github_path, "touches_github", "Changes files under `.github/`."),
        (is_gitattributes_path, "touches_gitattributes", "Changes `.gitattributes`."),
        (is_gitignore_path, "touches_gitignore", "Changes `.gitignore`."),
        (is_per_install_harness_path, "touches_local_ignored_path", "Touches a per-install harness path."),
    )
    for f in files:
        fn, prev = str(f.get("filename") or ""), str(f.get("previous_filename") or "")
        status, patch = str(f.get("status") or "modified").lower(), f.get("patch")
        changes = int(f.get("changes") or (int(f.get("additions") or 0) + int(f.get("deletions") or 0)))
        if not fn: return False, "invalid_file_list", "Pull request file entry missing filename.", {}
        for p in (x for x in (fn, prev) if x):
            if any(ch in p for ch in ("\x00", "\r", "\n", "\t")): return False, "unsupported_filename", "Unsupported filename characters.", {}
            for pred, code, msg in path_rules:
                if pred(p): return False, code, msg, {}
            modes = {str((tm.get(p) or {}).get("mode") or "") for tm in (head_tree, base_tree)}
            if "120000" in modes: return False, "touches_symlink", "Adds or changes a symlink.", {}
            if "160000" in modes: return False, "touches_submodule", "Adds or changes a submodule.", {}
        head_ent = head_tree.get(fn)
        head_mode, head_blob = str((head_ent or {}).get("mode") or ""), str((head_ent or {}).get("sha") or "")
        base_blob = str((base_tree.get(prev or fn) or {}).get("sha") or "")
        if patch is None and not (
            (status == "added" and changes == 0 and head_blob == EMPTY_BLOB_SHA)
            or (status == "removed" and changes == 0 and base_blob == EMPTY_BLOB_SHA)
            or (status in ("renamed", "copied", "modified") and changes == 0 and bool(head_blob) and head_blob == base_blob)
        ):
            return False, "binary_or_incomplete", "Includes a binary or unrendered file.", {}
        patch_str = str(patch or "")
        total_patch_bytes += len(patch_str.encode("utf-8", errors="replace"))
        if total_patch_bytes > max_patch_bytes: return False, "too_large", f"Diff exceeds {max_patch_bytes // 1024} KiB cap.", {}
        if status == "removed":
            if head_ent is not None: return False, "tree_mismatch", "Removed file still exists in head tree.", {}
            deleted.add(fn)
        else:
            if not head_ent or head_mode not in ALLOWED_FILE_MODES or not SHA_RE.fullmatch(head_blob):
                return False, "unsupported_file_mode", "Unsupported file mode.", {}
            non_deleted.append(fn)
            if status == "renamed" and prev and prev != fn: deleted.add(prev)
            added_or_mod[fn] = {"status": status, "previous_filename": prev, "head_mode": head_mode,
                                "head_blob": head_blob, "added_lines": _extract_added_lines(patch_str)}
        manifest_files.append({"filename": fn, "previous_filename": prev, "status": status,
                               "head_mode": head_mode, "head_blob": head_blob, "patch": patch_str})
    deleted -= set(added_or_mod)
    manifest_files.sort(key=lambda r: (r["filename"], r["previous_filename"]))
    diff_sha256 = hashlib.sha256(json.dumps(manifest_files, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    return True, "ok", "", {
        "diff_sha256": diff_sha256, "files": manifest_files, "added_or_mod": added_or_mod,
        "deleted": deleted, "created_paths": sorted(set(non_deleted)),
        "all_paths": set(added_or_mod) | deleted, "total_patch_bytes": total_patch_bytes,
    }


def _inert_git_env(*, allow_protocol: str = "") -> dict[str, str]:
    return {**{k: v for k, v in os.environ.items() if k not in _STRIP_GIT_ENV},
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0",
            "GIT_ASKPASS": "/bin/true", "GIT_ALLOW_PROTOCOL": allow_protocol, "LC_ALL": "C"}


def _inert_git(repo: Path, *args: str, check: bool = True, timeout: int = INERT_GIT_TIMEOUT_S,
               input_bytes: bytes | None = None, text: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *_INERT_GIT_CONFIG_ARGS, *args],
                          input=input_bytes, capture_output=True, text=text, check=check,
                          timeout=timeout, env=_inert_git_env())


def _inert_rev(repo: Path, ref: str) -> str | None:
    p = _inert_git(repo, "rev-parse", "--verify", "--quiet", ref, check=False)
    out = (p.stdout or "").strip().lower()
    return out if p.returncode == 0 and SHA_RE.fullmatch(out) else None


def _fetch_origin_main(repo: Path, *, timeout: int = INERT_GIT_TIMEOUT_S) -> None:
    argv = [
        "git", "-C", str(repo), "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
        "-c", "core.sshCommand=/usr/bin/ssh", "-c", "core.attributesFile=/dev/null", "-c", "core.quotePath=false",
        "-c", "protocol.ext.allow=never", "-c", "credential.https://github.com.helper=",
        "-c", "credential.https://github.com.helper=!/usr/bin/gh auth git-credential",
        "fetch", "--quiet", "--no-tags", "--no-recurse-submodules", "origin", f"+refs/heads/{MAIN}:refs/remotes/origin/{MAIN}",
    ]
    if subprocess.run(argv, capture_output=True, text=True, check=False, timeout=timeout,
                      env=_inert_git_env(allow_protocol="https:ssh:file")).returncode != 0:
        raise RuntimeError(f"git fetch origin/{MAIN} failed")


def check_local_ignored_paths(canonical: Path, paths: list[str]) -> list[str]:
    """Return any path ignored/excluded at canonical repo root or colliding with an untracked file."""
    clean = [_norm_path(p) for p in paths if _norm_path(p)]
    if not clean: return []
    hits = [p for p in dict.fromkeys(clean) if is_per_install_harness_path(p)]
    seen = set(hits)
    ci = _inert_git(canonical, "check-ignore", "--no-index", "-z", "--stdin", check=False, text=False,
                    input_bytes=b"\x00".join(p.encode("utf-8", errors="surrogateescape") for p in clean) + b"\x00")
    if ci.returncode not in (0, 1): raise RuntimeError(f"git check-ignore failed (rc={ci.returncode})")
    for raw in (ci.stdout.split(b"\x00") if ci.returncode == 0 and ci.stdout else ()):
        if raw and (mp := _norm_path(raw.decode("utf-8", errors="surrogateescape"))) and mp not in seen:
            hits.append(mp); seen.add(mp)
    for p in clean:
        if p in seen: continue
        try: exists = (canonical / p).is_symlink() or (canonical / p).exists()
        except OSError: hits.append(p); seen.add(p); continue
        if exists and _inert_git(canonical, "ls-files", "--error-unmatch", "--", p, check=False).returncode != 0:
            hits.append(p); seen.add(p)
    return hits


def _gh_api(endpoint: str, *, method: str = "GET", payload: dict[str, Any] | None = None,
            timeout: int = GITHUB_TIMEOUT_S) -> tuple[int, Any, str]:
    argv = ["gh", "api", "--include", "-X", method, endpoint] + (["--input", "-"] if payload is not None else [])
    p = subprocess.run(argv, input=json.dumps(payload).encode("utf-8") if payload is not None else None,
                       capture_output=True, timeout=timeout, check=False)
    body, err = (p.stdout or b"").decode("utf-8", errors="replace"), (p.stderr or b"").decode("utf-8", errors="replace").strip()
    status, headers_low = 0, ""
    while body.startswith("HTTP/"):
        sep = "\r\n\r\n" if "\r\n\r\n" in body else "\n\n"
        if sep not in body: break
        head, body = body.split(sep, 1)
        headers_low, parts = head.lower(), (head.splitlines()[0].split() if head.splitlines() else [])
        if len(parts) >= 2 and parts[1].isdigit(): status = int(parts[1])
        if status != 100: break
    try: parsed = json.loads(body) if body.strip() else None
    except json.JSONDecodeError: parsed = None
    if status == 403 and "x-ratelimit-remaining: 0" in headers_low and "rate limit" not in err.lower():
        err = (err + " (rate limit exceeded)").strip()
    return (0, parsed, err or f"gh api exited {p.returncode}") if (p.returncode != 0 and status == 0) else (status, parsed, err)


def _gh_api_paginated(endpoint: str, *, list_key: str | None = None, max_pages: int = 10,
                      timeout: int = GITHUB_TIMEOUT_S) -> tuple[list[dict[str, Any]], bool]:
    items, sep = [], "&" if "?" in endpoint else "?"
    for page in range(1, max_pages + 1):
        st, data, _ = _gh_api(f"{endpoint}{sep}per_page=100&page={page}", timeout=timeout)
        batch = (data.get(list_key) if (list_key and isinstance(data, dict)) else data) if 200 <= st < 300 else None
        if not isinstance(batch, list): raise RuntimeError(f"GitHub API HTTP {st}")
        items.extend(x for x in batch if isinstance(x, dict))
        if len(batch) < 100: return items, False
    return items, True


def _gh_dict(gh_api_fn, endpoint: str) -> tuple[int, dict[str, Any] | None]:
    st, data, _ = gh_api_fn(endpoint)
    return st, data if (200 <= st < 300 and isinstance(data, dict)) else None


def _fetch_git_tree_map(repo_slug: str, sha: str, *, gh_api_fn=_gh_api) -> dict[str, dict[str, str]]:
    _, data = _gh_dict(gh_api_fn, f"repos/{repo_slug}/git/trees/{sha}?recursive=1")
    if data is None or data.get("truncated"):
        raise RuntimeError(f"GitHub tree {sha[:10]} unavailable or truncated")
    return {
        str(e["path"]): {"mode": str(e.get("mode") or ""), "type": str(e.get("type") or ""), "sha": str(e.get("sha") or "")}
        for e in (data.get("tree") or []) if isinstance(e, dict) and e.get("path") and str(e.get("type") or "") != "tree"
    }


def select_checks_workflow_run(workflow_runs: list[dict[str, Any]], *, head_sha: str,
                               workflow_path: str = REQUIRED_WORKFLOW_PATH) -> dict[str, Any] | None:
    """Newest `checks.yml` `pull_request` run for exact `head_sha` (sorted by `(id, run_attempt)`)."""
    want_sha, want_path = head_sha.strip().lower(), workflow_path.strip().lower()
    matches = [
        wr for wr in workflow_runs if isinstance(wr, dict)
        and str(wr.get("path") or "").strip().lower() == want_path
        and str(wr.get("event") or "").strip().lower() == "pull_request"
        and (not want_sha or not wr.get("head_sha") or str(wr["head_sha"]).strip().lower() == want_sha)
    ]
    return max(matches, key=lambda r: (int(r.get("id") or 0), int(r.get("run_attempt") or 1)), default=None)


def verify_github_checks(workflow_runs: list[dict[str, Any]], run_jobs: list[dict[str, Any]], *,
                         head_sha: str, required_checks: tuple[str, ...] = DEFAULT_REQUIRED_CHECKS,
                         workflow_path: str = REQUIRED_WORKFLOW_PATH) -> tuple[bool, str, str]:
    run = select_checks_workflow_run(workflow_runs, head_sha=head_sha, workflow_path=workflow_path)
    if run is None: return False, "checks_pending", f"No `{workflow_path}` pull_request run found for `{head_sha[:10]}`."
    r_st, r_concl = str(run.get("status") or "").lower(), str(run.get("conclusion") or "").lower()
    if r_st == "action_required" or (r_st == "completed" and r_concl == "action_required"):
        return False, "checks_waiting_approval", "GitHub checks are waiting for workflow approval."
    want_sha, latest = head_sha.strip().lower(), {}
    for job in run_jobs:
        if isinstance(job, dict) and (not job.get("head_sha") or str(job["head_sha"]).strip().lower() == want_sha):
            if (name := str(job.get("name") or "").strip()) and int(job.get("id") or 0) >= int((latest.get(name) or {}).get("id") or -1):
                latest[name] = job
    pending, failed = [], []
    for name in (*required_checks, *(n for n in latest if n not in required_checks)):
        j = latest.get(name)
        st, concl = str((j or {}).get("status") or "").lower(), str((j or {}).get("conclusion") or "").lower()
        if not j or st != "completed": pending.append(name)
        elif (name in required_checks and concl != "success") or concl in {"failure", "timed_out", "cancelled", "action_required", "startup_failure"}:
            failed.append(name)
    if failed: return False, "checks_failed", "GitHub checks failed: " + ", ".join(failed)
    if pending or r_st != "completed" or r_concl != "success": return False, "checks_pending", "GitHub checks have not passed yet."
    return True, "ok", f"All {len(required_checks)} required GitHub Actions checks passed."


def verify_pr_commits_and_compose_message(
    *, pr_number: int, pr_title: str, opener_login: str, pr_author_association: str,
    base_repo: str, head_repo: str, commits_api: list[dict[str, Any]], cla_version: str, cla_owner_login: str | None,
) -> tuple[bool, str, str, str, str, list[str]]:
    if not commits_api: return False, "empty_pr", "Pull request has no commits.", "", "", []
    if detect_hidden_unicode(pr_title): return False, "hidden_unicode_title", "PR title contains hidden or bidirectional Unicode.", "", "", []
    if has_skip_ci(pr_title): return False, "skip_ci_directive", "PR title contains a skip-CI directive.", "", "", []
    opener_low, commit_dicts, verified_logins, mismatched = opener_login.strip().lower(), [], {}, []
    for c in commits_api:
        sha, cmeta = str(c.get("sha") or ""), c.get("commit") or {}
        ameta, msg = cmeta.get("author") or {}, str(cmeta.get("message") or "")
        aemail, gh_login = str(ameta.get("email") or ""), str(((c.get("author") or {}).get("login")) or "").strip()
        if sha and gh_login: verified_logins[sha] = gh_login
        entry = {"sha": sha, "subject": msg.splitlines()[0] if msg else "", "author_name": str(ameta.get("name") or ""),
                 "author_email": aemail, "body": msg, "parents": c.get("parents") or []}
        commit_dicts.append(entry)
        if not pr_terms.is_merge_commit(entry):
            m_nr = NOREPLY_LOGIN_RE.match(aemail.strip())
            if (gh_login and gh_login.lower() != opener_low) or (m_nr and m_nr.group(1).lower() != opener_low):
                mismatched.append(sha[:10])
    if mismatched: return False, "author_mismatch", f"Commit author does not match PR opener ({', '.join(mismatched[:5])}).", "", "", []
    terms = pr_terms.check_commits(
        commit_dicts, base_repo=base_repo, head_repo=head_repo, pr_user=opener_login,
        pr_author_association=pr_author_association, expected_version=cla_version,
        owner_login=cla_owner_login, verified_logins=verified_logins,
    )
    if terms["total"] == 0: return False, "empty_pr", "Pull request has no non-merge commits.", "", "", []
    if not terms.get("ok"): return False, "terms_failed", "Contributor sign-off & CLA check failed.", "", "", []
    seen_t, trailers = set(), []
    for ag in terms.get("agreed") or []:
        for key in ("matched_dco", "matched_cla"):
            if (line := str(ag.get(key) or "").strip()) and (norm := " ".join(line.split()).lower()) not in seen_t:
                seen_t.add(norm); trailers.append(line)
    clean_title = re.sub(r"[\x00-\x1f\x7f]", "", " ".join(str(pr_title or f"PR #{pr_number}").split())).strip()[:110]
    suffix = f" (#{pr_number})"
    commit_title = clean_title if clean_title.endswith(suffix) else f"{clean_title}{suffix}"
    commit_msg = "\n".join([f"Pull request #{pr_number} by @{opener_login}."] + (["", *trailers] if trailers else [])) + "\n"
    if has_skip_ci(commit_title) or has_skip_ci(commit_msg):
        return False, "skip_ci_directive", "Composed commit message contains a skip-CI directive.", "", "", []
    return True, "ok", "", commit_title, commit_msg, trailers


def _scan_text_against_deny(*, commit_title: str, commit_message: str, paths: list[str],
                            added_lines: list[tuple[str, str]], canonical: Path,
                            deny_override: list[str] | None) -> list[str]:
    if deny_override is not None:
        pats = [re.escape(w) for w in deny_override if w]
        big, allows, problems = (re.compile("|".join(pats), re.IGNORECASE) if pats else None), [], []
    else:
        big, allows, problems = wt.deny_rules(canonical)
    hits = list(problems)
    if big is None:
        return hits
    if big.search(f"{commit_title}\n{commit_message}"):
        hits.append("commit_message_denied")
    if any(big.search(p) for p in paths):
        hits.append("path_denied")
    if any(big.search(ln) and not any(ap == p and rx.search(ln) for ap, rx in allows) for p, ln in added_lines):
        hits.append("added_line_denied")
    return hits


def _pid_start_ticks(pid: int) -> int | None:
    try:
        raw = Path(f"/proc/{int(pid)}/stat").read_text(encoding="utf-8", errors="replace")
        rest = raw[raw.rfind(")") + 2:].split() if ")" in raw else []
        return int(rest[19]) if len(rest) > 19 else None
    except (OSError, ValueError):
        return None


def _writer_alive(pid: Any, expected_start_ticks: Any) -> bool:
    try:
        return (p := int(pid)) > 0 and (want := int(expected_start_ticks)) >= 0 and _pid_start_ticks(p) == want
    except (TypeError, ValueError):
        return False


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try: os.write(fd, (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")); os.fsync(fd)
    finally: os.close(fd)
    os.replace(tmp, path)
    try:
        dfd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try: os.fsync(dfd)
        finally: os.close(dfd)
    except OSError: pass
    return path


def write_sync_hold(canonical: Path, payload: dict[str, Any]) -> Path:
    if (hold := wt.sync_hold_path(canonical)) is None: raise RuntimeError("Canonical checkout has no gitdir.")
    clean = {k: v for k, v in payload.items() if k != "message"}
    if "code" in clean: clean["code"] = _safe_code(clean["code"])
    if "repo" in clean: clean["repo"] = _safe_repo_slug(clean["repo"])
    return _atomic_write_json(hold, {**clean, "updated_at": now_iso()})


def clear_sync_hold_file(canonical: Path) -> bool:
    if (hold := wt.sync_hold_path(canonical)) is not None and hold.is_file():
        hold.unlink(); return True
    return False


def read_sync_hold(canonical: Path) -> dict[str, Any] | None:
    if (hold := wt.sync_hold_path(canonical)) is None or not hold.is_file(): return None
    try:
        data = json.loads(hold.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"code": "unreadable_hold"}
    except (OSError, ValueError): return {"code": "unreadable_hold"}


def _write_result_file(result_file: str | None, payload: dict[str, Any]) -> None:
    if result_file:
        try: _atomic_write_json(Path(result_file), {**payload, "recorded_at": now_iso()})
        except OSError: pass


def _notify_hold(*, canonical: Path, repo_slug: str, pr_number: int, code: str, expected_main: str = "",
                 merge_sha: str = "", notify_agent: str | None = None, key_suffix: str = "") -> str:
    """Alert via `loam_attention.tell` with ZERO contributor-authored text (N6, N7, F9)."""
    hold, sc, safe_repo, pr_n = wt.sync_hold_path(canonical), _safe_code(code), _safe_repo_slug(repo_slug) or "Loam", _pos_int(pr_number)
    detail = json.dumps({
        "repo": safe_repo, "pr_number": pr_n, "code": sc, "hold_file": str(hold) if hold else "",
        "pr_url": f"https://github.com/{safe_repo}/pull/{pr_n}" if (safe_repo != "Loam" and pr_n) else "",
        "expected_main_sha": expected_main if SHA_RE.fullmatch(expected_main or "") else "",
        "merge_sha": merge_sha if SHA_RE.fullmatch(merge_sha or "") else "",
    }, indent=2, sort_keys=True)
    key = f"sync-hold:{pr_n}:{sc}" + (f":{_safe_code(key_suffix)}" if key_suffix else "")
    try:
        import loam_attention  # noqa: PLC0415
        return loam_attention.tell(f"Loam main sync event on {safe_repo} for PR #{pr_n} ({sc}).",
                                   by="loam-accept-pr", key=key, evidence=str(hold) if hold else None,
                                   detail=detail, to=notify_agent)
    except Exception as exc:  # noqa: BLE001
        return f"failed: {type(exc).__name__}"


def _resolve_project_and_canonical(project_name: str = "Loam", project: eng.Project | None = None) -> tuple[eng.Project, Path]:
    proj = project if project is not None else eng.resolve_project(project_name)
    return proj, wt.canonical(proj).resolve()


def _repo_slug(canonical: Path, explicit: str | None) -> str:
    if explicit is not None and str(explicit).strip():
        return _safe_repo_slug(explicit)
    m = re.search(r"[:/]([^/:]+/[^/]+?)(?:\.git)?$", _inert_git(canonical, "remote", "get-url", "origin", check=False).stdout.strip())
    return _safe_repo_slug(m.group(1)) if m else "loamhq/loam"


def _post_thanks(repo_slug: str, pr_number: int, message: str, *, gh_api_fn=_gh_api) -> tuple[int | None, str]:
    if not (body := (message or "").strip()):
        return None, ""
    st, data, _ = gh_api_fn(f"repos/{repo_slug}/issues/{pr_number}/comments", method="POST", payload={"body": body})
    return (data.get("id"), "") if (200 <= st < 300 and isinstance(data, dict)) else (None, f"HTTP {st}")


def _validate_pr_snapshot(pr: dict[str, Any], *, pr_number: int, repo_slug: str, expected_head_sha: str,
                          expected_title: str | None, recheck: bool = False) -> tuple[bool, str, str, str]:
    base, head, live_title = pr.get("base") or {}, pr.get("head") or {}, str(pr.get("title") or "").strip()
    for bad, code, msg, st in (
        (str(pr.get("state") or "").lower() != "open", "not_open", f"PR #{pr_number} is no longer open.", "failed"),
        (bool(pr.get("draft")), "draft", f"PR #{pr_number} is a draft.", "failed"),
        (str(base.get("ref") or "") != MAIN, "base_moved" if recheck else "base_not_main", f"PR #{pr_number} does not target `{MAIN}`.", "failed"),
        (str(((base.get("repo") or {}).get("full_name")) or repo_slug).lower() != repo_slug.lower(), "base_repo_mismatch", "PR base repository mismatch.", "failed"),
        (str(head.get("sha") or "").strip().lower() != expected_head_sha, "head_moved", f"PR #{pr_number} head moved (expected `{expected_head_sha[:10]}`).", "failed"),
        (expected_title is not None and live_title != expected_title, "title_changed", f"PR #{pr_number} title changed since it was read — needs a fresh read.", "failed"),
        (bool(detect_hidden_unicode(live_title)), "hidden_unicode_title", f"PR #{pr_number} title contains hidden or bidirectional Unicode.", "failed"),
        (has_skip_ci(live_title), "skip_ci_directive", f"PR #{pr_number} title contains a skip-CI directive.", "failed"),
        (pr.get("mergeable") is False or str(pr.get("mergeable_state") or "").lower() == "dirty", "conflict", "Loam changed in the same place. Send this pull request back to its author to update.", "needs_update"),
    ):
        if bad:
            return False, code, msg, st
    return True, "ok", live_title, ""


def _local_tree_map(repo: Path, ref: str) -> dict[str, dict[str, str]]:
    """Read full flat leaf tree map from inert local git (`git ls-tree -r -z`)."""
    raw = _inert_git(repo, "ls-tree", "-r", "-z", ref, text=False).stdout or b""
    out: dict[str, dict[str, str]] = {}
    for rec in raw.split(b"\x00"):
        if rec:
            meta_b, path_b = rec.split(b"\t", 1)
            mode, typ, sha = meta_b.decode("ascii").split(" ", 2)
            out[path_b.decode("utf-8", errors="surrogateescape")] = {"mode": mode, "type": typ, "sha": sha.lower()}
    return out


def compute_tree_sha(tree_map: dict[str, dict[str, str]]) -> str:
    """Deterministically compute exact Git root tree SHA-1 from a flat path -> {mode, sha} map."""
    root: dict[str, Any] = {}
    for path, ent in tree_map.items():
        *dirs, leaf = path.split("/")
        cur = root
        for comp in dirs:
            nxt = cur.setdefault(comp, {})
            if not isinstance(nxt, dict): raise ValueError(f"file_dir_collision:{comp}")
            cur = nxt
        if isinstance(cur.get(leaf), dict): raise ValueError(f"file_dir_collision:{leaf}")
        cur[leaf] = (str(ent["mode"]).lstrip("0") or "100644", str(ent["sha"]).lower())

    def _hash_dir(node: dict[str, Any]) -> bytes:
        entries = []
        for name, val in node.items():
            nb = name.encode("utf-8", errors="surrogateescape")
            if isinstance(val, dict): entries.append((nb + b"/", b"40000 " + nb + b"\x00" + _hash_dir(val)))
            else: entries.append((nb, val[0].encode("ascii") + b" " + nb + b"\x00" + bytes.fromhex(val[1])))
        body = b"".join(raw for _, raw in sorted(entries, key=lambda pair: pair[0]))
        return hashlib.sha1(f"tree {len(body)}\x00".encode("ascii") + body).digest()

    return _hash_dir(root).hex()


def _parent_dirs(tree_map: dict[str, Any]) -> set[str]:
    return {p.rsplit("/", i)[0] for p in tree_map for i in range(1, p.count("/") + 1)}


def verify_and_build_expected_tree_sha(
    main_tree: dict[str, dict[str, str]], mb_tree: dict[str, dict[str, str]], manifest: dict[str, Any],
    *, head_tree: dict[str, dict[str, str]] | None = None, expected_main_tree_sha: str = "",
) -> tuple[bool, str, str, str]:
    """Refuse 3-way merges / vanished dirs pre-merge and compute exact post-squash tree SHA-1 `T`."""
    added_or_mod, deleted, all_paths = manifest["added_or_mod"], manifest["deleted"], manifest["all_paths"]
    msg = "Loam changed the same files since this was written; please update the branch."
    if head_tree is not None and any(head_tree.get(p) != mb_tree.get(p) for p in (set(head_tree) | set(mb_tree)) - all_paths):
        return False, "tree_mismatch", "PR file list did not cover all tree differences.", ""
    if any(main_tree.get(p) != mb_tree.get(p) for p in all_paths):
        return False, "needs_update", msg, ""
    if (_parent_dirs(mb_tree) - _parent_dirs(main_tree)) & _parent_dirs(added_or_mod):
        return False, "needs_update", msg, ""
    if expected_main_tree_sha and compute_tree_sha(main_tree) != expected_main_tree_sha:
        return False, "tree_hash_mismatch", "Local tree hash self-check disagreed with git.", ""
    next_tree = dict(main_tree)
    for p in deleted:
        next_tree.pop(p, None)
    for p, exp in added_or_mod.items():
        next_tree[p] = {"mode": exp["head_mode"], "type": "blob", "sha": exp["head_blob"]}
    try:
        return True, "ok", "", compute_tree_sha(next_tree)
    except ValueError:
        return False, "needs_update", msg, ""


def _complete_after_merge(
    *, canonical: Path, hold_base: dict[str, Any], repo_slug: str, pr_number: int,
    expected_main: str, expected_tree_sha: str, expected_opener: str, merge_sha: str,
    thanks_message: str, notify_agent: str | None, result_file: str | None,
    gh_api_fn=_gh_api, notifier=_notify_hold,
) -> dict[str, Any]:
    """Verify exact post-merge tree (tip, sole parent, tree == T), fast-forward, clear hold, post thanks."""
    def _hold_mismatch(hold_state: str, code: str) -> dict[str, Any]:
        sc, told, tell_status = _safe_code(code), list(hold_base.get("told_codes") or []), ""
        if sc not in told:
            tell_status = notifier(canonical=canonical, repo_slug=repo_slug, pr_number=pr_number, code=sc,
                                   expected_main=expected_main, merge_sha=merge_sha, notify_agent=notify_agent,
                                   key_suffix=str(hold_base.get("created_at") or ""))
            told.append(sc)
        try: write_sync_hold(canonical, {**hold_base, "state": hold_state, "code": sc, "merge_sha": merge_sha, "pid": 0, "pid_start_ticks": 0, "told_codes": told})
        except OSError: pass
        out = {"ok": False, "state": "merged_sync_failed", "code": sc, "hold_written": True,
               "merged_on_github": True, "sha": merge_sha, "tell_status": tell_status,
               "message": f"Main sync hold active ({sc}) for PR #{pr_number} — inspect before clearing."}
        _write_result_file(result_file, out)
        return out

    if not SHA_RE.fullmatch(merge_sha): return _hold_mismatch("post_merge_mismatch", "missing_merge_sha")
    try:
        _fetch_origin_main(canonical)
        if _inert_rev(canonical, f"refs/remotes/origin/{MAIN}") != merge_sha: return _hold_mismatch("post_merge_mismatch", "merge_not_on_main")
        if [p.lower() for p in _inert_git(canonical, "show", "--no-patch", "--format=%P", merge_sha).stdout.split() if p] != [expected_main]: return _hold_mismatch("post_merge_mismatch", "parent_mismatch")
        if (_inert_rev(canonical, f"{merge_sha}^{{tree}}") or "") != expected_tree_sha: return _hold_mismatch("post_merge_mismatch", "tree_mismatch")
        ff = _inert_git(canonical, "merge", "--ff-only", "--no-overwrite-ignore", f"refs/remotes/origin/{MAIN}", check=False)
        if ff.returncode != 0 or _inert_rev(canonical, f"refs/heads/{MAIN}") != merge_sha: return _hold_mismatch("ff_failed", "ff_failed")
    except Exception: return _hold_mismatch("post_merge_mismatch", "post_merge_exception")  # noqa: BLE001

    clear_sync_hold_file(canonical)
    meta_note = ""
    try:
        _, mc = _gh_dict(gh_api_fn, f"repos/{repo_slug}/commits/{merge_sha}")
        gh_author = str(((mc or {}).get("author") or {}).get("login") or "").strip()
        if expected_opener and gh_author and gh_author.lower() != expected_opener.lower():
            meta_note = "squash_author_unexpected"
            notifier(canonical=canonical, repo_slug=repo_slug, pr_number=pr_number, code=meta_note,
                     expected_main=expected_main, merge_sha=merge_sha, notify_agent=notify_agent, key_suffix=merge_sha[:12])
    except Exception:  # noqa: BLE001
        pass

    comment_id, comment_err = _post_thanks(repo_slug, pr_number, thanks_message, gh_api_fn=gh_api_fn)
    out = {
        "ok": True, "state": "landed", "sha": merge_sha, "head_sha": str(hold_base.get("expected_head_sha") or ""),
        "expected_main": expected_main, "expected_tree_sha": expected_tree_sha, "pr_number": pr_number,
        "opener": expected_opener, "merged_on_github": True, "verified": True, "hold_written": False,
        "comment_id": comment_id, "comment_error": comment_err, "metadata_note": meta_note,
        "message": f"Added PR #{pr_number} on {MAIN} at {merge_sha[:10]}.",
    }
    _write_result_file(result_file, out)
    return out


def _is_definite_unmerged_status(status: int, m_data: Any, m_err: str) -> bool:
    msg = (str(m_data.get("message") or "") if isinstance(m_data, dict) else "") + " " + (m_err or "")
    return status in (405, 409, 422) or (status == 403 and "rate limit" in msg.lower())


def _check_canonical_ready(canonical: Path) -> tuple[bool, str, str, str]:
    """Reuse landing's `wt.canonical_ready` + tracked cleanliness + ahead distinction (N8)."""
    if _inert_git(canonical, "diff-index", "--quiet", "HEAD", "--", check=False).returncode != 0:
        return False, "canonical_dirty", "Canonical checkout has uncommitted tracked changes.", ""
    ready_res: dict[str, Any] = {}
    if not wt.canonical_ready(canonical, ready_res):
        detail = str(ready_res.get("detail") or "")
        if "loam-sync-hold.json" in detail: return False, "sync_hold_active", "Canonical main sync hold is active.", ""
        if ready_res.get("reason") == "canonical": return False, "canonical_not_on_main", f"Canonical checkout is not on `{MAIN}`.", ""
        if "could not fast-forward" in detail: return False, "pre_sync_failed", f"Could not fast-forward local `{MAIN}` to `origin/{MAIN}`.", ""
        return False, "main_diverged", f"Canonical `{MAIN}` is not level with `origin/{MAIN}`.", ""
    try: _fetch_origin_main(canonical)
    except Exception: return False, "git_fetch_failed", f"Could not fetch origin/{MAIN}.", ""  # noqa: BLE001
    local_main, origin_main = _inert_rev(canonical, f"refs/heads/{MAIN}"), _inert_rev(canonical, f"refs/remotes/origin/{MAIN}")
    if not local_main or not origin_main:
        return False, "main_missing", f"Could not resolve local or origin `{MAIN}`.", ""
    if local_main != origin_main:
        if _inert_git(canonical, "merge-base", "--is-ancestor", origin_main, local_main, check=False).returncode == 0:
            return False, "local_main_ahead", f"Local `{MAIN}` is ahead of `origin/{MAIN}`; push or sync before accepting.", ""
        if _inert_git(canonical, "merge-base", "--is-ancestor", local_main, origin_main, check=False).returncode != 0:
            return False, "main_diverged", f"Local `{MAIN}` diverged from `origin/{MAIN}`.", ""
        if _inert_git(canonical, "merge", "--ff-only", "--no-overwrite-ignore", f"refs/remotes/origin/{MAIN}", check=False).returncode != 0 or _inert_rev(canonical, f"refs/heads/{MAIN}") != origin_main:
            return False, "pre_sync_failed", f"Could not fast-forward local `{MAIN}` to `origin/{MAIN}`.", ""
    return True, "ok", "", origin_main


def carry_over_pr(
    pr_number: int, *, expected_head_sha: str, expected_base: str = MAIN,
    expected_diff_sha256: str | None = None, expected_title: str | None = None,
    project_name: str = "Loam", project: eng.Project | None = None,
    repo_slug: str | None = None, thanks_message: str = "",
    notify_agent: str | None = None, result_file: str | None = None,
    required_checks: tuple[str, ...] = DEFAULT_REQUIRED_CHECKS,
    config_path: Path | None = None, deny_override: list[str] | None = None,
    gh_api_fn: Callable[..., tuple[int, Any, str]] = _gh_api,
    gh_paginated_fn: Callable[..., tuple[list[dict[str, Any]], bool]] = _gh_api_paginated,
    notify_hold_fn: Callable[..., str] | None = None,
    bound_s: int = AMBIGUOUS_HOLD_BOUND_S, lock_wait_s: float = 15.0,
) -> dict[str, Any]:
    def _fail(code: str, msg: str, *, state: str = "failed", **extra: Any) -> dict[str, Any]:
        out = {"ok": False, "state": state, "code": _safe_code(code), "message": msg, **extra}
        if state in ("needs_update", "merge_uncertain"):
            _write_result_file(result_file, out)
        return out

    expected_head_sha = (expected_head_sha or "").strip().lower()
    expected_diff_sha256 = None if expected_diff_sha256 is None else str(expected_diff_sha256).strip().lower()
    expected_title = None if expected_title is None else str(expected_title).strip()
    for bad, code, msg in (
        (not accept_enabled(config_path=config_path), "accept_disabled", "Accepting outside contributions is not switched on yet (set `feedback.accept_enabled = true` in `/etc/loam/loam.toml` to enable)."),
        (not SHA_RE.fullmatch(expected_head_sha), "invalid_head_sha", "A valid 40-character --head-sha is required."),
        (expected_base != MAIN, "base_not_main", f"Only pull requests targeting `{MAIN}` can be accepted."),
        (expected_diff_sha256 is not None and not SHA256_RE.fullmatch(expected_diff_sha256), "invalid_diff_sha256", "Expected --diff-sha256 must be a valid 64-character SHA-256 hex digest."),
        (expected_title is not None and not expected_title, "missing_expected_title", "Expected PR title must not be empty."),
        (expected_title is not None and bool(detect_hidden_unicode(expected_title)), "hidden_unicode_title", "Expected PR title contains hidden or bidirectional Unicode."),
        (expected_title is not None and has_skip_ci(expected_title), "skip_ci_directive", "Expected PR title contains a skip-CI directive."),
    ):
        if bad:
            return _fail(code, msg)

    proj, canonical = _resolve_project_and_canonical(project_name, project)
    if proj.pull_request: return _fail("project_unsupported", f"Project `{proj.name}` lands via pull requests and is not supported here.")
    if wt.sync_hold_path(canonical) is None: return _fail("no_gitdir", "Canonical checkout has no gitdir.")
    if not (slug := _repo_slug(canonical, repo_slug)): return _fail("invalid_repo_slug", "Repository slug must match `owner/name`.")
    if read_sync_hold(canonical) is not None: return _fail("sync_hold_active", "Canonical main sync hold is active; inspect before accepting.")
    notifier = notify_hold_fn or _notify_hold

    try:
        with loam_lock.live(proj.live_lock, f"accept-pr:{pr_number}", wait_seconds=lock_wait_s):
            ok_r, r_code, r_msg, expected_main = _check_canonical_ready(canonical)
            if not ok_r: return _fail(r_code, r_msg)

            st, pr = _gh_dict(gh_api_fn, f"repos/{slug}/pulls/{pr_number}")
            if pr is None: return _fail("github_read_failed", f"Could not read PR #{pr_number} from GitHub (HTTP {st}).")
            ok_s, s_code, s_msg, s_state = _validate_pr_snapshot(
                pr, pr_number=pr_number, repo_slug=slug, expected_head_sha=expected_head_sha, expected_title=expected_title)
            if not ok_s: return _fail(s_code, s_msg, state=s_state or "failed")
            live_title = s_msg

            user = pr.get("user") or {}
            opener_login = _safe_login(user.get("login"))
            if not opener_login or str(user.get("type") or "").lower() == "bot" or str(user.get("login") or "").endswith("[bot]"):
                return _fail("bot_opener", f"PR #{pr_number} opener is not a human GitHub account.")

            st_cmp, cmp_data = _gh_dict(gh_api_fn, f"repos/{slug}/compare/{expected_main}...{expected_head_sha}")
            if cmp_data is None: return _fail("github_read_failed", f"Could not compare `{expected_main[:10]}...{expected_head_sha[:10]}` (HTTP {st_cmp}).")
            merge_base_sha = str(((cmp_data.get("merge_base_commit") or {}).get("sha")) or "").strip().lower()
            if not SHA_RE.fullmatch(merge_base_sha): return _fail("github_read_failed", "GitHub compare did not return a valid merge_base_commit SHA.")
            files = [f for f in (cmp_data.get("files") or []) if isinstance(f, dict)]
            reported_count = int(pr.get("changed_files") or len(files))
            if reported_count >= MAX_PR_FILES or len(files) >= MAX_PR_FILES or (pr.get("changed_files") is not None and len(files) != reported_count):
                return _fail("too_large", f"PR #{pr_number} exceeds file cap ({MAX_PR_FILES}).")

            try:
                commits_api, c_trunc = gh_paginated_fn(f"repos/{slug}/pulls/{pr_number}/commits")
                if c_trunc:
                    return _fail("too_large", f"PR #{pr_number} has too many commits to verify completely.")
                head_tree = _fetch_git_tree_map(slug, expected_head_sha, gh_api_fn=gh_api_fn)
                mb_tree = _fetch_git_tree_map(slug, merge_base_sha, gh_api_fn=gh_api_fn)
                main_tree = _local_tree_map(canonical, expected_main)
                expected_main_tree_sha = _inert_rev(canonical, f"{expected_main}^{{tree}}") or ""
                wf_runs, wf_trunc = gh_paginated_fn(f"repos/{slug}/actions/runs?head_sha={expected_head_sha}&event=pull_request", list_key="workflow_runs")
                sel_run = select_checks_workflow_run(wf_runs, head_sha=expected_head_sha)
                run_jobs, j_trunc = (gh_paginated_fn(f"repos/{slug}/actions/runs/{int(sel_run['id'])}/jobs", list_key="jobs")
                                     if (sel_run and sel_run.get("id")) else ([], False))
                if wf_trunc or j_trunc or not expected_main_tree_sha:
                    return _fail("github_read_failed", "GitHub workflow response was truncated.")
            except Exception:  # noqa: BLE001
                return _fail("github_read_failed", f"Could not inspect PR #{pr_number} metadata/checks on GitHub.")

            ok_f, f_code, f_msg, manifest = check_pr_files_and_modes(files, head_tree, mb_tree)
            if not ok_f: return _fail(f_code, f_msg)
            if expected_diff_sha256 and manifest["diff_sha256"] != expected_diff_sha256:
                return _fail("diff_mismatch", "Live PR diff digest does not match the diff served to the reader.")
            ok_tree, tree_code, tree_msg, expected_tree_sha = verify_and_build_expected_tree_sha(
                main_tree, mb_tree, manifest, head_tree=head_tree, expected_main_tree_sha=expected_main_tree_sha)
            if not ok_tree:
                return _fail(tree_code, tree_msg, state="needs_update" if tree_code == "needs_update" else "failed")
            try:
                if check_local_ignored_paths(canonical, manifest["created_paths"]):
                    return _fail("touches_local_ignored_path", f"PR #{pr_number} touches a locally ignored, excluded, or untracked path.")
            except Exception:  # noqa: BLE001
                return _fail("local_ignore_check_failed", "Could not verify local ignored paths.")
            ok_chk, chk_code, chk_msg = verify_github_checks(wf_runs, run_jobs, head_sha=expected_head_sha, required_checks=required_checks)
            if not ok_chk: return _fail(chk_code, chk_msg)

            cla_show = _inert_git(canonical, "show", f"refs/heads/{MAIN}:CLA.md", check=False)
            cla_meta = pr_terms.parse_cla_metadata(cla_show.stdout if cla_show.returncode == 0 else "")
            ok_t, t_code, t_msg, commit_title, commit_msg, _ = verify_pr_commits_and_compose_message(
                pr_number=pr_number, pr_title=live_title, opener_login=opener_login,
                pr_author_association=str(pr.get("author_association") or ""),
                base_repo=slug, head_repo=str((((pr.get("head") or {}).get("repo")) or {}).get("full_name") or ""),
                commits_api=commits_api, cla_version=cla_meta.get("version") or pr_terms.CLA_VERSION,
                cla_owner_login=cla_meta.get("owner_login"),
            )
            if not ok_t: return _fail(t_code, t_msg)
            pre_added = [(p, ln) for p, meta in manifest["added_or_mod"].items() for ln in (meta.get("added_lines") or [])]
            if _scan_text_against_deny(commit_title=commit_title, commit_message=commit_msg,
                                       paths=sorted(manifest["all_paths"]), added_lines=pre_added,
                                       canonical=canonical, deny_override=deny_override):
                return _fail("push_deny", f"PR #{pr_number} refused by push deny list.")

            st_l, lpr = _gh_dict(gh_api_fn, f"repos/{slug}/pulls/{pr_number}")
            if lpr is None:
                return _fail("github_read_failed", f"Could not recheck PR #{pr_number} before merge (HTTP {st_l}).")
            ok_l, l_code, l_msg, l_state = _validate_pr_snapshot(
                lpr, pr_number=pr_number, repo_slug=slug, expected_head_sha=expected_head_sha, expected_title=live_title, recheck=True)
            if not ok_l: return _fail(l_code, l_msg, state=l_state or "failed")
            if not accept_enabled(config_path=config_path):
                return _fail("accept_disabled", "Accepting outside contributions was switched off before merge; nothing merged.")

            now_ep = int(time.time())
            hold_base: dict[str, Any] = {
                "state": "merge_in_flight", "code": "merge_in_flight",
                "pid": os.getpid(), "pid_start_ticks": _pid_start_ticks(os.getpid()),
                "notify_agent": notify_agent or "", "repo": slug, "pr_number": pr_number,
                "expected_head_sha": expected_head_sha, "expected_main_sha": expected_main,
                "expected_tree_sha": expected_tree_sha, "expected_opener": opener_login,
                "thanks_message": (thanks_message or "").strip(), "result_file": result_file or "",
                "created_at": now_iso(), "created_epoch": now_ep,
                "resolve_deadline_epoch": now_ep + int(bound_s), "told_codes": [],
            }
            try: write_sync_hold(canonical, hold_base)
            except (OSError, RuntimeError):
                return _fail("hold_write_failed", "Could not write pre-merge sync hold; merge was NOT called.")

            def _keep_uncertain(code: str) -> dict[str, Any]:
                sc = _safe_code(code)
                try: write_sync_hold(canonical, {**hold_base, "state": "merge_uncertain", "code": sc})
                except OSError: pass
                return _fail(sc, f"Merge call for PR #{pr_number} returned an ambiguous result ({sc}); hold kept for resolver.",
                             state="merge_uncertain", hold_written=True, merged_on_github=False)

            try:
                st_m, m_data, m_err = gh_api_fn(
                    f"repos/{slug}/pulls/{pr_number}/merge", method="PUT",
                    payload={"merge_method": "squash", "sha": expected_head_sha, "commit_title": commit_title, "commit_message": commit_msg},
                )
            except Exception:  # noqa: BLE001
                return _keep_uncertain("merge_call_uncertain")

            if not (200 <= st_m < 300 and isinstance(m_data, dict) and m_data.get("merged")):
                if _is_definite_unmerged_status(st_m, m_data, m_err):
                    try:
                        _, pr_now = _gh_dict(gh_api_fn, f"repos/{slug}/pulls/{pr_number}")
                        if pr_now is not None and pr_now.get("merged") is False:
                            _fetch_origin_main(canonical)
                            if _inert_rev(canonical, f"refs/remotes/origin/{MAIN}") == expected_main:
                                clear_sync_hold_file(canonical)
                                if st_m in (405, 409) or pr_now.get("mergeable") is False or str(pr_now.get("mergeable_state") or "").lower() == "dirty":
                                    return _fail("conflict", "Loam changed in the same place. Send this pull request back to its author to update.", state="needs_update", hold_written=False)
                                return _fail(f"merge_refused_{st_m}", f"GitHub refused merge for PR #{pr_number} (HTTP {st_m}), confirmed unmerged.", hold_written=False)
                    except Exception:  # noqa: BLE001
                        pass
                return _keep_uncertain(f"merge_http_{st_m}")

            return _complete_after_merge(
                canonical=canonical, hold_base=hold_base, repo_slug=slug, pr_number=pr_number,
                expected_main=expected_main, expected_tree_sha=expected_tree_sha,
                expected_opener=opener_login, merge_sha=str(m_data.get("sha") or "").strip().lower(),
                thanks_message=thanks_message, notify_agent=notify_agent, result_file=result_file,
                gh_api_fn=gh_api_fn, notifier=notifier,
            )
    except loam_lock.Busy:
        return _fail("busy", "Another landing or accept is running right now — try again in a moment.")


def resolve_hold(
    *, project_name: str = "Loam", project: eng.Project | None = None,
    notify_agent: str | None = None, gh_api_fn: Callable[..., tuple[int, Any, str]] = _gh_api,
    notify_hold_fn: Callable[..., str] | None = None,
    now_fn: Callable[[], float] = time.time, bound_s: int = AMBIGUOUS_HOLD_BOUND_S,
) -> dict[str, Any]:
    """Finish an interrupted/ambiguous hold or ensure a terminal hold was told once. Zero I/O when clear."""
    proj, canonical = _resolve_project_and_canonical(project_name, project)
    if read_sync_hold(canonical) is None:
        return {"ok": True, "hold_active": False, "orphaned": False}
    notifier = notify_hold_fn or _notify_hold
    try:
        with loam_lock.live(proj.live_lock, "resolve-hold", wait_seconds=0):
            if (hold := read_sync_hold(canonical)) is None:
                return {"ok": True, "hold_active": False, "orphaned": False}
            if _writer_alive(hold.get("pid"), hold.get("pid_start_ticks")):
                return {"ok": True, "hold_active": True, "active_writer": True, "orphaned": False}

            state, code = str(hold.get("state") or ""), _safe_code(hold.get("code") or hold.get("state") or "orphaned_hold")
            pr_num, slug = _pos_int(hold.get("pr_number")), _safe_repo_slug(hold.get("repo"))
            expected_main = str(hold.get("expected_main_sha") or "").strip().lower()
            expected_tree = str(hold.get("expected_tree_sha") or "").strip().lower()
            target_agent = notify_agent or str(hold.get("notify_agent") or "") or None
            result_file, told = str(hold.get("result_file") or "") or None, list(hold.get("told_codes") or [])

            def _tell_once(tell_code: str, *, merge_sha: str = "", keep_hold: bool = True) -> str:
                sc = _safe_code(tell_code)
                if sc in told: return "repeat"
                st_t = notifier(canonical=canonical, repo_slug=slug, pr_number=pr_num, code=sc,
                                expected_main=expected_main, merge_sha=merge_sha,
                                notify_agent=target_agent, key_suffix=str(hold.get("created_at") or ""))
                told.append(sc)
                if keep_hold:
                    try: write_sync_hold(canonical, {**hold, "code": sc, "told_codes": told})
                    except OSError: pass
                return st_t

            if state in ("post_merge_mismatch", "ff_failed"):
                if told: return {"ok": True, "hold_active": True, "already_told": True, "orphaned": False, "code": code}
                return {"ok": True, "hold_active": True, "orphaned": True, "code": code,
                        "tell": _tell_once(code, merge_sha=str(hold.get("merge_sha") or ""))}

            if state in ("merge_in_flight", "merge_uncertain") and slug and pr_num and SHA_RE.fullmatch(expected_main) and SHA_RE.fullmatch(expected_tree):
                try: _, pr_data = _gh_dict(gh_api_fn, f"repos/{slug}/pulls/{pr_num}")
                except Exception: pr_data = None  # noqa: BLE001
                if pr_data is not None:
                    if pr_data.get("merged") is True:
                        res = _complete_after_merge(
                            canonical=canonical, hold_base=hold, repo_slug=slug, pr_number=pr_num,
                            expected_main=expected_main, expected_tree_sha=expected_tree,
                            expected_opener=_safe_login(hold.get("expected_opener")),
                            merge_sha=str(pr_data.get("merge_commit_sha") or "").strip().lower(),
                            thanks_message=str(hold.get("thanks_message") or ""),
                            notify_agent=target_agent, result_file=result_file, gh_api_fn=gh_api_fn, notifier=notifier,
                        )
                        return {"ok": res["ok"], "hold_active": bool(res.get("hold_written")), "resolved": True, "completed": res["ok"], "result": res}
                    if pr_data.get("merged") is False:
                        try:
                            _fetch_origin_main(canonical)
                            origin_now = _inert_rev(canonical, f"refs/remotes/origin/{MAIN}") or ""
                        except Exception: origin_now = ""  # noqa: BLE001
                        if origin_now and origin_now != expected_main:
                            return {"ok": True, "hold_active": True, "orphaned": True, "code": "origin_moved_unmerged",
                                    "tell": _tell_once("origin_moved_unmerged")}
                        deadline = int(hold.get("resolve_deadline_epoch") or (int(hold.get("created_epoch") or 0) + int(bound_s)))
                        if origin_now == expected_main and now_fn() >= deadline:
                            clear_sync_hold_file(canonical)
                            t_st = _tell_once("merge_unresolved_released", keep_hold=False)
                            _write_result_file(result_file, {
                                "ok": False, "state": "failed", "code": "merge_unresolved_released",
                                "message": f"Merge call for PR #{pr_num} was released unresolved after timeout.",
                                "hold_written": False, "merged_on_github": False,
                            })
                            return {"ok": True, "hold_active": False, "released_unresolved": True,
                                    "code": "merge_unresolved_released", "tell": t_st}
                        return {"ok": True, "hold_active": True, "waiting": True, "orphaned": False}

            if told: return {"ok": True, "hold_active": True, "already_told": True, "code": code}
            return {"ok": True, "hold_active": True, "orphaned": True, "pr_number": pr_num, "code": code, "tell": _tell_once(f"orphaned_{code}")}
    except loam_lock.Busy:
        return {"ok": True, "hold_active": True, "busy": True, "orphaned": False}


check_orphaned_hold = resolve_hold


def inspect_sync_hold(*, project_name: str = "Loam", project: eng.Project | None = None,
                      repo_slug: str | None = None, gh_api_fn: Callable[..., tuple[int, Any, str]] = _gh_api) -> dict[str, Any]:
    _, canonical = _resolve_project_and_canonical(project_name, project)
    hold, local_main, fetch_err = read_sync_hold(canonical), _inert_rev(canonical, f"refs/heads/{MAIN}") or "", ""
    try: _fetch_origin_main(canonical)
    except Exception: fetch_err = "fetch_failed"  # noqa: BLE001
    origin_main = _inert_rev(canonical, f"refs/remotes/origin/{MAIN}") or ""
    slug, pr_state, pr_num = _repo_slug(canonical, repo_slug or (hold or {}).get("repo")), None, _pos_int((hold or {}).get("pr_number"))
    if slug and pr_num:
        st, data = _gh_dict(gh_api_fn, f"repos/{slug}/pulls/{pr_num}")
        pr_state = ({"number": pr_num, "state": data.get("state"), "merged": bool(data.get("merged")),
                     "merge_commit_sha": data.get("merge_commit_sha"), "base_ref": (data.get("base") or {}).get("ref"),
                     "head_sha": (data.get("head") or {}).get("sha")} if data is not None else {"number": pr_num, "error": f"HTTP {st}"})
    hp = wt.sync_hold_path(canonical)
    return {"ok": True, "hold_active": hold is not None, "hold_path": str(hp) if hp else "", "hold": hold,
            "local_main": local_main, "origin_main": origin_main, "in_sync": bool(local_main and local_main == origin_main),
            "fetch_error": fetch_err, "pr_state": pr_state}


def clear_sync_hold(*, confirm_origin_main: str, reason: str = "", project_name: str = "Loam",
                    project: eng.Project | None = None) -> dict[str, Any]:
    _, canonical = _resolve_project_and_canonical(project_name, project)
    if (hold := read_sync_hold(canonical)) is None:
        return {"ok": True, "cleared": False, "message": "No sync hold is active."}
    if not SHA_RE.fullmatch(confirm := str(confirm_origin_main or "").strip().lower()):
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
    for fl in ("--head-sha", "--confirm-origin-main", "--reason", "--thanks"): ap.add_argument(fl, default="")
    for fl in ("--diff-sha256", "--expected-title", "--repo", "--notify-agent", "--result-file"): ap.add_argument(fl, default=None)
    ap.add_argument("--pr", type=int); ap.add_argument("--base", default=MAIN); ap.add_argument("--project", default="Loam")
    for fl in ("--inspect-hold", "--check-hold", "--clear-hold"): ap.add_argument(fl, action="store_true")
    args = ap.parse_args(argv)
    if args.inspect_hold: res = inspect_sync_hold(project_name=args.project, repo_slug=args.repo)
    elif args.check_hold: res = resolve_hold(project_name=args.project, notify_agent=args.notify_agent)
    elif args.clear_hold: res = clear_sync_hold(confirm_origin_main=args.confirm_origin_main, reason=args.reason, project_name=args.project)
    elif args.pr:
        res = carry_over_pr(
            args.pr, expected_head_sha=args.head_sha, expected_base=args.base,
            expected_diff_sha256="" if args.diff_sha256 is None else args.diff_sha256,
            expected_title="" if args.expected_title is None else args.expected_title,
            project_name=args.project, repo_slug=args.repo, thanks_message=args.thanks,
            notify_agent=args.notify_agent, result_file=args.result_file,
        )
    else:
        ap.error("Specify --pr <N> --head-sha <SHA> --diff-sha256 <SHA256> --expected-title <TITLE>, --inspect-hold, --check-hold, or --clear-hold.")
        return 2
    print(json.dumps(res, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
