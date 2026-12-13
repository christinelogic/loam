#!/usr/bin/env python3
"""Run the app's npm test suite as part of the repository landing suite.

Run: python3 tests/test_app.py"""

from __future__ import annotations

import collections
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"


def _kill_group(proc: subprocess.Popen, grace: float = 1.0) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        pass
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            proc.wait(timeout=2)
        except (subprocess.TimeoutExpired, OSError):
            pass


def main() -> int:
    if os.environ.get("LOAM_SKIP_APP_TEST") == "1":
        print("SKIP  LOAM_SKIP_APP_TEST=1 (covered by dedicated App tests job)")
        return 0
    node = shutil.which("node")
    if node is None:
        print("FAIL  node is not on PATH; the app's suite needs Node 22 or newer")
        return 1
    env = {k: v for k, v in os.environ.items() if not k.startswith("LOAM_")}
    env.setdefault("TMPDIR", os.environ.get("TMPDIR", "/tmp"))
    proc = subprocess.Popen(
        ["npm", "test", "--silent"], cwd=APP, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, errors="replace", stdin=subprocess.DEVNULL,
        start_new_session=True)

    summary: list[str] = []
    failed: list[str] = []
    recent: collections.deque[str] = collections.deque(maxlen=60)
    seen = 0
    last_test = ""
    last_report = time.monotonic()
    capturing_yaml = False
    yaml_lines = 0

    class _Interrupted(BaseException):
        pass

    def _on_term(_signum, _frame) -> None:
        raise _Interrupted()

    prev = signal.signal(signal.SIGTERM, _on_term)
    try:
        assert proc.stdout is not None
        for raw in proc.stdout:
            ln = raw.rstrip("\r\n")
            recent.append(ln)
            stripped = ln.lstrip()
            if ln.startswith(("ℹ tests", "ℹ pass", "ℹ fail", "# tests ", "# pass ", "# fail ", "# cancelled ", "# skipped ")):
                summary.append(ln)
            # Capture BOTH Node spec reporter (`✖ ...`) AND TAP reporter (`not ok N - ...` + YAML block).
            is_tap_fail = stripped.startswith("not ok ")
            is_tap_pass = stripped.startswith("ok ") and not is_tap_fail
            if capturing_yaml:
                if stripped == "..." or (ln and not ln[0].isspace()):
                    if stripped == "...":
                        failed.append(ln)
                    capturing_yaml = False
                elif yaml_lines < 25:
                    failed.append(ln)
                    yaml_lines += 1
            if stripped.startswith("✖") or is_tap_fail:
                failed.append(ln)
                print(ln, flush=True)
                if is_tap_fail:
                    capturing_yaml = True
                    yaml_lines = 0
            if stripped.startswith(("✔", "✖", "▶")) or is_tap_pass or is_tap_fail:
                seen += 1
                last_test = stripped
                now = time.monotonic()
                if seen % 50 == 0 or now - last_report >= 15.0:
                    last_report = now
                    print(f"... app tests: {seen} done (last: {last_test[:100]})", flush=True)
        proc.wait(timeout=1800)
    except _Interrupted:
        print(f"INTERRUPTED app tests after {seen} done (last: {last_test[:120] or 'starting'})",
              flush=True)
        if failed:
            print("\n".join(failed[:40]), flush=True)
        _kill_group(proc, grace=1.0)
        return 124
    finally:
        signal.signal(signal.SIGTERM, prev)
        if proc.poll() is None:
            _kill_group(proc, grace=1.0)

    if summary:
        print("\n".join(summary))
    if proc.returncode != 0:
        if failed:
            print("Failed app tests:")
            print("\n".join(failed[:80]))
        else:
            print("\n".join(recent))
        print(f"FAIL  npm test in app/ exited {proc.returncode}")
        return 1
    print("PASS  the app's suite (npm test in app/)")
    print("\nOK: 0 failure(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
