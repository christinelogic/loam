#!/usr/bin/env python3
"""Ensure no per-install generated harness file is tracked in git.

Per-install files (`engineer/*`, `reviewer/*`, `app/{CLAUDE.md,role.md,project.md,.claude/*}`)
are rendered by `bin/provision` and excluded via `.git/info/exclude`. If a commit or
release ever tracked one, `git merge --ff-only` / `loam update` would overwrite live
configuration on every owner's install.

Run: python3 tests/test_no_tracked_harness.py
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import subprocess
import sys
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AGENTS / "lib"))

import loam_config as lc  # noqa: E402


def _load_provision_harness_paths() -> tuple[str, ...]:
    path = AGENTS / "bin" / "provision"
    loader = importlib.machinery.SourceFileLoader("provision_harness_guard", str(path))
    spec = importlib.util.spec_from_loader("provision_harness_guard", loader)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return tuple(getattr(mod, "HARNESS_PATHS"))


def forbidden_prefixes() -> list[str]:
    """Derive every per-install excluded path directly from the generators."""
    harness = _load_provision_harness_paths()
    # Match bin/provision:ensure_engineer_excluded() and exclude_harness(AGENTS, "app"):
    # app/memory/ is tracked repository history; every other harness entry is per-install.
    app_paths = [f"app/{p.rstrip('/')}" for p in harness if p != "memory/"]
    return sorted({
        *(p.rstrip("/") for p in lc.ENGINEER_HARNESS),
        *(p.rstrip("/") for p in lc.REVIEWER_HARNESS),
        *app_paths,
    })


def check_tracked(tracked: list[str], forbidden: list[str]) -> list[str]:
    hits: list[str] = []
    for rel in tracked:
        norm = rel.strip().lstrip("./").lstrip("/")
        for pat in forbidden:
            if norm == pat or norm.startswith(pat + "/"):
                hits.append(f"{norm} (matches {pat})")
                break
    return hits


def main() -> int:
    forbidden = forbidden_prefixes()
    assert forbidden, "generator returned empty forbidden harness list"
    # Self-test: synthetic collision MUST be caught.
    synth = check_tracked(["README.md", "reviewer/.claude/settings.json", "app/CLAUDE.md"], forbidden)
    if len(synth) != 2:
        print(f"FAIL  self-test expected 2 harness collisions, got {synth!r}")
        return 1
    print("PASS  self-test catches tracked reviewer/.claude/settings.json and app/CLAUDE.md")

    # Self-test: app/memory/ and engineer/memory/ are allowed repository history.
    allowed = check_tracked(["app/memory/MEMORY.md", "engineer/memory/MEMORY.md"], forbidden)
    if allowed:
        print(f"FAIL  self-test flagged allowed memory files: {allowed!r}")
        return 1
    print("PASS  self-test allows tracked app/memory/ and engineer/memory/")

    # Live repository check (skip gracefully on a git-archive snapshot without .git).
    if not (AGENTS / ".git").exists():
        print("SKIP  not a git checkout (.git missing); self-tests passed")
        print("\nOK: 0 failure(s)")
        return 0
    res = subprocess.run(
        ["git", "-C", str(AGENTS), "ls-files", "-z"],
        capture_output=True, check=True,
    )
    tracked = [raw.decode("utf-8", errors="surrogateescape") for raw in res.stdout.split(b"\x00") if raw]
    hits = check_tracked(tracked, forbidden)
    if hits:
        print("FAIL  tracked file(s) collide with per-install generated harness paths:")
        for h in hits:
            print(f"      - {h}")
        return 1
    print(f"PASS  0/{len(tracked)} tracked files collide with {len(forbidden)} per-install harness paths")
    print("\nOK: 0 failure(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
