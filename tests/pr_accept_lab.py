"""Real-CLI, real-git-object test lab for `bin/loam-accept-pr` and `lib/loam_pr_accept.py`.

Creates a lightweight (<2 MB), production-shaped scratch Loam install per test:
  agents/          canonical git checkout with untracked `engineer/` (`proj.root` != `canonical`)
  gh/origin.git    bare repo standing in for GitHub (canonical's `origin`)
  gh/state.json    PRs, scripted faults, merges, and comments for the `gh` stub on PATH
  loam.toml        scratch config (`paths.root = agents/`, `[feedback] accept_enabled`)

Switch seam (narrow & explicit):
  - On hosts where `/etc/loam/loam.toml` exists and unprivileged user+mount namespaces
    work (all real Loam installs), runs the 100% unmodified `bin/loam-accept-pr` inside
    `unshare -Urmn` with `mount --bind <lab.cfg> /etc/loam/loam.toml`.
  - On hosts without `/etc/loam/loam.toml` (e.g. GitHub Actions `ubuntu-latest`), falls
    back to a 3-line Python launcher that points `loam_pr_accept.DEFAULT_CONFIG_PATH`
    at `<lab.cfg>` before executing `bin/loam-accept-pr` via `runpy.run_path`.
    Production code itself has zero environment-variable or CLI switch overrides.
"""
from __future__ import annotations

import getpass
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SLUG = "sam-owner/demo"
AUTHOR = ("Ada Sample", "200+ada-sample@users.noreply.github.com")
BASE40 = "".join(f"line {i}\n" for i in range(1, 41))
EXCLUDE_TXT = (
    "engineer/\n"
    "projects/\n"
    "deploy/\n"
    "reviewer/\n"
    "app/CLAUDE.md\n"
    "*.local\n"
    "__pycache__/\n"
    "*.pyc\n"
)

_GH_STUB_SRC = r'''#!/usr/bin/python3 -I
"""Real-git-object GitHub API stand-in on PATH for `tests/test_pr_accept.py`."""
import base64, fcntl, json, os, re, signal, subprocess, sys, time, urllib.parse

D = os.environ.get("GHSIM_DIR") or ""
if not D or not os.path.isdir(D):
    sys.stderr.write("gh stub: GHSIM_DIR not set; refused\n"); sys.exit(97)
ORIGIN = os.path.join(D, "origin.git")
STATE = os.path.join(D, "state.json")
REQUIRED = ["Commit sign-off & CLA", "App tests (npm test)", "Runtime tests (tests/run-all)"]
GENV = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "LC_ALL": "C"}


def g(*a, check=True, text=True, env=None, inp=None):
    p = subprocess.run(["git", "-C", ORIGIN, "-c", "core.quotePath=false", *a],
                       capture_output=True, text=text, env={**GENV, **(env or {})}, input=inp)
    if check and p.returncode != 0:
        raise RuntimeError(f"git {a}: {p.stderr}")
    return p.stdout.strip() if text else p.stdout


class St:
    def __enter__(self):
        self.fp = open(STATE + ".lock", "a+"); fcntl.flock(self.fp, fcntl.LOCK_EX)
        self.s = json.load(open(STATE)); return self.s
    def __exit__(self, *a):
        tmp = STATE + f".{os.getpid()}.tmp"
        with open(tmp, "w") as fp: json.dump(self.s, fp, indent=1)
        os.replace(tmp, STATE)
        fcntl.flock(self.fp, fcntl.LOCK_UN); self.fp.close()


def log(line):
    with open(os.path.join(D, "calls.log"), "a") as f:
        f.write(f"{time.time():.3f} {os.getppid()} {line}\n")


def tip():
    return g("rev-parse", "refs/heads/main")


def login_for(s, email):
    m = re.match(r"^(?:\d+\+)?([A-Za-z0-9-]+)@users\.noreply\.github\.com$", email or "")
    if m: return m.group(1)
    return (s.get("email_logins") or {}).get(email)


def files(mb, head, patch_overrides=None):
    raw = g("diff", "--raw", "-z", "-M", "--abbrev=40", mb, head, text=False).split(b"\0")
    ents, i = [], 0
    while i < len(raw) and raw[i]:
        meta = raw[i].decode().lstrip(":").split()
        om, nm, osha, nsha, st = meta
        if st[0] in "RC":
            old, new = raw[i + 1].decode("utf-8", "replace"), raw[i + 2].decode("utf-8", "replace"); i += 3
        else:
            old, new = "", raw[i + 1].decode("utf-8", "replace"); i += 2
        ents.append((st[0], om, nm, osha, nsha, old, new))
    full = g("diff", "-M", "--full-index", "-U3", mb, head, text=False).decode("utf-8", "replace")
    chunks = re.split(r"(?m)^diff --git ", full)[1:]
    out = []
    for (st, om, nm, osha, nsha, old, new), chunk in zip(ents, chunks):
        idx = chunk.find("\n@@ ")
        binary = ("\nBinary files " in chunk) or ("GIT binary patch" in chunk)
        patch = chunk[idx + 1:] if (idx >= 0 and not binary) else None
        if patch is not None and patch.endswith("\n"): patch = patch[:-1]
        if patch is not None:
            patch = patch.replace("\x00", "^@").replace("\x1b", "^[")
        if patch_overrides and new in patch_overrides:
            patch = patch_overrides[new]
        adds = dels = 0
        if patch is not None:
            inh = False
            for ln in patch.split("\n"):
                if ln.startswith("@@"): inh = True; continue
                if inh and ln.startswith("+"): adds += 1
                elif inh and ln.startswith("-"): dels += 1
        status = {"A": "added", "M": "modified", "D": "removed", "R": "renamed", "C": "copied", "T": "changed"}[st]
        e = {"sha": nsha, "filename": new, "status": status, "additions": adds, "deletions": dels, "changes": adds + dels}
        if old: e["previous_filename"] = old
        if patch is not None: e["patch"] = patch
        out.append(e)
    return out


def tree(sha):
    rawt = g("ls-tree", "-r", "-t", "-z", sha, text=False)
    ents = []
    for rec in rawt.split(b"\0"):
        if not rec: continue
        meta, path = rec.split(b"\t", 1)
        mode, typ, osha = meta.decode().split()
        ents.append({"path": path.decode("utf-8", "replace"), "mode": mode, "type": typ, "sha": osha})
    return ents


def test_merge(s, head):
    p = subprocess.run(["git", "-C", ORIGIN, "-c", f"merge.directoryRenames={s.get('directory_renames', 'false')}",
                        "merge-tree", "--write-tree", tip(), head], capture_output=True, text=True, env=GENV)
    return p.returncode == 0, (p.stdout.split("\n")[0].strip() if p.stdout else "")


def _stale_base(pr, t):
    return pr.get("stale_commits_base") or pr.get("opened_base") or t


def pr_obj(s, n):
    pr = s["prs"][str(n)]
    head = g("rev-parse", pr["head_ref"]); t = tip()
    obj = {"number": int(n), "title": pr["title"], "draft": bool(pr.get("draft")), "author_association": pr.get("assoc", "NONE"),
           "html_url": f"https://github.com/{s['slug']}/pull/{n}", "body": pr.get("body", ""),
           "user": {"login": pr["opener"], "type": pr.get("opener_type", "User")},
           "base": {"ref": pr.get("base_ref", "main"),
                    "sha": pr.get("base_sha") or (pr.get("merged_base") if pr.get("merged") else _stale_base(pr, t)),
                    "repo": {"full_name": s["slug"]}},
           "head": {"ref": "fix", "sha": head, "repo": {"full_name": pr.get("head_repo", f"{pr['opener']}/demo")}},
           "updated_at": pr.get("updated_at", "2026-12-12T00:00:00Z"),
           "created_at": pr.get("created_at", "2026-12-12T00:00:00Z")}
    if pr.get("merged"):
        obj.update(state="closed", merged=True, merged_at="2026-12-12T00:00:01Z", merge_commit_sha=pr.get("merge_commit_sha"),
                   mergeable=None, mergeable_state="unknown")
    else:
        list_base = _stale_base(pr, t)
        mb = g("merge-base", list_base, head, check=False) or g("merge-base", t, head, check=False)
        fl = files(mb, head, pr.get("patch_overrides")) if mb else []
        if pr.get("drop_compare_file"):
            fl = [f for f in fl if f["filename"] != pr["drop_compare_file"]]
        # Real GitHub returns mergeable=None on the first read right after main moves.
        if pr.get("opened_base") and t != pr.get("opened_base") and pr.get("mergeable_computed_for") != t:
            pr["mergeable_computed_for"] = t
            mg, mgs = None, "unknown"
        else:
            ok, _ = test_merge(s, head)
            mg, mgs = ok, ("clean" if ok else "dirty")
        n_commits = len(pr["override_commits"]) if pr.get("override_commits") is not None else len(g("rev-list", f"{list_base}..{head}", check=False).split())
        obj.update(state=pr.get("state", "open"), merged=False, mergeable=mg, mergeable_state=mgs,
                   merge_commit_sha=pr.get("test_merge_sha"), changed_files=len(fl), commits=n_commits)
    obj.update(pr.get("overrides") or {})
    return obj


def commits(s, n):
    pr = s["prs"][str(n)]; head = g("rev-parse", pr["head_ref"]); out = []
    if pr.get("override_commits") is not None:
        return list(pr["override_commits"])
    base = pr.get("merged_base") if pr.get("merged") else _stale_base(pr, tip())
    revs = g("rev-list", "--reverse", f"{base}..{head}", check=False).split()
    if pr.get("max_commits_return") is not None:
        revs = revs[:int(pr["max_commits_return"])]
    for sha in revs:
        an, ae = g("show", "-s", "--format=%an", sha), g("show", "-s", "--format=%ae", sha)
        lg = login_for(s, ae)
        out.append({"sha": sha, "author": ({"login": lg} if lg else None),
                    "parents": [{"sha": p} for p in g("show", "-s", "--format=%P", sha).split()],
                    "commit": {"author": {"name": an, "email": ae}, "message": g("show", "-s", "--format=%B", sha)}})
    return out


def runs_for(s, sha):
    custom = (s.get("runs") or {}).get(sha)
    if custom is not None: return custom
    if s.get("no_auto_runs"): return []
    return [{"id": int(sha[:7], 16), "path": ".github/workflows/checks.yml", "event": "pull_request", "head_sha": sha,
             "status": "completed", "conclusion": "success", "run_attempt": 1}]


def jobs_for(s, rid):
    matched = []
    for _, rs in (s.get("runs") or {}).items():
        for r in rs:
            if int(r.get("id") or 0) == rid:
                matched.append(r)
    if matched:
        best = max(matched, key=lambda r: int(r.get("run_attempt") or 1))
        if "jobs" in best:
            return best["jobs"]
    return [{"id": i + 1, "name": nme, "status": "completed", "conclusion": "success"} for i, nme in enumerate(REQUIRED)]


def do_merge(s, n, payload):
    pr = s["prs"][str(n)]
    if pr.get("merged"):
        return 200, {"sha": pr.get("merge_commit_sha"), "merged": True, "message": "Pull Request successfully merged"}
    if pr.get("state", "open") != "open":
        return 405, {"message": "Pull Request is not mergeable"}
    head = g("rev-parse", pr["head_ref"])
    if (payload or {}).get("sha") and payload["sha"] != head:
        return 409, {"message": "Head branch was modified. Review and try the merge again."}
    ok, tr = test_merge(s, head)
    if not ok:
        return 405, {"message": "Pull Request is not mergeable"}
    if s.get("tamper_tree"):
        tr = s["tamper_tree"]
    first = g("rev-list", "--reverse", f"{tip()}..{head}").split()
    an = g("show", "-s", "--format=%an", first[0]) if first else "x"
    ae = g("show", "-s", "--format=%ae", first[0]) if first else "x@x"
    msg = f"{payload.get('commit_title') or pr['title']}\n\n{payload.get('commit_message') or ''}"
    base = tip()
    mm = str((payload or {}).get("merge_method") or "squash").strip().lower()
    if mm == "merge":
        sha = g("commit-tree", tr, "-p", base, "-p", head, "-m", msg, env={"GIT_AUTHOR_NAME": an, "GIT_AUTHOR_EMAIL": ae,
                "GIT_COMMITTER_NAME": "GitHub", "GIT_COMMITTER_EMAIL": "noreply@github.com"})
    else:
        sha = g("commit-tree", tr, "-p", base, "-m", msg, env={"GIT_AUTHOR_NAME": an, "GIT_AUTHOR_EMAIL": ae,
                "GIT_COMMITTER_NAME": "GitHub", "GIT_COMMITTER_EMAIL": "noreply@github.com"})
    g("update-ref", "refs/heads/main", sha, base)
    pr.update(merged=True, state="closed", merge_commit_sha=sha, merged_base=base)
    s.setdefault("merges", []).append({"pr": int(n), "sha": sha, "payload": payload, "at": time.time()})
    return 200, {"sha": sha, "merged": True, "message": "Pull Request successfully merged"}


def route(s, method, ep, payload, accept):
    u = urllib.parse.urlsplit(ep); path = u.path.lstrip("/"); q = urllib.parse.parse_qs(u.query)
    slug = s["slug"]
    if path == "user": return 200, s.get("viewer") or {"login": "sam-owner", "type": "User", "name": "Owner"}
    pre = f"repos/{slug}/"
    if not path.startswith(pre): return 404, {"message": "Not Found"}
    rest = path[len(pre):]
    def page(items):
        pp, pg = int((q.get("per_page") or ["30"])[0]), int((q.get("page") or ["1"])[0])
        return items[(pg - 1) * pp: pg * pp]
    m = re.fullmatch(r"pulls/(\d+)", rest)
    if m and method == "GET":
        return (200, pr_obj(s, m.group(1))) if m.group(1) in s["prs"] else (404, {"message": "Not Found"})
    if m and method == "PATCH" and m.group(1) in s["prs"]:
        pr = s["prs"][m.group(1)]
        if isinstance(payload, dict) and isinstance(payload.get("title"), str):
            pr["title"] = payload["title"]
        if isinstance(payload, dict) and payload.get("state") in ("open", "closed"):
            pr["state"] = payload["state"]
            if payload["state"] == "open":
                pr["opened_base"] = tip(); pr.pop("stale_commits_base", None)
        return 200, pr_obj(s, m.group(1))
    if rest == "pulls" and method == "GET":
        out = []
        for n in s["prs"]:
            o = pr_obj(s, n)
            if o["state"] == "open":
                o.pop("mergeable", None); o.pop("mergeable_state", None); out.append(o)
        return 200, page(out)
    m = re.fullmatch(r"pulls/(\d+)/files", rest)
    if m:
        pr = s["prs"][m.group(1)]; head = g("rev-parse", pr["head_ref"])
        b_ref = pr.get("merged_base") if pr.get("merged") else _stale_base(pr, tip())
        mb = g("merge-base", b_ref, head, check=False) or g("merge-base", tip(), head, check=False)
        fl = files(mb, head, pr.get("patch_overrides")) if mb else []
        if pr.get("drop_compare_file"):
            fl = [f for f in fl if f["filename"] != pr["drop_compare_file"]]
        return 200, page(fl)
    m = re.fullmatch(r"pulls/(\d+)/commits", rest)
    if m: return 200, page(commits(s, m.group(1)))
    m = re.fullmatch(r"compare/([0-9a-f]{40}|[A-Za-z0-9._/-]+)\.\.\.([0-9a-f]{40})", rest)
    if m:
        raw_a, b = m.groups()
        a = raw_a if re.fullmatch(r"[0-9a-f]{40}", raw_a) else g("rev-parse", f"refs/heads/{raw_a}")
        # Pick one merge base naturally (or explicit override for criss-cross tests).
        mb = s.get("force_compare_mb") or g("merge-base", a, b, check=False)
        if not mb:
            return 200, {"merge_base_commit": {"sha": a}, "files": files(a, b)[:300], "total_commits": 1}
        if accept and "diff" in accept:
            return 200, g("diff", "-M", "--full-index", "-U3", mb, b, text=False).decode("utf-8", "replace")
        patch_ov, drop_f = None, None
        for pr in s["prs"].values():
            if g("rev-parse", pr["head_ref"]) == b:
                patch_ov = pr.get("patch_overrides")
                drop_f = pr.get("drop_compare_file")
                break
        fl = files(mb, b, patch_ov)
        if drop_f:
            fl = [f for f in fl if f["filename"] != drop_f]
        return 200, {"merge_base_commit": {"sha": mb}, "files": fl[:300], "total_commits": len(g("rev-list", f"{a}..{b}", check=False).split())}
    m = re.fullmatch(r"git/trees/([0-9a-f]{40})", rest)
    if m: return 200, {"sha": m.group(1), "tree": tree(m.group(1)), "truncated": bool(s.get("truncate_trees"))}
    m = re.fullmatch(r"git/blobs/([0-9a-f]{40})", rest)
    if m:
        raw_b = g("cat-file", "blob", m.group(1), text=False)
        return 200, {"sha": m.group(1), "encoding": "base64", "content": base64.b64encode(raw_b).decode("ascii")}
    if rest == "actions/runs":
        sha = (q.get("head_sha") or [""])[0]
        return 200, {"total_count": len(runs_for(s, sha)), "workflow_runs": page(runs_for(s, sha))}
    m = re.fullmatch(r"actions/runs/(\d+)/jobs", rest)
    if m: return 200, {"jobs": page(jobs_for(s, int(m.group(1))))}
    m = re.fullmatch(r"pulls/(\d+)/merge", rest)
    if m and method == "PUT": return do_merge(s, m.group(1), payload or {})
    m = re.fullmatch(r"commits/([0-9a-f]{40})", rest)
    if m:
        lg = s.get("squash_author_login")
        if not lg:
            for _, pr in s["prs"].items():
                if pr.get("merge_commit_sha") == m.group(1): lg = pr["opener"]
        return 200, {"sha": m.group(1), "author": {"login": lg or "someone"}}
    m = re.fullmatch(r"issues/(\d+)/comments", rest)
    if m and method == "GET":
        pr_n = int(m.group(1))
        since = (q.get("since") or [""])[0]
        rows = []
        for c in (s.get("comments") or []):
            if c["pr"] != pr_n: continue
            cts = str(c.get("created_at") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(float(c.get("at") or 0))))
            if since and cts < since: continue
            rows.append({"id": c["id"], "body": c["body"], "created_at": cts, "updated_at": cts})
        return 200, page(rows)
    if m and method == "POST":
        cid = 1000 + len(s.get("comments") or []) + 1
        now_t = time.time()
        cts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_t))
        s.setdefault("comments", []).append({"id": cid, "pr": int(m.group(1)), "body": (payload or {}).get("body"), "at": now_t, "created_at": cts})
        return 201, {"id": cid, "created_at": cts}
    if rest == "contents/CLA.md":
        txt = g("show", "refs/heads/main:CLA.md", check=False)
        return 200, {"content": base64.b64encode(txt.encode()).decode(), "encoding": "base64"}
    if rest == "issues": return 200, []
    return 404, {"message": "Not Found"}


def main():
    a = sys.argv[1:]
    if not a or a[0] != "api":
        sys.stderr.write("gh stub: only `gh api` is modelled\n"); sys.exit(97)
    method, ep, accept, has_input, i = "GET", None, None, False, 1
    while i < len(a):
        x = a[i]
        if x in ("--include", "-i"): pass
        elif x in ("-X", "--method"): method = a[i + 1]; i += 1
        elif x == "-H":
            if a[i + 1].lower().startswith("accept:"): accept = a[i + 1].split(":", 1)[1].strip()
            i += 1
        elif x == "--input": has_input = True; i += 1
        else: ep = x
        i += 1
    payload = json.loads(sys.stdin.read() or "null") if has_input else None
    log(f"{method} {ep}")
    fault = None
    with St() as s:
        for f in s.get("faults") or []:
            if f.get("times", 1) > 0 and f["method"] == method and re.search(f["match"], ep):
                f["times"] = f.get("times", 1) - 1; fault = dict(f); break
    do = (fault or {}).get("do", "")
    if fault: log(f"  FAULT {do} {fault.get('arg', '')}")
    if fault and fault.get("pre_hook"):
        subprocess.run(fault["pre_hook"], shell=True, env=os.environ, capture_output=True)
    if do == "kill_parent_before":
        os.kill(os.getppid(), signal.SIGKILL); time.sleep(0.2); sys.exit(1)
    if do == "hang_before":
        time.sleep(float(fault.get("arg", 90)))
    if do == "status":
        st, body = int(fault["arg"]), fault.get("body", {"message": "Server Error"})
    elif do == "transport":
        sys.stderr.write("error connecting to api.github.com\n"); sys.exit(1)
    else:
        with St() as s:
            try: st, body = route(s, method, ep, payload, accept)
            except Exception as exc:  # noqa: BLE001
                st, body = 500, {"message": f"stub error: {exc}"}
        if do == "then_status":
            st, body = int(fault["arg"]), fault.get("body", {"message": "Server Error"})
        if do == "then_body":
            body = {**body, **fault["body"]} if isinstance(body, dict) else body
    if fault and fault.get("post_hook"):
        subprocess.run(fault["post_hook"], shell=True, env=os.environ, capture_output=True)
    if do == "kill_parent_after":
        os.kill(os.getppid(), signal.SIGKILL); time.sleep(0.2); sys.exit(1)
    if do == "hang_after":
        time.sleep(float(fault.get("arg", 90)))
    hdr = f"HTTP/2.0 {st} {'OK' if st < 400 else 'ERR'}\r\nContent-Type: application/json; charset=utf-8\r\n"
    if fault and fault.get("headers"): hdr += fault["headers"]
    sys.stdout.write(hdr + "\r\n")
    sys.stdout.write(body if isinstance(body, str) else json.dumps(body))
    sys.stdout.flush()
    if st >= 400:
        sys.stderr.write(f"gh: {body.get('message') if isinstance(body, dict) else 'error'} (HTTP {st})\n"); sys.exit(1)


main()
'''

_KILLAT_SRC = r'''#!/usr/bin/env python3
"""SIGKILL this process the first time execution reaches <suffix>:<line>."""
import os, runpy, signal, sys
suffix, line, script = sys.argv[1], int(sys.argv[2]), sys.argv[3]
sys.argv = sys.argv[3:]
def tracer(frame, event, arg):
    if not frame.f_code.co_filename.endswith(suffix): return None
    def local(frame, event, arg):
        if event == "line" and frame.f_lineno == line:
            os.kill(os.getpid(), signal.SIGKILL)
        return local
    return local
sys.settrace(tracer)
sys.path.insert(0, os.path.dirname(os.path.abspath(script)))
runpy.run_path(script, run_name="__main__")
'''

_SYSTEMD_RUN_STUB_SRC = r'''#!/usr/bin/python3 -I
"""Stub `systemd-run` recording unit launches without touching host systemd."""
import json, os, sys, time
d = os.environ.get("FAKE_SYSTEMD_DIR") or ""
if d:
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "calls.log"), "a") as fp:
        fp.write(json.dumps({"at": time.time(), "argv": sys.argv[1:]}) + "\n")
sys.exit(0)
'''

_SESSION_DIR: Path | None = None
_BIND_NS_OK: bool | None = None


def _sh(argv: list[str], *, env: dict[str, str] | None = None, check: bool = True,
        inp: str | None = None, cwd: str | None = None, timeout: int = 120) -> subprocess.CompletedProcess:
    p = subprocess.run(argv, capture_output=True, text=True, env=env, input=inp, cwd=cwd, timeout=timeout)
    if check and p.returncode != 0:
        raise RuntimeError(f"{argv}: rc={p.returncode}\n{p.stdout}\n{p.stderr}")
    return p


def _can_bind_etc_loam() -> bool:
    """True iff `/etc/loam/loam.toml` exists AND unprivileged user+mount ns bind-mount works."""
    global _BIND_NS_OK
    if _BIND_NS_OK is not None:
        return _BIND_NS_OK
    etc_cfg = Path("/etc/loam/loam.toml")
    if not etc_cfg.is_file() or not shutil.which("unshare"):
        _BIND_NS_OK = False
        return False
    uid, gid = os.getuid(), os.getgid()
    tmp = tempfile.NamedTemporaryFile("w", prefix="loam-ns-probe-", suffix=".toml", delete=False)
    try:
        tmp.write("[feedback]\naccept_enabled = true\n")
        tmp.close()
        p = subprocess.run(
            ["unshare", "-Urmn", "sh", "-c",
             f'mount --bind "$0" /etc/loam/loam.toml && '
             f'exec unshare -U --map-user={uid} --map-group={gid} -- cat /etc/loam/loam.toml',
             tmp.name],
            capture_output=True, text=True, timeout=10,
        )
        _BIND_NS_OK = (p.returncode == 0 and "accept_enabled = true" in (p.stdout or ""))
    except Exception:  # noqa: BLE001
        _BIND_NS_OK = False
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass
    return _BIND_NS_OK


def _session_assets() -> tuple[Path, Path, Path]:
    """Create once-per-process template bare repo, stubbin/, and killat.py (<2 MB)."""
    global _SESSION_DIR
    if _SESSION_DIR is not None and (_SESSION_DIR / "tmpl" / "origin.git").is_dir():
        return _SESSION_DIR / "tmpl" / "origin.git", _SESSION_DIR / "stubbin", _SESSION_DIR / "killat.py"
    base = Path(tempfile.mkdtemp(prefix="loam-accept-lab-"))
    stubbin = base / "stubbin"
    stubbin.mkdir(parents=True)
    for name, src in (("gh", _GH_STUB_SRC), ("systemd-run", _SYSTEMD_RUN_STUB_SRC)):
        p = stubbin / name
        p.write_text(src, encoding="utf-8")
        p.chmod(0o755)
    killat = base / "killat.py"
    killat.write_text(_KILLAT_SRC, encoding="utf-8")
    killat.chmod(0o755)

    origin = base / "tmpl" / "origin.git"
    work = base / "tmpl" / "seed"
    origin.parent.mkdir(parents=True)
    genv = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(base),
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "LC_ALL": "C",
            "GIT_AUTHOR_DATE": "2026-12-12T12:00:00Z", "GIT_COMMITTER_DATE": "2026-12-12T12:00:00Z"}
    _sh(["git", "init", "-q", "--bare", "-b", "main", str(origin)], env=genv)
    _sh(["git", "init", "-q", "-b", "main", str(work)], env=genv)
    _sh(["git", "-C", str(work), "config", "user.name", "Sam Maintainer"], env=genv)
    _sh(["git", "-C", str(work), "config", "user.email", "100+sam-owner@users.noreply.github.com"], env=genv)

    # Copy current runtime lib/ and bin/loam-accept-pr + CLA.md into the template repo.
    shutil.copytree(REPO_ROOT / "lib", work / "lib",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (work / "bin").mkdir()
    shutil.copy2(REPO_ROOT / "bin" / "loam-accept-pr", work / "bin" / "loam-accept-pr")
    (work / "bin" / "loam-accept-pr").chmod(0o755)
    cla = REPO_ROOT / "CLA.md"
    (work / "CLA.md").write_text(
        cla.read_text(encoding="utf-8") if cla.is_file()
        else "# Loam Individual Contributor License Agreement (CLA-1.0)\nOwner: @sam-owner\n",
        encoding="utf-8",
    )
    (work / "README.md").write_text("# Demo Loam\nhello world\n", encoding="utf-8")
    (work / "docs").mkdir()
    (work / "docs" / "guide.txt").write_text(BASE40, encoding="utf-8")
    (work / "pkg").mkdir()
    (work / "pkg" / "a.py").write_text("X = 1\n", encoding="utf-8")
    (work / "olddir").mkdir()
    (work / "olddir" / "one.txt").write_text("one\n", encoding="utf-8")
    _sh(["git", "-C", str(work), "add", "-A"], env=genv)
    _sh(["git", "-C", str(work), "commit", "-q", "-m", "Initial seed"], env=genv)
    _sh(["git", "-C", str(work), "remote", "add", "origin", str(origin)], env=genv)
    _sh(["git", "-C", str(work), "push", "-q", "origin", "main"], env=genv)
    shutil.rmtree(work)
    _SESSION_DIR = base
    return origin, stubbin, killat


def cleanup_session() -> None:
    global _SESSION_DIR
    if _SESSION_DIR is not None:
        shutil.rmtree(_SESSION_DIR, ignore_errors=True)
        _SESSION_DIR = None


class AcceptLab:
    """Isolated scratch Loam install backed by real git objects and stub `gh`."""

    def __init__(self, name: str, *, accept_on: bool = True, local_ignored: bool = True, slug: str = SLUG):
        origin_tmpl, self.stubbin, self.killat = _session_assets()
        self.name, self.slug = name, slug
        self.dir = Path(tempfile.mkdtemp(prefix=f"loam-lab-{name}-"))
        (self.dir / "gh").mkdir(parents=True)
        self.origin = self.dir / "gh" / "origin.git"
        self.canon = self.dir / "agents"
        self.fork = self.dir / "fork"
        self.maint = self.dir / "maint"
        self.author = AUTHOR

        _sh(["git", "clone", "-q", "--bare", str(origin_tmpl), str(self.origin)], env=self.genv())
        _sh(["git", "clone", "-q", str(self.origin), str(self.canon)], env=self.genv())
        self.g(self.canon, "config", "user.name", "Sam Maintainer")
        self.g(self.canon, "config", "user.email", "100+sam-owner@users.noreply.github.com")
        (self.canon / ".git" / "info" / "exclude").write_text(EXCLUDE_TXT, encoding="utf-8")
        if local_ignored:
            for rel, txt in (
                ("engineer/CLAUDE.md", "LOCAL HARNESS\n"),
                ("engineer/role.md", "LOCAL\n"),
                ("projects/registry.json", "{}\n"),
                ("deploy/loam-ui-next/compose.yml", "LOCAL LIVE CONFIG\n"),
                ("reviewer/CLAUDE.md", "LOCAL\n"),
                ("app/CLAUDE.md", "LOCAL\n"),
            ):
                p = self.canon / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(txt, encoding="utf-8")
        for d in ("home/ai-labs/iris", "state/loam/attention", "state/waiters",
                  "state/locks", "state/plugin-data", "state/plugin-private", "xdg", "ghcfg"):
            (self.dir / d).mkdir(parents=True, exist_ok=True)
        (self.dir / "home/ai-labs/iris/agent.json").write_text(json.dumps({
            "name": "iris",
            "workspace": str(self.dir / "home/ai-labs/iris"),
            "vault": str(self.dir / "home/vault"),
        }), encoding="utf-8")
        self.cfg = self.dir / "loam.toml"
        self.write_cfg(accept_on)
        self.state_path = self.dir / "gh" / "state.json"
        self.state_path.write_text(json.dumps({
            "slug": slug, "prs": {}, "faults": [], "directory_renames": "false",
            "viewer": {"login": "sam-owner", "type": "User", "name": "Owner"},
        }), encoding="utf-8")
        self.base = self.g(self.origin, "rev-parse", "main")

    def close(self) -> None:
        # Ensure read-only attention dirs created by S7 tests are cleaned cleanly.
        att = self.dir / "state/loam/attention"
        if att.exists():
            try:
                os.chmod(att, 0o700)
            except OSError:
                pass
        shutil.rmtree(self.dir, ignore_errors=True)

    def __enter__(self) -> "AcceptLab":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def write_cfg(self, accept_on: bool, extra: str = "") -> None:
        self.cfg.write_text(
            f'user = "{getpass.getuser()}"\n[paths]\nhome = "{self.dir}/home"\n'
            f'root = "{self.canon}"\nstate = "{self.dir}/state/loam"\n'
            f'[feedback]\naccept_enabled = {"true" if accept_on else "false"}\n{extra}',
            encoding="utf-8",
        )

    def genv(self) -> dict[str, str]:
        return {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": str(self.dir / "home"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "LC_ALL": "C",
            "GIT_AUTHOR_DATE": "2026-12-12T12:00:00Z",
            "GIT_COMMITTER_DATE": "2026-12-12T12:00:00Z",
        }

    def env(self, **more: Any) -> dict[str, str]:
        d = self.dir
        e = {
            "HOME": str(d / "home"),
            "XDG_CONFIG_HOME": str(d / "xdg/config"),
            "XDG_DATA_HOME": str(d / "xdg/data"),
            "XDG_STATE_HOME": str(d / "xdg/state"),
            "XDG_CACHE_HOME": str(d / "xdg/cache"),
            "GH_TOKEN": "invalid",
            "GITHUB_TOKEN": "invalid",
            "GH_CONFIG_DIR": str(d / "ghcfg"),
            "PATH": f"{self.stubbin}:/usr/local/bin:/usr/bin:/bin",
            "LOAM_CONFIG": str(self.cfg),
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent/bus",
            "XDG_RUNTIME_DIR": "/nonexistent",
            "LOAM_HOST_SETTINGS": str(d / "state/settings.json"),
            "LOAM_AI_LABS": str(d / "home/ai-labs"),
            "LOAM_RESULTS_KICK": "0",
            "LOAM_USAGE_READS": "off",
            "LOAM_AGENTS_ROOT": str(self.canon),
            "LOAM_PLUGIN_DATA": str(d / "state/plugin-data"),
            "LOAM_PLUGIN_PRIVATE": str(d / "state/plugin-private"),
            "CONTRIBUTIONS_REPO": self.slug,
            "CONTRIBUTIONS_OWNER_LOGIN": "sam-owner",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "PYTHONDONTWRITEBYTECODE": "1",
            "GHSIM_DIR": str(d / "gh"),
            "FAKE_SYSTEMD_DIR": str(d / "state/fake-systemd"),
            "LANG": "C.UTF-8",
        }
        e.update({k: str(v) for k, v in more.items()})
        return e

    @property
    def using_bind_ns(self) -> bool:
        return _can_bind_etc_loam()

    def run_ns(self, argv: list[str], *, env: dict[str, str] | None = None,
               check: bool = False, inp: str | None = None, timeout: int = 120,
               patch_config_fallback: bool = True) -> subprocess.CompletedProcess:
        """Run argv with `/etc/loam/loam.toml` bound to `self.cfg` (or CI fallback)."""
        run_env = env if env is not None else self.env()
        if _can_bind_etc_loam():
            uid, gid = os.getuid(), os.getgid()
            wrap = [
                "unshare", "-Urmn", "sh", "-c",
                f'mount --bind "$0" /etc/loam/loam.toml && '
                f'exec unshare -U --map-user={uid} --map-group={gid} -- "$@"',
                str(self.cfg), *argv,
            ]
            return _sh(wrap, env=run_env, check=check, inp=inp, timeout=timeout)
        # CI fallback ONLY when /etc/loam/loam.toml does not exist on the host.
        if patch_config_fallback and len(argv) >= 2 and Path(argv[0]).name.startswith("python"):
            target = argv[1]
            if target != "-c":
                code = (
                    "import pathlib, runpy, sys\n"
                    f"sys.path.insert(0, {str(self.canon / 'lib')!r})\n"
                    "import loam_pr_accept as _pa\n"
                    f"_pa.DEFAULT_CONFIG_PATH = pathlib.Path({str(self.cfg)!r})\n"
                    f"sys.argv = {argv[1:]!r}\n"
                    f"runpy.run_path({target!r}, run_name='__main__')\n"
                )
                argv = [argv[0], "-c", code]
        return _sh(argv, env=run_env, check=check, inp=inp, timeout=timeout)

    def g(self, repo: Path, *a: str, check: bool = True, env: dict[str, str] | None = None) -> str:
        return _sh(["git", "-C", str(repo), "-c", "core.quotePath=false", *a],
                   env={**self.genv(), **(env or {})}, check=check).stdout.strip()

    def tip(self) -> str:
        return self.g(self.origin, "rev-parse", "refs/heads/main")

    def local_main(self) -> str:
        return self.g(self.canon, "rev-parse", "refs/heads/main")

    def _apply(self, repo: Path, files: dict[str, Any], rm=(), mv=(), modes=None, force: bool = True) -> None:
        for a, b in mv:
            (repo / b).parent.mkdir(parents=True, exist_ok=True)
            self.g(repo, "mv", a, b)
        for rel in rm:
            self.g(repo, "rm", "-q", "-r", rel)
        for rel, data in files.items():
            p = repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(data, tuple) and data[0] == "symlink":
                if p.exists() or p.is_symlink():
                    p.unlink()
                os.symlink(data[1], p)
            elif isinstance(data, bytes):
                p.write_bytes(data)
            else:
                p.write_text(data, encoding="utf-8")
            _sh(["git", "-C", str(repo), "add", *(["-f"] if force else []), "--", rel], env=self.genv())
        for rel, mode in (modes or {}).items():
            self.g(repo, "update-index", f"--chmod={mode}", "--", rel)

    def main_commit(self, files: dict[str, Any] | None = None, *, rm=(), mv=(), msg: str = "main change",
                    sync_canon: bool = True, modes=None) -> str:
        if not self.maint.exists():
            _sh(["git", "clone", "-q", str(self.origin), str(self.maint)], env=self.genv())
            self.g(self.maint, "config", "user.name", "Sam Maintainer")
            self.g(self.maint, "config", "user.email", "100+sam-owner@users.noreply.github.com")
        self.g(self.maint, "fetch", "-q", "origin")
        self.g(self.maint, "reset", "-q", "--hard", "origin/main")
        self._apply(self.maint, files or {}, rm, mv, modes)
        self.g(self.maint, "commit", "-q", "--allow-empty", "-m", msg)
        self.g(self.maint, "push", "-q", "origin", "main")
        if sync_canon:
            self.g(self.canon, "fetch", "-q", "origin")
            self.g(self.canon, "merge", "-q", "--ff-only", "origin/main")
        return self.tip()

    def fork_from(self, base: str | None = None, *, author=AUTHOR) -> None:
        shutil.rmtree(self.fork, ignore_errors=True)
        _sh(["git", "clone", "-q", str(self.origin), str(self.fork)], env=self.genv())
        self.g(self.fork, "config", "user.name", author[0])
        self.g(self.fork, "config", "user.email", author[1])
        self.g(self.fork, "checkout", "-q", "-b", "fix", base or self.tip())
        self.author = author

    def fork_commit(self, files: dict[str, Any] | None = None, *, n: int = 7, rm=(), mv=(),
                    msg: str = "Fix greeting", trailers: bool = True, modes=None,
                    merge_main: bool = False, push: bool = True) -> str:
        if merge_main:
            self.g(self.fork, "fetch", "-q", "origin")
            self.g(self.fork, "merge", "-q", "--no-ff", "--no-edit", "origin/main")
        else:
            self._apply(self.fork, files or {}, rm, mv, modes)
            body = msg
            if trailers:
                body += (
                    f"\n\nSigned-off-by: {self.author[0]} <{self.author[1]}>\n"
                    f"Contributor-agreement: CLA-1.0 {self.author[0]} <{self.author[1]}>\n"
                )
            self.g(self.fork, "commit", "-q", "--allow-empty", "-m", body)
        head = self.g(self.fork, "rev-parse", "HEAD")
        if push:
            self.g(self.fork, "push", "-q", "-f", str(self.origin), f"{head}:refs/pull/{n}/head")
        return head

    def state(self) -> dict[str, Any]:
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def set_state(self, fn) -> None:
        s = self.state()
        fn(s)
        self.state_path.write_text(json.dumps(s, indent=1), encoding="utf-8")

    def open_pr(self, n: int = 7, title: str = "Fix greeting", opener: str = "ada-sample", **kw: Any) -> None:
        base_tip = self.tip()
        self.set_state(lambda s: s["prs"].__setitem__(str(n), {
            "title": title, "opener": opener, "state": "open",
            "head_ref": f"refs/pull/{n}/head", "opened_base": base_tip, **kw,
        }))

    def reopen_pr(self, n: int = 7) -> None:
        """Model closing & reopening a PR on GitHub (refreshes stale commit/file lists)."""
        cur_tip = self.tip()
        self.set_state(lambda s: s["prs"][str(n)].update({"state": "open", "opened_base": cur_tip}))

    def fault(self, method: str, match: str, do: str, **kw: Any) -> None:
        self.set_state(lambda s: s["faults"].append({"method": method, "match": match, "do": do, **kw}))

    def head(self, n: int = 7) -> str:
        return self.g(self.origin, "rev-parse", f"refs/pull/{n}/head")

    def calls(self) -> list[str]:
        p = self.dir / "gh" / "calls.log"
        return p.read_text(encoding="utf-8").splitlines() if p.exists() else []

    def cli(self, *args: str, env: dict[str, str] | None = None, timeout: int = 120,
            killat: tuple[str, int] | None = None) -> tuple[int, dict[str, Any] | None, str, str]:
        script = str(self.canon / "bin" / "loam-accept-pr")
        if killat is not None:
            argv = [sys.executable, str(self.killat), killat[0], str(killat[1]), script, *args]
        else:
            argv = [sys.executable, script, *args]
        p = self.run_ns(argv, env=env, timeout=timeout)
        try:
            parsed = json.loads(p.stdout)
        except ValueError:
            parsed = None
        return p.returncode, parsed, p.stdout, p.stderr

    def py(self, code: str, *, env: dict[str, str] | None = None, timeout: int = 120,
           patch_config_fallback: bool = True) -> subprocess.CompletedProcess:
        pre = f"import pathlib, sys; sys.path.insert(0, {str(self.canon / 'lib')!r})\n"
        if patch_config_fallback and not _can_bind_etc_loam():
            pre += f"import loam_pr_accept as _pa; _pa.DEFAULT_CONFIG_PATH = pathlib.Path({str(self.cfg)!r})\n"
        return self.run_ns([sys.executable, "-c", pre + textwrap.dedent(code)], env=env, timeout=timeout,
                           patch_config_fallback=False)

    def lock_path(self) -> Path:
        return self.dir / "state/loam/locks/live-Loam.lock"

    def write_hook(self, name: str, code: str) -> str:
        """Write a small Python hook script into the lab dir (avoids nested shell quoting)."""
        hp = self.dir / f"hook_{name}.py"
        hp.write_text(textwrap.dedent(code), encoding="utf-8")
        return f"{sys.executable} {hp}"

    def engine_digest(self, n: int = 7) -> dict[str, Any]:
        """Compute diff_sha256 fast via the gh stub without an extra unshare roundtrip."""
        head, tip = self.head(n), self.tip()
        e = self.env()
        def _gh(ep: str) -> dict[str, Any]:
            p = _sh([str(self.stubbin / "gh"), "api", "--include", ep], env=e)
            body = p.stdout.split("\n\n", 1)[-1] if "\n\n" in p.stdout else p.stdout
            return json.loads(body)
        cmp_d = _gh(f"repos/{self.slug}/compare/{tip}...{head}")
        mb = cmp_d["merge_base_commit"]["sha"]
        def _tmap(sha: str) -> dict[str, dict[str, str]]:
            raw = _gh(f"repos/{self.slug}/git/trees/{sha}?recursive=1")
            return {
                str(x["path"]): {"mode": str(x.get("mode") or ""), "type": str(x.get("type") or ""), "sha": str(x.get("sha") or "")}
                for x in (raw.get("tree") or []) if isinstance(x, dict) and x.get("path") and x.get("type") != "tree"
            }
        import loam_pr_accept as pa  # noqa: PLC0415
        ok, code, msg, man = pa.check_pr_files_and_modes(cmp_d["files"], _tmap(head), _tmap(mb))
        return {"ok": ok, "code": code, "msg": msg, "digest": man.get("diff_sha256", "")}

    def accept(self, n: int = 7, *, head: str | None = None, digest: str | None = None,
               title: str | None = None, extra: tuple[str, ...] = (), env: dict[str, str] | None = None,
               timeout: int = 120, killat: tuple[str, int] | None = None) -> tuple[int, dict[str, Any] | None, str, str]:
        st = self.state()["prs"][str(n)]
        if digest is None:
            digest = self.engine_digest(n).get("digest") or ""
        args = [
            "--pr", str(n),
            f"--head-sha={head or self.head(n)}",
            f"--diff-sha256={digest}",
            "--base=main",
            f"--repo={self.slug}",
            "--notify-agent=iris",
            f"--expected-title={title if title is not None else st['title']}",
            f"--result-file={self.result_path(n)}",
            *extra,
        ]
        return self.cli(*args, env=env, timeout=timeout, killat=killat)

    def result_path(self, n: int = 7) -> Path:
        return self.dir / "state/plugin-private/accept_results" / f"pr_{n}.json"

    def result_json(self, n: int = 7) -> dict[str, Any] | None:
        rf = self.result_path(n)
        return json.loads(rf.read_text(encoding="utf-8")) if rf.is_file() else None

    def hold_path(self) -> Path:
        return self.canon / ".git" / "loam-sync-hold.json"

    def hold(self) -> dict[str, Any] | None:
        return json.loads(self.hold_path().read_text(encoding="utf-8")) if self.hold_path().is_file() else None

    def landing_gate(self) -> dict[str, Any]:
        p = self.py("""
            import json, loam_engineer as eng, loam_worktree as wt
            proj = eng.resolve_project("Loam")
            repo = wt.canonical(proj)
            r = {}
            ok = wt.canonical_ready(repo, r)
            print(json.dumps({
                "ready": ok, "result": r,
                "project_root": str(proj.root), "canonical": str(repo),
                "hold_path": str(wt.sync_hold_path(repo)),
            }))
        """)
        if p.returncode != 0:
            raise RuntimeError(p.stderr[-2000:])
        return json.loads(p.stdout.strip().splitlines()[-1])

    def sweep(self, *, kicks_on: bool = False) -> dict[str, Any]:
        p = self.py(
            "import json, loam_results; print(json.dumps(loam_results.kick_all()))",
            env=self.env(LOAM_RESULTS_KICK="1" if kicks_on else "0"),
        )
        if p.returncode != 0:
            raise RuntimeError(p.stderr[-2000:])
        return json.loads(p.stdout.strip().splitlines()[-1])

    def facts(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for p in sorted((self.dir / "state/loam/attention").glob("*.json")):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
            except ValueError:
                continue
            if isinstance(d, dict) and "fact" in d:
                out.append(d)
        return out
