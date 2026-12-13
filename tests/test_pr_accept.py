"""Verify clean-rebase-only PR carry-over, exact tree export, airtight seal, and sync hold."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "lib"))
import loam_config as lc  # noqa: E402
import loam_engineer as eng  # noqa: E402
import loam_lock  # noqa: E402
import loam_pr_accept as pr_accept  # noqa: E402
import loam_pr_terms as pr_terms  # noqa: E402
import loam_worktree as wt  # noqa: E402

fails = 0


def check(label: str, got, want) -> None:
    global fails
    ok = got == want
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label:72} {got!r}"
          + ("" if ok else f"\n      wanted {want!r}"))


def git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    merged = {**os.environ, **(env or {})}
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, env=merged, check=True,
    ).stdout.strip()


OWNER_NAME = "Sam Maintainer"
OWNER_EMAIL = "sam@example.invalid"
OWNER_LOGIN = "sammaintainer"
CONTRIB_NAME = "Ada Sample"
CONTRIB_EMAIL = "1048576+ada-sample@users.noreply.github.com"
CONTRIB_WHO = f"{CONTRIB_NAME} <{CONTRIB_EMAIL}>"


def signed_msg(subject: str, who: str = CONTRIB_WHO, cla: str = "CLA-1.0", extra_body: str = "") -> str:
    body = f"{subject}\n"
    if extra_body:
        body += f"\n{extra_body}\n"
    return (
        f"{body}\n"
        f"Signed-off-by: {who}\n"
        f"Contributor-agreement: {cla} {who}\n"
    )


root = Path(tempfile.mkdtemp(prefix="loam-pr-accept-test-"))
saved_wt = wt.WORKTREES
saved_lock = loam_lock.LOCK_DIR
saved_resolve = eng.resolve_project

try:
    wt.WORKTREES = root / "worktrees"
    loam_lock.LOCK_DIR = root / "locks"

    cfg_on = root / "loam-on.toml"
    cfg_on.write_text("[feedback]\naccept_enabled = true\n", encoding="utf-8")
    cfg_off = root / "loam-off.toml"
    cfg_off.write_text("[feedback]\naccept_enabled = false\n", encoding="utf-8")
    cfg_missing = root / "does-not-exist.toml"

    # -----------------------------------------------------------------------
    # 1. Off switch: default off, explicit config_path only, ZERO env bypass
    # -----------------------------------------------------------------------
    saved_loam_cfg_env = os.environ.get("LOAM_CONFIG")
    os.environ["LOAM_CONFIG"] = str(cfg_on)
    try:
        check("accept_enabled ignores LOAM_CONFIG env override (missing path -> False)",
              pr_accept.accept_enabled(config_path=cfg_missing), False)
        check("accept_enabled reads explicit off config -> False",
              pr_accept.accept_enabled(config_path=cfg_off), False)
        check("accept_enabled reads explicit on config -> True",
              pr_accept.accept_enabled(config_path=cfg_on), True)
    finally:
        if saved_loam_cfg_env is None:
            os.environ.pop("LOAM_CONFIG", None)
        else:
            os.environ["LOAM_CONFIG"] = saved_loam_cfg_env

    # Helper to build a gated repo + bare origin + CLA.md + pushDeny
    def make_repo(
        name: str,
        *,
        test_cmd: str = "true",
        platform: bool = True,
        pull_request: bool = False,
    ) -> tuple[eng.Project, Path, Path]:
        origin = root / f"{name}-origin.git"
        repo = root / name
        subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(origin)], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
        git(repo, "config", "user.name", OWNER_NAME)
        git(repo, "config", "user.email", OWNER_EMAIL)
        git(repo, "config", "loam.pushGate", "true")
        deny = root / f"{name}-deny.txt"
        deny.write_text("SECRET_WORD_XYZ\n", encoding="utf-8")
        git(repo, "config", "loam.pushDeny", str(deny))
        (repo / "CLA.md").write_text(
            f"# Loam Contributor License Agreement\n\n"
            f"**Version:** 1.0  \n**Date:** 2026-11-18  \n"
            f"**Project owner:** {OWNER_NAME} (GitHub: `@{OWNER_LOGIN}`)\n",
            encoding="utf-8",
        )
        (repo / "app.txt").write_text("line 1\nline 2\nline 3\n", encoding="utf-8")
        (repo / "engineer").mkdir(exist_ok=True)
        (repo / "engineer" / "project.md").write_text(f"tests: `{test_cmd}`\n", encoding="utf-8")
        if platform:
            (repo / "tests").mkdir(exist_ok=True)
            (repo / "tests" / "run-all").write_text(
                "#!/usr/bin/env python3\n"
                "import pathlib, sys\n"
                "# When running PR #10's tree (feature.txt present, owner_followup.txt absent),\n"
                "# assert we are truly inside the NoNewPrivs=1 airtight seal!\n"
                "if pathlib.Path('feature.txt').exists() and not pathlib.Path('owner_followup.txt').exists():\n"
                "    nnp = [l for l in pathlib.Path('/proc/self/status').read_text().splitlines() if l.startswith('NoNewPrivs:')]\n"
                "    if not (nnp and nnp[0].split()[-1] == '1'):\n"
                "        sys.exit('REFUSED: PR run-all ran outside NoNewPrivs seal!')\n"
                "print('SEALED_RUN_ALL_OK')\n",
                encoding="utf-8",
            )
            os.chmod(repo / "tests" / "run-all", 0o755)
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", "Initial commit")
        git(repo, "remote", "add", "origin", str(origin))
        git(repo, "push", "-q", "-u", "origin", "main")
        proj = eng.Project(
            name,
            repo / "engineer" if platform else repo,
            root / f"{name}-jobs",
            record={"test_command": test_cmd, **({"landing": "pull_request"} if pull_request else {})},
            platform=platform,
        )
        return proj, repo, origin

    def add_pr_branch(
        origin: Path,
        repo: Path,
        pr_num: int,
        commits: list[tuple[dict[str, str | bytes | tuple[str, str]], str]],
        *,
        base_sha: str | None = None,
        author_name: str = CONTRIB_NAME,
        author_email: str = CONTRIB_EMAIL,
    ) -> str:
        """Create a contributor branch in a fresh clone and push it to refs/pull/<n>/head."""
        tmp_c = root / f"contrib-{pr_num}-{time.time_ns()}"
        subprocess.run(["git", "clone", "-q", str(origin), str(tmp_c)], check=True)
        if base_sha:
            git(tmp_c, "checkout", "-q", "-b", f"pr-{pr_num}", base_sha)
        else:
            git(tmp_c, "checkout", "-q", "-b", f"pr-{pr_num}")
        env = {
            "GIT_AUTHOR_NAME": author_name,
            "GIT_AUTHOR_EMAIL": author_email,
            "GIT_COMMITTER_NAME": author_name,
            "GIT_COMMITTER_EMAIL": author_email,
        }
        for files, msg in commits:
            for rel, spec in files.items():
                p = tmp_c / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                if isinstance(spec, tuple) and spec[0] == "symlink":
                    if p.exists() or p.is_symlink():
                        p.unlink()
                    os.symlink(spec[1], p)
                elif isinstance(spec, tuple) and spec[0] == "exec":
                    p.write_text(spec[1], encoding="utf-8")
                    os.chmod(p, 0o755)
                elif isinstance(spec, bytes):
                    p.write_bytes(spec)
                else:
                    p.write_text(str(spec), encoding="utf-8")
            git(tmp_c, "add", "-A")
            git(tmp_c, "commit", "-q", "-m", msg, env=env)
        head = git(tmp_c, "rev-parse", "HEAD")
        git(tmp_c, "push", "-q", "origin", f"HEAD:refs/pull/{pr_num}/head")
        shutil.rmtree(tmp_c, ignore_errors=True)
        return head

    def fake_gh_for(
        origin: Path,
        pr_map: dict[int, dict],
        *,
        merge_behavior: str = "rebase",
        merge_calls: list[dict] | None = None,
    ):
        """Simulate GitHub REST API using raw `git cherry-pick` (NOT module code)."""
        calls = merge_calls if merge_calls is not None else []

        def _api(path: str, *, method: str = "GET", payload=None, timeout: int = 30):
            if path == "/user":
                return 200, {"login": OWNER_LOGIN, "id": 999, "name": OWNER_NAME}
            if "/pulls/" in path and path.endswith("/merge") and method == "PUT":
                num = int(path.split("/pulls/")[1].split("/")[0])
                pr = pr_map[num]
                calls.append({"pr": num, "payload": payload})
                if payload.get("sha") != pr["head"]["sha"]:
                    return 409, {"message": "Head branch was modified"}
                if merge_behavior == "tamper_tree":
                    # Simulate a mismatched post-merge tree on origin/main
                    tc = root / f"gh-tamper-{time.time_ns()}"
                    subprocess.run(["git", "clone", "-q", str(origin), str(tc)], check=True)
                    git(tc, "config", "user.name", OWNER_NAME)
                    git(tc, "config", "user.email", OWNER_EMAIL)
                    (tc / "tampered.txt").write_text("unexpected remote content\n", encoding="utf-8")
                    git(tc, "add", "tampered.txt")
                    git(tc, "commit", "-q", "-m", "Tampered remote merge")
                    sha = git(tc, "rev-parse", "HEAD")
                    git(tc, "push", "-q", "origin", "HEAD:main")
                    shutil.rmtree(tc, ignore_errors=True)
                    pr["merged"] = True
                    pr["state"] = "closed"
                    return 200, {"merged": True, "sha": sha}
                # True independent rebase via raw git cherry-pick onto origin's main
                tc = root / f"gh-rebase-{time.time_ns()}"
                subprocess.run(["git", "clone", "-q", str(origin), str(tc)], check=True)
                git(tc, "fetch", "-q", "origin", f"refs/pull/{num}/head:refs/tmp/pr")
                mb = git(tc, "merge-base", "main", "refs/tmp/pr")
                shas = git(tc, "rev-list", "--reverse", f"{mb}..refs/tmp/pr").splitlines()
                cp_env = {
                    "GIT_COMMITTER_NAME": "GitHub",
                    "GIT_COMMITTER_EMAIL": "noreply@github.com",
                }
                for s in shas:
                    git(tc, "cherry-pick", "--keep-redundant-commits", s, env=cp_env)
                sha = git(tc, "rev-parse", "HEAD")
                git(tc, "push", "-q", "origin", "HEAD:main")
                shutil.rmtree(tc, ignore_errors=True)
                pr["merged"] = True
                pr["state"] = "closed"
                return 200, {"merged": True, "sha": sha}
            if "/pulls/" in path and method == "GET":
                num = int(path.split("/pulls/")[1].split("?")[0])
                return 200, pr_map[num]
            if "/issues/" in path and path.endswith("/comments") and method == "POST":
                return 201, {"id": 4242, "html_url": "https://example.invalid/c/4242", "user": {"login": OWNER_LOGIN}}
            return 404, {"message": f"unhandled {method} {path}"}

        return _api

    # -----------------------------------------------------------------------
    # 2. Exact tree export: .gitattributes immunity, submodules, symlinks (F7)
    # -----------------------------------------------------------------------
    proj_attr, repo_attr, _ = make_repo("attr-repo")
    (repo_attr / ".gitattributes").write_text(
        "hidden_payload.py export-ignore\n"
        "subst_file.txt export-subst\n",
        encoding="utf-8",
    )
    (repo_attr / "hidden_payload.py").write_text("SECRET_TEST_FILE = True\n", encoding="utf-8")
    (repo_attr / "subst_file.txt").write_text("marker $Format:%H$ literal\n", encoding="utf-8")
    (repo_attr / "run.sh").write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    os.chmod(repo_attr / "run.sh", 0o755)
    (repo_attr / "sub").mkdir()
    os.symlink("../app.txt", repo_attr / "sub" / "ok-link")
    git(repo_attr, "add", "-A")
    git(repo_attr, "commit", "-q", "-m", "Add attributes, exec, and in-repo symlink")

    exp_dir = root / "exp-attr"
    want_tree = pr_accept._tree_sha(repo_attr, "HEAD")
    got_tree = pr_accept.export_exact_tree(repo_attr, "HEAD", exp_dir)
    check("export_exact_tree matches HEAD^{tree} with .gitattributes + exec + symlink",
          got_tree, want_tree)
    check("export-ignore file IS present in exact export (immune to .gitattributes)",
          (exp_dir / "hidden_payload.py").is_file(), True)
    check("export-subst file is NOT rewritten (literal $Format:%H$ preserved)",
          (exp_dir / "subst_file.txt").read_text(encoding="utf-8"), "marker $Format:%H$ literal\n")
    check("executable mode 0755 preserved in exact export",
          bool(os.stat(exp_dir / "run.sh").st_mode & 0o111), True)
    check("in-repo relative symlink preserved in exact export",
          os.readlink(exp_dir / "sub" / "ok-link"), "../app.txt")

    # Escaping symlink must be refused
    os.symlink("../../etc/passwd", repo_attr / "sub" / "escape-link")
    git(repo_attr, "add", "-A")
    git(repo_attr, "commit", "-q", "-m", "Add escaping symlink")
    escape_code = None
    try:
        pr_accept.export_exact_tree(repo_attr, "HEAD", root / "exp-escape")
    except pr_accept.CarryOverError as exc:
        escape_code = exc.code
    check("escaping symlink is refused by export_exact_tree", escape_code, "unsafe_symlink")

    # Reset and test absolute symlink
    git(repo_attr, "reset", "--hard", "HEAD~1")
    os.symlink("/etc/passwd", repo_attr / "abs-link")
    git(repo_attr, "add", "-A")
    git(repo_attr, "commit", "-q", "-m", "Add absolute symlink")
    abs_code = None
    try:
        pr_accept.export_exact_tree(repo_attr, "HEAD", root / "exp-abs")
    except pr_accept.CarryOverError as exc:
        abs_code = exc.code
    check("absolute symlink is refused by export_exact_tree", abs_code, "unsafe_symlink")

    # Reset and test gitlink / submodule (mode 160000)
    git(repo_attr, "reset", "--hard", "HEAD~1")
    sub_sha = git(repo_attr, "rev-parse", "HEAD")
    git(repo_attr, "update-index", "--add", "--cacheinfo", f"160000,{sub_sha},evil-submod")
    git(repo_attr, "commit", "-q", "-m", "Add gitlink submodule")
    sub_code = None
    try:
        pr_accept.export_exact_tree(repo_attr, "HEAD", root / "exp-sub")
    except pr_accept.CarryOverError as exc:
        sub_code = exc.code
    check("submodule (160000 gitlink) is refused by export_exact_tree", sub_code, "unsupported_tree_entry")

    # -----------------------------------------------------------------------
    # 3. Airtight test seal: non-vacuous probes + time/memory/output bounds (F8)
    # -----------------------------------------------------------------------
    # Start a live host loopback listener so the loopback-isolation assertion is non-vacuous!
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)
    srv_port = srv.getsockname()[1]
    stop_srv = threading.Event()

    def _accept_loop():
        srv.settimeout(0.2)
        while not stop_srv.is_set():
            try:
                conn, _ = srv.accept()
                conn.sendall(b"HOST_LOOPBACK_ALIVE")
                conn.close()
            except OSError:
                pass

    srv_thr = threading.Thread(target=_accept_loop, daemon=True)
    srv_thr.start()

    # Confirm the host loopback listener IS reachable outside the seal!
    probe_out = socket.socket()
    probe_out.settimeout(2)
    probe_out.connect(("127.0.0.1", srv_port))
    host_lo_alive = probe_out.recv(64) == b"HOST_LOOPBACK_ALIVE"
    probe_out.close()
    check("pre-check: host loopback sentinel IS reachable outside the seal", host_lo_alive, True)

    # Plant real host canaries in /var/tmp and /dev/shm so isolation is non-vacuous!
    canary_name = f"loam-seal-canary-{os.getpid()}-{time.time_ns()}"
    host_vartmp_canary = Path("/var/tmp") / canary_name
    host_shm_canary = Path("/dev/shm") / canary_name
    host_vartmp_canary.write_text("HOST_SECRET_VARTMP", encoding="utf-8")
    host_shm_canary.write_text("HOST_SECRET_SHM", encoding="utf-8")
    try:
        proj_seal, repo_seal, _ = make_repo("seal-repo")
        seal_probe_py = f"""
import os, pathlib, socket, subprocess, sys
uid = os.getuid()
# 1. Host loopback listener must NOT answer inside the seal
s = socket.socket(); s.settimeout(1)
try:
    s.connect(("127.0.0.1", {srv_port}))
    sys.exit("FAIL: connected to host loopback listener")
except OSError:
    pass
finally:
    s.close()
# 2. Host Unix sockets (D-Bus, user bus, systemd) must NOT answer
for sp in ("/run/dbus/system_bus_socket", f"/run/user/{{uid}}/bus", f"/run/user/{{uid}}/systemd/private"):
    u = socket.socket(socket.AF_UNIX)
    try:
        u.connect(sp)
        sys.exit(f"FAIL: connected to host unix socket {{sp}}")
    except OSError:
        pass
    finally:
        u.close()
# 3. DNS resolution must fail
try:
    socket.getaddrinfo("example.com", 443)
    sys.exit("FAIL: DNS resolved example.com")
except OSError:
    pass
# 4. Host /var/tmp and /dev/shm canaries must be invisible, and writes must not leak
for d in ("/var/tmp", "/dev/shm"):
    if (pathlib.Path(d) / {canary_name!r}).exists():
        sys.exit(f"FAIL: host canary visible in {{d}}")
    (pathlib.Path(d) / "leak-test-{os.getpid()}").write_text("inside")
# 5. /run/lock must not be writable, /etc/loam must be empty, NoNewPrivs must be 1
if pathlib.Path("/run/lock").exists() and os.access("/run/lock", os.W_OK):
    sys.exit("FAIL: /run/lock writable")
if pathlib.Path("/etc/loam").exists() and list(pathlib.Path("/etc/loam").iterdir()):
    sys.exit("FAIL: /etc/loam non-empty")
nnp = [l for l in pathlib.Path("/proc/self/status").read_text().splitlines() if l.startswith("NoNewPrivs:")]
assert nnp and nnp[0].split()[-1] == "1", f"FAIL: NoNewPrivs={{nnp}}"
print("AIRTIGHT_SEAL_OK")
"""
        (repo_seal / "probe.py").write_text(seal_probe_py, encoding="utf-8")
        git(repo_seal, "add", "probe.py")
        git(repo_seal, "commit", "-q", "-m", "Add seal probe")
        s_ok, _s_cmd, s_out = pr_accept.run_untrusted_tests(
            proj_seal, repo_seal, command="python3 probe.py", use_cgroup=False,
        )
        check("airtight seal blocks host loopback, D-Bus, DNS, host canaries, /etc/loam, NNP=1",
              s_ok and "AIRTIGHT_SEAL_OK" in s_out, True)
        check("writes inside seal /var/tmp do NOT leak to host",
              (Path("/var/tmp") / f"leak-test-{os.getpid()}").exists(), False)
        check("writes inside seal /dev/shm do NOT leak to host",
              (Path("/dev/shm") / f"leak-test-{os.getpid()}").exists(), False)

        # Wall-clock timeout bound
        t0 = time.monotonic()
        t_ok, _t_cmd, t_out = pr_accept.run_untrusted_tests(
            proj_seal, repo_seal, command="sleep 30", timeout_seconds=1.5, use_cgroup=False,
        )
        check("seal enforces wall-clock timeout promptly",
              (t_ok is False, "wall-clock ceiling" in t_out, (time.monotonic() - t0) < 15),
              (True, True, True))

        # Memory bound (prlimit RLIMIT_AS)
        m_ok, _m_cmd, _m_out = pr_accept.run_untrusted_tests(
            proj_seal, repo_seal,
            command="python3 -c 'b = bytearray(300 * 1024 * 1024); print(len(b))'",
            rlimit_as_bytes=128 * 1024 * 1024,
            use_cgroup=False,
        )
        check("seal enforces memory bound (300 MB alloc killed under 128 MB cap)", m_ok, False)

        # Output flood bound (kills runaway stdout before filling /tmp or RAM)
        o_ok, _o_cmd, o_out = pr_accept.run_untrusted_tests(
            proj_seal, repo_seal,
            command="python3 -c 'import sys; sys.stdout.write(\"A\" * (2 * 1024 * 1024))'",
            max_total_output_bytes=128 * 1024,
            use_cgroup=False,
        )
        check("seal kills runaway output past hard output byte cap",
              (o_ok is False, "hard limit" in o_out), (True, True))
    finally:
        stop_srv.set()
        srv.close()
        host_vartmp_canary.unlink(missing_ok=True)
        host_shm_canary.unlink(missing_ok=True)

    # -----------------------------------------------------------------------
    # 4. Finding 12: \x1e / \x1f inside commit message cannot inject entries
    # -----------------------------------------------------------------------
    proj_inj, repo_inj, _ = make_repo("inj-repo")
    inj_base = git(repo_inj, "rev-parse", "HEAD")
    (repo_inj / "note.txt").write_text("hi\n", encoding="utf-8")
    git(repo_inj, "add", "note.txt")
    forged_msg = (
        "Real commit\n\n"
        f"Body line\x1e{'a'*40}\x1fFake Author\x1ffake@example.invalid\x1fFake subj\x1f"
        f"Fake body\n\nSigned-off-by: {CONTRIB_WHO}\n"
    )
    git(repo_inj, "commit", "-q", "-m", forged_msg)
    parsed = pr_terms._git_log_commits(repo_inj, inj_base, "HEAD")
    check("Finding 12: \\x1e/\\x1f in commit message yields exactly 1 parsed commit",
          len(parsed), 1)
    check("Finding 12: parsed SHA equals real HEAD SHA",
          parsed[0]["sha"], git(repo_inj, "rev-parse", "HEAD"))

    # -----------------------------------------------------------------------
    # 5. Finding 5: verify_merged_commits checks EVERY commit (incl. owner!)
    #    and requires BOTH patch_id AND diff_sha256 AND body_sha256
    # -----------------------------------------------------------------------
    proj_v, repo_v, _ = make_repo("verify-repo")
    v_base = git(repo_v, "rev-parse", "HEAD")
    # Variant A: original Python indentation
    (repo_v / "code.py").write_text("def f(x):\n    if x:\n        return 1\n    return 2\n", encoding="utf-8")
    (repo_v / "bin.dat").write_bytes(b"\x00\x01\x02\x03")
    (repo_v / "script.sh").write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
    git(repo_v, "add", "-A")
    c_env = {
        "GIT_AUTHOR_NAME": CONTRIB_NAME, "GIT_AUTHOR_EMAIL": CONTRIB_EMAIL,
        "GIT_COMMITTER_NAME": CONTRIB_NAME, "GIT_COMMITTER_EMAIL": CONTRIB_EMAIL,
    }
    git(repo_v, "commit", "-q", "-m", signed_msg("Add code and script"), env=c_env)
    sha_orig = git(repo_v, "rev-parse", "HEAD")
    tree_orig = pr_accept._tree_sha(repo_v, sha_orig)
    exp_fp = [pr_accept.commit_fingerprint(repo_v, sha_orig)]

    # Positive sanity check
    check("verify_merged_commits accepts exact matching commit + tree",
          pr_accept.verify_merged_commits(repo_v, v_base, sha_orig, exp_fp, expected_tree=tree_orig),
          [])

    # Indentation-only change (same patch_id, different diff_sha256!)
    git(repo_v, "checkout", "-q", "-b", "indent-var", v_base)
    (repo_v / "code.py").write_text("def f(x):\n    if x:\n        return 1\n        return 2\n", encoding="utf-8")
    (repo_v / "bin.dat").write_bytes(b"\x00\x01\x02\x03")
    (repo_v / "script.sh").write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
    git(repo_v, "add", "-A")
    git(repo_v, "commit", "-q", "-m", signed_msg("Add code and script"), env=c_env)
    sha_indent = git(repo_v, "rev-parse", "HEAD")
    fp_indent = pr_accept.commit_fingerprint(repo_v, sha_indent)
    check("indentation variant has same patch_id but different diff_sha256",
          (fp_indent["patch_id"] == exp_fp[0]["patch_id"], fp_indent["diff_sha256"] != exp_fp[0]["diff_sha256"]),
          (True, True))
    indent_probs = pr_accept.verify_merged_commits(
        repo_v, v_base, sha_indent, exp_fp, expected_tree=pr_accept._tree_sha(repo_v, sha_indent),
    )
    check("verify_merged_commits refuses indentation-only diff_sha256 mismatch",
          any("diff_sha256 mismatch" in p for p in indent_probs), True)

    # Mode +x change (same patch_id, different diff_sha256!)
    git(repo_v, "checkout", "-q", "-b", "mode-var", v_base)
    (repo_v / "code.py").write_text("def f(x):\n    if x:\n        return 1\n    return 2\n", encoding="utf-8")
    (repo_v / "bin.dat").write_bytes(b"\x00\x01\x02\x03")
    (repo_v / "script.sh").write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
    os.chmod(repo_v / "script.sh", 0o755)
    git(repo_v, "add", "-A")
    git(repo_v, "commit", "-q", "-m", signed_msg("Add code and script"), env=c_env)
    sha_mode = git(repo_v, "rev-parse", "HEAD")
    mode_probs = pr_accept.verify_merged_commits(
        repo_v, v_base, sha_mode, exp_fp, expected_tree=pr_accept._tree_sha(repo_v, sha_mode),
    )
    check("verify_merged_commits refuses +x mode diff_sha256 mismatch",
          any("diff_sha256 mismatch" in p for p in mode_probs), True)

    # Owner-authored commit NOT matching expected commit must ALSO be refused (no owner exemption!)
    git(repo_v, "checkout", "-q", "-b", "owner-var", v_base)
    (repo_v / "sneaky.txt").write_text("unreviewed owner commit\n", encoding="utf-8")
    git(repo_v, "add", "-A")
    git(repo_v, "commit", "-q", "-m", "Sneaky owner commit")
    sha_owner = git(repo_v, "rev-parse", "HEAD")
    owner_probs = pr_accept.verify_merged_commits(
        repo_v, v_base, sha_owner, exp_fp, expected_tree=pr_accept._tree_sha(repo_v, sha_owner),
    )
    check("verify_merged_commits refuses unreviewed owner-authored commit (zero identity exemption)",
          bool(owner_probs), True)

    # -----------------------------------------------------------------------
    # 6. Full carry_over_pr scenarios: PR-project refusal, base pinning,
    #    head pinning, off-switch mid-run, conflict & merge-commit refusal,
    #    local_ahead refusal, tree_mismatch sync-hold + ordinary landing block,
    #    and clean carry-over + subsequent ordinary landing keeping author!
    # -----------------------------------------------------------------------
    proj_m, repo_m, origin_m = make_repo("main-loam", test_cmd="true")
    proj_pr, _, _ = make_repo("pr-only-proj", platform=False, pull_request=True)
    eng.resolve_project = lambda n: proj_pr if n == "pr-only-proj" else proj_m

    # 6a. Finding 13: --project with a pull-request project is refused immediately
    res_pr_proj = pr_accept.carry_over_pr(
        1, expected_head_sha="a" * 40, project_name="pr-only-proj",
        config_path=cfg_on, require_github_check=False,
    )
    check("Finding 13: pull-request project refused by carry_over_pr",
          (res_pr_proj.get("ok"), res_pr_proj.get("code")), (False, "project_unsupported"))

    # 6b. Off switch refused at entry
    res_off = pr_accept.carry_over_pr(
        1, expected_head_sha="a" * 40, config_path=cfg_off, require_github_check=False,
    )
    check("off switch refused at entry",
          (res_off.get("ok"), res_off.get("code")), (False, "accept_disabled"))

    # Create a clean PR #10
    head_10 = add_pr_branch(origin_m, repo_m, 10, [({"feature.txt": "clean feature\n"}, signed_msg("Add clean feature"))])
    pr_map: dict[int, dict] = {
        10: {
            "number": 10, "state": "open", "draft": False, "title": "Add clean feature",
            "user": {"login": "adasample"}, "author_association": "NONE",
            "base": {"ref": "main", "sha": git(repo_m, "rev-parse", "main"), "repo": {"full_name": "sammaintainer/loam"}},
            "head": {"sha": head_10, "repo": {"full_name": "adasample/loam"}},
        }
    }

    # 6c. Base != main refused BEFORE accept
    pr_map[10]["base"]["ref"] = "other-branch"
    m_calls: list[dict] = []
    res_base_pre = pr_accept.carry_over_pr(
        10, expected_head_sha=head_10, repo_slug="sammaintainer/loam",
        config_path=cfg_on, require_github_check=False,
        gh_api=fake_gh_for(origin_m, pr_map, merge_calls=m_calls),
    )
    check("base != main refused before accept (nothing merged)",
          (res_base_pre.get("ok"), res_base_pre.get("code"), len(m_calls)),
          (False, "base_not_main", 0))
    pr_map[10]["base"]["ref"] = "main"

    # 6d. Head moved refused BEFORE accept
    res_head_pre = pr_accept.carry_over_pr(
        10, expected_head_sha="f" * 40, repo_slug="sammaintainer/loam",
        config_path=cfg_on, require_github_check=False,
        gh_api=fake_gh_for(origin_m, pr_map, merge_calls=m_calls),
    )
    check("moved head refused before accept (nothing merged)",
          (res_head_pre.get("ok"), res_head_pre.get("code"), len(m_calls)),
          (False, "head_moved", 0))

    # 6e. Finding 6: Base retargeted DURING test window refused BEFORE merge!
    m_calls = []
    res_base_mid = pr_accept.carry_over_pr(
        10, expected_head_sha=head_10, repo_slug="sammaintainer/loam",
        config_path=cfg_on, require_github_check=False, use_cgroup=False,
        gh_api=fake_gh_for(origin_m, pr_map, merge_calls=m_calls),
        before_merge_hook=lambda: pr_map[10]["base"].__setitem__("ref", "release-2"),
    )
    check("Finding 6: base retarget during test window refused before merge",
          (res_base_mid.get("ok"), res_base_mid.get("code"), len(m_calls)),
          (False, "base_moved", 0))
    pr_map[10]["base"]["ref"] = "main"

    # 6f. Force-push DURING test window refused BEFORE merge!
    m_calls = []
    res_head_mid = pr_accept.carry_over_pr(
        10, expected_head_sha=head_10, repo_slug="sammaintainer/loam",
        config_path=cfg_on, require_github_check=False, use_cgroup=False,
        gh_api=fake_gh_for(origin_m, pr_map, merge_calls=m_calls),
        before_merge_hook=lambda: pr_map[10]["head"].__setitem__("sha", "b" * 40),
    )
    check("force-push during test window refused before merge",
          (res_head_mid.get("ok"), res_head_mid.get("code"), len(m_calls)),
          (False, "head_moved", 0))
    pr_map[10]["head"]["sha"] = head_10

    # 6g. Finding 9: Off switch flipped DURING test window refused BEFORE merge!
    cfg_toggle = root / "loam-toggle.toml"
    cfg_toggle.write_text("[feedback]\naccept_enabled = true\n", encoding="utf-8")
    m_calls = []
    res_off_mid = pr_accept.carry_over_pr(
        10, expected_head_sha=head_10, repo_slug="sammaintainer/loam",
        config_path=cfg_toggle, require_github_check=False, use_cgroup=False,
        gh_api=fake_gh_for(origin_m, pr_map, merge_calls=m_calls),
        before_merge_hook=lambda: cfg_toggle.write_text("[feedback]\naccept_enabled = false\n", encoding="utf-8"),
    )
    check("Finding 9: off switch flipped during tests refused before merge",
          (res_off_mid.get("ok"), res_off_mid.get("code"), len(m_calls)),
          (False, "accept_disabled", 0))

    # 6h. Conflicting PR refused with needs_update and ZERO PR code executed!
    base_old = git(repo_m, "rev-parse", "main")
    (repo_m / "app.txt").write_text("main changed line 1\nline 2\nline 3\n", encoding="utf-8")
    git(repo_m, "add", "app.txt")
    git(repo_m, "commit", "-q", "-m", "Main updates app.txt")
    git(repo_m, "push", "-q", "origin", "main")

    head_11 = add_pr_branch(
        origin_m, repo_m, 11,
        [({"app.txt": "contrib conflicting line 1\nline 2\nline 3\n"}, signed_msg("Conflict edit"))],
        base_sha=base_old,
    )
    pr_map[11] = {
        "number": 11, "state": "open", "draft": False, "title": "Conflict edit",
        "user": {"login": "adasample"}, "author_association": "NONE",
        "base": {"ref": "main", "sha": git(repo_m, "rev-parse", "main"), "repo": {"full_name": "sammaintainer/loam"}},
        "head": {"sha": head_11, "repo": {"full_name": "adasample/loam"}},
    }
    runner_invoked: list[bool] = []
    res_conf = pr_accept.carry_over_pr(
        11, expected_head_sha=head_11, repo_slug="sammaintainer/loam",
        config_path=cfg_on, require_github_check=False,
        gh_api=fake_gh_for(origin_m, pr_map),
        test_runner=lambda *a, **kw: runner_invoked.append(True) or (True, "true", ""),
    )
    check("conflicting PR returns needs_update/conflict and NEVER runs PR code",
          (res_conf.get("ok"), res_conf.get("state"), res_conf.get("code"), len(runner_invoked)),
          (False, "needs_update", "conflict", 0))

    # 6i. PR with internal merge commit refused with needs_update and ZERO PR code executed!
    tc_m = root / f"contrib-merge-{time.time_ns()}"
    subprocess.run(["git", "clone", "-q", str(origin_m), str(tc_m)], check=True)
    git(tc_m, "checkout", "-q", "-b", "side-a", base_old)
    m_env = {
        "GIT_AUTHOR_NAME": CONTRIB_NAME, "GIT_AUTHOR_EMAIL": CONTRIB_EMAIL,
        "GIT_COMMITTER_NAME": CONTRIB_NAME, "GIT_COMMITTER_EMAIL": CONTRIB_EMAIL,
    }
    (tc_m / "side.txt").write_text("side\n", encoding="utf-8")
    git(tc_m, "add", "side.txt")
    git(tc_m, "commit", "-q", "-m", signed_msg("Side work"), env=m_env)
    git(tc_m, "merge", "--no-ff", "-q", "-m", signed_msg("Merge main into side"), "origin/main", env=m_env)
    head_12 = git(tc_m, "rev-parse", "HEAD")
    git(tc_m, "push", "-q", "origin", "HEAD:refs/pull/12/head")
    shutil.rmtree(tc_m, ignore_errors=True)
    pr_map[12] = {
        "number": 12, "state": "open", "draft": False, "title": "Branch with merge commit",
        "user": {"login": "adasample"}, "author_association": "NONE",
        "base": {"ref": "main", "sha": git(repo_m, "rev-parse", "main"), "repo": {"full_name": "sammaintainer/loam"}},
        "head": {"sha": head_12, "repo": {"full_name": "adasample/loam"}},
    }
    runner_invoked_12: list[bool] = []
    res_mc = pr_accept.carry_over_pr(
        12, expected_head_sha=head_12, repo_slug="sammaintainer/loam",
        config_path=cfg_on, require_github_check=False,
        gh_api=fake_gh_for(origin_m, pr_map),
        test_runner=lambda *a, **kw: runner_invoked_12.append(True) or (True, "true", ""),
    )
    check("PR with merge commits returns needs_update/has_merge_commits and runs ZERO PR code",
          (res_mc.get("ok"), res_mc.get("state"), res_mc.get("code"), len(runner_invoked_12)),
          (False, "needs_update", "has_merge_commits", 0))

    # 6j. Clean PR #10 lands cleanly via real git cherry-pick rebase, keeping author,
    #     AND subsequent ordinary wt.land succeeds and keeps contributor commit author intact!
    res_10 = pr_accept.carry_over_pr(
        10, expected_head_sha=head_10, repo_slug="sammaintainer/loam",
        thanks_comment="Thank you!", config_path=cfg_on, require_github_check=False,
        use_cgroup=False, gh_api=fake_gh_for(origin_m, pr_map),
    )
    check("clean PR #10 carries over cleanly (landed, tree_matched, commits_verified)",
          (res_10.get("ok"), res_10.get("state"), res_10.get("tree_matched"), res_10.get("commits_verified")),
          (True, "landed", True, True))
    landed_sha_10 = res_10["sha"]
    check("landed PR #10 commit preserves contributor author on canonical main",
          git(repo_m, "show", "-s", "--format=%an <%ae>", landed_sha_10),
          CONTRIB_WHO)

    # Subsequent ordinary landing must work and NEVER rewrite the contributor's commit!
    j_ord = proj_m.jobs / "job-ordinary-after-pr"
    j_ord.mkdir(parents=True, exist_ok=True)
    rec_ord = wt.setup(proj_m, "job-ordinary-after-pr", j_ord, None)
    tree_ord = Path(rec_ord["path"])
    (tree_ord / "owner_followup.txt").write_text("owner change\n", encoding="utf-8")
    git(tree_ord, "add", "owner_followup.txt")
    git(tree_ord, "commit", "-q", "-m", "Ordinary follow-up")
    land_ord = wt.land(proj_m, rec_ord, "Ordinary follow-up")
    check("ordinary landing AFTER accepted PR lands & pushes cleanly",
          (land_ord.get("state"), land_ord.get("pushed")), ("landed", True))
    check("contributor commit on main is untouched by later ordinary landing",
          git(repo_m, "show", "-s", "--format=%an <%ae>", landed_sha_10),
          CONTRIB_WHO)

    # 6k. Local main ahead of origin/main is refused BEFORE GitHub merge
    (repo_m / "unpushed.txt").write_text("ahead\n", encoding="utf-8")
    git(repo_m, "add", "unpushed.txt")
    git(repo_m, "commit", "-q", "-m", "Unpushed local commit")
    head_13 = add_pr_branch(origin_m, repo_m, 13, [({"pr13.txt": "p13\n"}, signed_msg("PR 13"))])
    pr_map[13] = {
        "number": 13, "state": "open", "draft": False, "title": "PR 13",
        "user": {"login": "adasample"}, "author_association": "NONE",
        "base": {"ref": "main", "sha": git(origin_m, "rev-parse", "main"), "repo": {"full_name": "sammaintainer/loam"}},
        "head": {"sha": head_13, "repo": {"full_name": "adasample/loam"}},
    }
    m_calls_13: list[dict] = []
    res_ahead = pr_accept.carry_over_pr(
        13, expected_head_sha=head_13, repo_slug="sammaintainer/loam",
        config_path=cfg_on, require_github_check=False,
        gh_api=fake_gh_for(origin_m, pr_map, merge_calls=m_calls_13),
    )
    check("local_ahead refused before GitHub merge",
          (res_ahead.get("ok"), res_ahead.get("code"), len(m_calls_13)),
          (False, "local_ahead", 0))
    git(repo_m, "reset", "--hard", "origin/main")

    # 6l. Finding 11: post-merge tree_mismatch leaves local main untouched, writes
    #     .git/loam-sync-hold.json, AND blocks the next ordinary landing until cleared!
    main_before_13 = git(repo_m, "rev-parse", "main")
    res_tamper = pr_accept.carry_over_pr(
        13, expected_head_sha=head_13, repo_slug="sammaintainer/loam",
        config_path=cfg_on, require_github_check=False, use_cgroup=False,
        gh_api=fake_gh_for(origin_m, pr_map, merge_behavior="tamper_tree"),
    )
    check("Finding 11: post-merge tree_mismatch fails loudly and leaves local main untouched",
          (res_tamper.get("ok"), res_tamper.get("code"), res_tamper.get("merged_on_github"),
           git(repo_m, "rev-parse", "main") == main_before_13),
          (False, "tree_mismatch", True, True))
    hold_file = wt.sync_hold_path(repo_m)
    check("Finding 11: .git/loam-sync-hold.json written on tree_mismatch",
          hold_file.is_file(), True)

    # Next ordinary landing MUST refuse (never fast-forward to absorb the mismatched origin/main!)
    j_blk = proj_m.jobs / "job-blocked-by-hold"
    j_blk.mkdir(parents=True, exist_ok=True)
    rec_blk = wt.setup(proj_m, "job-blocked-by-hold", j_blk, None)
    tree_blk = Path(rec_blk["path"])
    (tree_blk / "blocked.txt").write_text("should wait\n", encoding="utf-8")
    git(tree_blk, "add", "blocked.txt")
    git(tree_blk, "commit", "-q", "-m", "Should be blocked by sync hold")
    land_blk = wt.land(proj_m, rec_blk, "Should be blocked by sync hold")
    check("Finding 11: next ordinary landing REFUSES while sync hold is active",
          (land_blk.get("state"), land_blk.get("reason"),
           "loam-sync-hold.json" in (land_blk.get("detail") or ""),
           git(repo_m, "rev-parse", "main") == main_before_13),
          ("not_landed", "diverged", True, True))

    # Clearing the hold lets ordinary syncing resume
    hold_file.unlink()
    check("after person clears sync hold, sync_with_origin resumes cleanly",
          wt.sync_with_origin(repo_m), None)

    # -----------------------------------------------------------------------
    # 7. Finding 14: Ordinary walls, push_gate, reauthor_landed completely untouched
    # -----------------------------------------------------------------------
    proj_n, repo_n, _ = make_repo("ordinary-proj", platform=False)
    j_n = proj_n.jobs / "j1"
    j_n.mkdir(parents=True, exist_ok=True)
    (j_n / "brief.md").write_text("---\nproject: ordinary-proj\n---\nhi\n", encoding="utf-8")
    rec_n = wt.setup(proj_n, "j1", j_n, None)
    script_n = wt.wall_script(proj_n, rec_n, j_n)
    check("Finding 14: ordinary wall_script has ZERO tmpfs mounts",
          "tmpfs" in script_n, False)
    check("Finding 14: ordinary wall_script has ZERO accepted-contributions reference",
          "accepted-contributions" in script_n, False)
    check("Finding 14: ordinary wall_script does NOT bind-mount brief.md read-only",
          "brief.md" in script_n, False)
    check("Finding 14: ordinary wall_check passes cleanly",
          wt.wall_check(proj_n, rec_n, j_n), None)

    # push_gate has zero foreign carve-out; reauthor_landed still re-authors landed
    # commits carrying outside DCO+CLA trailers (non-vacuous: landings_only=True!)
    git(repo_n, "checkout", "-q", "main")
    orig_n_head = git(repo_n, "rev-parse", "main")
    git(repo_n, "checkout", "-q", "-b", "ext-branch")
    (repo_n / "ext.txt").write_text("ext\n", encoding="utf-8")
    git(repo_n, "add", "ext.txt")
    git(repo_n, "commit", "-q", "-m", signed_msg("Foreign commit"), env={
        "GIT_AUTHOR_NAME": CONTRIB_NAME, "GIT_AUTHOR_EMAIL": CONTRIB_EMAIL,
        "GIT_COMMITTER_NAME": CONTRIB_NAME, "GIT_COMMITTER_EMAIL": CONTRIB_EMAIL,
    })
    ext_sha = git(repo_n, "rev-parse", "HEAD")
    git(repo_n, "checkout", "-q", "main")
    git(repo_n, "merge", "--ff-only", "-q", "ext-branch")
    git(repo_n, "branch", "-D", "ext-branch")
    check("pre-check: landings_only is True (non-vacuous reauthor_landed check)",
          wt.landings_only(repo_n, orig_n_head), True)
    pg_probs = wt.push_gate(repo_n, orig_n_head)
    check("push_gate refuses foreign commit with valid CLA (zero carve-out)",
          any("author is" in p for p in pg_probs), True)
    reauth = wt.reauthor_landed(repo_n, orig_n_head, expected=(OWNER_NAME, OWNER_EMAIL))
    check("reauthor_landed still re-authors commit carrying outside DCO+CLA (matches 5cf27519)",
          reauth is not None and reauth[0] != reauth[1], True)

finally:
    eng.resolve_project = saved_resolve
    wt.WORKTREES = saved_wt
    loam_lock.LOCK_DIR = saved_lock
    shutil.rmtree(root, ignore_errors=True)

print(f"\n{'OK' if fails == 0 else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
