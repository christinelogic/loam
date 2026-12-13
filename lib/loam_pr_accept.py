"""Clean rebase-only carry-over of accepted outside pull requests.

Maintainer-side engine invoked by `bin/loam-accept-pr` (or a maintainer's
personal app). Completely inert on non-maintainer installs, and gated behind
`feedback.accept_enabled = true` in `/etc/loam/loam.toml` (default off, with
zero environment-variable override).

Design invariants:
  - Clean rebases onto `main` only. Pull requests that conflict with `main` or
    contain merge commits are refused with `state="needs_update"` before any
    contributed code ever runs; no engineer job or LLM session is launched.
  - No grant files on disk, no push-gate carve-outs, and no changes to
    ordinary engineer walls or landings. This box never pushes a
    foreign-authored commit: GitHub performs the rebase-merge onto `main`
    pinned to `head_sha`, and this box fast-forwards local `main` only after
    verifying the exact merged tree and every commit by both `patch_id` and
    `diff_sha256` plus message and author.
  - Contributed code runs only inside an allowlist Linux namespace seal
    (`unshare -Urmnpif --mount-proc`, `setpriv --no-new-privs`, `prlimit`,
    cgroup v2 `MemoryMax`/`TasksMax` when available, private tmpfs `/tmp`,
    `/var/tmp`, `/dev/shm`, `$HOME`, masked `/run`, `/etc/loam`, `/dev/mqueue`,
    `/etc/resolv.conf`, bounded wall-clock time and bounded output) on an
    exact tree exported directly from `git ls-tree` + `git cat-file` (never
    `git archive`, so `.gitattributes` `export-ignore`/`export-subst` cannot
    hide or rewrite files) whose pure-Python git tree hash matches `HEAD^{tree}`.
  - Both base (`main`) and head (`expected_head_sha`) are pinned before
    testing and re-verified live under the merge lock immediately before the
    GitHub merge call, along with `accept_enabled()` and `local main ==
    origin/main`.
  - If GitHub merges but the post-merge tree, commit list, or fast-forward
    check fails, local `main` is left untouched and `.git/loam-sync-hold.json`
    is written so ordinary landings refuse loudly until a person resolves it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import select
import shlex
import shutil
import signal
import stat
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
import loam_pr_terms as pr_terms
import loam_worktree as wt

DEFAULT_REPO = "loamhq/loam"
REQUIRED_BASE_REF = "main"
REQUIRED_CHECK_NAME = "Commit sign-off & CLA"
SYSTEM_CONFIG_PATH = Path("/etc/loam/loam.toml")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
ALLOWED_TREE_MODES = frozenset({"100644", "100755", "120000"})

DEFAULT_TEST_TIMEOUT_SECONDS = wt.TEST_TIMEOUT
DEFAULT_MEMORY_MAX_BYTES = 4 * 1024 * 1024 * 1024  # 4 GiB cgroup MemoryMax
DEFAULT_RLIMIT_AS_BYTES = 6 * 1024 * 1024 * 1024   # 6 GiB per-process RLIMIT_AS
DEFAULT_TASKS_MAX = 512
DEFAULT_FSIZE_BYTES = 64 * 1024 * 1024             # 64 MiB per file inside seal
DEFAULT_MAX_OUTPUT_BYTES = 256 * 1024              # 256 KiB retained tail
DEFAULT_MAX_TOTAL_OUTPUT_BYTES = 32 * 1024 * 1024  # 32 MiB hard kill cap
_TERM_GRACE_SECONDS = 10

_SAFE_GIT_FLAGS = (
    "-c", "core.hooksPath=/dev/null",
    "-c", "core.fsmonitor=false",
    "-c", "core.autocrlf=false",
    "-c", "core.symlinks=false",
    "-c", "protocol.file.allow=always",
)


class CarryOverError(RuntimeError):
    """Structured failure with a machine-readable error code."""

    def __init__(self, code: str, message: str, *, state: str = "failed", **extra: Any):
        super().__init__(message)
        self.code = code
        self.message = message
        self.state = state
        self.extra = extra


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _q(value: str) -> str:
    return shlex.quote(value)


def _safe_git(
    repo: Path,
    *args: str,
    check: bool = True,
    timeout: int = 120,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess:
    """Run git with hooks, fsmonitor, and autocrlf forcibly disabled."""
    merged_env = {**os.environ, **(env or {}), "GIT_TERMINAL_PROMPT": "0"}
    return subprocess.run(
        ["git", *_SAFE_GIT_FLAGS, "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
        timeout=timeout,
        env=merged_env,
    )


def _tree_sha(repo: Path, ref: str) -> str:
    """Resolve the 40-hex git tree SHA for ``ref`` (unlike ``wt.rev`` which appends ``^{commit}``)."""
    out = _safe_git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{tree}}", check=False)
    return out.stdout.strip().lower()


# ---------------------------------------------------------------------------
# Off switch (root-owned `/etc/loam/loam.toml`, zero env override)
# ---------------------------------------------------------------------------

def accept_enabled(*, config_path: Path | None = None) -> bool:
    """Return True iff `[feedback] accept_enabled = true` in the config file.

    Always reads fresh from disk. In production ``config_path`` is omitted and
    `/etc/loam/loam.toml` is read directly — never `LOAM_CONFIG` or any other
    environment variable. Fails closed (False) on missing, unreadable, or
    non-boolean values.
    """
    path = config_path if config_path is not None else SYSTEM_CONFIG_PATH
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return False
    fb = data.get("feedback")
    return isinstance(fb, dict) and fb.get("accept_enabled") is True


# ---------------------------------------------------------------------------
# GitHub CLI helpers (maintainer's personal `gh` login)
# ---------------------------------------------------------------------------

def _gh_api(
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    timeout: int = 30,
) -> tuple[int, Any]:
    cmd = ["gh", "api", "-X", method, path, "-i"]
    input_bytes: bytes | None = None
    if payload is not None:
        cmd += ["-H", "Content-Type: application/json", "--input", "-"]
        input_bytes = json.dumps(payload).encode("utf-8")
    proc = subprocess.run(
        cmd,
        input=input_bytes,
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    raw = (proc.stdout or b"").decode("utf-8", "replace")
    status = 0
    body_text = ""
    if raw:
        sep = "\r\n\r\n" if "\r\n\r\n" in raw else "\n\n"
        head, _, body_text = raw.partition(sep)
        while body_text.startswith("HTTP/"):
            head, _, body_text = body_text.partition(sep)
        first = (head.splitlines() or [""])[0]
        parts = first.split()
        if len(parts) >= 2 and parts[1].isdigit():
            status = int(parts[1])
    if status == 0:
        err = (proc.stderr or b"").decode("utf-8", "replace").strip()
        return (0, {"error": err or f"gh api exited {proc.returncode}"})
    try:
        parsed = json.loads(body_text) if body_text.strip() else {}
    except ValueError:
        parsed = {"raw": body_text}
    return status, parsed


def verify_gh_user(gh_api: Callable[..., tuple[int, Any]] = _gh_api) -> dict[str, Any]:
    status, data = gh_api("/user", timeout=20)
    if status != 200 or not isinstance(data, dict) or not data.get("login"):
        raise CarryOverError(
            "gh_unauthenticated",
            f"GitHub CLI is not signed in as the maintainer (HTTP {status}).",
        )
    return data


def _check_github_terms_gate(
    repo_slug: str,
    head_sha: str,
    *,
    gh_api: Callable[..., tuple[int, Any]] = _gh_api,
) -> dict[str, Any]:
    """Verify the required GitHub Actions `Commit sign-off & CLA` check passed on `head_sha`."""
    status, data = gh_api(
        f"/repos/{repo_slug}/commits/{head_sha}/check-runs?per_page=100",
        timeout=25,
    )
    if status != 200 or not isinstance(data, dict):
        return {
            "ok": False,
            "state": "error",
            "detail": f"Could not read GitHub check-runs for {head_sha[:10]} (HTTP {status}).",
        }
    runs = data.get("check_runs") or []
    matches = [
        r for r in runs
        if isinstance(r, dict) and str(r.get("name") or "").strip() == REQUIRED_CHECK_NAME
    ]
    if not matches:
        return {
            "ok": False,
            "state": "missing",
            "detail": f"No '{REQUIRED_CHECK_NAME}' check run found on commit {head_sha[:10]}.",
        }
    matches.sort(key=lambda r: int(r.get("id") or 0))
    latest = matches[-1]
    run_status = str(latest.get("status") or "").lower()
    conclusion = str(latest.get("conclusion") or "").lower()
    if run_status != "completed":
        return {
            "ok": False,
            "state": "pending",
            "detail": f"The '{REQUIRED_CHECK_NAME}' check is still {run_status or 'running'} on commit {head_sha[:10]}.",
        }
    if conclusion != "success":
        return {
            "ok": False,
            "state": conclusion or "failed",
            "detail": f"The '{REQUIRED_CHECK_NAME}' check ended '{conclusion or 'failed'}' on commit {head_sha[:10]}.",
        }
    return {
        "ok": True,
        "state": "success",
        "detail": f"{REQUIRED_CHECK_NAME} passed on {head_sha[:10]}.",
    }


def fetch_pr_state(
    repo_slug: str,
    pr_number: int,
    *,
    gh_api: Callable[..., tuple[int, Any]] = _gh_api,
) -> dict[str, Any]:
    status, pr = gh_api(f"/repos/{repo_slug}/pulls/{pr_number}", timeout=25)
    if status != 200 or not isinstance(pr, dict):
        raise CarryOverError(
            "pr_fetch_failed",
            f"Could not read pull request #{pr_number} on {repo_slug} (HTTP {status}).",
        )
    return pr


def verify_pr_target_and_head(
    pr: dict[str, Any],
    *,
    repo_slug: str,
    pr_number: int,
    expected_head_sha: str,
    expected_base_ref: str = REQUIRED_BASE_REF,
    phase: str = "before_accept",
) -> tuple[str, str]:
    """Verify PR is open, not draft, targets `expected_base_ref` on `repo_slug`,
    and still sits at `expected_head_sha`. Returns `(head_sha, base_sha)`."""
    if expected_base_ref != REQUIRED_BASE_REF:
        raise CarryOverError(
            "base_not_main",
            f"Only pull requests targeting '{REQUIRED_BASE_REF}' can be accepted (got {expected_base_ref!r}).",
        )
    if not SHA_RE.fullmatch(expected_head_sha):
        raise CarryOverError(
            "missing_head_sha",
            f"A 40-character --head-sha is required (got {expected_head_sha!r}).",
        )
    pr_state = str(pr.get("state") or "").lower()
    if pr_state != "open":
        raise CarryOverError(
            "pr_not_open",
            f"Pull request #{pr_number} is {pr_state or 'closed'}, not open.",
        )
    if pr.get("draft"):
        raise CarryOverError(
            "pr_draft",
            f"Pull request #{pr_number} is still a draft.",
        )
    base_obj = pr.get("base") or {}
    base_ref = str(base_obj.get("ref") or "")
    base_sha = str(base_obj.get("sha") or "").strip().lower()
    base_repo_full = str(((base_obj.get("repo") or {}).get("full_name")) or repo_slug)
    if base_ref != expected_base_ref or base_repo_full.lower() != repo_slug.lower():
        code = "base_moved" if phase == "before_merge" else "base_not_main"
        raise CarryOverError(
            code,
            f"Pull request #{pr_number} targets '{base_repo_full}:{base_ref}' instead of "
            f"'{repo_slug}:{expected_base_ref}'. Nothing merged.",
        )
    head_obj = pr.get("head") or {}
    head_sha = str(head_obj.get("sha") or "").strip().lower()
    if not SHA_RE.fullmatch(head_sha):
        raise CarryOverError(
            "missing_head_sha",
            f"Pull request #{pr_number} has no valid head SHA.",
        )
    if head_sha != expected_head_sha.lower():
        raise CarryOverError(
            "head_moved",
            f"Pull request #{pr_number} moved to {head_sha[:10]} after you read "
            f"{expected_head_sha[:10]}. Re-read the updated pull request before accepting.",
        )
    return head_sha, base_sha


def post_pr_comment(
    repo_slug: str,
    pr_number: int,
    body: str,
    *,
    gh_api: Callable[..., tuple[int, Any]] = _gh_api,
) -> dict[str, Any]:
    text = body.strip()
    if not text:
        return {"posted": False, "reason": "empty comment"}
    status, data = gh_api(
        f"/repos/{repo_slug}/issues/{pr_number}/comments",
        method="POST",
        payload={"body": text},
        timeout=25,
    )
    if status not in (200, 201) or not isinstance(data, dict):
        return {
            "posted": False,
            "status": status,
            "error": (data.get("message") if isinstance(data, dict) else str(data))[:300],
        }
    return {
        "posted": True,
        "url": str(data.get("html_url") or ""),
        "id": data.get("id"),
        "author": str((data.get("user") or {}).get("login") or ""),
    }


# ---------------------------------------------------------------------------
# Commit fingerprinting, pushDeny, and exact post-merge verification
# ---------------------------------------------------------------------------

def _body_hash(body: str) -> str:
    norm = body.replace("\r\n", "\n").rstrip("\n")
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def commit_fingerprint(repo: Path, sha: str) -> dict[str, Any]:
    """Compute exact content + message + author fingerprint for a single commit.

    Computes BOTH `patch_id` (`git patch-id --stable`) AND `diff_sha256`
    (`git diff-tree --no-commit-id -p --binary --full-index --no-ext-diff
    --no-textconv --no-renames`), plus `body_sha256` and exact author fields
    read with NUL delimiters so no character in a commit message can inject
    or split records.
    """
    meta = _safe_git(
        repo, "show", "-s", "--format=%H%x00%an%x00%ae%x00%cn%x00%ce%x00%B", sha,
    ).stdout
    parts = meta.split("\x00", 5)
    if len(parts) < 6:
        raise CarryOverError("commit_read_failed", f"Could not inspect commit {sha[:10]}.")
    got_sha, aname, aemail, cname, cemail, body = parts
    raw_diff = subprocess.run(
        [
            "git", *_SAFE_GIT_FLAGS, "-C", str(repo),
            "diff-tree", "--no-commit-id", "-p", "--root", "--binary",
            "--full-index", "--no-ext-diff", "--no-textconv", "--no-renames",
            sha,
        ],
        capture_output=True,
        check=True,
        timeout=60,
    ).stdout
    diff_sha256 = hashlib.sha256(raw_diff).hexdigest()
    pid_proc = subprocess.run(
        ["git", "patch-id", "--stable"],
        input=raw_diff,
        capture_output=True,
        check=False,
        timeout=60,
    )
    pid_out = pid_proc.stdout.decode("utf-8", "replace").strip().split()
    patch_id = pid_out[0] if pid_out else ""
    return {
        "sha": got_sha.strip().lower(),
        "author_name": aname.strip(),
        "author_email": aemail.strip(),
        "committer_name": cname.strip(),
        "committer_email": cemail.strip(),
        "body": body,
        "body_sha256": _body_hash(body),
        "patch_id": patch_id,
        "diff_sha256": diff_sha256,
    }


def _enumerate_linear_commits(repo: Path, base_sha: str, head_sha: str) -> list[str]:
    """Return ordered commit SHAs in `base_sha..head_sha`; refuse merge commits."""
    out = _safe_git(repo, "rev-list", "--parents", "--reverse", f"{base_sha}..{head_sha}").stdout
    shas: list[str] = []
    for line in out.splitlines():
        cols = line.strip().split()
        if not cols:
            continue
        if len(cols) > 2:
            raise CarryOverError(
                "has_merge_commits",
                "Needs updating — this pull request contains merge commits and needs a clean rebase onto main.",
                state="needs_update",
            )
        shas.append(cols[0].lower())
    return shas


def check_commits_against_push_deny(
    deny_repo: Path,
    objects_repo: Path,
    shas: list[str],
) -> list[str]:
    """Scan every commit message, changed path, and added line against `loam.pushDeny`."""
    big, allows, problems = wt.deny_rules(deny_repo)
    if problems or not big:
        return list(problems)
    found: list[str] = []
    for sha in shas:
        meta = _safe_git(
            objects_repo, "show", "-s", "--format=%an <%ae>%x00%B", sha,
        ).stdout
        author_line, body = (meta.split("\x00", 1) + [""])[:2]
        for m in big.finditer(author_line):
            found.append(f"{sha[:7]}: author names {m.group(0)!r}")
        for m in big.finditer(body):
            found.append(f"{sha[:7]}: commit message names {m.group(0)!r}")
        diff = _safe_git(
            objects_repo, "show", "--format=", "-U0", "--no-color",
            "--no-renames", "--no-ext-diff", "--text", sha, check=False,
        ).stdout
        cur_path: str | None = None
        for line in diff.splitlines():
            if line.startswith("+++ "):
                cur_path = line[6:] if line.startswith("+++ b/") else None
                for m in big.finditer(cur_path or ""):
                    found.append(f"{sha[:7]}: path {cur_path} names {m.group(0)!r}")
            elif line.startswith("+") and cur_path:
                for m in big.finditer(line[1:]):
                    if not any(cur_path == w and rx.search(m.group(0)) for w, rx in allows):
                        found.append(f"{sha[:7]}: {cur_path} adds {m.group(0)!r}")
    return found


def verify_merged_commits(
    repo: Path,
    base_sha: str,
    new_sha: str,
    expected_commits: list[dict[str, Any]],
    *,
    expected_tree: str,
    deny_repo: Path | None = None,
) -> list[str]:
    """Strictly verify every commit in `base_sha..new_sha` and the final tree.

    Checks EVERY commit regardless of author/committer identity (zero owner
    exemption), requires BOTH `patch_id` AND `diff_sha256` AND `body_sha256`
    plus exact author match, refuses merge commits, verifies `new_sha^{tree}
    == expected_tree`, and enforces `loam.pushDeny`.
    """
    problems: list[str] = []
    if not wt.is_ancestor(repo, base_sha, new_sha):
        return [f"merged head {new_sha[:10]} is not a descendant of tested base {base_sha[:10]}"]
    actual_tree = _tree_sha(repo, new_sha)
    if actual_tree != expected_tree.lower():
        problems.append(
            f"merged tree {actual_tree[:10] or '?'} does not match tested tree {expected_tree[:10]}"
        )
    try:
        actual_shas = _enumerate_linear_commits(repo, base_sha, new_sha)
    except CarryOverError as exc:
        problems.append(exc.message)
        return problems
    if len(actual_shas) != len(expected_commits):
        problems.append(
            f"merged commit count ({len(actual_shas)}) differs from expected ({len(expected_commits)})"
        )
        return problems
    for idx, (sha, exp) in enumerate(zip(actual_shas, expected_commits)):
        fp = commit_fingerprint(repo, sha)
        if fp["diff_sha256"] != exp["diff_sha256"]:
            problems.append(
                f"commit {idx + 1} ({sha[:7]}): diff_sha256 mismatch "
                f"(got {fp['diff_sha256'][:12]}, expected {exp['diff_sha256'][:12]})"
            )
        if fp["patch_id"] != exp["patch_id"]:
            problems.append(
                f"commit {idx + 1} ({sha[:7]}): patch_id mismatch "
                f"(got {fp['patch_id'][:12]}, expected {exp['patch_id'][:12]})"
            )
        if fp["body_sha256"] != exp["body_sha256"]:
            problems.append(
                f"commit {idx + 1} ({sha[:7]}): commit message mismatch"
            )
        if (
            fp["author_name"] != exp["author_name"]
            or fp["author_email"].lower() != exp["author_email"].lower()
        ):
            problems.append(
                f"commit {idx + 1} ({sha[:7]}): author mismatch "
                f"(got {fp['author_name']} <{fp['author_email']}>, "
                f"expected {exp['author_name']} <{exp['author_email']}>)"
            )
    if deny_repo is not None:
        problems.extend(check_commits_against_push_deny(deny_repo, repo, actual_shas))
    return problems


# ---------------------------------------------------------------------------
# Exact tree export (NO `git archive` — immune to `.gitattributes`)
# ---------------------------------------------------------------------------

def _git_tree_sort_key(name: str, is_dir: bool) -> bytes:
    """Git's exact tree-entry sorting key (directories sort with trailing `/`)."""
    raw = name.encode("utf-8")
    return raw + (b"/" if is_dir else b"")


def compute_dir_git_tree_sha(root: Path) -> str:
    """Compute the exact git tree SHA-1 directly from a directory on disk.

    Reads raw bytes, symlink targets, and executable bits without invoking git
    or consulting `.gitattributes`. Proves the exported directory matches
    `HEAD^{tree}` byte-for-byte, mode-for-mode, and symlink-for-symlink.
    """
    def _hash_dir(cur: Path) -> bytes:
        entries: list[tuple[bytes, bytes]] = []
        for child in cur.iterdir():
            name = child.name
            if name == ".git":
                continue
            st = os.lstat(child)
            if stat.S_ISLNK(st.st_mode):
                target = os.readlink(child).encode("utf-8")
                blob = f"blob {len(target)}\0".encode("ascii") + target
                oid = hashlib.sha1(blob).digest()
                entries.append((_git_tree_sort_key(name, False), b"120000 " + name.encode("utf-8") + b"\0" + oid))
            elif stat.S_ISDIR(st.st_mode):
                oid = _hash_dir(child)
                entries.append((_git_tree_sort_key(name, True), b"40000 " + name.encode("utf-8") + b"\0" + oid))
            elif stat.S_ISREG(st.st_mode):
                data = child.read_bytes()
                mode = b"100755" if (st.st_mode & 0o111) else b"100644"
                blob = f"blob {len(data)}\0".encode("ascii") + data
                oid = hashlib.sha1(blob).digest()
                entries.append((_git_tree_sort_key(name, False), mode + b" " + name.encode("utf-8") + b"\0" + oid))
            else:
                raise CarryOverError(
                    "unsupported_tree_entry",
                    f"Unsupported non-regular filesystem entry in test tree: {child}",
                )
        entries.sort(key=lambda item: item[0])
        payload = b"".join(raw for _, raw in entries)
        header = f"tree {len(payload)}\0".encode("ascii")
        return hashlib.sha1(header + payload).digest()

    return _hash_dir(root).hex()


def _validate_rel_path(rel_path: str) -> list[str]:
    if not rel_path or rel_path.startswith("/") or "\x00" in rel_path:
        raise CarryOverError("unsafe_tree_path", f"Refused unsafe path in tree: {rel_path!r}")
    parts = rel_path.split("/")
    for part in parts:
        if part in ("", ".", "..", ".git"):
            raise CarryOverError("unsafe_tree_path", f"Refused unsafe path component in tree: {rel_path!r}")
    return parts


def _validate_symlink_target(rel_parts: list[str], target: str) -> None:
    if not target or target.startswith("/") or "\x00" in target:
        raise CarryOverError(
            "unsafe_symlink",
            f"Refused absolute or empty symlink at {'/'.join(rel_parts)!r} -> {target!r}",
        )
    # Lexically resolve relative to the symlink's parent inside the repo root.
    stack = list(rel_parts[:-1])
    for seg in target.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if not stack:
                raise CarryOverError(
                    "unsafe_symlink",
                    f"Refused escaping symlink at {'/'.join(rel_parts)!r} -> {target!r}",
                )
            stack.pop()
        elif seg == ".git":
            raise CarryOverError(
                "unsafe_symlink",
                f"Refused symlink targeting .git at {'/'.join(rel_parts)!r} -> {target!r}",
            )
        else:
            stack.append(seg)


def export_exact_tree(repo: Path, ref: str, dest: Path) -> str:
    """Export `ref` from `repo` into `dest` directly from git object data.

    Never uses `git archive` (immune to `.gitattributes` `export-ignore`,
    `export-subst`, and filters). Refuses submodules (`160000`), unsupported
    modes, unsafe paths, and escaping/absolute symlinks, and verifies the
    unpacked directory's pure-Python git tree SHA equals `ref^{tree}`.
    """
    expected_tree = _tree_sha(repo, ref)
    if not SHA_RE.fullmatch(expected_tree):
        raise CarryOverError("tree_missing", f"Could not resolve tree hash for {ref}.")

    ls_proc = subprocess.run(
        ["git", *_SAFE_GIT_FLAGS, "-C", str(repo), "ls-tree", "-r", "-z", ref],
        capture_output=True,
        check=True,
        timeout=120,
    )
    entries: list[tuple[str, str, str, list[str]]] = []
    for raw_rec in ls_proc.stdout.split(b"\x00"):
        if not raw_rec:
            continue
        meta_b, sep, path_b = raw_rec.partition(b"\t")
        if not sep:
            raise CarryOverError("tree_parse_failed", "Malformed ls-tree record.")
        meta_parts = meta_b.decode("ascii").split()
        if len(meta_parts) != 3:
            raise CarryOverError("tree_parse_failed", f"Malformed ls-tree header: {meta_b!r}")
        mode, obj_type, oid = meta_parts
        rel_path = path_b.decode("utf-8", "strict")
        if mode not in ALLOWED_TREE_MODES or obj_type != "blob":
            raise CarryOverError(
                "unsupported_tree_entry",
                f"Refused unsupported tree entry '{rel_path}' (mode={mode}, type={obj_type}); "
                f"submodules and non-regular entries are not supported in automated carry-over.",
            )
        rel_parts = _validate_rel_path(rel_path)
        entries.append((mode, oid, rel_path, rel_parts))

    dest.mkdir(parents=True, exist_ok=True)
    if not entries:
        actual = compute_dir_git_tree_sha(dest)
        if actual != expected_tree:
            raise CarryOverError("tree_export_mismatch", "Exported empty tree hash mismatch.")
        return expected_tree

    # Batch-read all blobs in one `git cat-file --batch` pass.
    batch_in = "".join(f"{oid}\n" for _, oid, _, _ in entries).encode("ascii")
    cat = subprocess.Popen(
        ["git", *_SAFE_GIT_FLAGS, "-C", str(repo), "cat-file", "--batch"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert cat.stdin is not None and cat.stdout is not None and cat.stderr is not None
    # Feed OIDs from a helper thread or write all if small; use communicate-free streaming via thread.
    import threading
    write_err: list[BaseException] = []

    def _feed() -> None:
        try:
            cat.stdin.write(batch_in)
            cat.stdin.close()
        except BaseException as exc:  # noqa: BLE001
            write_err.append(exc)

    feeder = threading.Thread(target=_feed, daemon=True)
    feeder.start()

    try:
        for mode, oid, rel_path, rel_parts in entries:
            header_line = cat.stdout.readline()
            if not header_line:
                raise CarryOverError("tree_export_failed", f"Unexpected EOF reading blob {oid}")
            hdr = header_line.decode("ascii").strip().split()
            if len(hdr) != 3 or hdr[1] != "blob":
                raise CarryOverError("tree_export_failed", f"Unexpected cat-file header for {rel_path}: {hdr}")
            size = int(hdr[2])
            data = cat.stdout.read(size)
            if len(data) != size:
                raise CarryOverError("tree_export_failed", f"Short read for blob {oid} ({rel_path})")
            trailing_nl = cat.stdout.read(1)
            if trailing_nl != b"\n":
                raise CarryOverError("tree_export_failed", f"Framing error reading blob {oid}")

            out_path = dest.joinpath(*rel_parts)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            if mode == "120000":
                target = data.decode("utf-8", "strict")
                _validate_symlink_target(rel_parts, target)
                os.symlink(target, out_path)
            else:
                out_path.write_bytes(data)
                os.chmod(out_path, 0o755 if mode == "100755" else 0o644)
    finally:
        feeder.join(timeout=10)
        cat.stdout.close()
        stderr_data = cat.stderr.read()
        cat.stderr.close()
        rc = cat.wait(timeout=30)

    if write_err:
        raise CarryOverError("tree_export_failed", f"Error feeding cat-file: {write_err[0]}")
    if rc != 0:
        raise CarryOverError(
            "tree_export_failed",
            f"git cat-file --batch failed (exit {rc}): {stderr_data.decode('utf-8', 'replace')[:300]}",
        )

    # Final cryptographic proof: recompute the git tree hash directly from disk.
    actual_tree = compute_dir_git_tree_sha(dest)
    if actual_tree != expected_tree:
        raise CarryOverError(
            "tree_export_mismatch",
            f"Exported test directory tree hash {actual_tree[:10]} != expected {expected_tree[:10]}.",
        )
    return actual_tree


# ---------------------------------------------------------------------------
# Airtight allowlist test seal (zero host sockets, zero host shared dirs, bounded)
# ---------------------------------------------------------------------------

def _systemd_scope_available() -> bool:
    if shutil.which("systemd-run") is None:
        return False
    env = dict(os.environ)
    uid = os.getuid()
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{uid}")
    env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path=/run/user/{uid}/bus")
    try:
        r = subprocess.run(
            ["systemd-run", "--user", "--scope", "-q", "-p", "TasksMax=16", "--", "true"],
            capture_output=True, text=True, check=False, timeout=10, env=env,
        )
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def untrusted_test_argv(
    project: eng.Project,
    exported_src: Path,
    command: str,
    stage_dir: Path,
    *,
    rlimit_as_bytes: int | None = DEFAULT_RLIMIT_AS_BYTES,
    tasks_max: int = DEFAULT_TASKS_MAX,
    fsize_bytes: int = DEFAULT_FSIZE_BYTES,
) -> tuple[list[str], Path]:
    """Build an airtight allowlist Linux namespace test command for untrusted code.

    Isolation properties:
      - `unshare -Urmnpif --mount-proc`: isolated User, Mount, Network, PID,
        and IPC namespaces (loopback `lo` only; no host routes, no host
        loopback services, no SysV IPC or POSIX mqueue sharing).
      - Masks `/run` (ro empty tmpfs — hides `/run/dbus/system_bus_socket`,
        `/run/systemd/resolve`, `/run/lock`, `/run/user/*`), `/var/run` (if
        non-symlink dir), `/etc/loam` (ro), `/dev/mqueue` (ro), and binds an
        empty ro file over `/etc/resolv.conf` so neither host Unix sockets nor
        libc/systemd DNS resolution can answer.
      - Replaces `$HOME`, `/tmp`, `/var/tmp`, and `/dev/shm` with private
        size-bounded RAM `tmpfs` mounts — zero host-shared writable directories.
      - Exposes only read-only `MCP_VENV` and `uv` (via `mount --bind -o ro`).
      - Copies `exported_src` (already verified against `HEAD^{tree}` by
        `export_exact_tree`) into `/tmp/work` and initializes a fresh 1-commit
        git repo with `core.attributesfile=/dev/null` and `core.autocrlf=false`.
      - Drops privileges via `unshare -U --map-user=<uid> --map-group=<gid>` +
        `setpriv --no-new-privs` + `prlimit --as=... --nproc=... --fsize=...` +
        `env -i`.
    """
    uid, gid = os.getuid(), os.getgid()
    real_home = Path(os.path.expanduser("~"))
    venv_dir = lc.MCP_VENV
    uv_bin = shutil.which("uv")
    have_venv = venv_dir.is_dir()
    have_uv = bool(uv_bin and Path(uv_bin).is_file())

    inner_work = "/tmp/work"
    inner_home = str(real_home)
    inner_venv = f"{inner_home}/.local/share/loam/mcp-venv"
    inner_uv = f"{inner_home}/.local/bin/uv"
    inner_cfg = "/tmp/seal-loam.toml"
    inner_locks = "/tmp/seal-locks"
    inner_path = f"{inner_home}/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    seal_email = f"seal+{uid}@seal.invalid"

    steps = [
        "set -e",
        "ip link set lo up 2>/dev/null || true",
        # Stage exported source, venv, and uv BEFORE replacing /tmp and $HOME.
        "mkdir -p /tmp/.seal-stage /tmp/.seal-stage/src /tmp/.seal-stage/venv",
        f"mount --bind {_q(str(exported_src))} /tmp/.seal-stage/src",
    ]
    if have_venv:
        steps.append(f"mount --bind {_q(str(venv_dir))} /tmp/.seal-stage/venv")
    if have_uv:
        steps += [
            ": > /tmp/.seal-stage/uv",
            f"mount --bind {_q(str(uv_bin))} /tmp/.seal-stage/uv",
        ]

    # Mask host sockets, host IPC, host shared tmp/shm, host /etc/loam, and $HOME.
    steps += [
        "mount -t tmpfs -o ro,nosuid,nodev,noexec,size=64k,mode=0555 loam-no-run /run",
        "[ -d /var/run ] && [ ! -L /var/run ] && mount -t tmpfs -o ro,nosuid,nodev,noexec,size=64k,mode=0555 loam-no-varrun /var/run || true",
        "[ -d /etc/loam ] && mount -t tmpfs -o ro,nosuid,nodev,noexec,size=64k,mode=0555 loam-no-etcloam /etc/loam || true",
        "[ -d /dev/mqueue ] && mount -t tmpfs -o ro,nosuid,nodev,noexec,size=64k,mode=0555 loam-no-mqueue /dev/mqueue || true",
        "mount -t tmpfs -o nosuid,nodev,size=128m,mode=1777 loam-seal-vartmp /var/tmp",
        "mount -t tmpfs -o nosuid,nodev,noexec,size=64m,mode=1777 loam-seal-shm /dev/shm",
        f"mount -t tmpfs -o nosuid,nodev,size=128m,mode=0700 loam-seal-home {_q(inner_home)}",
        "mkdir -p /tmp/.seal-newtmp",
        "mount -t tmpfs -o nosuid,nodev,size=512m,mode=1777 loam-seal-tmp /tmp/.seal-newtmp",
        "mkdir -p /tmp/.seal-newtmp/work /tmp/.seal-newtmp/seal-locks",
        "cp -a /tmp/.seal-stage/src/. /tmp/.seal-newtmp/work/",
        ": > /tmp/.seal-newtmp/.empty-resolv",
        "chmod 0444 /tmp/.seal-newtmp/.empty-resolv",
        "[ -e /etc/resolv.conf ] && mount --bind -o ro /tmp/.seal-newtmp/.empty-resolv /etc/resolv.conf 2>/dev/null || true",
    ]
    if have_venv:
        steps += [
            f"mkdir -p {_q(inner_venv)}",
            f"mount --bind -o ro /tmp/.seal-stage/venv {_q(inner_venv)}",
        ]
    if have_uv:
        steps += [
            f"mkdir -p {_q(str(Path(inner_uv).parent))}",
            f": > {_q(inner_uv)}",
            f"mount --bind -o ro /tmp/.seal-stage/uv {_q(inner_uv)}",
        ]

    steps += [
        "mount --move /tmp/.seal-newtmp /tmp",
        "rm -rf /tmp/.seal-stage 2>/dev/null || true",
        f"printf '[install]\\nname = \"Seal\"\\n[paths]\\nhome = \"%s\"\\nagents = \"%s\"\\n' {_q(inner_home)} {_q(inner_work)} > {_q(inner_cfg)}",
        "chmod 0444 " + _q(inner_cfg),
        f"mkdir -p {_q(inner_home + '/vault')} {_q(inner_home + '/ai-labs')} {_q(inner_home + '/plugins')}",
        f"cd {_q(inner_work)}",
        # Clean 1-commit git repo inside tmpfs; disable attributes & autocrlf so
        # `.gitattributes` inside the PR cannot transform checked-in files.
        "git -c init.defaultBranch=main -c core.autocrlf=false init -q",
        "git config user.name 'Seal Runner'",
        f"git config user.email {_q(seal_email)}",
        "git config core.autocrlf false",
        "git config core.attributesfile /dev/null",
        "GIT_ATTR_NOSYSTEM=1 git add -A",
        "git commit -q -m 'Sealed test tree'",
    ]

    inner_cmd = wt._shell_term_wrapper(command)  # noqa: SLF001
    prlimit_bits: list[str] = []
    if shutil.which("prlimit"):
        prlimit_bits = ["prlimit"]
        if rlimit_as_bytes is not None:
            prlimit_bits.append(f"--as={int(rlimit_as_bytes)}")
        prlimit_bits += [
            f"--nproc={int(tasks_max)}",
            f"--fsize={int(fsize_bytes)}",
            "--",
        ]
    exec_argv = [
        "unshare", "-U", f"--map-user={uid}", f"--map-group={gid}",
        "setpriv", "--no-new-privs", "--",
        *prlimit_bits,
        "env", "-i",
        f"PATH={inner_path}",
        f"HOME={inner_home}",
        "TMPDIR=/tmp",
        "LOAM_OFFLINE=1",
        f"LOAM_CONFIG={inner_cfg}",
        f"LOAM_LOCK_DIR={inner_locks}",
        "GIT_ATTR_NOSYSTEM=1",
        "LANG=C.UTF-8",
        "LC_ALL=C.UTF-8",
        "sh", "-c", inner_cmd,
    ]
    steps.append("exec " + " ".join(_q(a) for a in exec_argv))
    script = "\n".join(steps)
    return ["unshare", "-Urmnpif", "--mount-proc", "sh", "-c", script], stage_dir


def run_untrusted_tests(
    project: eng.Project,
    tree: Path,
    *,
    expected_tree: str | None = None,
    command: str | None = None,
    timeout_seconds: float = DEFAULT_TEST_TIMEOUT_SECONDS,
    memory_max_bytes: int = DEFAULT_MEMORY_MAX_BYTES,
    rlimit_as_bytes: int | None = None,
    tasks_max: int = DEFAULT_TASKS_MAX,
    fsize_bytes: int = DEFAULT_FSIZE_BYTES,
    max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
    max_total_output_bytes: int = DEFAULT_MAX_TOTAL_OUTPUT_BYTES,
    use_cgroup: bool = True,
) -> tuple[bool | None, str | None, str]:
    """Run tests on an exact, attribute-immune export inside the allowlist seal.

    Enforces wall-clock timeout, cgroup v2 `MemoryMax`/`TasksMax` (when
    available), per-process `prlimit` (`RLIMIT_AS` when cgroup is inactive or
    explicitly set, plus `NPROC` and `FSIZE`), and bounded streaming output
    (kills the process group if output exceeds `max_total_output_bytes` and
    keeps only the trailing `max_output_bytes`).
    """
    cmd = command if command is not None else wt.test_command(project)
    if not cmd:
        return None, None, ""
    want_tree = (expected_tree or _tree_sha(tree, "HEAD")).lower()
    stage_dir = Path(tempfile.mkdtemp(prefix="loam-untrusted-seal-"))
    try:
        exported_src = stage_dir / "src"
        actual_tree = export_exact_tree(tree, "HEAD", exported_src)
        if want_tree and actual_tree != want_tree:
            raise CarryOverError(
                "tree_export_mismatch",
                f"Exported tree {actual_tree[:10]} != expected {want_tree[:10]}.",
            )
        cgroup_active = bool(use_cgroup and _systemd_scope_available())
        effective_as = rlimit_as_bytes if rlimit_as_bytes is not None else (
            None if cgroup_active else DEFAULT_RLIMIT_AS_BYTES
        )
        argv, cwd = untrusted_test_argv(
            project,
            exported_src,
            cmd,
            stage_dir,
            rlimit_as_bytes=effective_as,
            tasks_max=tasks_max,
            fsize_bytes=fsize_bytes,
        )
        run_env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
        if cgroup_active:
            uid = os.getuid()
            run_env["XDG_RUNTIME_DIR"] = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{uid}")
            run_env["DBUS_SESSION_BUS_ADDRESS"] = os.environ.get(
                "DBUS_SESSION_BUS_ADDRESS", f"unix:path=/run/user/{uid}/bus",
            )
            argv = [
                "systemd-run", "--user", "--scope", "-q",
                "-p", f"MemoryMax={int(memory_max_bytes)}",
                "-p", "MemorySwapMax=0",
                "-p", f"TasksMax={int(tasks_max)}",
                "--",
                *argv,
            ]

        proc = subprocess.Popen(
            argv,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            env=run_env,
            start_new_session=True,
        )
        assert proc.stdout is not None
        fd = proc.stdout.fileno()
        os.set_blocking(fd, False)

        buf = bytearray()
        total_bytes = 0
        deadline = time.monotonic() + float(timeout_seconds)
        abort_reason: str | None = None

        def _kill_group() -> None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except OSError:
                pass
            try:
                proc.wait(timeout=_TERM_GRACE_SECONDS)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    pass
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass

        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    abort_reason = f"test suite exceeded {timeout_seconds:g}s wall-clock ceiling"
                    _kill_group()
                    break
                ready, _, _ = select.select([fd], [], [], min(0.25, remaining))
                if ready:
                    try:
                        chunk = os.read(fd, 65536)
                    except BlockingIOError:
                        chunk = b""
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    buf.extend(chunk)
                    if len(buf) > max_output_bytes:
                        del buf[: len(buf) - max_output_bytes]
                    if total_bytes > max_total_output_bytes:
                        abort_reason = (
                            f"test output exceeded hard limit ({max_total_output_bytes} bytes); killed"
                        )
                        _kill_group()
                        break
                elif proc.poll() is not None:
                    # Drain any last buffered bytes before exiting.
                    while True:
                        try:
                            chunk = os.read(fd, 65536)
                        except BlockingIOError:
                            break
                        if not chunk:
                            break
                        total_bytes += len(chunk)
                        buf.extend(chunk)
                        if len(buf) > max_output_bytes:
                            del buf[: len(buf) - max_output_bytes]
                    break
        finally:
            try:
                proc.stdout.close()
            except OSError:
                pass

        if proc.poll() is None:
            _kill_group()

        text = buf.decode("utf-8", "replace")
        if abort_reason is not None:
            body = wt.tail(text)
            return False, cmd, (body + "\n" if body else "") + abort_reason
        return proc.returncode == 0, cmd, wt.tail(text)
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Strict `local main == origin/main` & persistent sync hold
# ---------------------------------------------------------------------------

def write_sync_hold(repo: Path, info: dict[str, Any]) -> Path:
    """Persist `<repo>/.git/loam-sync-hold.json` so ordinary landings refuse
    loudly until a human inspects and resolves a post-merge sync/tree failure."""
    hold_path = wt.sync_hold_path(repo)
    payload = {**info, "recorded_at": _now_iso()}
    tmp = hold_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, hold_path)
    return hold_path


def require_exact_origin_main(
    repo: Path,
    *,
    expected_sha: str | None = None,
    allow_fast_forward: bool = True,
) -> tuple[bool, str, str]:
    """Require canonical `main` to match `origin/main` with zero drift.

    Refuses if a sync hold is active, if `git fetch origin main` fails, if
    local `main` is ahead or diverged, or if `expected_sha` is supplied and
    either `local` or `origin/main` moved away from it.
    Returns `(ok, code_or_sha, detail)`.
    """
    hold = wt.sync_hold_path(repo)
    if hold.is_file():
        return (
            False,
            "sync_held",
            f"Canonical main sync is held ({hold.name}); inspect local main vs origin/main "
            f"and remove that file before accepting or landing.",
        )
    if not wt.has_remote(repo):
        return False, "no_remote", f"Canonical checkout {repo} has no origin remote."
    if wt.local_main(repo):
        return False, "local_main", "This install tracks a release's own local main."
    if (_safe_git(repo, "symbolic-ref", "--short", "HEAD", check=False).stdout.strip() != wt.MAIN):
        return False, "not_on_main", f"Canonical checkout {repo} is not on {wt.MAIN}."
    fetch = _safe_git(repo, "fetch", "--quiet", "origin", wt.MAIN, check=False, timeout=120)
    if fetch.returncode != 0:
        return (
            False,
            "fetch_failed",
            f"Could not fetch origin/{wt.MAIN}: {(fetch.stderr or fetch.stdout).strip()[:300]}",
        )
    local = (wt.rev(repo, wt.MAIN) or "").lower()
    remote = (wt.rev(repo, f"origin/{wt.MAIN}") or "").lower()
    if not local or not remote:
        return False, "missing_ref", "Could not resolve local main or origin/main."
    if expected_sha is not None:
        want = expected_sha.lower()
        if local != want:
            return (
                False,
                "local_moved",
                f"Local main moved from {want[:10]} to {local[:10]} before merge.",
            )
        if remote != want:
            return (
                False,
                "origin_moved",
                f"origin/{wt.MAIN} moved from {want[:10]} to {remote[:10]} before merge.",
            )
        return True, local, ""
    if local == remote:
        return True, local, ""
    if allow_fast_forward and wt.is_ancestor(repo, local, remote):
        ff = _safe_git(repo, "merge", "--ff-only", remote, check=False)
        if ff.returncode != 0:
            return (
                False,
                "ff_failed",
                f"Could not fast-forward local main to origin/{wt.MAIN} ({remote[:10]}): {ff.stderr.strip()[:300]}",
            )
        return True, remote, ""
    if wt.is_ancestor(repo, remote, local):
        return (
            False,
            "local_ahead",
            f"Local main ({local[:10]}) is ahead of origin/{wt.MAIN} ({remote[:10]}). "
            f"Push or resolve unpushed local commits before accepting an outside PR.",
        )
    return (
        False,
        "diverged",
        f"Local main ({local[:10]}) and origin/{wt.MAIN} ({remote[:10]}) have diverged.",
    )


# ---------------------------------------------------------------------------
# GitHub rebase-merge + post-merge verification
# ---------------------------------------------------------------------------

def github_rebase_merge(
    repo_slug: str,
    pr_number: int,
    head_sha: str,
    *,
    gh_api: Callable[..., tuple[int, Any]] = _gh_api,
) -> dict[str, Any]:
    """Call GitHub's `PUT /repos/<repo>/pulls/<n>/merge` with `merge_method: rebase`
    pinned strictly to `head_sha`."""
    status, data = gh_api(
        f"/repos/{repo_slug}/pulls/{pr_number}/merge",
        method="PUT",
        payload={"merge_method": "rebase", "sha": head_sha},
        timeout=60,
    )
    if status != 200 or not isinstance(data, dict) or not data.get("merged"):
        msg = (data.get("message") if isinstance(data, dict) else str(data)) or f"HTTP {status}"
        code = "head_moved" if status == 409 else "gh_merge_failed"
        return {
            "ok": False,
            "code": code,
            "status": status,
            "merged_on_github": False,
            "detail": f"GitHub rebase-merge refused (HTTP {status}): {msg[:300]}",
        }
    return {
        "ok": True,
        "merged_on_github": True,
        "sha": str(data.get("sha") or "").strip().lower(),
    }


# ---------------------------------------------------------------------------
# Main carry-over entry point (clean rebase onto `main` ONLY)
# ---------------------------------------------------------------------------

def _write_progress(path: Path | None, data: dict[str, Any]) -> None:
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(
            json.dumps({**data, "updated_at": _now_iso()}, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp, path)
    except OSError:
        pass


def carry_over_pr(
    pr_number: int,
    *,
    expected_head_sha: str,
    expected_base_ref: str = REQUIRED_BASE_REF,
    repo_slug: str = DEFAULT_REPO,
    project_name: str = "Loam",
    thanks_comment: str = "",
    status_file: Path | None = None,
    require_github_check: bool = True,
    config_path: Path | None = None,
    gh_api: Callable[..., tuple[int, Any]] = _gh_api,
    test_runner: Callable[..., tuple[bool | None, str | None, str]] | None = None,
    test_command_override: str | None = None,
    use_cgroup: bool = True,
    before_merge_hook: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Test and rebase-merge a clean outside PR onto `main`, keeping contributor authorship.

    Never launches an engineer job, never writes a grant file, and never pushes
    a foreign-authored commit from this box. Conflicting PRs and PRs with merge
    commits return `state="needs_update"` before any PR code runs.
    """
    def progress(state: str, message: str, **extra: Any) -> dict[str, Any]:
        payload = {"state": state, "message": message, **extra}
        _write_progress(status_file, payload)
        return payload

    # 1. Off switch check (first gate — zero env override).
    if not accept_enabled(config_path=config_path):
        return progress(
            "failed",
            "Accepting outside contributions is not switched on yet "
            "(set `feedback.accept_enabled = true` in `/etc/loam/loam.toml` to enable).",
            ok=False,
            code="accept_disabled",
        )

    # 2. Validate inputs and project (refuse PR-landing projects — Finding 13).
    expected_head_sha = (expected_head_sha or "").strip().lower()
    if not SHA_RE.fullmatch(expected_head_sha):
        return progress(
            "failed",
            "A 40-character --head-sha (the exact PR head that was read) is required.",
            ok=False,
            code="missing_head_sha",
        )
    if expected_base_ref != REQUIRED_BASE_REF:
        return progress(
            "failed",
            f"Only pull requests targeting '{REQUIRED_BASE_REF}' can be accepted.",
            ok=False,
            code="base_not_main",
        )
    try:
        project = eng.resolve_project(project_name)
    except Exception as exc:  # noqa: BLE001
        return progress("failed", f"Unknown project {project_name!r}: {exc}", ok=False, code="unknown_project")
    if project.pull_request:
        return progress(
            "failed",
            f"Project {project.name!r} lands via pull requests and is not supported for direct carry-over.",
            ok=False,
            code="project_unsupported",
        )
    canonical = wt.canonical(project)

    # 3. Verify maintainer GitHub auth + live PR state (base == main, head == expected_head_sha).
    try:
        progress("checking", f"Checking pull request #{pr_number} and terms…")
        verify_gh_user(gh_api=gh_api)
        pr = fetch_pr_state(repo_slug, pr_number, gh_api=gh_api)
        head_sha, _base_sha = verify_pr_target_and_head(
            pr,
            repo_slug=repo_slug,
            pr_number=pr_number,
            expected_head_sha=expected_head_sha,
            expected_base_ref=expected_base_ref,
            phase="before_accept",
        )
        if require_github_check:
            gh_check = _check_github_terms_gate(repo_slug, head_sha, gh_api=gh_api)
            if not gh_check["ok"]:
                raise CarryOverError("terms_check_not_passed", gh_check["detail"])
    except CarryOverError as exc:
        return progress(exc.state, exc.message, ok=False, code=exc.code, **exc.extra)

    pr_user = str(((pr.get("user") or {}).get("login")) or "")
    pr_assoc = str(pr.get("author_association") or "")
    head_repo = str((((pr.get("head") or {}).get("repo") or {}).get("full_name")) or "")

    # 4. Require canonical main == origin/main under live_lock (capture main_tested).
    with loam_lock.live(project.live_lock, f"pr-accept-{pr_number}"):
        ok_sync, main_or_code, sync_detail = require_exact_origin_main(canonical)
        if not ok_sync:
            return progress("failed", sync_detail, ok=False, code=main_or_code)
        main_tested = main_or_code

    # 5. Ephemeral scratch clone: fetch PR head, verify linear history, DCO+CLA,
    #    cherry-pick cleanly onto main_tested, check pushDeny, capture exact tree + commits.
    scratch_root = Path(tempfile.mkdtemp(prefix=f"loam-accept-pr{pr_number}-"))
    try:
        scratch = scratch_root / "repo"
        progress("rebasing", f"Checking whether #{pr_number} applies cleanly to main…")
        clone_proc = subprocess.run(
            ["git", *_SAFE_GIT_FLAGS, "clone", "--quiet", "--shared", str(canonical), str(scratch)],
            capture_output=True, text=True, check=False, timeout=120,
        )
        if clone_proc.returncode != 0:
            return progress(
                "failed",
                f"Could not create scratch clone: {clone_proc.stderr.strip()[:300]}",
                ok=False,
                code="clone_failed",
            )
        _safe_git(scratch, "checkout", "--quiet", "-B", "accept-work", main_tested)
        origin_url = _safe_git(canonical, "remote", "get-url", "origin", check=False).stdout.strip()
        if not origin_url:
            return progress("failed", "Canonical repository has no origin URL.", ok=False, code="no_remote")
        pr_ref = f"refs/loam/pr-{pr_number}"
        fetch_pr = _safe_git(
            scratch, "fetch", "--quiet", "--no-tags", origin_url,
            f"+refs/pull/{pr_number}/head:{pr_ref}", check=False, timeout=180,
        )
        if fetch_pr.returncode != 0:
            return progress(
                "failed",
                f"Could not fetch pull request #{pr_number}: {fetch_pr.stderr.strip()[:300]}",
                ok=False,
                code="fetch_pr_failed",
            )
        fetched_head = (wt.rev(scratch, pr_ref) or "").lower()
        if fetched_head != head_sha:
            return progress(
                "failed",
                f"Pull request #{pr_number} moved to {fetched_head[:10]} while fetching "
                f"(expected {head_sha[:10]}). Re-read the updated pull request before accepting.",
                ok=False,
                code="head_moved",
            )

        mb_proc = _safe_git(scratch, "merge-base", main_tested, pr_ref, check=False)
        if mb_proc.returncode != 0 or not mb_proc.stdout.strip():
            return progress(
                "needs_update",
                "Needs updating — this pull request has no common history with main.",
                ok=False,
                code="no_merge_base",
            )
        merge_base = mb_proc.stdout.strip().lower()

        try:
            pr_shas = _enumerate_linear_commits(scratch, merge_base, pr_ref)
        except CarryOverError as exc:
            return progress(exc.state, exc.message, ok=False, code=exc.code)
        if not pr_shas:
            return progress(
                "failed",
                f"Pull request #{pr_number} has no commits ahead of main.",
                ok=False,
                code="empty_pr",
            )

        # Self-verify DCO + CLA-1.0 locally against main_tested:CLA.md (NUL-safe).
        cla_meta = pr_terms._read_base_cla_metadata(scratch, main_tested)  # noqa: SLF001
        raw_commits = pr_terms._git_log_commits(scratch, merge_base, pr_ref)  # noqa: SLF001
        if len(raw_commits) != len(pr_shas):
            return progress(
                "failed",
                "Commit enumeration mismatch while verifying sign-off and CLA.",
                ok=False,
                code="commit_parse_mismatch",
            )
        terms_res = pr_terms.check_commits(
            raw_commits,
            pr_user=pr_user,
            pr_author_association=pr_assoc,
            base_repo=repo_slug,
            head_repo=head_repo,
            expected_version=str(cla_meta.get("version") or pr_terms.CLA_VERSION),
            owner_login=cla_meta.get("owner_login"),
        )
        if not terms_res.get("ok"):
            return progress(
                "failed",
                "Sign-off or contributor agreement check did not pass on every commit.",
                ok=False,
                code="terms_check_not_passed",
                detail=pr_terms.format_failure(terms_res)[:600],
            )

        # Cherry-pick each commit onto main_tested; refuse conflicts cleanly (ZERO PR code runs).
        owner_name, owner_email = wt.identity(canonical)
        cp_env = {
            "GIT_COMMITTER_NAME": owner_name or "Loam Maintainer",
            "GIT_COMMITTER_EMAIL": owner_email or "maintainer@loam.invalid",
        }
        for csha in pr_shas:
            cp = _safe_git(
                scratch, "cherry-pick", "--keep-redundant-commits", csha,
                check=False, env=cp_env, timeout=120,
            )
            if cp.returncode != 0:
                _safe_git(scratch, "cherry-pick", "--abort", check=False)
                return progress(
                    "needs_update",
                    "Needs updating before it can be added — Loam changed in the same place.",
                    ok=False,
                    code="conflict",
                )

        rebased_head = (wt.rev(scratch, "HEAD") or "").lower()
        rebased_shas = _enumerate_linear_commits(scratch, main_tested, rebased_head)
        if len(rebased_shas) != len(pr_shas):
            return progress(
                "needs_update",
                "Needs updating — rebasing onto main changed the commit count.",
                ok=False,
                code="rebase_mismatch",
            )

        # Scan every rebased commit against `loam.pushDeny` BEFORE running tests.
        deny_problems = check_commits_against_push_deny(canonical, scratch, rebased_shas)
        if deny_problems:
            return progress(
                "failed",
                "Refused by pushDeny: " + "; ".join(deny_problems[:5]),
                ok=False,
                code="push_deny",
                problems=deny_problems,
            )

        expected_tree = _tree_sha(scratch, "HEAD")
        expected_commits = [commit_fingerprint(scratch, s) for s in rebased_shas]

        # Validate exact tree exportability (refuses submodules / escaping symlinks BEFORE running tests).
        # 6. Run full test suite in the airtight allowlist seal (OUTSIDE live_lock).
        progress("testing", f"Running full tests on #{pr_number} inside the sealed sandbox…")
        runner = test_runner or run_untrusted_tests
        try:
            if test_runner is not None:
                passed, cmd_used, out_tail = runner(
                    project, scratch, expected_tree=expected_tree,
                    command=test_command_override, use_cgroup=use_cgroup,
                )
            else:
                passed, cmd_used, out_tail = run_untrusted_tests(
                    project, scratch, expected_tree=expected_tree,
                    command=test_command_override, use_cgroup=use_cgroup,
                )
        except CarryOverError as exc:
            return progress(exc.state, exc.message, ok=False, code=exc.code, **exc.extra)

        if passed is not True:
            return progress(
                "failed",
                f"Tests failed on #{pr_number}; nothing was merged.",
                ok=False,
                code="tests_failed" if passed is False else "no_tests",
                test_command=cmd_used,
                test_tail=(out_tail or "")[-1200:],
            )

        # Optional test-only hook to simulate mid-flight mutations (off switch, force-push, base retarget).
        if before_merge_hook is not None:
            before_merge_hook()

        # 7. Re-check off switch BEFORE acquiring lock and again INSIDE lock right before merge.
        if not accept_enabled(config_path=config_path):
            return progress(
                "failed",
                "Accepting was switched off while tests were running; nothing merged.",
                ok=False,
                code="accept_disabled",
            )

        # 8. Under live_lock: re-check off switch, exact main, live PR base+head, merge on GitHub,
        #    fetch origin/main, verify exact tree + every commit, then fast-forward local main.
        progress("merging", f"Re-checking #{pr_number} and merging on GitHub…")
        with loam_lock.live(project.live_lock, f"pr-accept-{pr_number}"):
            if not accept_enabled(config_path=config_path):
                return progress(
                    "failed",
                    "Accepting was switched off before merge; nothing merged.",
                    ok=False,
                    code="accept_disabled",
                )
            ok_still, still_code, still_detail = require_exact_origin_main(
                canonical, expected_sha=main_tested, allow_fast_forward=False,
            )
            if not ok_still:
                return progress("failed", still_detail, ok=False, code=still_code)

            try:
                pr_live = fetch_pr_state(repo_slug, pr_number, gh_api=gh_api)
                verify_pr_target_and_head(
                    pr_live,
                    repo_slug=repo_slug,
                    pr_number=pr_number,
                    expected_head_sha=head_sha,
                    expected_base_ref=expected_base_ref,
                    phase="before_merge",
                )
            except CarryOverError as exc:
                return progress(exc.state, exc.message, ok=False, code=exc.code, **exc.extra)

            gh_res = github_rebase_merge(repo_slug, pr_number, head_sha, gh_api=gh_api)
            if not gh_res.get("ok"):
                return progress(
                    "failed",
                    str(gh_res.get("detail") or "GitHub rebase-merge failed."),
                    ok=False,
                    code=str(gh_res.get("code") or "gh_merge_failed"),
                    merged_on_github=False,
                )

            # Fetch origin/main and verify exact tree + every commit BEFORE moving local main.
            fetch_after = _safe_git(canonical, "fetch", "--quiet", "origin", wt.MAIN, check=False, timeout=120)
            if fetch_after.returncode != 0:
                msg = (
                    f"Pull request #{pr_number} merged on GitHub, but fetching origin/main failed: "
                    f"{(fetch_after.stderr or fetch_after.stdout).strip()[:250]}. Local main was not moved."
                )
                write_sync_hold(canonical, {
                    "pr_number": pr_number, "code": "merged_sync_failed", "message": msg,
                    "main_tested": main_tested, "expected_tree": expected_tree,
                })
                return progress(
                    "not_landed", msg, ok=False, code="merged_sync_failed",
                    merged_on_github=True, sha=gh_res.get("sha"), tree_matched=False,
                )

            origin_after = (wt.rev(canonical, f"origin/{wt.MAIN}") or "").lower()
            problems = verify_merged_commits(
                canonical,
                main_tested,
                origin_after,
                expected_commits,
                expected_tree=expected_tree,
                deny_repo=canonical,
            )
            if problems:
                actual_tree = _tree_sha(canonical, f"origin/{wt.MAIN}")
                code = "tree_mismatch" if actual_tree != expected_tree else "commit_mismatch"
                msg = (
                    f"Pull request #{pr_number} merged on GitHub ({origin_after[:10]}), but post-merge "
                    f"verification failed ({'; '.join(problems[:3])}). Local main was NOT moved and "
                    f"subsequent landings are held until a person clears `.git/loam-sync-hold.json`."
                )
                write_sync_hold(canonical, {
                    "pr_number": pr_number, "code": code, "message": msg,
                    "main_tested": main_tested, "origin_sha": origin_after,
                    "expected_tree": expected_tree, "actual_tree": actual_tree,
                    "problems": problems,
                })
                return progress(
                    "not_landed", msg, ok=False, code=code,
                    merged_on_github=True, sha=origin_after,
                    tree_matched=(actual_tree == expected_tree),
                    problems=problems,
                )

            ff_after = _safe_git(canonical, "merge", "--ff-only", origin_after, check=False)
            if ff_after.returncode != 0:
                msg = (
                    f"Pull request #{pr_number} merged on GitHub ({origin_after[:10]}), but local "
                    f"fast-forward failed: {ff_after.stderr.strip()[:250]}. Local main was not moved "
                    f"and subsequent landings are held until a person clears `.git/loam-sync-hold.json`."
                )
                write_sync_hold(canonical, {
                    "pr_number": pr_number, "code": "merged_sync_failed", "message": msg,
                    "main_tested": main_tested, "origin_sha": origin_after,
                    "expected_tree": expected_tree,
                })
                return progress(
                    "not_landed", msg, ok=False, code="merged_sync_failed",
                    merged_on_github=True, sha=origin_after, tree_matched=True,
                )

        # 9. Post optional thanks comment as owner (outside lock).
        comment_res = (
            post_pr_comment(repo_slug, pr_number, thanks_comment, gh_api=gh_api)
            if thanks_comment.strip()
            else {"posted": False, "reason": "none requested"}
        )
        authors = sorted({f"{c['author_name']} <{c['author_email']}>" for c in expected_commits})
        return progress(
            "landed",
            "In Loam — going out with the next release.",
            ok=True,
            pr_number=pr_number,
            sha=origin_after,
            head_sha=head_sha,
            tree_matched=True,
            commits_verified=True,
            merge_method="rebase",
            merged_on_github=True,
            comment=comment_res,
            authors=authors,
        )
    finally:
        shutil.rmtree(scratch_root, ignore_errors=True)


# ---------------------------------------------------------------------------
# CLI entry point (`bin/loam-accept-pr`)
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="loam-accept-pr",
        description="Test and rebase-merge a clean outside PR onto main under its author's name.",
    )
    ap.add_argument("--pr", type=int, required=True, help="Pull request number to accept")
    ap.add_argument("--head-sha", default="", help="Exact 40-hex commit SHA that was read (required)")
    ap.add_argument("--base", default=REQUIRED_BASE_REF, help="Expected target branch (must be main)")
    ap.add_argument("--repo", default=DEFAULT_REPO, help="GitHub repository slug (default: loamhq/loam)")
    ap.add_argument("--project", default="Loam", help="Direct-push project name (default: Loam)")
    ap.add_argument("--thanks-file", type=Path, help="Optional file containing thanks comment text")
    ap.add_argument("--status-file", type=Path, help="Optional JSON path updated as steps run")
    ap.add_argument("--no-github-check", action="store_true", help="Skip GitHub Actions check-run lookup (tests only)")
    args = ap.parse_args(argv)

    thanks = ""
    if args.thanks_file and args.thanks_file.is_file():
        thanks = args.thanks_file.read_text(encoding="utf-8")

    res = carry_over_pr(
        args.pr,
        expected_head_sha=args.head_sha,
        expected_base_ref=args.base,
        repo_slug=args.repo,
        project_name=args.project,
        thanks_comment=thanks,
        status_file=args.status_file,
        require_github_check=not args.no_github_check,
    )
    print(json.dumps(res, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
