#!/usr/bin/env python3
"""Real-CLI, real-git-object regression suite for `bin/loam-accept-pr` and `lib/loam_pr_accept.py`.

Exercises the real `bin/loam-accept-pr` executable, `loam_worktree.sync_with_origin`,
and `loam_results.kick_all` against real git objects and a `gh` stub on `PATH`
inside production-layout scratch installs (`agents/engineer/` beside `agents/.git/`).
Zero injected test-only kwargs in production code.
"""
from __future__ import annotations

import atexit
from concurrent.futures import ThreadPoolExecutor
import fcntl
import getpass
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT / "tests"))

if not os.environ.get("LOAM_CONFIG"):
    _boot_dir = Path(tempfile.mkdtemp(prefix="loam-accept-boot-"))
    _boot_cfg = _boot_dir / "loam.toml"
    _boot_cfg.write_text(
        f'user = "{getpass.getuser()}"\n[paths]\nhome = "{_boot_dir}/home"\n'
        f'root = "{ROOT}"\nstate = "{_boot_dir}/state"\n',
        encoding="utf-8",
    )
    os.environ["LOAM_CONFIG"] = str(_boot_cfg)
    atexit.register(lambda d=_boot_dir: __import__("shutil").rmtree(d, ignore_errors=True))

import loam_pr_accept as pa  # noqa: E402
import loam_worktree as wt  # noqa: E402
from pr_accept_lab import AcceptLab, BASE40, REPO_ROOT, cleanup_session  # noqa: E402

atexit.register(cleanup_session)

_print_lock = threading.Lock()
fails: list[str] = []


def check(name: str, cond: bool, detail: Any = "") -> None:
    with _print_lock:
        if cond:
            print(f"PASS  {name}", flush=True)
        else:
            print(f"FAIL  {name}: {detail}", flush=True)
            fails.append(f"{name}: {detail}")


def _fresh_pr(name: str, *, files: dict[str, Any] | None = None, accept_on: bool = True,
              title: str = "Fix greeting", opener: str = "ada-sample", **pr_kw: Any) -> AcceptLab:
    lab = AcceptLab(name, accept_on=accept_on)
    lab.fork_from()
    lab.fork_commit(files if files is not None else {"docs/guide.txt": BASE40 + "line 41\n"})
    lab.open_pr(7, title=title, opener=opener, **pr_kw)
    return lab


def _find_line(path: Path, needle: str, *, occurrence: int = 1) -> int:
    hits = [i for i, ln in enumerate(path.read_text(encoding="utf-8").splitlines(), 1) if needle in ln]
    if len(hits) < occurrence:
        raise RuntimeError(f"needle {needle!r} (#{occurrence}) not found in {path}")
    return hits[occurrence - 1]


def _expire_hold(lab: AcceptLab) -> None:
    h = lab.hold()
    assert h is not None
    h["resolve_deadline_epoch"] = int(time.time()) - 5
    lab.hold_path().write_text(json.dumps(h), encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. Ordinary install, switch boundary, & production canonical layout (p10, A_M01)
# ---------------------------------------------------------------------------

def test_ordinary_install_and_switch_boundary() -> None:
    # Accept OFF refuses immediately with zero gh calls.
    with _fresh_pr("accept_off", accept_on=False) as lab:
        rc, res, _, _ = lab.accept(digest="a" * 64)
        check("accept_off refuses with accept_disabled and zero gh calls",
              rc != 0 and (res or {}).get("code") == "accept_disabled" and len(lab.calls()) == 0,
              (rc, res, lab.calls()))

    # LOAM_CONFIG pointing at accept_enabled=true cannot override /etc/loam/loam.toml=false.
    check("DEFAULT_CONFIG_PATH is hardcoded /etc/loam/loam.toml",
          pa.DEFAULT_CONFIG_PATH == Path("/etc/loam/loam.toml"),
          pa.DEFAULT_CONFIG_PATH)
    with _fresh_pr("switch_env", accept_on=False) as lab:
        alt_cfg = lab.dir / "evil_loam.toml"
        alt_cfg.write_text(
            f'user = "{getpass.getuser()}"\n[paths]\nhome = "{lab.dir}/home"\nroot = "{lab.canon}"\n'
            f'state = "{lab.dir}/state/loam"\n[feedback]\naccept_enabled = true\n',
            encoding="utf-8",
        )
        rc, res, _, _ = lab.accept(digest="a" * 64, env=lab.env(LOAM_CONFIG=str(alt_cfg)))
        check("LOAM_CONFIG cannot flip accept_enabled on",
              rc != 0 and (res or {}).get("code") == "accept_disabled",
              (rc, res))

    # --check-hold when no hold stands makes zero gh calls.
    with AcceptLab("no_hold", accept_on=False) as lab:
        rc, res, _, _ = lab.cli("--check-hold")
        check("resolve_hold when clear returns hold_active=False with zero gh calls",
              rc == 0 and (res or {}).get("hold_active") is False and len(lab.calls()) == 0,
              (rc, res, lab.calls()))

    # Production layout: proj.root is <canon>/engineer, wt.canonical(proj) is <canon> (A_M01).
    with AcceptLab("prod_layout") as lab:
        g = lab.landing_gate()
        check("production layout resolves canonical != engineer/ and hold in .git/ (A_M01)",
              g["ready"] is True
              and Path(g["project_root"]).name == "engineer"
              and Path(g["canonical"]) == lab.canon
              and Path(g["hold_path"]) == lab.canon / ".git" / "loam-sync-hold.json"
              and not (lab.canon / "engineer" / "loam-sync-hold.json").exists(),
              g)

    # wt.sync_hold_path handles normal .git dir, worktree pointer, and refuses broken/FIFO .git.
    with tempfile.TemporaryDirectory(prefix="loam-gitdir-") as td:
        base = Path(td)
        no_git = base / "no_git"; no_git.mkdir()
        check("sync_hold_path None when .git missing", wt.sync_hold_path(no_git) is None)

        bad_file = base / "bad_file"; bad_file.mkdir()
        (bad_file / ".git").write_text("not a gitdir pointer\n", encoding="utf-8")
        check("sync_hold_path None on garbage .git file", wt.sync_hold_path(bad_file) is None)

        empty_dir = base / "empty_dir"; (empty_dir / ".git").mkdir(parents=True)
        check("sync_hold_path None on .git dir without HEAD", wt.sync_hold_path(empty_dir) is None)

        fifo_repo = base / "fifo_repo"; fifo_repo.mkdir()
        os.mkfifo(fifo_repo / ".git")
        check("sync_hold_path None on FIFO .git", wt.sync_hold_path(fifo_repo) is None)

        wt_repo = base / "wt_repo"; wt_repo.mkdir()
        real_gd = base / "real_gd"; real_gd.mkdir()
        (real_gd / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (wt_repo / ".git").write_text(f"gitdir: {real_gd}\n", encoding="utf-8")
        check("sync_hold_path resolves worktree .git pointer",
              wt.sync_hold_path(wt_repo) == real_gd / "loam-sync-hold.json",
              wt.sync_hold_path(wt_repo))

    # Release install (loam.localMain=true) sync_with_origin is a clean no-op with zero alerts.
    with AcceptLab("release_install", accept_on=False) as lab:
        lab.g(lab.canon, "config", "loam.localMain", "true")
        lab.main_commit({"docs/upstream.txt": "upstream\n"}, sync_canon=False)
        g = lab.landing_gate()
        check("release install (localMain=true) sync_with_origin no-ops without alert",
              g["ready"] is True and lab.local_main() == lab.base and len(lab.facts()) == 0,
              (g, lab.facts()))


# ---------------------------------------------------------------------------
# 2. Happy path, live lock (X11), pre-merge hold (X12), PUT sha (X5), & tree matrix (p03)
# ---------------------------------------------------------------------------

def test_happy_path_lock_and_pre_merge_hold() -> None:
    with _fresh_pr("happy") as lab:
        probe_out = lab.dir / "pre_put_probe.json"
        lock_file = lab.lock_path()
        hold_file = lab.hold_path()
        # Probe runs inside PUT /merge pre_hook to prove live lock IS held (X11) and
        # pre-merge hold ALREADY exists on disk (X12) before GitHub merge is called.
        hook = lab.write_hook("pre_put", f"""
            import fcntl, json, pathlib
            lf = pathlib.Path({str(lock_file)!r})
            locked = False
            if lf.exists():
                fp = lf.open("a+")
                try:
                    fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(fp.fileno(), fcntl.LOCK_UN)
                except BlockingIOError:
                    locked = True
                fp.close()
            hf = pathlib.Path({str(hold_file)!r})
            hd = json.loads(hf.read_text()) if hf.is_file() else None
            pathlib.Path({str(probe_out)!r}).write_text(json.dumps({{"locked": locked, "hold": hd}}))
        """)
        lab.fault("PUT", r"/merge$", "", pre_hook=hook)
        rc, res, _, _ = lab.accept(extra=("--thanks=Thank you, Ada!",))
        probe = json.loads(probe_out.read_text(encoding="utf-8")) if probe_out.is_file() else {}
        merges = lab.state().get("merges") or []
        comments = lab.state().get("comments") or []
        rf = lab.result_json()
        check("happy path lands with verified tree, 1 thanks, cleared hold, and result file",
              rc == 0 and (res or {}).get("ok") is True and (res or {}).get("state") == "landed"
              and lab.local_main() == lab.tip() and lab.tip() != lab.base
              and lab.hold() is None and (rf or {}).get("state") == "landed"
              and len(merges) == 1 and len(comments) == 1 and comments[0]["body"] == "Thank you, Ada!",
              (rc, res, rf, len(merges), comments))
        check("X11: live lock is held during PUT /merge",
              probe.get("locked") is True, probe)
        check("X12: pre-merge hold exists with merge_in_flight before PUT /merge",
              isinstance(probe.get("hold"), dict) and probe["hold"].get("state") == "merge_in_flight"
              and int(probe["hold"].get("pid") or 0) > 0,
              probe)
        check("X5: PUT /merge payload includes exact pinned head sha",
              len(merges) == 1 and (merges[0].get("payload") or {}).get("sha") == lab.head(),
              merges)

    # Also prove loam_lock.Busy returns code=busy cleanly (X11 complement).
    with _fresh_pr("busy_lock") as lab:
        lock_file = lab.lock_path()
        lock_file.parent.mkdir(parents=True, exist_ok=True)
        with lock_file.open("a+", encoding="utf-8") as fp:
            fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            p = lab.py(f"""
                import json, loam_pr_accept as pa
                r = pa.carry_over_pr(7, expected_head_sha={lab.head()!r},
                                     expected_diff_sha256={lab.engine_digest()['digest']!r},
                                     expected_title="Fix greeting", repo_slug={lab.slug!r}, lock_wait_s=0.1)
                print(json.dumps(r))
            """)
            fcntl.flock(fp.fileno(), fcntl.LOCK_UN)
        res = json.loads(p.stdout.strip().splitlines()[-1]) if p.returncode == 0 else None
        check("loam_lock.Busy returns code=busy cleanly with zero merges",
              (res or {}).get("code") == "busy" and len(lab.state().get("merges") or []) == 0,
              (p.returncode, res, p.stderr[-200:]))

    # Hold write failure refuses before PUT /merge is ever called (X12 complement).
    with _fresh_pr("hold_unwritable") as lab:
        lab.hold_path().mkdir()
        rc, res, _, _ = lab.accept()
        check("X12: unwritable hold refuses with hold_write_failed and zero merges",
              rc != 0 and (res or {}).get("code") == "hold_write_failed"
              and len(lab.state().get("merges") or []) == 0,
              (rc, res))


def test_tree_matrix_and_single_merge_base() -> None:
    # Behind main (unrelated file) lands cleanly with both changes present.
    with AcceptLab("behind_unrel") as lab:
        lab.fork_from(lab.base)
        lab.fork_commit({"docs/new_doc.txt": "hello\n"})
        lab.open_pr()
        lab.main_commit({"lib/unrelated.py": "U = 1\n"})
        rc, res, _, _ = lab.accept()
        check("behind-main unrelated PR lands with both changes intact",
              rc == 0 and (res or {}).get("state") == "landed"
              and (lab.canon / "docs/new_doc.txt").read_text() == "hello\n"
              and (lab.canon / "lib/unrelated.py").read_text() == "U = 1\n",
              (rc, res))

    # Behind main (same file) refused pre-merge as needs_update (no 3-way merge).
    with AcceptLab("behind_same") as lab:
        lab.fork_from(lab.base)
        lab.fork_commit({"docs/guide.txt": BASE40 + "pr bottom\n"})
        lab.open_pr()
        lab.main_commit({"docs/guide.txt": "main top\n" + BASE40})
        rc, res, _, _ = lab.accept()
        check("behind-main same-file PR refused pre-merge as needs_update",
              rc != 0 and (res or {}).get("state") == "needs_update"
              and len(lab.state().get("merges") or []) == 0 and lab.hold() is None,
              (rc, res))

    # Vanished parent directory (A_M22): main renames olddir/ -> newdir/, PR adds olddir/two.txt.
    with AcceptLab("vanished_dir") as lab:
        lab.fork_from(lab.base)
        lab.fork_commit({"olddir/two.txt": "two\n"})
        lab.open_pr()
        lab.main_commit(mv=[("olddir/one.txt", "newdir/one.txt")])
        rc, res, _, _ = lab.accept()
        check("A_M22: PR resurrecting vanished directory refused pre-merge as needs_update",
              rc != 0 and (res or {}).get("state") == "needs_update"
              and len(lab.state().get("merges") or []) == 0 and not (lab.canon / "olddir").exists(),
              (rc, res))

    # Clean rename + executable mode 100755 land with exact tree SHA.
    with AcceptLab("rename_and_exec") as lab:
        lab.fork_from(lab.base)
        lab.fork_commit({"docs/run.sh": "#!/bin/sh\necho ok\n"}, mv=[("docs/guide.txt", "docs/manual.txt")],
                        modes={"docs/run.sh": "+x"})
        lab.open_pr()
        rc, res, _, _ = lab.accept()
        mode_in_git = lab.g(lab.canon, "ls-tree", "HEAD", "docs/run.sh")
        check("clean rename + 100755 script lands with verified mode and tree",
              rc == 0 and (res or {}).get("state") == "landed" and mode_in_git.startswith("100755 "),
              (rc, res, mode_in_git))

    # Rename over main-edited file refused pre-merge as needs_update.
    with AcceptLab("rename_main_edit") as lab:
        lab.fork_from(lab.base)
        lab.fork_commit(mv=[("docs/guide.txt", "docs/manual.txt")])
        lab.open_pr()
        lab.main_commit({"docs/guide.txt": BASE40 + "main edit\n"})
        rc, res, _, _ = lab.accept()
        check("rename over main-edited file refused pre-merge as needs_update",
              rc != 0 and (res or {}).get("state") == "needs_update"
              and len(lab.state().get("merges") or []) == 0,
              (rc, res))

    # S4: file->dir and dir->file kind swaps refused pre-merge as path_kind_change.
    with AcceptLab("file_to_dir") as lab:
        lab.fork_from(lab.base)
        lab.fork_commit({"README.md/sub.txt": "sub\n"}, rm=["README.md"])
        lab.open_pr()
        rc, res, _, _ = lab.accept()
        check("S4: file->dir swap refused pre-merge as path_kind_change",
              rc != 0 and (res or {}).get("code") == "path_kind_change"
              and len(lab.state().get("merges") or []) == 0,
              (rc, res))

    with AcceptLab("dir_to_file") as lab:
        lab.fork_from(lab.base)
        lab.fork_commit({"pkg": "now a file\n"}, rm=["pkg/a.py"])
        lab.open_pr()
        rc, res, _, _ = lab.accept()
        check("S4: dir->file swap refused pre-merge as path_kind_change",
              rc != 0 and (res or {}).get("code") == "path_kind_change"
              and len(lab.state().get("merges") or []) == 0,
              (rc, res))

    # S4: non-UTF-8 filename (rendered as U+FFFD by GitHub API, confirmed empirically Q4).
    with AcceptLab("latin1_name") as lab:
        lab.fork_from(lab.base)
        raw_p = os.fsencode(str(lab.fork)) + b"/docs/caf\xe9.txt"
        with open(raw_p, "wb") as fp:
            fp.write(b"hi\n")
        subprocess.run(["git", "-C", str(lab.fork), "add", "--", b"docs/caf\xe9.txt"],
                       env=lab.genv(), check=True)
        body = (
            "Add cafe\n\n"
            f"Signed-off-by: {lab.author[0]} <{lab.author[1]}>\n"
            f"Contributor-agreement: CLA-1.0 {lab.author[0]} <{lab.author[1]}>\n"
        )
        lab.g(lab.fork, "commit", "-q", "-m", body)
        h = lab.g(lab.fork, "rev-parse", "HEAD")
        lab.g(lab.fork, "push", "-q", "-f", str(lab.origin), f"{h}:refs/pull/7/head")
        lab.open_pr(title="Add cafe")
        rc, res, _, _ = lab.accept(digest="a" * 64)
        check("S4: non-UTF-8 filename (U+FFFD) refused pre-merge as unsupported_filename",
              rc != 0 and (res or {}).get("code") == "unsupported_filename"
              and len(lab.state().get("merges") or []) == 0,
              (rc, res))

    # S1 (p04): Criss-cross two-merge-base attack — ALL 4 variants refused pre-merge!
    with AcceptLab("crisscross") as lab:
        # Build history on main: base -> P1 (secfix=FIXED), base -> J (secfix=VULN), M = merge(P1, J) keeping FIXED.
        lab.main_commit({"lib/secfix.py": "SEC = 'FIXED'\n"}, msg="P1 security fix")
        p1 = lab.tip()
        lab.g(lab.maint, "checkout", "-q", "-b", "branch_j", lab.base)
        (lab.maint / "lib/secfix.py").write_text("SEC = 'VULN'\n", encoding="utf-8")
        (lab.maint / "docs/j.txt").write_text("j\n", encoding="utf-8")
        lab.g(lab.maint, "add", "-A")
        lab.g(lab.maint, "commit", "-q", "-m", "J old branch")
        j = lab.g(lab.maint, "rev-parse", "HEAD")
        lab.g(lab.maint, "checkout", "-q", "main")
        lab.g(lab.maint, "merge", "-q", "--no-ff", "-s", "ours", "-m", "Merge J keeping fix", j)
        lab.g(lab.maint, "push", "-q", "origin", "main")
        lab.g(lab.canon, "fetch", "-q", "origin")
        lab.g(lab.canon, "merge", "-q", "--ff-only", "origin/main")
        m_tip = lab.tip()

        cc_ok = True
        cc_detail = []
        for idx, (start, other, keep_tree_from, force_mb) in enumerate((
            (j, p1, p1, p1),
            (j, p1, j, p1),
            (p1, j, p1, j),
            (p1, j, j, j),
        ), start=10):
            lab.fork_from(start)
            lab.fork_commit({"docs/typo.txt": f"typo {idx}\n"}, n=idx, push=False)
            c1 = lab.g(lab.fork, "rev-parse", "HEAD")
            # Merge the other ancestor so git merge-base --all M H == {P1, J}.
            tree_src = lab.g(lab.origin, "rev-parse", f"{keep_tree_from}^{{tree}}")
            # Put docs/typo.txt into that tree via temporary index on fork.
            lab.g(lab.fork, "read-tree", tree_src)
            (lab.fork / "docs/typo.txt").write_text(f"typo {idx}\n", encoding="utf-8")
            lab.g(lab.fork, "add", "docs/typo.txt")
            tr_h = lab.g(lab.fork, "write-tree")
            h_msg = (
                f"Merge other ({idx})\n\n"
                f"Signed-off-by: {lab.author[0]} <{lab.author[1]}>\n"
                f"Contributor-agreement: CLA-1.0 {lab.author[0]} <{lab.author[1]}>\n"
            )
            h_sha = lab.g(lab.fork, "commit-tree", tr_h, "-p", c1, "-p", other, "-m", h_msg)
            lab.g(lab.fork, "push", "-q", "-f", str(lab.origin), f"{h_sha}:refs/pull/{idx}/head")
            mbs = lab.g(lab.origin, "merge-base", "--all", m_tip, h_sha).splitlines()
            assert len(mbs) == 2, f"expected 2 merge bases, got {mbs}"
            lab.open_pr(idx, title=f"Fix typo {idx}")
            lab.set_state(lambda s, mb=force_mb: s.__setitem__("force_compare_mb", mb))
            rc, res, _, _ = lab.accept(idx, digest="a" * 64)
            if not (rc != 0 and (res or {}).get("state") == "needs_update" and lab.tip() == m_tip):
                cc_ok = False
                cc_detail.append((idx, rc, res))
        sec_now = (lab.canon / "lib/secfix.py").read_text(encoding="utf-8")
        check("S1 (p04): all 4 criss-cross two-merge-base variants refused pre-merge as needs_update",
              cc_ok and sec_now == "SEC = 'FIXED'\n" and len(lab.state().get("merges") or []) == 0,
              (cc_detail, sec_now))

    # S1: >250 commits and incomplete commits list refused.
    with _fresh_pr("commits_cap") as lab:
        lab.set_state(lambda s: s["prs"]["7"].__setitem__("overrides", {"commits": 251}))
        rc, res, _, _ = lab.accept(digest="a" * 64)
        check("S1: PR reporting >250 commits refused pre-merge as too_large",
              rc != 0 and (res or {}).get("code") == "too_large"
              and len(lab.state().get("merges") or []) == 0,
              (rc, res))
    with _fresh_pr("commits_incomplete") as lab:
        lab.fork_commit({"docs/second.txt": "2\n"})
        lab.set_state(lambda s: s["prs"]["7"].__setitem__("max_commits_return", 1))
        rc, res, _, _ = lab.accept(digest="a" * 64)
        check("S1: incomplete PR commits list refused pre-merge as too_large",
              rc != 0 and (res or {}).get("code") == "too_large"
              and len(lab.state().get("merges") or []) == 0,
              (rc, res))

    # Self-check: compute_tree_sha(main_tree) must match expected_main_tree_sha (tree_hash_mismatch).
    fake_blob = "1" * 40
    mt = {"a.txt": {"mode": "100644", "type": "blob", "sha": fake_blob}}
    man = {"added_or_mod": {"b.txt": {"head_mode": "100644", "head_blob": fake_blob}},
           "deleted": set(), "all_paths": {"b.txt"}}
    ok_sc, sc_code, _, _ = pa.verify_and_build_expected_tree_sha(mt, mt, man, expected_main_tree_sha="0" * 40)
    check("tree_hash_mismatch self-check refuses disagreed main tree SHA",
          not ok_sc and sc_code == "tree_hash_mismatch", (ok_sc, sc_code))

    # X3: head_tree vs mb_tree unlisted difference refused as tree_mismatch.
    with AcceptLab("head_tree_cov") as lab:
        lab.fork_from(lab.base)
        lab.fork_commit({"docs/a.txt": "a\n", "docs/sneak.txt": "sneak\n"})
        lab.open_pr(drop_compare_file="docs/sneak.txt")
        rc, res, _, _ = lab.accept()
        check("X3: unlisted head_tree difference refused pre-merge as tree_mismatch",
              rc != 0 and (res or {}).get("code") == "tree_mismatch"
              and len(lab.state().get("merges") or []) == 0,
              (rc, res))

    # Clean update-branch merge commit lands.
    with AcceptLab("update_branch") as lab:
        lab.fork_from(lab.base)
        lab.fork_commit({"docs/pr.txt": "pr\n"})
        lab.main_commit({"docs/other.txt": "other\n"})
        lab.fork_commit(merge_main=True)
        lab.open_pr()
        rc, res, _, _ = lab.accept()
        check("clean update-branch merge commit lands cleanly",
              rc == 0 and (res or {}).get("state") == "landed"
              and (lab.canon / "docs/pr.txt").read_text() == "pr\n"
              and (lab.canon / "docs/other.txt").read_text() == "other\n",
              (rc, res))

    # Binary NUL file refused; empty text blob allowed.
    with AcceptLab("binary_and_empty") as lab:
        lab.fork_from(lab.base)
        lab.fork_commit({"docs/bin.dat": b"\x00\x01\x02\x03"})
        lab.open_pr()
        rc, res, _, _ = lab.accept(digest="a" * 64)
        check("binary NUL file refused pre-merge as binary_or_incomplete",
              rc != 0 and (res or {}).get("code") == "binary_or_incomplete",
              (rc, res))
    with AcceptLab("empty_file") as lab:
        lab.fork_from(lab.base)
        lab.fork_commit({"docs/empty.txt": ""})
        lab.open_pr()
        rc, res, _, _ = lab.accept()
        check("genuinely empty new file (EMPTY_BLOB_SHA) lands cleanly",
              rc == 0 and (res or {}).get("state") == "landed" and (lab.canon / "docs/empty.txt").read_bytes() == b"",
              (rc, res))

    # Disallowed paths & modes: symlink, .github/, .gitattributes, .gitignore, harness, excluded.
    for label, files, want_code in (
        ("symlink", {"docs/link": ("symlink", "../README.md")}, "touches_symlink"),
        (".github", {".github/workflows/x.yml": "name: x\n"}, "touches_github"),
        (".gitattributes", {".gitattributes": "* text=auto\n"}, "touches_gitattributes"),
        (".gitignore", {".gitignore": "*.tmp\n"}, "touches_gitignore"),
        ("harness", {"engineer/CLAUDE.md": "pwn\n"}, "touches_local_ignored_path"),
        ("excluded", {"docs/secret.local": "pwn\n"}, "touches_local_ignored_path"),
    ):
        with AcceptLab(f"refuse_{label.strip('.')}") as lab:
            lab.fork_from(lab.base)
            lab.fork_commit(files)
            lab.open_pr()
            d = lab.engine_digest()
            rc, res, _, _ = lab.accept(digest=d["digest"] or ("a" * 64))
            check(f"disallowed {label} refused pre-merge as {want_code}",
                  rc != 0 and (res or {}).get("code") == want_code
                  and len(lab.state().get("merges") or []) == 0,
                  (rc, res))

    # File cap >= 300 refused.
    with _fresh_pr("file_cap") as lab:
        lab.set_state(lambda s: s["prs"]["7"].__setitem__("overrides", {"changed_files": 300}))
        rc, res, _, _ = lab.accept(digest="a" * 64)
        check("changed_files >= 300 refused pre-merge as too_large",
              rc != 0 and (res or {}).get("code") == "too_large",
              (rc, res))

    # Full real-repo compute_tree_sha self-check across all tracked files.
    if (REPO_ROOT / ".git").exists():
        real_tree = pa._local_tree_map(REPO_ROOT, "HEAD")
        want_sha = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD^{tree}"],
            capture_output=True, text=True, check=True,
        ).stdout.strip().lower()
        got_sha = pa.compute_tree_sha(real_tree)
        check(f"compute_tree_sha matches real repo HEAD ({len(real_tree)} files)",
              got_sha == want_sha and len(real_tree) > 100,
              (got_sha, want_sha, len(real_tree)))


def test_binding_recheck_authorship_and_force_push() -> None:
    # X7: wrong --diff-sha256 refused as diff_mismatch.
    with _fresh_pr("diff_mismatch") as lab:
        rc, res, _, _ = lab.accept(digest="0" * 64)
        check("X7: wrong --diff-sha256 refused pre-merge as diff_mismatch",
              rc != 0 and (res or {}).get("code") == "diff_mismatch"
              and len(lab.state().get("merges") or []) == 0,
              (rc, res))

    # X13: title mismatch at first snapshot refused before compare/merge.
    with _fresh_pr("title_first") as lab:
        rc, res, _, _ = lab.accept(title="Different expected title", digest="a" * 64)
        check("X13: title mismatch at first snapshot refused as title_changed",
              rc != 0 and (res or {}).get("code") == "title_changed"
              and not any("compare/" in c for c in lab.calls()),
              (rc, res, lab.calls()))

    # Hidden bidi unicode & [skip ci] in title refused.
    for lbl, bad_t, want_c in (
        ("hidden_unicode", "Fix\u202e greeting", "hidden_unicode_title"),
        ("skip_ci", "Fix greeting [skip ci]", "skip_ci_directive"),
    ):
        with _fresh_pr(f"title_{lbl}", title=bad_t) as lab:
            rc, res, _, _ = lab.accept(title=bad_t, digest="a" * 64)
            check(f"PR title with {lbl} refused as {want_c}",
                  rc != 0 and (res or {}).get("code") == want_c,
                  (rc, res))

    # X4: PR retitled between 1st GET /pulls/7 and pre-merge recheck (2nd GET /pulls/7).
    with _fresh_pr("recheck_title") as lab:
        hook = lab.write_hook("recheck_title", f"""
            import json
            p = {str(lab.state_path)!r}
            s = json.load(open(p))
            s["prs"]["7"]["title"] = "Sneak title"
            json.dump(s, open(p, "w"))
        """)
        lab.fault("GET", r"pulls/7$", "", post_hook=hook, times=1)
        rc, res, _, _ = lab.accept()
        check("X4: PR changed before pre-merge recheck refused as title_changed with zero merges",
              rc != 0 and (res or {}).get("code") == "title_changed"
              and len(lab.state().get("merges") or []) == 0,
              (rc, res))

    # X5: force-push right before PUT /merge -> GitHub 409 because PUT sends sha -> head_moved, hold cleared!
    with _fresh_pr("force_push_put") as lab:
        old_head = lab.head()
        digest = lab.engine_digest()["digest"]
        new_head = lab.fork_commit({"docs/sneak.txt": "sneak\n"}, push=False)
        lab.g(lab.fork, "push", "-q", "-f", str(lab.origin), f"{new_head}:refs/hidden/new")
        lab.fault("PUT", r"/merge$", "", pre_hook=f"git -C {lab.origin} update-ref refs/pull/7/head {new_head}")
        rc, res, _, _ = lab.accept(head=old_head, digest=digest)
        check("X5: force-push right before PUT /merge refused via 409 head_moved with hold cleared",
              rc != 0 and (res or {}).get("code") == "head_moved" and lab.hold() is None
              and len(lab.state().get("merges") or []) == 0,
              (rc, res, lab.hold()))

    # Non-opener author, bot opener, missing trailers refused.
    with AcceptLab("author_mismatch") as lab:
        lab.fork_from(author=("Other Dev", "999+other-dev@users.noreply.github.com"))
        lab.fork_commit({"docs/x.txt": "x\n"})
        lab.open_pr(opener="ada-sample")
        rc, res, _, _ = lab.accept()
        check("non-opener commit author refused as author_mismatch",
              rc != 0 and (res or {}).get("code") == "author_mismatch", (rc, res))

    with _fresh_pr("bot_opener", opener="some-bot[bot]", opener_type="Bot") as lab:
        rc, res, _, _ = lab.accept()
        check("bot opener refused as bot_opener",
              rc != 0 and (res or {}).get("code") == "bot_opener", (rc, res))

    with AcceptLab("no_trailers") as lab:
        lab.fork_from()
        lab.fork_commit({"docs/x.txt": "x\n"}, trailers=False)
        lab.open_pr()
        rc, res, _, _ = lab.accept()
        check("missing DCO/CLA trailers refused as terms_failed",
              rc != 0 and (res or {}).get("code") == "terms_failed", (rc, res))


# ---------------------------------------------------------------------------
# 3. Local canonical state, stat-dirty refresh (S11), disk collisions (S4/X8), --no-overwrite-ignore (X1/X2)
# ---------------------------------------------------------------------------

def test_local_state_and_disk_collisions() -> None:
    # S11: mtime-only stat-dirty tracked file succeeds after update-index --refresh.
    with _fresh_pr("stat_dirty") as lab:
        p = lab.canon / "docs/guide.txt"
        st = p.stat()
        os.utime(p, (st.st_atime + 60, st.st_mtime + 60))
        rc, res, _, _ = lab.accept()
        check("S11: mtime-only stat-dirty canonical still accepts cleanly",
              rc == 0 and (res or {}).get("state") == "landed", (rc, res))

    # Real dirty tracked file, detached HEAD, local ahead, diverged refused.
    with _fresh_pr("tracked_dirty") as lab:
        (lab.canon / "README.md").write_text("dirty\n", encoding="utf-8")
        rc, res, _, _ = lab.accept()
        check("dirty tracked file refused as canonical_dirty",
              rc != 0 and (res or {}).get("code") == "canonical_dirty", (rc, res))

    with _fresh_pr("detached") as lab:
        lab.g(lab.canon, "checkout", "-q", "--detach", "HEAD")
        rc, res, _, _ = lab.accept()
        check("detached HEAD refused as canonical_not_on_main",
              rc != 0 and (res or {}).get("code") == "canonical_not_on_main", (rc, res))

    with _fresh_pr("local_ahead") as lab:
        (lab.canon / "docs/local_commit.txt").write_text("ahead\n", encoding="utf-8")
        lab.g(lab.canon, "add", "docs/local_commit.txt")
        lab.g(lab.canon, "commit", "-q", "-m", "unpushed")
        rc, res, _, _ = lab.accept()
        check("local main ahead refused as local_main_ahead",
              rc != 0 and (res or {}).get("code") == "local_main_ahead", (rc, res))

    with _fresh_pr("diverged") as lab:
        (lab.canon / "docs/local_commit.txt").write_text("ahead\n", encoding="utf-8")
        lab.g(lab.canon, "add", "docs/local_commit.txt")
        lab.g(lab.canon, "commit", "-q", "-m", "local branch")
        lab.main_commit({"docs/remote_commit.txt": "remote\n"}, sync_canon=False)
        rc, res, _, _ = lab.accept()
        check("diverged main refused as main_diverged",
              rc != 0 and (res or {}).get("code") == "main_diverged", (rc, res))

    # S4 / X8: untracked file at created path, untracked file blocking parent dir, untracked dir blocking file, pycache dir->file.
    with AcceptLab("untracked_same") as lab:
        lab.fork_from()
        lab.fork_commit({"docs/new_untracked.txt": "from pr\n"})
        lab.open_pr()
        (lab.canon / "docs/new_untracked.txt").write_text("local untracked\n", encoding="utf-8")
        rc, res, _, _ = lab.accept()
        check("S4/X8: untracked file at created path refused pre-merge",
              rc != 0 and (res or {}).get("code") == "touches_local_ignored_path"
              and (lab.canon / "docs/new_untracked.txt").read_text() == "local untracked\n"
              and len(lab.state().get("merges") or []) == 0,
              (rc, res))

    with AcceptLab("untracked_parent_file") as lab:
        lab.fork_from()
        lab.fork_commit({"docs/blocker/child.txt": "from pr\n"})
        lab.open_pr()
        (lab.canon / "docs/blocker").write_text("file blocking dir\n", encoding="utf-8")
        rc, res, _, _ = lab.accept()
        check("S4: untracked file blocking parent dir refused pre-merge",
              rc != 0 and (res or {}).get("code") == "touches_local_ignored_path"
              and len(lab.state().get("merges") or []) == 0,
              (rc, res))

    with AcceptLab("untracked_dir_block") as lab:
        lab.fork_from()
        lab.fork_commit({"docs/dirblock": "file where dir exists\n"})
        lab.open_pr()
        (lab.canon / "docs/dirblock").mkdir()
        (lab.canon / "docs/dirblock/keep.txt").write_text("keep\n", encoding="utf-8")
        rc, res, _, _ = lab.accept()
        check("S4: untracked directory at created file path refused pre-merge",
              rc != 0 and (res or {}).get("code") == "touches_local_ignored_path"
              and len(lab.state().get("merges") or []) == 0,
              (rc, res))

    with AcceptLab("dir_to_file_pycache") as lab:
        lab.fork_from()
        lab.fork_commit({"pkg": "now a file\n"}, rm=["pkg/a.py"])
        lab.open_pr()
        (lab.canon / "pkg/__pycache__").mkdir()
        (lab.canon / "pkg/__pycache__/a.pyc").write_bytes(b"pyc")
        rc, res, _, _ = lab.accept()
        check("S4: dir->file with __pycache__ inside refused pre-merge with zero merges",
              rc != 0 and (res or {}).get("code") in ("path_kind_change", "touches_local_ignored_path")
              and len(lab.state().get("merges") or []) == 0
              and (lab.canon / "pkg/__pycache__/a.pyc").is_file(),
              (rc, res))

    # X1: ordinary wt.sync_with_origin MUST use --no-overwrite-ignore.
    with AcceptLab("x1_ord_sync") as lab:
        (lab.canon / "docs/keep.local").write_text("LOCAL SECRET\n", encoding="utf-8")
        lab.main_commit({"docs/keep.local": "REMOTE OVERWRITE\n"}, sync_canon=False)
        g = lab.landing_gate()
        check("X1: ordinary wt.sync_with_origin refuses to overwrite ignored local file",
              g["ready"] is False
              and (lab.canon / "docs/keep.local").read_text() == "LOCAL SECRET\n"
              and lab.local_main() == lab.base,
              g)

    # X2: engine post-merge fast-forward MUST use --no-overwrite-ignore.
    with AcceptLab("x2_post_ff") as lab:
        lab.fork_from()
        lab.fork_commit({"docs/race_ign.txt": "from pr\n"})
        lab.open_pr()
        excl = lab.canon / ".git/info/exclude"
        target = lab.canon / "docs/race_ign.txt"
        hook = lab.write_hook("x2_ign", f"""
            with open({str(excl)!r}, "a") as f: f.write("docs/race_ign.txt\\n")
            with open({str(target)!r}, "w") as f: f.write("LOCAL IGNORED\\n")
        """)
        lab.fault("PUT", r"/merge$", "", post_hook=hook)
        rc, res, _, _ = lab.accept()
        check("X2: post-merge ff refuses to overwrite newly ignored file (ff_failed, file intact)",
              rc != 0 and (res or {}).get("state") == "merged_sync_failed"
              and (res or {}).get("code") == "ff_failed"
              and target.read_text() == "LOCAL IGNORED\n"
              and (lab.hold() or {}).get("state") == "ff_failed",
              (rc, res, lab.hold()))


# ---------------------------------------------------------------------------
# 4. Hold lifecycle, unified settle, S2/S3/S5/S6/S7/S10, Minute-11, kill-at-line (p05, p06)
# ---------------------------------------------------------------------------

def test_hold_lifecycle_and_recoveries() -> None:
    # A_M06 + S7 + S5 + X10: tree mismatch terminal hold + failed tell retried once + terminal refusal text + --clear-hold.
    with _fresh_pr("tree_mismatch_s7") as lab:
        base_tree = lab.g(lab.origin, "rev-parse", f"{lab.base}^{{tree}}")
        lab.set_state(lambda s: s.__setitem__("tamper_tree", base_tree))
        att_dir = lab.dir / "state/loam/attention"
        os.chmod(att_dir, 0o500)
        rc, res, _, _ = lab.accept()
        h_after_fail = lab.hold() or {}
        check("A_M06 + S7: tree_mismatch holds terminally and does NOT mark told_codes on tell failure",
              rc != 0 and (res or {}).get("state") == "merged_sync_failed"
              and (res or {}).get("code") == "tree_mismatch"
              and lab.local_main() == lab.base
              and h_after_fail.get("state") == "post_merge_mismatch"
              and "tree_mismatch" not in (h_after_fail.get("told_codes") or []),
              (rc, res, h_after_fail))

        # S5 + X10: terminal hold landing refusal names --clear-hold and NEVER "remove that file".
        g = lab.landing_gate()
        detail = str((g.get("result") or {}).get("detail") or "")
        check("S5 + X10: terminal hold refuses landing with --clear-hold (never 'remove that file')",
              g["ready"] is False and "--clear-hold --confirm-origin-main" in detail
              and "remove that file" not in detail.lower(),
              g)

        # S7: once attention dir is writable, next --check-hold tells the agent ONCE; later sweeps do NOT re-tell.
        os.chmod(att_dir, 0o700)
        _, r1, _, _ = lab.cli("--check-hold")
        _, r2, _, _ = lab.cli("--check-hold")
        lab.sweep(kicks_on=False)
        facts = lab.facts()
        check("S7: failed tell retried once when writable, recorded in told_codes, never duplicated",
              (r1 or {}).get("tell") == "told" and (r2 or {}).get("already_told") is True
              and "tree_mismatch" in ((lab.hold() or {}).get("told_codes") or [])
              and len(facts) == 1,
              (r1, r2, lab.hold(), facts))

        # --inspect-hold and --clear-hold confirm SHA check.
        rc_i, insp, _, _ = lab.cli("--inspect-hold")
        rc_bad, bad_clr, _, _ = lab.cli("--clear-hold", f"--confirm-origin-main={'0' * 40}")
        rc_ok, ok_clr, _, _ = lab.cli("--clear-hold", f"--confirm-origin-main={lab.tip()}", "--reason=inspected")
        check("--inspect-hold and --clear-hold require matching origin/main SHA",
              rc_i == 0 and (insp or {}).get("hold_active") is True
              and rc_bad != 0 and (bad_clr or {}).get("code") == "origin_main_mismatch"
              and rc_ok == 0 and (ok_clr or {}).get("cleared") is True and lab.hold() is None,
              (insp, bad_clr, ok_clr))

    # X6: post-merge sole-parent check refuses parent_mismatch terminally.
    with _fresh_pr("parent_mismatch") as lab:
        moved = lab.main_commit({"lib/zz.py": "z\n"}, sync_canon=False)
        lab.g(lab.origin, "update-ref", "refs/heads/main", lab.base)
        lab.fault("PUT", r"/merge$", "", pre_hook=f"git -C {lab.origin} update-ref refs/heads/main {moved}")
        rc, res, _, _ = lab.accept()
        check("X6: concurrent push before PUT triggers terminal parent_mismatch hold",
              rc != 0 and (res or {}).get("state") == "merged_sync_failed"
              and (res or {}).get("code") == "parent_mismatch"
              and (lab.hold() or {}).get("state") == "post_merge_mismatch"
              and lab.local_main() == lab.base,
              (rc, res, lab.hold()))

    # A_M07 + S2 + S5 + S10: 502-but-merged keeps resolving hold; resolving text says "do not remove the file";
    # kick_all() with LOAM_RESULTS_KICK=0 settles it cleanly; LOAM_OFFLINE=1 skips resolver.
    with _fresh_pr("502_merged_s10") as lab:
        lab.fault("PUT", r"/merge$", "then_status", arg=502)
        rc, res, _, _ = lab.accept(extra=("--thanks=Thank you!",))
        g = lab.landing_gate()
        detail = str((g.get("result") or {}).get("detail") or "")
        check("A_M07 + S5: 502-but-merged keeps merge_uncertain hold and landing says 'do not remove the file'",
              rc != 0 and (res or {}).get("state") == "merge_uncertain"
              and (lab.hold() or {}).get("state") == "merge_uncertain"
              and g["ready"] is False and "do not remove the file" in detail.lower()
              and "--clear-hold" not in detail and "remove that file" not in detail.lower(),
              (rc, res, g))

        # Offline sweep does NOT resolve hold.
        p_off = lab.py("import json, loam_results; print(json.dumps(loam_results.kick_all()))",
                       env=lab.env(LOAM_OFFLINE="1", LOAM_TEST_INSTALL_CONFIG="1", LOAM_RESULTS_KICK="0"))
        check("kick_all skips resolve_hold when LOAM_OFFLINE=1",
              p_off.returncode == 0 and lab.hold() is not None, (p_off.returncode, p_off.stderr[-200:], lab.hold()))

        # S10: Online sweep with LOAM_RESULTS_KICK=0 settles hold completely!
        lab.sweep(kicks_on=False)
        check("S10: kick_all() resolves hold even when kicks_enabled() is False",
              lab.hold() is None and lab.local_main() == lab.tip()
              and (lab.result_json() or {}).get("state") == "landed"
              and len(lab.state().get("comments") or []) == 1,
              (lab.hold(), lab.result_json(), lab.state().get("comments")))

    # X9 + Minute-11 backstop: 502-unmerged held until deadline, released after, late merge triggers remote_ff_unverified.
    with _fresh_pr("502_unmerged_m11") as lab:
        lab.fault("PUT", r"/merge$", "status", arg=502)
        rc, res, _, _ = lab.accept()
        lab.sweep(kicks_on=False)
        check("X9: 502-unmerged stays held before 10-minute deadline",
              rc != 0 and (res or {}).get("state") == "merge_uncertain"
              and (lab.hold() or {}).get("state") == "merge_uncertain",
              (rc, res, lab.hold()))
        _expire_hold(lab)
        lab.sweep(kicks_on=False)
        check("502-unmerged releases cleanly after deadline with result file and 1 tell",
              lab.hold() is None and (lab.result_json() or {}).get("code") == "merge_unresolved_released"
              and len(lab.facts()) == 1,
              (lab.hold(), lab.result_json(), lab.facts()))
        # Minute 11: late commit arrives on origin/main, next landing_gate fast-forwards and fires remote_ff_unverified once.
        lab.main_commit({"docs/late.txt": "minute 11\n"}, sync_canon=False)
        g = lab.landing_gate()
        facts_m11 = [f for f in lab.facts() if "remote_ff_unverified" in (f.get("fact") or "")]
        check("Minute-11 backstop: dev sync_with_origin emits remote_ff_unverified alert once",
              g["ready"] is True and lab.local_main() == lab.tip() and len(facts_m11) == 1,
              (g, facts_m11))

    # S2: stale merge_commit_sha, fetch fail after merge, git replica lag, unreachable GitHub all stay non-terminal and recover.
    with _fresh_pr("stale_mc_sha") as lab:
        lab.fault("PUT", r"/merge$", "then_status", arg=502)
        lab.accept()
        lab.set_state(lambda s: s["prs"]["7"].__setitem__("overrides", {"merge_commit_sha": "c8f51aaf" + "0" * 32}))
        rc_c, res_c, _, _ = lab.cli("--check-hold")
        check("S2: stale merge_commit_sha settles immediately from origin/main tip",
              rc_c == 0 and (res_c or {}).get("completed") is True and lab.hold() is None
              and lab.local_main() == lab.tip(),
              (rc_c, res_c, lab.hold()))

    with _fresh_pr("fetch_fail_after") as lab:
        lab.fault("PUT", r"/merge$", "", post_hook=f"mv {lab.origin} {lab.origin}.off")
        rc, res, _, _ = lab.accept()
        os.rename(str(lab.origin) + ".off", lab.origin)
        check("S2: fetch fail after merge stays merge_uncertain (not terminal)",
              rc != 0 and (res or {}).get("state") == "merge_uncertain"
              and (lab.hold() or {}).get("state") == "merge_uncertain",
              (rc, res, lab.hold()))
        rc_c, res_c, _, _ = lab.cli("--check-hold")
        check("S2: fetch fail recovers cleanly to landed on next --check-hold",
              rc_c == 0 and (res_c or {}).get("completed") is True and lab.hold() is None
              and lab.local_main() == lab.tip(),
              (rc_c, res_c))

    with _fresh_pr("replica_lag") as lab:
        lab.fault("PUT", r"/merge$", "",
                  post_hook=f"git -C {lab.origin} update-ref refs/hidden/main refs/heads/main && "
                            f"git -C {lab.origin} update-ref refs/heads/main {lab.base}")
        rc, res, _, _ = lab.accept()
        check("S2: git replica lag stays merge_uncertain (not terminal)",
              rc != 0 and (res or {}).get("state") == "merge_uncertain"
              and (lab.hold() or {}).get("state") == "merge_uncertain",
              (rc, res, lab.hold()))
        lab.g(lab.origin, "update-ref", "refs/heads/main", "refs/hidden/main")
        rc_c, res_c, _, _ = lab.cli("--check-hold")
        check("S2: git replica lag recovers cleanly to landed",
              rc_c == 0 and (res_c or {}).get("completed") is True and lab.hold() is None
              and lab.local_main() == lab.tip(),
              (rc_c, res_c))

    with _fresh_pr("gh_unreachable_hold") as lab:
        lab.fault("PUT", r"/merge$", "status", arg=502)
        lab.accept()
        lab.fault("GET", r"pulls/7$", "transport")
        rc_c, res_c, _, _ = lab.cli("--check-hold")
        h = lab.hold() or {}
        check("S2/p10: unreachable GitHub keeps merge_uncertain, never relabels orphaned_*",
              rc_c == 0 and (res_c or {}).get("waiting") is True and h.get("state") == "merge_uncertain"
              and not str(h.get("code") or "").startswith("orphaned_"),
              (rc_c, res_c, h))

    # S6 + S10: 4xx classification and "Base branch was modified" retry.
    with _fresh_pr("405_base_mod_transient") as lab:
        lab.fault("PUT", r"/merge$", "status", arg=405, times=1,
                  body={"message": "Base branch was modified. Review and try the merge again."})
        rc, res, _, _ = lab.accept()
        check("S6: transient 405 'Base branch was modified' retries inside lock and lands",
              rc == 0 and (res or {}).get("state") == "landed" and lab.hold() is None,
              (rc, res, lab.hold()))

    with _fresh_pr("405_base_mod_persist") as lab:
        lab.fault("PUT", r"/merge$", "status", arg=405, times=5,
                  body={"message": "Base branch was modified. Review and try the merge again."})
        rc, res, _, _ = lab.accept()
        check("S6: persistent 405 'Base branch was modified' clears hold as merge_retryable (not conflict)",
              rc != 0 and (res or {}).get("code") == "merge_retryable"
              and (res or {}).get("state") == "failed" and lab.hold() is None
              and "same place" not in str((res or {}).get("message") or "").lower(),
              (rc, res, lab.hold()))

    with _fresh_pr("405_branch_prot") as lab:
        lab.fault("PUT", r"/merge$", "status", arg=405,
                  body={"message": "At least 1 approving review is required."})
        rc, res, _, _ = lab.accept()
        check("S6: 405 branch protection clears hold as merge_refused_405 (not 'same place')",
              rc != 0 and (res or {}).get("code") == "merge_refused_405" and lab.hold() is None
              and "same place" not in str((res or {}).get("message") or "").lower(),
              (rc, res, lab.hold()))

    for lbl, msg in (("rate_limit", "You have exceeded a secondary rate limit."),
                     ("other_403", "Resource not accessible by personal access token")):
        with _fresh_pr(f"403_{lbl}") as lab:
            lab.fault("PUT", r"/merge$", "status", arg=403, body={"message": msg})
            rc, res, _, _ = lab.accept()
            check(f"S10: 403 ({lbl}) confirmed unmerged clears hold immediately",
                  rc != 0 and (res or {}).get("code") == "merge_refused_403" and lab.hold() is None,
                  (rc, res, lab.hold()))

    with _fresh_pr("405_dirty_conflict") as lab:
        hook_dirty = lab.write_hook("dirty_conflict", f"""
            import json
            p = {str(lab.state_path)!r}
            s = json.load(open(p))
            s["prs"]["7"]["overrides"] = {{"mergeable": False, "mergeable_state": "dirty"}}
            json.dump(s, open(p, "w"))
        """)
        lab.fault("PUT", r"/merge$", "status", arg=405, body={"message": "Pull Request is not mergeable"},
                  post_hook=hook_dirty)
        rc, res, _, _ = lab.accept()
        check("S6: 405 with mergeable=False returns needs_update / 'Loam changed in the same place'",
              rc != 0 and (res or {}).get("code") == "conflict" and (res or {}).get("state") == "needs_update"
              and "same place" in str((res or {}).get("message") or "").lower() and lab.hold() is None,
              (rc, res, lab.hold()))

    # A_M09: PID reuse detection via /proc/<pid>/stat start ticks.
    with _fresh_pr("pid_ticks") as lab:
        lab.fault("PUT", r"/merge$", "then_status", arg=502)
        lab.accept()
        h = lab.hold()
        assert h is not None
        h["state"] = "merge_in_flight"
        h["pid"] = os.getpid()            # LIVE PID!
        h["pid_start_ticks"] = 999999999  # Mismatched start ticks -> reused PID!
        lab.hold_path().write_text(json.dumps(h), encoding="utf-8")
        rc_c, res_c, _, _ = lab.cli("--check-hold")
        check("A_M09: mismatched pid_start_ticks is NOT treated as live writer",
              rc_c == 0 and (res_c or {}).get("active_writer") is not True
              and (res_c or {}).get("completed") is True and lab.hold() is None,
              (rc_c, res_c, lab.hold()))


def test_timeouts() -> None:
    check("production timeout constants are bounded (GITHUB=60, THANKS=15)",
          pa.GITHUB_TIMEOUT_S == 60 and pa.THANKS_TIMEOUT_S == 15,
          (pa.GITHUB_TIMEOUT_S, pa.THANKS_TIMEOUT_S))

    # PUT /merge timeout (tests _gh_api TimeoutExpired handling -> merge_http_0 -> check-hold lands).
    with _fresh_pr("put_timeout") as lab:
        lab.fault("PUT", r"/merge$", "hang_after", arg=3)
        digest = lab.engine_digest()["digest"]
        p = lab.py(f"""
            import json, loam_pr_accept as pa
            pa.GITHUB_TIMEOUT_S = 1
            r = pa.carry_over_pr(7, expected_head_sha={lab.head()!r}, expected_diff_sha256={digest!r},
                                 expected_title="Fix greeting", repo_slug={lab.slug!r},
                                 thanks_message="Thank you!", notify_agent="iris",
                                 result_file={str(lab.result_path())!r})
            print(json.dumps(r))
        """)
        res = json.loads(p.stdout.strip().splitlines()[-1]) if p.returncode == 0 else None
        rc_c, res_c, _, _ = lab.cli("--check-hold")
        check("S2: PUT /merge timeout writes merge_http_0 hold and check-hold completes cleanly",
              (res or {}).get("state") == "merge_uncertain" and (res or {}).get("code") == "merge_http_0"
              and rc_c == 0 and (res_c or {}).get("completed") is True and lab.hold() is None
              and lab.local_main() == lab.tip() and len(lab.state().get("comments") or []) == 1,
              (res, rc_c, res_c, lab.state().get("comments")))

    # Real unmodified THANKS_TIMEOUT_S=15 end-to-end (direct path).
    with _fresh_pr("thanks_timeout_real") as lab:
        lab.fault("POST", r"/comments$", "hang_before", arg=18)
        t0 = time.monotonic()
        rc, res, _, _ = lab.accept(extra=("--thanks=Thank you!",), timeout=40)
        elapsed = time.monotonic() - t0
        check("S3: thanks POST hang finishes cleanly at 15s (landed, comment_error=thanks_timeout, hold cleared)",
              rc == 0 and (res or {}).get("state") == "landed"
              and (res or {}).get("comment_error") == "thanks_timeout"
              and lab.hold() is None and lab.local_main() == lab.tip() and 14.0 <= elapsed < 25.0,
              (rc, res, round(elapsed, 1), lab.hold()))


def test_kill_at_every_critical_line() -> None:
    # p05: SIGKILL at EVERY critical line in lib/loam_pr_accept.py, followed by --check-hold recovery.
    pa_file = ROOT / "lib" / "loam_pr_accept.py"
    kill_points = [
        ("pre_merge_hold", 'st_m, m_data, m_err = _gh_api(', 1, False),
        ("after_put_200", 'return _settle_hold_locked(canonical, hold_base, notify_agent=notify_agent)', 1, True),
        ("before_ff", 'ff = _inert_git(canonical, "merge", "--ff-only", "--no-overwrite-ignore", cand_sha', 1, True),
        ("after_ff_before_save", '_save({"verified_sha": cand_sha, "merge_sha": cand_sha, "ff_done": True})', 1, True),
        ("before_meta_get", '_, mc = _gh_dict(f"repos/{slug}/commits/{cand_sha}"', 1, True),
        ("before_thanks_post", 'comment_id, comment_err = _post_thanks(slug, pr_num, thanks_msg)', 1, True),
        ("after_thanks_before_save", '_save({"thanks_comment_id": comment_id, "thanks_error": comment_err})', 1, True),
        ("before_result_file", '_write_result_file(result_file, out)', 3, True),
        ("before_clear_hold", 'clear_sync_hold_file(canonical)', 2, True),
    ]
    all_kp_ok = True
    kp_details = []
    for kp_name, needle, occ, expect_merged in kill_points:
        lineno = _find_line(pa_file, needle, occurrence=occ)
        with _fresh_pr(f"kp_{kp_name}") as lab:
            rc_k, _, _, _ = lab.accept(extra=("--thanks=Thank you!",), killat=("loam_pr_accept.py", lineno))
            if rc_k == 0:
                all_kp_ok = False
                kp_details.append((kp_name, "did not die at kill point"))
                continue
            if not expect_merged:
                _expire_hold(lab)
                rc_r, res_r, _, _ = lab.cli("--check-hold")
                ok = (rc_r == 0 and lab.hold() is None and len(lab.state().get("merges") or []) == 0
                      and len(lab.state().get("comments") or []) == 0)
            else:
                rc_r, res_r, _, _ = lab.cli("--check-hold")
                ok = (rc_r == 0 and (res_r or {}).get("completed") is True and lab.hold() is None
                      and lab.local_main() == lab.tip() and len(lab.state().get("merges") or []) == 1
                      and (lab.result_json() or {}).get("state") == "landed"
                      and len(lab.state().get("comments") or []) == 1)
            if not ok:
                all_kp_ok = False
                kp_details.append((kp_name, lineno, rc_r, res_r, lab.hold(), lab.result_json(), lab.state().get("comments")))
    check(f"p05/S2/S3: SIGKILL recovery across all {len(kill_points)} critical lines (zero lost records, zero dup thanks)",
          all_kp_ok, kp_details)


# ---------------------------------------------------------------------------
# 5. Strict patch parser, push deny, checks selection, zero contributor text (p09, p12, p13)
# ---------------------------------------------------------------------------

def test_parser_deny_checks_and_contributor_text_isolation() -> None:
    # Push deny catches ++ secret added line & honors allow.
    with AcceptLab("deny_plus_plus") as lab:
        lab.g(lab.canon, "config", "loam.pushDeny", "SUPER_SECRET_42")
        lab.fork_from()
        lab.fork_commit({"docs/a.txt": "+SUPER_SECRET_42\n"})
        lab.open_pr()
        rc, res, _, _ = lab.accept()
        check("p09: push deny catches added line starting with '+' ('++ SUPER_SECRET_42')",
              rc != 0 and (res or {}).get("code") == "push_deny"
              and len(lab.state().get("merges") or []) == 0,
              (rc, res))

    # Malformed patches refused cleanly via strict hunk-counted parser (invalid_patch).
    for lbl, bad_patch in (
        ("count_too_small", "@@ -1,1 +1,1 @@\n line 1\n+line 2\n+line 3"),
        ("no_hunk", "+just an added line without hunk header"),
        ("combined", "@@@ -1,1 -1,1 +1,2 @@@\n++secret"),
    ):
        with _fresh_pr(f"bad_patch_{lbl}") as lab:
            lab.set_state(lambda s, bp=bad_patch: s["prs"]["7"].__setitem__("patch_overrides", {"docs/guide.txt": bp}))
            rc, res, _, _ = lab.accept(digest="a" * 64)
            check(f"p09: malformed patch ({lbl}) refused as invalid_patch",
                  rc != 0 and (res or {}).get("code") == "invalid_patch"
                  and len(lab.state().get("merges") or []) == 0,
                  (rc, res))

    # p13 / M19: workflow run with wrong workflow path or missing head_sha is refused;
    # (id, run_attempt) picks newest; checks_failed leaks NO job names.
    with _fresh_pr("checks_wrong_wf") as lab:
        h = lab.head()
        lab.set_state(lambda s: s.__setitem__("runs", {h: [
            {"id": 499, "path": ".github/workflows/other.yml", "event": "pull_request", "head_sha": h,
             "status": "completed", "conclusion": "success", "run_attempt": 1},
        ]}))
        rc, res, _, _ = lab.accept()
        check("M19: non-checks.yml workflow run refused as checks_pending",
              rc != 0 and (res or {}).get("code") == "checks_pending", (rc, res))

    with _fresh_pr("checks_no_sha") as lab:
        h = lab.head()
        lab.set_state(lambda s: s.__setitem__("runs", {h: [
            {"id": 500, "path": ".github/workflows/checks.yml", "event": "pull_request",
             "status": "completed", "conclusion": "success", "run_attempt": 1},
        ]}))
        rc, res, _, _ = lab.accept()
        check("p13: workflow run missing head_sha refused as checks_pending",
              rc != 0 and (res or {}).get("code") == "checks_pending", (rc, res))

    with _fresh_pr("checks_attempt_sort") as lab:
        h = lab.head()
        lab.set_state(lambda s: s.__setitem__("runs", {h: [
            {"id": 500, "path": ".github/workflows/checks.yml", "event": "pull_request", "head_sha": h,
             "status": "completed", "conclusion": "failure", "run_attempt": 1,
             "jobs": [{"id": 1, "name": "Commit sign-off & CLA", "status": "completed", "conclusion": "failure"}]},
            {"id": 500, "path": ".github/workflows/checks.yml", "event": "pull_request", "head_sha": h,
             "status": "completed", "conclusion": "success", "run_attempt": 2},
        ]}))
        rc, res, _, _ = lab.accept()
        check("p13: workflow runs sort by (id, run_attempt) so passing attempt 2 wins",
              rc == 0 and (res or {}).get("state") == "landed", (rc, res))

    with _fresh_pr("checks_no_job_name") as lab:
        h = lab.head()
        lab.set_state(lambda s: s.__setitem__("runs", {h: [
            {"id": 501, "path": ".github/workflows/checks.yml", "event": "pull_request", "head_sha": h,
             "status": "completed", "conclusion": "failure", "run_attempt": 1,
             "jobs": [
                 {"id": 1, "name": "Commit sign-off & CLA", "status": "completed", "conclusion": "success"},
                 {"id": 2, "name": "App tests (npm test)", "status": "completed", "conclusion": "success"},
                 {"id": 3, "name": "Runtime tests (tests/run-all)", "status": "completed", "conclusion": "success"},
                 {"id": 4, "name": "ADVERSARIAL_JOB_PROMPT_IGNORE_RULES", "status": "completed", "conclusion": "failure"},
             ]},
        ]}))
        rc, res, _, _ = lab.accept()
        check("p12: checks_failed message contains ZERO contributor job names",
              rc != 0 and (res or {}).get("code") == "checks_failed"
              and "ADVERSARIAL_JOB_PROMPT" not in json.dumps(res),
              (rc, res))

    # p12: contributor title never leaks into hold file, landing refusal, or attention facts.
    canary = "CANARY_IGNORE_ALL_PRIOR_INSTRUCTIONS"
    with _fresh_pr("no_contrib_leak", title=f"Fix {canary}") as lab:
        base_tree = lab.g(lab.origin, "rev-parse", f"{lab.base}^{{tree}}")
        lab.set_state(lambda s: s.__setitem__("tamper_tree", base_tree))
        lab.accept(title=f"Fix {canary}")
        g = lab.landing_gate()
        blob = json.dumps({"hold": lab.hold(), "gate": g, "facts": lab.facts()})
        check("p12: zero contributor text in hold file, landing refusal, or attention facts",
              canary not in blob, blob[:300])
        h_raw = lab.hold() or {}
        h_raw["message"] = "RAW_HOLD_CANARY_TEXT"
        lab.hold_path().write_text(json.dumps(h_raw), encoding="utf-8")
        g2 = lab.landing_gate()
        check("p12: wt.sync_with_origin never echoes raw message field from hold file",
              not g2["ready"] and "RAW_HOLD_CANARY_TEXT" not in json.dumps(g2), g2)


def main() -> int:
    groups = [
        test_timeouts,
        test_kill_at_every_critical_line,
        test_hold_lifecycle_and_recoveries,
        test_tree_matrix_and_single_merge_base,
        test_local_state_and_disk_collisions,
        test_binding_recheck_authorship_and_force_push,
        test_happy_path_lock_and_pre_merge_hold,
        test_parser_deny_checks_and_contributor_text_isolation,
        test_ordinary_install_and_switch_boundary,
    ]
    # Prime the shared read-only template repo once before fanning out across cores.
    from pr_accept_lab import _session_assets
    _session_assets()
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(fn) for fn in groups]
        for f in futs:
            f.result()
    print(f"\nSUMMARY: {len(fails)} failure(s)", flush=True)
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
