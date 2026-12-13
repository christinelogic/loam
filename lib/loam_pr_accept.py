#!/usr/bin/env python3
"""Carry an accepted outside PR into Loam via GitHub squash merge — zero on-box PR execution.

- Canonical is always `wt.canonical(project)` (repo root, never `engineer/`); holds live
  only in the real gitdir (`wt.sync_hold_path`).
- Single merge base & zero 3-way merges: pre-merge refuses shallow checkouts, proves
  `merge_base` is the unique merge base of `expected_main` and `expected_head_sha` (complete
  commits list <= 250, `head` in PR commits, `merge_base <= expected_main`, no PR commit
  `<= expected_main`, every PR commit has >=1 parent in PR or `<= merge_base`, and
  `merge_base` is reached from `head`), refuses CR/CRLF, non-UTF-8, non-printable controls,
  and invisible/hidden Unicode in filenames or patches (verifying `^@`/`^[` against raw git
  blobs), checks disk collisions and kind swaps, verifies `main` touched neither any PR path
  nor any parent dir of PR files, self-checks `compute_tree_sha(main_tree) == expected_main^{tree}`,
  and computes tree `T`.
- One idempotent settle function (`_settle_hold_locked`) finishes every merge (direct and
  sweep): only wrong parent/tree on this PR's merge commit or `ff_failed` is terminal;
  order is verify -> fast-forward -> metadata -> thanks (bounded, never twice) -> result ->
  clear hold last. Definite 4xx confirmed unmerged clear at once; unmerged 5xx/timeouts
  release once after `AMBIGUOUS_HOLD_BOUND_S` (600 s); fetch/GitHub/replica waits tell once
  past the bound (`overdue=True`) and keep waiting without releasing unverified state.
- Zero contributor-chosen text in holds, refusals, job messages, or facts.
"""
from __future__ import annotations

import argparse, base64, hashlib, json, os, re, stat, subprocess, time, tomllib, unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import loam_pr_terms as pr_terms

MAIN = "main"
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
_INVISIBLE_CP = frozenset({0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x180B, 0x180C, 0x180D, 0x180E, 0x180F, 0x2800, 0x3164, 0xFFA0})
MAX_PR_FILES, MAX_PR_COMMITS, MAX_PR_PATCH_BYTES = 300, 250, 400 * 1024
GITHUB_TIMEOUT_S, THANKS_TIMEOUT_S, INERT_GIT_TIMEOUT_S = 60, 15, 60
AMBIGUOUS_HOLD_BOUND_S, MAX_MERGE_RETRIES = 600, 2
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
    "engineer/CLAUDE.md", "engineer/role.md", "engineer/project.md", "engineer/agent.json", "engineer/.claude",
    "reviewer/CLAUDE.md", "reviewer/agent.json", "reviewer/.mcp.json", "reviewer/.claude/settings.json",
    "app/CLAUDE.md", "app/role.md", "app/project.md", "app/.claude",
)


def _rt():
    """Lazy runtime imports so pure validators can be imported in standalone tests without LOAM_CONFIG."""
    import loam_config as lc, loam_engineer as eng, loam_lock, loam_worktree as wt  # noqa: PLC0415
    return lc, eng, loam_lock, wt

now_iso = lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
_safe_code = lambda c: re.sub(r"[^a-zA-Z0-9_.-]", "_", str(c or "unknown"))[:60] or "unknown"
_safe_repo_slug = lambda s: str(s or "").strip() if REPO_SLUG_RE.fullmatch(str(s or "").strip()) else ""
_safe_login = lambda s: str(s or "").strip() if LOGIN_RE.fullmatch(str(s or "").strip()) else ""
_pos_int = lambda v: v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0
has_skip_ci = lambda text: bool(text and SKIP_CI_RE.search(text))
_norm_path = lambda p: re.sub(r"^(?:\./)+", "", str(p or "").replace("\\", "/")).lstrip("/")
is_github_path = lambda p: (low := _norm_path(p).lower()) == ".github" or low.startswith(".github/") or "/.github/" in low or low.endswith("/.github")
is_gitattributes_path = lambda p: bool(n := _norm_path(p).rstrip("/")) and n.rsplit("/", 1)[-1].lower() == ".gitattributes"
is_gitignore_path = lambda p: bool(n := _norm_path(p).rstrip("/")) and n.rsplit("/", 1)[-1].lower() == ".gitignore"
is_per_install_harness_path = lambda p: bool(n := _norm_path(p).rstrip("/")) and any(n == h.rstrip("/") or n.startswith(h.rstrip("/") + "/") for h in PER_INSTALL_HARNESS_PATHS)


def accept_enabled() -> bool:
    """True iff `[feedback] accept_enabled = true` in `DEFAULT_CONFIG_PATH` (ignores env vars)."""
    try:
        fb = tomllib.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8")).get("feedback")
        return isinstance(fb, dict) and fb.get("accept_enabled") is True
    except (OSError, tomllib.TOMLDecodeError):
        return False


def _extract_added_lines(patch: str) -> list[str]:
    """Strictly parse `@@ -a,b +c,d @@` hunks (LF-only); raise ValueError on unaccounted lines or count mismatch."""
    if not patch: return []
    added, old_rem, new_rem, saw_hunk = [], 0, 0, False
    for line in (patch[:-1] if patch.endswith("\n") else patch).split("\n"):
        if line.startswith("\\"):
            if not saw_hunk: raise ValueError("no_hunk_header")
            continue
        if old_rem == 0 and new_rem == 0:
            if not (m := HUNK_RE.match(line)): raise ValueError("unaccounted_patch_line")
            old_rem, new_rem, saw_hunk = (1 if m.group(2) is None else int(m.group(2))), (1 if m.group(4) is None else int(m.group(4))), True
        elif line.startswith("+"):
            if new_rem <= 0: raise ValueError("hunk_new_overflow")
            added.append(line[1:]); new_rem -= 1
        elif line.startswith("-"):
            if old_rem <= 0: raise ValueError("hunk_old_overflow")
            old_rem -= 1
        elif line.startswith(" ") or line == "":
            if old_rem <= 0 or new_rem <= 0: raise ValueError("hunk_ctx_overflow")
            old_rem -= 1; new_rem -= 1
        else: raise ValueError("invalid_hunk_prefix")
    if not saw_hunk or old_rem != 0 or new_rem != 0: raise ValueError("hunk_count_mismatch")
    return added


def _is_disallowed_char(ch: str, *, allow_tab_lf: bool = True, allow_cr: bool = False) -> bool:
    """True iff `ch` is non-printable, CR (unless allowed), control, format/bidi, or invisible filler/VS."""
    if ch == "\r": return not allow_cr
    if ch in ("\t", "\n"): return not allow_tab_lf
    if ch == "\ufffd": return True
    cp = ord(ch)
    if cp in _INVISIBLE_CP or 0xFE00 <= cp <= 0xFE0F or 0xE0100 <= cp <= 0xE01EF: return True
    cat = unicodedata.category(ch)
    return cat in ("Cc", "Cf", "Zl", "Zp", "Cs", "Co", "Cn") or (cat == "Zs" and ch != " ")


def find_disallowed_chars(text: str, *, allow_tab_lf: bool = True, allow_cr: bool = False) -> list[str]:
    """Return sorted unique `U+XXXX` codes for every disallowed character in `text`."""
    if not text: return []
    return sorted({f"U+{ord(ch):04X}" for ch in text if _is_disallowed_char(ch, allow_tab_lf=allow_tab_lf, allow_cr=allow_cr)})


def detect_hidden_unicode(text: str, *, allow_tab_lf: bool = False, allow_cr: bool = False) -> list[str]:
    """Shared detector for disallowed control/invisible/bidirectional characters."""
    return find_disallowed_chars(text, allow_tab_lf=allow_tab_lf, allow_cr=allow_cr)


def check_raw_blob_bytes(raw: bytes) -> tuple[bool, str, str]:
    """Verify raw blob bytes when a JSON patch contains `^@` or `^[` caret escapes (Q1-a/F6)."""
    if b"\x00" in raw: return False, "binary_or_incomplete", "Includes a file containing a NUL byte."
    try: txt = raw.decode("utf-8")
    except UnicodeDecodeError: return False, "unsupported_patch_encoding", "File contains invalid UTF-8 bytes."
    if "\r" in txt: return False, "crlf_line_endings", "Contains Windows (CR/CRLF) line endings — convert files to LF (Unix) line endings and push again."
    if find_disallowed_chars(txt, allow_tab_lf=True, allow_cr=False):
        return False, "unsupported_patch_encoding", "File contains non-printable control or invisible Unicode characters."
    return True, "ok", ""


def check_pr_files_and_modes(
    files: list[dict[str, Any]], head_tree: dict[str, dict[str, str]], base_tree: dict[str, dict[str, str]],
    *, max_files: int = MAX_PR_FILES, max_patch_bytes: int = MAX_PR_PATCH_BYTES,
) -> tuple[bool, str, str, dict[str, Any]]:
    """Validate touched files/modes/encodings (N8, N10, S4, F6, Q1-a, `.gitignore`) and build diff manifest."""
    if not files: return False, "empty_pr", "Pull request changes no files.", {}
    if len(files) > max_files: return False, "too_large", f"Pull request exceeds {max_files}-file limit.", {}
    total_patch_bytes, manifest_files, added_or_mod, deleted, non_deleted, raw_blob_suspects = 0, [], {}, set(), [], []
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
            if any(ch in p for ch in ("\x00", "\r", "\n", "\t", "\ufffd")): return False, "unsupported_filename", "Unsupported filename characters.", {}
            if find_disallowed_chars(p, allow_tab_lf=False, allow_cr=False): return False, "hidden_unicode_content", "PR filename contains non-printable or invisible Unicode characters.", {}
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
        if patch_str:
            if "\r" in patch_str:
                return False, "crlf_line_endings", "Contains Windows (CR/CRLF) line endings — convert files to LF (Unix) line endings and push again.", {}
            if "\x00" in patch_str or "\ufffd" in patch_str:
                return False, "unsupported_patch_encoding", "PR diff patch contains invalid UTF-8 or NUL bytes.", {}
            bad_chars = [ch for ch in patch_str if _is_disallowed_char(ch, allow_tab_lf=True, allow_cr=False)]
            if bad_chars:
                if any(unicodedata.category(ch) == "Cc" for ch in bad_chars):
                    return False, "unsupported_patch_encoding", "PR diff patch contains non-printable control characters.", {}
                return False, "hidden_unicode_content", "PR diff patch contains hidden, invisible, or bidirectional Unicode characters.", {}
        total_patch_bytes += len(patch_str.encode("utf-8", errors="replace"))
        if total_patch_bytes > max_patch_bytes: return False, "too_large", f"Diff exceeds {max_patch_bytes // 1024} KiB cap.", {}
        try: added_lines = _extract_added_lines(patch_str) if patch_str else []
        except ValueError: return False, "invalid_patch", "PR diff patch could not be parsed cleanly.", {}
        if status == "removed":
            if head_ent is not None: return False, "tree_mismatch", "Removed file still exists in head tree.", {}
            if ("^@" in patch_str or "^[" in patch_str) and SHA_RE.fullmatch(base_blob):
                raw_blob_suspects.append((fn, base_blob))
            deleted.add(fn)
        else:
            if not head_ent or head_mode not in ALLOWED_FILE_MODES or not SHA_RE.fullmatch(head_blob):
                return False, "unsupported_file_mode", "Unsupported file mode.", {}
            non_deleted.append(fn)
            if "^@" in patch_str or "^[" in patch_str: raw_blob_suspects.append((fn, head_blob))
            if status == "renamed" and prev and prev != fn: deleted.add(prev)
            added_or_mod[fn] = {"status": status, "previous_filename": prev, "head_mode": head_mode,
                                "head_blob": head_blob, "added_lines": added_lines}
        manifest_files.append({"filename": fn, "previous_filename": prev, "status": status,
                               "head_mode": head_mode, "head_blob": head_blob, "patch": patch_str})
    deleted -= set(added_or_mod)
    manifest_files.sort(key=lambda r: (r["filename"], r["previous_filename"]))
    diff_sha256 = hashlib.sha256(json.dumps(manifest_files, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    return True, "ok", "", {
        "diff_sha256": diff_sha256, "files": manifest_files, "added_or_mod": added_or_mod,
        "deleted": deleted, "created_paths": sorted(set(non_deleted)),
        "all_paths": set(added_or_mod) | deleted, "total_patch_bytes": total_patch_bytes,
        "raw_blob_suspects": raw_blob_suspects,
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
    """Return any path ignored/excluded, colliding with disk/untracked/dir, or blocked by a non-dir parent (S4)."""
    clean = [_norm_path(p) for p in paths if _norm_path(p)]
    if not clean: return []
    hits, seen = [], set()
    for p in clean:
        if p in seen: continue
        parent_blocked = False
        for i in range(1, p.count("/") + 1):
            try:
                if not stat.S_ISDIR(os.lstat(canonical / p.rsplit("/", i)[0]).st_mode):
                    parent_blocked = True; break
            except FileNotFoundError: pass
            except OSError: parent_blocked = True; break
        if parent_blocked:
            hits.append(p); seen.add(p); continue
        try:
            st_p = os.lstat(canonical / p)
            is_dir, exists = stat.S_ISDIR(st_p.st_mode), True
        except FileNotFoundError: is_dir, exists = False, False
        except OSError: hits.append(p); seen.add(p); continue
        if is_dir or (exists and _inert_git(canonical, "ls-files", "--error-unmatch", "--", p, check=False).returncode != 0):
            hits.append(p); seen.add(p)
    rem = [p for p in clean if p not in seen]
    if rem:
        ci = _inert_git(canonical, "check-ignore", "--no-index", "-z", "--stdin", check=False, text=False,
                        input_bytes=b"\x00".join(p.encode("utf-8", errors="surrogateescape") for p in rem) + b"\x00")
        if ci.returncode not in (0, 1): raise RuntimeError(f"git check-ignore failed (rc={ci.returncode})")
        for raw in (ci.stdout.split(b"\x00") if ci.returncode == 0 and ci.stdout else ()):
            if raw and (mp := _norm_path(raw.decode("utf-8", errors="surrogateescape"))) and mp not in seen:
                hits.append(mp); seen.add(mp)
    return hits


def _gh_api(endpoint: str, *, method: str = "GET", payload: dict[str, Any] | None = None,
            timeout: int | None = None) -> tuple[int, Any, str]:
    t = GITHUB_TIMEOUT_S if timeout is None else timeout
    argv = ["gh", "api", "--include", "-X", method, endpoint] + (["--input", "-"] if payload is not None else [])
    try:
        p = subprocess.run(argv, input=json.dumps(payload).encode("utf-8") if payload is not None else None,
                           capture_output=True, timeout=t, check=False)
    except subprocess.TimeoutExpired:
        return 0, None, "gh api timed out"
    except OSError as exc:
        return 0, None, f"gh unavailable: {type(exc).__name__}"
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


def _gh_dict(endpoint: str, *, timeout: int = GITHUB_TIMEOUT_S) -> tuple[int, dict[str, Any] | None]:
    st, data, _ = _gh_api(endpoint, timeout=timeout)
    return st, data if (200 <= st < 300 and isinstance(data, dict)) else None


def _fetch_git_tree_map(repo_slug: str, sha: str) -> dict[str, dict[str, str]]:
    _, data = _gh_dict(f"repos/{repo_slug}/git/trees/{sha}?recursive=1")
    if data is None or data.get("truncated"): raise RuntimeError(f"GitHub tree {sha[:10]} unavailable or truncated")
    return {
        str(e["path"]): {"mode": str(e.get("mode") or ""), "type": str(e.get("type") or ""), "sha": str(e.get("sha") or "")}
        for e in (data.get("tree") or []) if isinstance(e, dict) and e.get("path") and str(e.get("type") or "") != "tree"
    }


def select_checks_workflow_run(workflow_runs: list[dict[str, Any]], *, head_sha: str,
                               workflow_path: str = REQUIRED_WORKFLOW_PATH) -> dict[str, Any] | None:
    """Newest `checks.yml` `pull_request` run with exact non-empty `head_sha`, sorted by `(id, run_attempt)`."""
    want_sha, want_path = head_sha.strip().lower(), workflow_path.strip().lower()
    if not want_sha: return None
    matches = [
        wr for wr in workflow_runs if isinstance(wr, dict)
        and str(wr.get("path") or "").strip().lower() == want_path
        and str(wr.get("event") or "").strip().lower() == "pull_request"
        and str(wr.get("head_sha") or "").strip().lower() == want_sha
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
    if failed: return False, "checks_failed", "Required GitHub Actions checks failed."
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
        if find_disallowed_chars(msg, allow_tab_lf=True, allow_cr=True):
            return False, "hidden_unicode_content", "PR commit message contains non-printable or invisible Unicode.", "", "", []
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
                            added_lines: list[tuple[str, str]], canonical: Path) -> list[str]:
    _, _, _, wt = _rt()
    big, allows, problems = wt.deny_rules(canonical)
    hits = list(problems)
    if big is None: return hits
    if big.search(f"{commit_title}\n{commit_message}"): hits.append("commit_message_denied")
    if any(big.search(p) for p in paths): hits.append("path_denied")
    if any(big.search(ln) and not any(ap == p and rx.search(ln) for ap, rx in allows) for p, ln in added_lines):
        hits.append("added_line_denied")
    return hits


def _pid_start_ticks(pid: int) -> int | None:
    try:
        raw = Path(f"/proc/{int(pid)}/stat").read_text(encoding="utf-8", errors="replace")
        rest = raw[raw.rfind(")") + 2:].split() if ")" in raw else []
        return int(rest[19]) if len(rest) > 19 else None
    except (OSError, ValueError): return None


def _writer_alive(pid: Any, expected_start_ticks: Any) -> bool:
    try: return (p := int(pid)) > 0 and (want := int(expected_start_ticks)) >= 0 and _pid_start_ticks(p) == want
    except (TypeError, ValueError): return False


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
    _, _, _, wt = _rt()
    if (hold := wt.sync_hold_path(canonical)) is None: raise RuntimeError("Canonical checkout has no gitdir.")
    clean = {k: v for k, v in payload.items() if k != "message"}
    if "code" in clean: clean["code"] = _safe_code(clean["code"])
    if "repo" in clean: clean["repo"] = _safe_repo_slug(clean["repo"])
    return _atomic_write_json(hold, {**clean, "updated_at": now_iso()})


def clear_sync_hold_file(canonical: Path) -> bool:
    _, _, _, wt = _rt()
    if (hold := wt.sync_hold_path(canonical)) is not None and hold.is_file():
        hold.unlink(); return True
    return False


def read_sync_hold(canonical: Path) -> dict[str, Any] | None:
    _, _, _, wt = _rt()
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
    _, _, _, wt = _rt()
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


def _resolve_project_and_canonical(project_name: str = "Loam") -> tuple[Any, Path]:
    _, eng, _, wt = _rt()
    proj = eng.resolve_project(project_name)
    return proj, wt.canonical(proj).resolve()


def _repo_slug(canonical: Path, explicit: str | None) -> str:
    if explicit is not None and str(explicit).strip(): return _safe_repo_slug(explicit)
    m = re.search(r"[:/]([^/:]+/[^/]+?)(?:\.git)?$", _inert_git(canonical, "remote", "get-url", "origin", check=False).stdout.strip())
    return _safe_repo_slug(m.group(1)) if m else "loamhq/loam"


def _post_thanks(repo_slug: str, pr_number: int, message: str) -> tuple[int | None, str]:
    if not (body := (message or "").strip()): return None, ""
    st, data, err = _gh_api(f"repos/{repo_slug}/issues/{pr_number}/comments", method="POST", payload={"body": body}, timeout=THANKS_TIMEOUT_S)
    if 200 <= st < 300 and isinstance(data, dict): return data.get("id"), ""
    return None, ("thanks_timeout" if (st == 0 and "timed out" in (err or "").lower()) else f"HTTP {st}")


def _find_existing_thanks(repo_slug: str, pr_number: int, message: str, *, since_epoch: int = 0) -> tuple[bool, int | None]:
    want = (message or "").strip()
    ep = f"repos/{repo_slug}/issues/{pr_number}/comments"
    if since_epoch > 0:
        since_iso = datetime.fromtimestamp(max(0, since_epoch - 60), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        ep = f"{ep}?since={since_iso}"
    try: items, trunc = _gh_api_paginated(ep, max_pages=10, timeout=THANKS_TIMEOUT_S)
    except RuntimeError: return False, None
    for c in reversed(items):
        if str(c.get("body") or "").strip() == want: return True, c.get("id")
    return (False, None) if trunc else (True, None)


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
        if bad: return False, code, msg, st
    return True, "ok", live_title, ""


def _local_tree_map(repo: Path, ref: str) -> dict[str, dict[str, str]]:
    """Read full flat leaf tree map from inert local git (`git ls-tree -r -z`)."""
    out: dict[str, dict[str, str]] = {}
    for rec in (_inert_git(repo, "ls-tree", "-r", "-z", ref, text=False).stdout or b"").split(b"\x00"):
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


def verify_single_merge_base(canonical: Path, expected_main: str, expected_head_sha: str,
                             merge_base_sha: str, commits_api: list[dict[str, Any]]) -> tuple[bool, str, str]:
    """Prove `merge_base_sha` is the unique merge base of `expected_main` and `expected_head_sha` (S1, F1)."""
    msg = "Loam changed in ways that require updating this branch before accepting; please update the branch."
    is_anc = lambda a, b: _inert_git(canonical, "merge-base", "--is-ancestor", a, b, check=False).returncode == 0
    parents_by_sha: dict[str, list[str]] = {}
    for c in commits_api:
        s = str(c.get("sha") or "").strip().lower()
        ps = [str((p or {}).get("sha") or "").strip().lower() for p in (c.get("parents") or []) if isinstance(p, dict)]
        if not SHA_RE.fullmatch(s) or not ps or any(not SHA_RE.fullmatch(p) for p in ps):
            return False, "needs_update", msg
        parents_by_sha[s] = ps
    if expected_head_sha not in parents_by_sha or not is_anc(merge_base_sha, expected_main):
        return False, "needs_update", msg
    anc_cache: dict[str, bool] = {}
    for s, ps in parents_by_sha.items():
        if is_anc(s, expected_main): return False, "needs_update", msg
        for p in ps:
            if p in parents_by_sha: continue
            if p not in anc_cache: anc_cache[p] = is_anc(p, merge_base_sha)
            if not anc_cache[p]: return False, "needs_update", msg
    seen, stack, saw_mb = {expected_head_sha}, [expected_head_sha], False
    while stack:
        for p in parents_by_sha[stack.pop()]:
            if p == merge_base_sha: saw_mb = True
            elif p in parents_by_sha and p not in seen: seen.add(p); stack.append(p)
    return (True, "ok", "") if saw_mb else (False, "needs_update", msg)


def verify_and_build_expected_tree_sha(
    main_tree: dict[str, dict[str, str]], mb_tree: dict[str, dict[str, str]], manifest: dict[str, Any],
    *, head_tree: dict[str, dict[str, str]] | None = None, expected_main_tree_sha: str = "",
) -> tuple[bool, str, str, str]:
    """Refuse 3-way merges, kind swaps, or vanished dirs pre-merge and compute exact tree SHA-1 `T`."""
    added_or_mod, deleted, all_paths = manifest["added_or_mod"], manifest["deleted"], manifest["all_paths"]
    msg = "Loam changed the same files since this was written; please update the branch."
    if head_tree is not None and any(head_tree.get(p) != mb_tree.get(p) for p in (set(head_tree) | set(mb_tree)) - all_paths):
        return False, "tree_mismatch", "PR file list did not cover all tree differences.", ""
    if any(main_tree.get(p) != mb_tree.get(p) for p in all_paths): return False, "needs_update", msg, ""
    if (_parent_dirs(mb_tree) - _parent_dirs(main_tree)) & _parent_dirs(added_or_mod): return False, "needs_update", msg, ""
    if expected_main_tree_sha and compute_tree_sha(main_tree) != expected_main_tree_sha:
        return False, "tree_hash_mismatch", "Local tree hash self-check disagreed with git.", ""
    next_tree = {k: v for k, v in main_tree.items() if k not in deleted}
    for p, exp in added_or_mod.items(): next_tree[p] = {"mode": exp["head_mode"], "type": "blob", "sha": exp["head_blob"]}
    next_dirs = _parent_dirs(next_tree)
    if (set(next_tree) & _parent_dirs(mb_tree)) or (set(mb_tree) & next_dirs):
        return False, "path_kind_change", "Pull request changes a file into a directory or vice versa.", ""
    if (set(next_tree) & _parent_dirs(main_tree)) or (set(main_tree) & next_dirs): return False, "needs_update", msg, ""
    try: return True, "ok", "", compute_tree_sha(next_tree)
    except ValueError: return False, "needs_update", msg, ""


def _settle_hold_locked(canonical: Path, hold: dict[str, Any], *, notify_agent: str | None = None) -> dict[str, Any]:
    """One idempotent settle function shared by direct accept and the 5-minute sweep (S2, S3, S7).

    Order: verify (from origin/main tip) -> fast-forward -> metadata -> thanks (bounded, never
    twice) -> write result -> clear hold last. Only wrong parent/tree or `ff_failed` is terminal.
    """
    h, state = dict(hold), str(hold.get("state") or "")
    code, pr_num, slug = _safe_code(h.get("code") or state or "orphaned_hold"), _pos_int(h.get("pr_number")), _safe_repo_slug(h.get("repo"))
    expected_main, expected_tree = str(h.get("expected_main_sha") or "").strip().lower(), str(h.get("expected_tree_sha") or "").strip().lower()
    expected_opener, thanks_msg = _safe_login(h.get("expected_opener")), str(h.get("thanks_message") or "").strip()
    target_agent, result_file, told = (notify_agent or str(h.get("notify_agent") or "") or None), (str(h.get("result_file") or "") or None), list(h.get("told_codes") or [])

    def _save(patch: dict[str, Any]) -> None:
        h.update(patch)
        try: write_sync_hold(canonical, h)
        except OSError: pass

    def _tell_once(tell_code: str, *, merge_sha: str = "", persist: bool = True) -> str:
        sc = _safe_code(tell_code)
        if sc in told: return "repeat"
        st_t = _notify_hold(canonical=canonical, repo_slug=slug, pr_number=pr_num, code=sc, expected_main=expected_main,
                            merge_sha=merge_sha, notify_agent=target_agent, key_suffix=str(h.get("created_at") or ""))
        if st_t in ("told", "repeat"):
            told.append(sc)
            if target_agent: h["notify_agent"] = target_agent
        if persist: _save({"code": sc, "pid": 0, "pid_start_ticks": 0, "told_codes": told})
        return st_t

    def _terminal(hold_state: str, err_code: str, merge_sha: str = "") -> dict[str, Any]:
        sc = _safe_code(err_code)
        st_t = _tell_once(sc, merge_sha=merge_sha, persist=False)
        _save({"state": hold_state, "code": sc, "merge_sha": merge_sha, "pid": 0, "pid_start_ticks": 0, "told_codes": told})
        out = {"ok": False, "state": "merged_sync_failed", "code": sc, "hold_written": True, "hold_active": True,
               "merged_on_github": True, "sha": merge_sha, "tell_status": st_t,
               "message": f"Main sync hold active ({sc}) for PR #{pr_num} — inspect before clearing."}
        _write_result_file(result_file, out); return out

    def _waiting(wait_code: str, *, allow_overdue_tell: bool = True) -> dict[str, Any]:
        sc = _safe_code(wait_code)
        dl = int(h.get("resolve_deadline_epoch") or (int(h.get("created_epoch") or 0) + AMBIGUOUS_HOLD_BOUND_S))
        overdue = bool(allow_overdue_tell and time.time() >= dl)
        t_st = _tell_once(sc, merge_sha=str(h.get("merge_sha") or ""), persist=False) if overdue else ""
        _save({"state": "merge_uncertain", "code": sc, "overdue": overdue, "pid": 0, "pid_start_ticks": 0, "told_codes": told})
        out = {"ok": False, "state": "merge_uncertain", "code": sc, "hold_written": True, "hold_active": True,
               "waiting": True, "overdue": overdue, "orphaned": False, "merged_on_github": False,
               **({"tell_status": t_st} if t_st else {}),
               "message": (f"Waiting past bound to finish settling PR #{pr_num} ({sc}) — inspect with --inspect-hold."
                           if overdue else f"Waiting to finish settling PR #{pr_num} ({sc}).")}
        _write_result_file(result_file, out); return out

    def _maybe_release(wait_code: str) -> dict[str, Any]:
        if time.time() < int(h.get("resolve_deadline_epoch") or (int(h.get("created_epoch") or 0) + AMBIGUOUS_HOLD_BOUND_S)):
            return _waiting(wait_code, allow_overdue_tell=False)
        _write_result_file(result_file, {"ok": False, "state": "failed", "code": "merge_unresolved_released",
                                         "message": f"Merge call for PR #{pr_num} was released unresolved after timeout.",
                                         "hold_written": False, "merged_on_github": False})
        t_st = _tell_once("merge_unresolved_released", persist=False)
        clear_sync_hold_file(canonical)
        return {"ok": True, "hold_active": False, "released_unresolved": True, "code": "merge_unresolved_released", "tell": t_st}

    if state in ("post_merge_mismatch", "ff_failed"):
        return ({"ok": True, "hold_active": True, "already_told": True, "orphaned": False, "code": code} if code in told
                else {"ok": True, "hold_active": True, "orphaned": False, "code": code, "tell": _tell_once(code, merge_sha=str(h.get("merge_sha") or ""))})
    if state not in ("merge_in_flight", "merge_uncertain") or not (slug and pr_num and SHA_RE.fullmatch(expected_main) and SHA_RE.fullmatch(expected_tree)):
        return ({"ok": True, "hold_active": True, "already_told": True, "orphaned": False, "code": code} if told
                else {"ok": True, "hold_active": True, "orphaned": True, "pr_number": pr_num, "code": code, "tell": _tell_once(f"orphaned_{code}")})

    cand_sha = str(h.get("verified_sha") or "").strip().lower() if h.get("ff_done") else ""
    if not SHA_RE.fullmatch(cand_sha):
        try: _fetch_origin_main(canonical)
        except Exception: return _waiting("fetch_pending")  # noqa: BLE001
        origin_tip, recorded_sha = (_inert_rev(canonical, f"refs/remotes/origin/{MAIN}") or ""), str(h.get("merge_sha") or "").strip().lower()
        if not origin_tip: return _waiting("fetch_pending")
        if SHA_RE.fullmatch(recorded_sha):
            if origin_tip == expected_main or not _inert_rev(canonical, f"{recorded_sha}^{{commit}}"): return _waiting("merge_tip_pending")
            cand_sha = recorded_sha
        else:
            _, pr_data = _gh_dict(f"repos/{slug}/pulls/{pr_num}")
            if pr_data is None: return _waiting("github_unreachable")
            if pr_data.get("merged") is False: return _maybe_release(code if origin_tip == expected_main else "origin_moved_pending")
            if pr_data.get("merged") is not True or origin_tip == expected_main: return _waiting("merge_tip_pending" if pr_data.get("merged") is True else code)
            cand_sha, mc = origin_tip, str(pr_data.get("merge_commit_sha") or "").strip().lower()
            if [p.lower() for p in _inert_git(canonical, "show", "--no-patch", "--format=%P", origin_tip).stdout.split() if p] != [expected_main] and SHA_RE.fullmatch(mc) and _inert_rev(canonical, f"{mc}^{{commit}}"):
                cand_sha = mc
        if [p.lower() for p in _inert_git(canonical, "show", "--no-patch", "--format=%P", cand_sha).stdout.split() if p] != [expected_main]:
            return _terminal("post_merge_mismatch", "parent_mismatch", cand_sha)
        if (_inert_rev(canonical, f"{cand_sha}^{{tree}}") or "") != expected_tree: return _terminal("post_merge_mismatch", "tree_mismatch", cand_sha)
        if _inert_rev(canonical, f"refs/heads/{MAIN}") != cand_sha:
            ff = _inert_git(canonical, "merge", "--ff-only", "--no-overwrite-ignore", cand_sha, check=False)
            if ff.returncode != 0 or _inert_rev(canonical, f"refs/heads/{MAIN}") != cand_sha: return _terminal("ff_failed", "ff_failed", cand_sha)
        _save({"verified_sha": cand_sha, "merge_sha": cand_sha, "ff_done": True})

    if not h.get("meta_checked"):
        meta_note = ""
        try:
            _, mc = _gh_dict(f"repos/{slug}/commits/{cand_sha}", timeout=10)
            gh_author = str(((mc or {}).get("author") or {}).get("login") or "").strip()
            if expected_opener and gh_author and gh_author.lower() != expected_opener.lower():
                meta_note = "squash_author_unexpected"
                _notify_hold(canonical=canonical, repo_slug=slug, pr_number=pr_num, code=meta_note,
                             expected_main=expected_main, merge_sha=cand_sha, notify_agent=target_agent, key_suffix=cand_sha[:12])
        except Exception: pass  # noqa: BLE001
        _save({"meta_checked": True, "meta_note": meta_note})

    comment_id, comment_err = h.get("thanks_comment_id"), str(h.get("thanks_error") or "")
    if thanks_msg and comment_id is None and not comment_err:
        if h.get("thanks_attempted"):
            ok_chk, found_id = _find_existing_thanks(slug, pr_num, thanks_msg, since_epoch=int(h.get("created_epoch") or 0))
            comment_id, comment_err = (found_id, "") if (ok_chk and found_id is not None) else (_post_thanks(slug, pr_num, thanks_msg) if ok_chk else (None, "thanks_uncertain"))
        else:
            _save({"thanks_attempted": True})
            comment_id, comment_err = _post_thanks(slug, pr_num, thanks_msg)
        _save({"thanks_comment_id": comment_id, "thanks_error": comment_err})

    out = {"ok": True, "state": "landed", "sha": cand_sha, "head_sha": str(h.get("expected_head_sha") or ""),
           "expected_main": expected_main, "expected_tree_sha": expected_tree, "pr_number": pr_num,
           "opener": expected_opener, "merged_on_github": True, "verified": True, "hold_written": False,
           "comment_id": comment_id, "comment_error": comment_err, "metadata_note": str(h.get("meta_note") or ""),
           "message": f"Added PR #{pr_num} on {MAIN} at {cand_sha[:10]}." + (f" (Thanks uncertain: {comment_err}.)" if comment_err else "")}
    _write_result_file(result_file, out)
    clear_sync_hold_file(canonical)
    return out


def _hold_is_overdue(hold: dict[str, Any]) -> bool:
    if hold.get("overdue"): return True
    dl = int(hold.get("resolve_deadline_epoch") or 0) or (int(hold.get("created_epoch") or 0) + AMBIGUOUS_HOLD_BOUND_S if int(hold.get("created_epoch") or 0) > 0 else 0)
    return bool(dl and time.time() >= dl)


def _hold_busy_error(hold: dict[str, Any]) -> tuple[str, str]:
    if str(hold.get("state") or "") in ("merge_in_flight", "merge_uncertain") and not _hold_is_overdue(hold):
        return "sync_hold_resolving", "Another pull request is still finishing its merge and resolves itself — try again in a few minutes."
    return "sync_hold_active", "Canonical main sync hold is active; inspect with --inspect-hold before accepting."


def verify_landed_commit_local(canonical: Path, sha: str, expected_main: str = "",
                               expected_tree_sha: str = "") -> tuple[bool | None, str]:
    """Verify a `landed` result file strictly against local git (Q3-b; never stale)."""
    s = str(sha or "").strip().lower()
    if not SHA_RE.fullmatch(s): return False, "invalid_sha"
    if not canonical.is_dir() or not (canonical / ".git").exists(): return None, "unavailable"
    if _inert_git(canonical, "merge-base", "--is-ancestor", s, f"refs/heads/{MAIN}", check=False).returncode != 0:
        return False, "not_on_main"
    em, et = str(expected_main or "").strip().lower(), str(expected_tree_sha or "").strip().lower()
    if SHA_RE.fullmatch(em):
        parents = [p.lower() for p in _inert_git(canonical, "show", "--no-patch", "--format=%P", s, check=False).stdout.split() if p]
        if parents != [em]: return False, "parent_mismatch"
    if SHA_RE.fullmatch(et) and (_inert_rev(canonical, f"{s}^{{tree}}") or "") != et:
        return False, "tree_mismatch"
    return True, "ok"


def _check_canonical_ready(canonical: Path) -> tuple[bool, str, str, str]:
    """Reuse landing's `wt.canonical_ready`, refuse shallow clones, refresh stat cache (S11), never silent-ff (Q2-a)."""
    _, _, _, wt = _rt()
    if _inert_git(canonical, "rev-parse", "--is-shallow-repository", check=False).stdout.strip().lower() == "true":
        return False, "shallow_canonical", "Canonical checkout is a shallow clone; full git history is required.", ""
    _inert_git(canonical, "update-index", "-q", "--refresh", check=False)
    if _inert_git(canonical, "diff-index", "--quiet", "HEAD", "--", check=False).returncode != 0:
        return False, "canonical_dirty", "Canonical checkout has uncommitted tracked changes.", ""
    ready_res: dict[str, Any] = {}
    if not wt.canonical_ready(canonical, ready_res):
        detail = str(ready_res.get("detail") or "")
        if "loam-sync-hold.json" in detail:
            hc, hm = _hold_busy_error(read_sync_hold(canonical) or {})
            return False, hc, hm, ""
        if ready_res.get("reason") == "canonical": return False, "canonical_not_on_main", f"Canonical checkout is not on `{MAIN}`.", ""
        if "could not fast-forward" in detail: return False, "pre_sync_failed", f"Could not fast-forward local `{MAIN}` to `origin/{MAIN}`.", ""
        return False, "main_diverged", f"Canonical `{MAIN}` is not level with `origin/{MAIN}`.", ""
    try: _fetch_origin_main(canonical)
    except Exception: return False, "git_fetch_failed", f"Could not fetch origin/{MAIN}.", ""  # noqa: BLE001
    local_main, origin_main = _inert_rev(canonical, f"refs/heads/{MAIN}"), _inert_rev(canonical, f"refs/remotes/origin/{MAIN}")
    if not local_main or not origin_main: return False, "main_missing", f"Could not resolve local or origin `{MAIN}`.", ""
    if local_main != origin_main:
        if _inert_git(canonical, "merge-base", "--is-ancestor", origin_main, local_main, check=False).returncode == 0:
            return False, "local_main_ahead", f"Local `{MAIN}` is ahead of `origin/{MAIN}`; push or sync before accepting.", ""
        if _inert_git(canonical, "merge-base", "--is-ancestor", local_main, origin_main, check=False).returncode == 0:
            return False, "origin_main_moved", f"origin/{MAIN} moved ahead of local `{MAIN}`; sync via landing gate before accepting.", ""
        return False, "main_diverged", f"Local `{MAIN}` diverged from `origin/{MAIN}`.", ""
    return True, "ok", "", origin_main


def carry_over_pr(
    pr_number: int, *, expected_head_sha: str, expected_base: str = MAIN,
    expected_diff_sha256: str | None = None, expected_title: str | None = None,
    project_name: str = "Loam", repo_slug: str | None = None, thanks_message: str = "",
    notify_agent: str | None = None, result_file: str | None = None,
    required_checks: tuple[str, ...] = DEFAULT_REQUIRED_CHECKS, lock_wait_s: float = 15.0,
) -> dict[str, Any]:
    def _fail(code: str, msg: str, *, state: str = "failed", **extra: Any) -> dict[str, Any]:
        out = {"ok": False, "state": state, "code": _safe_code(code), "message": msg, **extra}
        if state in ("needs_update", "merge_uncertain") or (state == "failed" and code not in ("accept_disabled", "busy", "sync_hold_active", "sync_hold_resolving")): _write_result_file(result_file, out)
        return out

    expected_head_sha = (expected_head_sha or "").strip().lower()
    expected_diff_sha256 = None if expected_diff_sha256 is None else str(expected_diff_sha256).strip().lower()
    expected_title = None if expected_title is None else str(expected_title).strip()
    for bad, code, msg in (
        (not accept_enabled(), "accept_disabled", "Accepting outside contributions is not switched on yet (set `feedback.accept_enabled = true` in `/etc/loam/loam.toml` to enable)."),
        (not SHA_RE.fullmatch(expected_head_sha), "invalid_head_sha", "A valid 40-character --head-sha is required."),
        (expected_base != MAIN, "base_not_main", f"Only pull requests targeting `{MAIN}` can be accepted."),
        (expected_diff_sha256 is not None and not SHA256_RE.fullmatch(expected_diff_sha256), "invalid_diff_sha256", "Expected --diff-sha256 must be a valid 64-character SHA-256 hex digest."),
        (expected_title is not None and not expected_title, "missing_expected_title", "Expected PR title must not be empty."),
        (expected_title is not None and bool(detect_hidden_unicode(expected_title)), "hidden_unicode_title", "Expected PR title contains hidden or bidirectional Unicode."),
        (expected_title is not None and has_skip_ci(expected_title), "skip_ci_directive", "Expected PR title contains a skip-CI directive."),
    ):
        if bad: return _fail(code, msg)

    _, _, loam_lock, wt = _rt()
    proj, canonical = _resolve_project_and_canonical(project_name)
    if proj.pull_request: return _fail("project_unsupported", f"Project `{proj.name}` lands via pull requests and is not supported here.")
    if wt.sync_hold_path(canonical) is None: return _fail("no_gitdir", "Canonical checkout has no gitdir.")
    if not (slug := _repo_slug(canonical, repo_slug)): return _fail("invalid_repo_slug", "Repository slug must match `owner/name`.")
    if (hold_now := read_sync_hold(canonical)) is not None:
        hc, hm = _hold_busy_error(hold_now)
        return _fail(hc, hm)

    try:
        with loam_lock.live(proj.live_lock, f"accept-pr:{pr_number}", wait_seconds=lock_wait_s):
            for attempt in range(MAX_MERGE_RETRIES + 1):
                ok_r, r_code, r_msg, expected_main = _check_canonical_ready(canonical)
                if not ok_r: return _fail(r_code, r_msg)

                st, pr = _gh_dict(f"repos/{slug}/pulls/{pr_number}")
                if pr is None: return _fail("github_read_failed", f"Could not read PR #{pr_number} from GitHub (HTTP {st}).")
                ok_s, s_code, s_msg, s_state = _validate_pr_snapshot(
                    pr, pr_number=pr_number, repo_slug=slug, expected_head_sha=expected_head_sha, expected_title=expected_title)
                if not ok_s: return _fail(s_code, s_msg, state=s_state or "failed")
                live_title = s_msg

                user = pr.get("user") or {}
                opener_login = _safe_login(user.get("login"))
                if not opener_login or str(user.get("type") or "").lower() == "bot" or str(user.get("login") or "").endswith("[bot]"):
                    return _fail("bot_opener", f"PR #{pr_number} opener is not a human GitHub account.")

                st_cmp, cmp_data = _gh_dict(f"repos/{slug}/compare/{expected_main}...{expected_head_sha}")
                if cmp_data is None: return _fail("github_read_failed", f"Could not compare `{expected_main[:10]}...{expected_head_sha[:10]}` (HTTP {st_cmp}).")
                merge_base_sha = str(((cmp_data.get("merge_base_commit") or {}).get("sha")) or "").strip().lower()
                if not SHA_RE.fullmatch(merge_base_sha): return _fail("github_read_failed", "GitHub compare did not return a valid merge_base_commit SHA.")
                files = [f for f in (cmp_data.get("files") or []) if isinstance(f, dict)]
                reported_count = int(pr.get("changed_files") or len(files))
                if reported_count >= MAX_PR_FILES or len(files) >= MAX_PR_FILES or (pr.get("changed_files") is not None and len(files) != reported_count):
                    return _fail("too_large", f"PR #{pr_number} exceeds file cap ({MAX_PR_FILES}).")

                try:
                    commits_api, c_trunc = _gh_api_paginated(f"repos/{slug}/pulls/{pr_number}/commits")
                    reported_commits = int(pr.get("commits") or len(commits_api))
                    if c_trunc or reported_commits > MAX_PR_COMMITS or len(commits_api) > MAX_PR_COMMITS or (pr.get("commits") is not None and len(commits_api) != reported_commits):
                        return _fail("too_large", f"PR #{pr_number} has too many commits to verify completely.")
                    head_tree, mb_tree = _fetch_git_tree_map(slug, expected_head_sha), _fetch_git_tree_map(slug, merge_base_sha)
                    main_tree, expected_main_tree_sha = _local_tree_map(canonical, expected_main), (_inert_rev(canonical, f"{expected_main}^{{tree}}") or "")
                    wf_runs, wf_trunc = _gh_api_paginated(f"repos/{slug}/actions/runs?head_sha={expected_head_sha}&event=pull_request", list_key="workflow_runs")
                    sel_run = select_checks_workflow_run(wf_runs, head_sha=expected_head_sha)
                    run_jobs, j_trunc = (_gh_api_paginated(f"repos/{slug}/actions/runs/{int(sel_run['id'])}/jobs", list_key="jobs")
                                         if (sel_run and sel_run.get("id")) else ([], False))
                    if wf_trunc or j_trunc or not expected_main_tree_sha:
                        return _fail("github_read_failed", "GitHub workflow response was truncated.")
                except Exception: return _fail("github_read_failed", f"Could not inspect PR #{pr_number} metadata/checks on GitHub.")  # noqa: BLE001

                ok_mb, mb_code, mb_msg = verify_single_merge_base(canonical, expected_main, expected_head_sha, merge_base_sha, commits_api)
                if not ok_mb: return _fail(mb_code, mb_msg, state="needs_update")
                ok_f, f_code, f_msg, manifest = check_pr_files_and_modes(files, head_tree, mb_tree)
                if not ok_f: return _fail(f_code, f_msg)
                for _, blob_sha in (manifest.get("raw_blob_suspects") or ()):
                    _, bdata = _gh_dict(f"repos/{slug}/git/blobs/{blob_sha}")
                    try: raw_b = base64.b64decode(str((bdata or {}).get("content") or "")) if bdata else None
                    except ValueError: raw_b = None
                    if raw_b is None:
                        return _fail("binary_or_incomplete", "Could not verify raw blob bytes for caret-escaped patch.")
                    ok_b, b_code, b_msg = check_raw_blob_bytes(raw_b)
                    if not ok_b: return _fail(b_code, b_msg)
                if expected_diff_sha256 and manifest["diff_sha256"] != expected_diff_sha256:
                    return _fail("diff_mismatch", "Live PR diff digest does not match the diff served to the reader.")
                ok_tree, tree_code, tree_msg, expected_tree_sha = verify_and_build_expected_tree_sha(
                    main_tree, mb_tree, manifest, head_tree=head_tree, expected_main_tree_sha=expected_main_tree_sha)
                if not ok_tree: return _fail(tree_code, tree_msg, state="needs_update" if tree_code == "needs_update" else "failed")
                try:
                    if check_local_ignored_paths(canonical, manifest["created_paths"]):
                        return _fail("touches_local_ignored_path", f"PR #{pr_number} touches a locally ignored, excluded, or colliding path.")
                except Exception: return _fail("local_ignore_check_failed", "Could not verify local ignored paths.")  # noqa: BLE001
                ok_chk, chk_code, chk_msg = verify_github_checks(wf_runs, run_jobs, head_sha=expected_head_sha, required_checks=required_checks)
                if not ok_chk: return _fail(chk_code, chk_msg)
                cla_show = _inert_git(canonical, "show", f"refs/heads/{MAIN}:CLA.md", check=False)
                cla_meta = pr_terms.parse_cla_metadata(cla_show.stdout if cla_show.returncode == 0 else "")
                ok_t, t_code, t_msg, commit_title, commit_msg, _ = verify_pr_commits_and_compose_message(
                    pr_number=pr_number, pr_title=live_title, opener_login=opener_login,
                    pr_author_association=str(pr.get("author_association") or ""), base_repo=slug,
                    head_repo=str((((pr.get("head") or {}).get("repo")) or {}).get("full_name") or ""), commits_api=commits_api,
                    cla_version=cla_meta.get("version") or pr_terms.CLA_VERSION, cla_owner_login=cla_meta.get("owner_login"),
                )
                if not ok_t: return _fail(t_code, t_msg)
                pre_added = [(p, ln) for p, meta in manifest["added_or_mod"].items() for ln in (meta.get("added_lines") or [])]
                if _scan_text_against_deny(commit_title=commit_title, commit_message=commit_msg,
                                           paths=sorted(manifest["all_paths"]), added_lines=pre_added, canonical=canonical):
                    return _fail("push_deny", f"PR #{pr_number} refused by push deny list.")
                st_l, lpr = _gh_dict(f"repos/{slug}/pulls/{pr_number}")
                if lpr is None: return _fail("github_read_failed", f"Could not recheck PR #{pr_number} before merge (HTTP {st_l}).")
                ok_l, l_code, l_msg, l_state = _validate_pr_snapshot(
                    lpr, pr_number=pr_number, repo_slug=slug, expected_head_sha=expected_head_sha, expected_title=live_title, recheck=True)
                if not ok_l: return _fail(l_code, l_msg, state=l_state or "failed")
                if not accept_enabled(): return _fail("accept_disabled", "Accepting outside contributions was switched off before merge; nothing merged.")

                now_ep = int(time.time())
                hold_base: dict[str, Any] = {
                    "state": "merge_in_flight", "code": "merge_in_flight", "pid": os.getpid(), "pid_start_ticks": _pid_start_ticks(os.getpid()),
                    "notify_agent": notify_agent or "", "repo": slug, "pr_number": pr_number, "expected_head_sha": expected_head_sha,
                    "expected_main_sha": expected_main, "expected_tree_sha": expected_tree_sha, "expected_opener": opener_login,
                    "thanks_message": (thanks_message or "").strip(), "result_file": result_file or "", "created_at": now_iso(),
                    "created_epoch": now_ep, "resolve_deadline_epoch": now_ep + AMBIGUOUS_HOLD_BOUND_S, "merge_sha": "", "told_codes": [],
                }
                try: write_sync_hold(canonical, hold_base)
                except (OSError, RuntimeError): return _fail("hold_write_failed", "Could not write pre-merge sync hold; merge was NOT called.")

                st_m, m_data, m_err = _gh_api(
                    f"repos/{slug}/pulls/{pr_number}/merge", method="PUT",
                    payload={"merge_method": "squash", "sha": expected_head_sha, "commit_title": commit_title, "commit_message": commit_msg},
                )
                if 200 <= st_m < 300 and isinstance(m_data, dict) and m_data.get("merged"):
                    m_sha = str(m_data.get("sha") or "").strip().lower()
                    hold_base["merge_sha"] = m_sha if SHA_RE.fullmatch(m_sha) else ""
                    try: write_sync_hold(canonical, hold_base)
                    except OSError: pass
                    return _settle_hold_locked(canonical, hold_base, notify_agent=notify_agent)

                if 400 <= st_m < 500:
                    try:
                        _, pr_now = _gh_dict(f"repos/{slug}/pulls/{pr_number}")
                        if pr_now is not None and pr_now.get("merged") is False:
                            _fetch_origin_main(canonical)
                            origin_now = _inert_rev(canonical, f"refs/remotes/origin/{MAIN}") or ""
                            if origin_now == expected_main or (_inert_rev(canonical, f"{origin_now}^{{tree}}") or "") != expected_tree_sha:
                                clear_sync_hold_file(canonical)
                                m_low = ((str(m_data.get("message") or "") if isinstance(m_data, dict) else "") + " " + (m_err or "")).lower()
                                live_head = str(((pr_now.get("head") or {}).get("sha")) or "").strip().lower()
                                if pr_now.get("mergeable") is False or str(pr_now.get("mergeable_state") or "").lower() == "dirty":
                                    return _fail("conflict", "Loam changed in the same place. Send this pull request back to its author to update.", state="needs_update", hold_written=False)
                                if live_head and live_head != expected_head_sha:
                                    return _fail("head_moved", f"PR #{pr_number} head moved before merge; needs a fresh read.", hold_written=False)
                                if "base branch was modified" in m_low or "try the merge again" in m_low:
                                    if attempt < MAX_MERGE_RETRIES: time.sleep(0.4); continue
                                    return _fail("merge_retryable", f"GitHub reported the base branch changed while merging PR #{pr_number} — try again.", hold_written=False)
                                return _fail(f"merge_refused_{st_m}", f"GitHub refused merge for PR #{pr_number} (HTTP {st_m}), confirmed unmerged.", hold_written=False)
                    except Exception: pass  # noqa: BLE001
                sc = _safe_code(f"merge_http_{st_m}")
                try: write_sync_hold(canonical, {**hold_base, "state": "merge_uncertain", "code": sc, "pid": 0, "pid_start_ticks": 0})
                except OSError: pass
                return _fail(sc, f"Merge call for PR #{pr_number} returned an ambiguous result ({sc}); hold kept for resolver.",
                             state="merge_uncertain", hold_written=True, merged_on_github=False)
            return _fail("merge_retryable", f"Could not complete merge for PR #{pr_number} after retries; try again.", hold_written=False)
    except loam_lock.Busy:
        return _fail("busy", "Another landing or accept is running right now — try again in a moment.")


def resolve_hold(*, project_name: str = "Loam", notify_agent: str | None = None) -> dict[str, Any]:
    """Settle an interrupted/ambiguous hold or ensure a terminal hold was told once. Stat-only when clear."""
    _, _, loam_lock, wt = _rt()
    proj, canonical = _resolve_project_and_canonical(project_name)
    if read_sync_hold(canonical) is None: return {"ok": True, "hold_active": False, "orphaned": False}
    try:
        with loam_lock.live(proj.live_lock, "resolve-hold", wait_seconds=0):
            if (hold := read_sync_hold(canonical)) is None: return {"ok": True, "hold_active": False, "orphaned": False}
            if _writer_alive(hold.get("pid"), hold.get("pid_start_ticks")):
                return {"ok": True, "hold_active": True, "active_writer": True, "orphaned": False}
            res = _settle_hold_locked(canonical, hold, notify_agent=notify_agent)
            if res.get("state") == "landed": return {"ok": True, "hold_active": False, "resolved": True, "completed": True, "result": res}
            if res.get("state") == "merged_sync_failed": return {"ok": False, "hold_active": True, "resolved": True, "completed": False, "code": res.get("code", ""), "result": res}
            if res.get("waiting"):
                return {"ok": True, "hold_active": True, "waiting": True, "overdue": bool(res.get("overdue")),
                        "orphaned": False, "code": res.get("code", ""),
                        **({"tell_status": res["tell_status"]} if res.get("tell_status") else {})}
            return res
    except loam_lock.Busy:
        return {"ok": True, "hold_active": True, "busy": True, "orphaned": False}


def inspect_sync_hold(*, project_name: str = "Loam", repo_slug: str | None = None) -> dict[str, Any]:
    _, _, _, wt = _rt()
    _, canonical = _resolve_project_and_canonical(project_name)
    hold, local_main, fetch_err = read_sync_hold(canonical), _inert_rev(canonical, f"refs/heads/{MAIN}") or "", ""
    try: _fetch_origin_main(canonical)
    except Exception: fetch_err = "fetch_failed"  # noqa: BLE001
    origin_main = _inert_rev(canonical, f"refs/remotes/origin/{MAIN}") or ""
    slug, pr_state, pr_num = _repo_slug(canonical, repo_slug or (hold or {}).get("repo")), None, _pos_int((hold or {}).get("pr_number"))
    if slug and pr_num:
        st, data = _gh_dict(f"repos/{slug}/pulls/{pr_num}")
        pr_state = ({"number": pr_num, "state": data.get("state"), "merged": bool(data.get("merged")),
                     "merge_commit_sha": data.get("merge_commit_sha"), "base_ref": (data.get("base") or {}).get("ref"),
                     "head_sha": (data.get("head") or {}).get("sha")} if data is not None else {"number": pr_num, "error": f"HTTP {st}"})
    hp = wt.sync_hold_path(canonical)
    return {"ok": True, "hold_active": hold is not None, "hold_path": str(hp) if hp else "", "hold": hold,
            "local_main": local_main, "origin_main": origin_main, "in_sync": bool(local_main and local_main == origin_main),
            "fetch_error": fetch_err, "pr_state": pr_state}


def clear_sync_hold(*, confirm_origin_main: str, reason: str = "", project_name: str = "Loam",
                    force_resolving: bool = False, lock_wait_s: float = 15.0) -> dict[str, Any]:
    _, _, loam_lock, wt = _rt()
    proj, canonical = _resolve_project_and_canonical(project_name)
    try:
        with loam_lock.live(proj.live_lock, "clear-hold", wait_seconds=lock_wait_s):
            if (hold := read_sync_hold(canonical)) is None:
                return {"ok": True, "cleared": False, "message": "No sync hold is active."}
            if not SHA_RE.fullmatch(confirm := str(confirm_origin_main or "").strip().lower()):
                return {"ok": False, "cleared": False, "code": "confirm_sha_required", "message": "Pass --confirm-origin-main <40-hex-sha>."}
            state = str(hold.get("state") or "")
            if _writer_alive(hold.get("pid"), hold.get("pid_start_ticks")):
                return {"ok": False, "cleared": False, "code": "active_writer", "message": "An accept process is currently active; wait for it to finish."}
            if state in ("merge_in_flight", "merge_uncertain") and not force_resolving:
                return {"ok": False, "cleared": False, "code": "hold_resolving", "state": state,
                        "message": "Sync hold is still resolving; wait for --check-hold or pass --force-resolving after inspecting origin/main."}
            _fetch_origin_main(canonical)
            origin_main = _inert_rev(canonical, f"refs/remotes/origin/{MAIN}") or ""
            if origin_main != confirm:
                return {"ok": False, "cleared": False, "code": "origin_main_mismatch",
                        "message": f"origin/{MAIN} is {origin_main[:10]}, not {confirm[:10]}; re-inspect before clearing.", "origin_main": origin_main}
            rf = str(hold.get("result_file") or "")
            if rf and state in ("merge_in_flight", "merge_uncertain"):
                pr_n = _pos_int(hold.get("pr_number"))
                _write_result_file(rf, {
                    "ok": False, "state": "failed", "code": "hold_cleared_manually",
                    "hold_written": False, "merged_on_github": False, "origin_main": origin_main,
                    "message": f"Sync hold for PR #{pr_n} was manually cleared before verification completed (origin/{MAIN} at {origin_main[:10]}).",
                })
            clear_sync_hold_file(canonical)
            return {"ok": True, "cleared": True, "origin_main": origin_main, "reason": reason.strip(),
                    "forced_resolving": bool(force_resolving and state in ("merge_in_flight", "merge_uncertain")),
                    "previous_hold": hold, "message": f"Cleared sync hold at origin/{MAIN} {origin_main[:10]}."}
    except loam_lock.Busy:
        return {"ok": False, "cleared": False, "code": "busy", "message": "Another landing or accept is running right now — try again in a moment."}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Carry an accepted outside PR into Loam via GitHub squash merge.")
    for fl in ("--head-sha", "--confirm-origin-main", "--reason", "--thanks"): ap.add_argument(fl, default="")
    for fl in ("--diff-sha256", "--expected-title", "--repo", "--notify-agent", "--result-file"): ap.add_argument(fl, default=None)
    ap.add_argument("--pr", type=int); ap.add_argument("--base", default=MAIN); ap.add_argument("--project", default="Loam")
    for fl in ("--inspect-hold", "--check-hold", "--clear-hold", "--force-resolving"): ap.add_argument(fl, action="store_true")
    a = ap.parse_args(argv)
    if a.inspect_hold: res = inspect_sync_hold(project_name=a.project, repo_slug=a.repo)
    elif a.check_hold: res = resolve_hold(project_name=a.project, notify_agent=a.notify_agent)
    elif a.clear_hold: res = clear_sync_hold(confirm_origin_main=a.confirm_origin_main, reason=a.reason, project_name=a.project, force_resolving=a.force_resolving)
    elif a.pr:
        res = carry_over_pr(a.pr, expected_head_sha=a.head_sha, expected_base=a.base,
                            expected_diff_sha256="" if a.diff_sha256 is None else a.diff_sha256,
                            expected_title="" if a.expected_title is None else a.expected_title,
                            project_name=a.project, repo_slug=a.repo, thanks_message=a.thanks,
                            notify_agent=a.notify_agent, result_file=a.result_file)
    else: ap.error("Specify --pr, --inspect-hold, --check-hold, or --clear-hold."); return 2
    print(json.dumps(res, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
