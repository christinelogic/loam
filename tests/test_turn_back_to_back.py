#!/usr/bin/env python3
"""Regression tests for back-to-back queued turns across all four providers,
transient in-flight retry, silent NO_REPLY turns, and non-owner failure copy.

Run: python3 tests/test_turn_back_to_back.py
"""

from __future__ import annotations

import asyncio
import http.server
import importlib.machinery
import importlib.util
import json
import os
import queue as std_queue
import shutil
import stat
import sys
import tempfile
import threading
import time
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-b2b-"))
os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(TMP / "ai-labs")
os.environ["LOAM_THREADS_STATE"] = str(TMP / "state")
os.environ["LOAM_AGY_CLI_HOME"] = str(TMP / "agy-cli")

for who in ("ada",):
    ws = TMP / "ai-labs" / who
    (ws / ".agents").mkdir(parents=True)
    (ws / ".agents" / "mcp_config.json").write_text('{"mcpServers":{}}\n', encoding="utf-8")
    (ws / ".codex").mkdir(parents=True)
    (ws / ".codex" / "config.toml").write_text("", encoding="utf-8")
    (ws / ".opencode").mkdir(parents=True)
    (ws / ".opencode" / "opencode.json").write_text('{"$schema":"https://opencode.ai/config.json"}\n', encoding="utf-8")
    (ws / "CLAUDE.md").write_text("You are Ada.\n", encoding="utf-8")
    (ws / "agent.json").write_text(json.dumps({"name": "Ada"}), encoding="utf-8")
(TMP / "agy-cli" / "conversations").mkdir(parents=True)
(TMP / "agy-cli" / "conversations" / "conv-b2b.db").write_bytes(b"")
(TMP / "vault" / "15_CONVERSATIONS").mkdir(parents=True)
(TMP / "vault" / "00_INBOX" / "from-agents").mkdir(parents=True)

sys.path.insert(0, str(AGENTS / "lib"))
import loam_antigravity as agy  # noqa: E402
import loam_broker as cfg  # noqa: E402
import loam_codex as codex  # noqa: E402
import loam_opencode as opencode  # noqa: E402
import loam_provider_session as ps  # noqa: E402
import loam_skills  # noqa: E402
import loam_threads as threads  # noqa: E402
import loam_waiters  # noqa: E402

cfg.SESSION_DIR = TMP / "sessions"
cfg.SESSION_DIR.mkdir(parents=True, exist_ok=True)
cfg.VAULT = TMP / "vault"
cfg.ATTACHMENT_ROOT = cfg.VAULT / "98_ATTACHMENTS"
cfg.AI_LABS = TMP / "ai-labs"
cfg.memory = lambda: {"available": None, "cgroup_room": None,
                      "reserve": cfg.MEMORY_RESERVE_MB}
cfg.roster = threads.roster
cfg.roster_cards = lambda: [{"id": p} for p in threads.roster()]
loam_skills.quiet_refresh = lambda *_a, **_kw: None

loader = importlib.machinery.SourceFileLoader(
    "session_broker_b2b", str(AGENTS / "bin" / "session-broker"))
spec = importlib.util.spec_from_loader(loader.name, loader)
broker_mod = importlib.util.module_from_spec(spec)
loader.exec_module(broker_mod)
engine_mod = broker_mod.loam_thread_engine
engine_mod._stored_provider_usage = lambda _engine: None

results: list[bool] = []


def check(label: str, got, want) -> None:
    ok = got == want
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label:72} got={got!r}")
    if not ok:
        print(f"      wanted {want!r}")


def write_executable(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


class RealSessionBroker:
    """Minimal in-process host using real Session / CodexSession / AntigravitySession / OpenCodeSession."""

    def __init__(self) -> None:
        self.sessions: dict[str, ps.Session] = {}
        self.stopping = False

    def load(self, sid: str) -> ps.Session:
        return self.sessions[sid]

    async def start_session(self, agent: str, sid: str | None = None,
                            resume: bool = False, provider: str | None = None,
                            model: str | None = None, effort: str | None = None) -> ps.Session:
        if sid and sid in self.sessions:
            existing = self.sessions[sid]
            if existing.is_live():
                return existing
            if existing.stdout_task is not None and not existing.stdout_task.done():
                try:
                    await asyncio.wait_for(existing.stdout_task, timeout=2.0)
                except (TimeoutError, asyncio.CancelledError):
                    pass
        cls = ps.session_class(provider)
        sess = cls(agent, session_id=sid, model=model, effort=effort)
        await sess.start(resume=resume)
        self.sessions[sess.id] = sess
        return sess

    async def stop_all(self) -> None:
        for sess in list(self.sessions.values()):
            if sess.state == "running":
                await sess.stop()


async def wait_idle(eng, tid: str, persona: str, timeout: float = 15.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        q = eng.queues.get((tid, persona))
        w = eng.workers.get((tid, persona))
        if ((tid, persona) not in eng.turns
                and (q is None or q.empty())
                and (w is None or w.done())):
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"timed out waiting for {(tid, persona)}")


# -- Fake provider executables ------------------------------------------------

AGY_LOG = TMP / "agy-calls.jsonl"
FAKE_AGY = write_executable(
    TMP / "fake-agy",
    f"""#!{sys.executable}
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
conv = None
for i, a in enumerate(args):
    if a == "--conversation" and i + 1 < len(args):
        conv = args[i + 1]

log = Path({str(AGY_LOG)!r})
def record(entry):
    calls = []
    if log.exists():
        calls = [json.loads(ln) for ln in log.read_text().splitlines() if ln.strip()]
    calls.append(entry)
    log.write_text("\\n".join(json.dumps(c) for c in calls) + "\\n")

def emit(obj):
    print(json.dumps(obj), flush=True)

active_conv = conv or "conv-b2b"
emit({{"event": "init", "init": {{
    "conversation_id": active_conv,
    "model": "gemini-4-neon-high",
    "permission_mode": "always-proceed",
    "tools": [],
}}}})

step = 0
for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    msg = json.loads(line)
    prompt = str((msg.get("message") or {{}}).get("content") or "")
    record({{"pid": os.getpid(), "prompt": prompt, "conversation": conv}})
    step += 1
    exit_after = False
    if "job-b2b-1" in prompt:
        text = "NO_REPLY"
    elif "job-b2b-ws" in prompt:
        text = " \\n"
    elif "job-b2b-drop" in prompt:
        text = "NO_REPLY"
        exit_after = True
    elif "job-b2b-2" in prompt:
        text = f"Second receipt handled (conv={{active_conv}})."
    else:
        text = f"Follow-up answered (conv={{active_conv}})."

    emit({{"event": "step_update", "step_update": {{
        "conversation_id": active_conv, "step_index": step, "step_type": "agent_response",
        "state": "ACTIVE", "text_delta": text,
    }}}})
    emit({{"event": "step_update", "step_update": {{
        "conversation_id": active_conv, "step_index": step, "step_type": "agent_response",
        "state": "DONE", "text_delta": "",
    }}}})
    emit({{"event": "result", "result": {{
        "conversation_id": active_conv, "status": "SUCCESS", "response": text,
        "duration_seconds": 0.1, "num_turns": 1, "usage": {{"input_tokens": 10, "output_tokens": 2}},
    }}}})
    if exit_after:
        sys.exit(0)
""",
)

FAKE_CLAUDE = write_executable(
    TMP / "fake-claude",
    f"""#!{sys.executable}
import json, sys

for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    msg = json.loads(line)
    if msg.get("type") == "control_request":
        print(json.dumps({{"type": "control_response", "request_id": msg["request_id"], "response": {{"subtype": "success"}}}}), flush=True)
        continue
    if msg.get("type") != "user":
        continue
    text_in = str((msg.get("message") or {{}}).get("content") or "")
    out = "NO_REPLY" if "job-claude-1" in text_in else "Claude turn 2 ok"
    print(json.dumps({{"type": "system", "subtype": "init", "session_id": "s-claude", "model": "claude-sonnet"}}), flush=True)
    print(json.dumps({{"type": "assistant", "parent_tool_use_id": None, "message": {{"id": "a1", "role": "assistant", "model": "claude-sonnet", "content": [{{"type": "text", "text": out}}]}}}}), flush=True)
    print(json.dumps({{"type": "result", "subtype": "success", "is_error": False, "num_turns": 1, "result": out}}), flush=True)
""",
)

FAKE_CODEX = write_executable(
    TMP / "fake-codex",
    f"""#!{sys.executable}
import json, sys, time

turn_n = 0
for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    msg = json.loads(line)
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        print(json.dumps({{"jsonrpc": "2.0", "id": mid, "result": {{"serverInfo": {{"name": "fake-codex"}}}}}}), flush=True)
    elif method in ("model/list", "hooks/list"):
        print(json.dumps({{"jsonrpc": "2.0", "id": mid, "result": {{"data": []}}}}), flush=True)
    elif method == "turn/interrupt":
        print(json.dumps({{"jsonrpc": "2.0", "id": mid, "result": {{}}}}), flush=True)
        print(json.dumps({{"jsonrpc": "2.0", "method": "turn/completed", "params": {{
            "threadId": "th-codex-1",
            "turn": {{"id": f"tu-{{turn_n}}", "status": "interrupted", "durationMs": 5}},
        }}}}), flush=True)
    elif method in ("thread/start", "thread/resume"):
        print(json.dumps({{"jsonrpc": "2.0", "id": mid, "result": {{"thread": {{"id": "th-codex-1"}}}}}}), flush=True)
    elif method == "turn/start":
        turn_n += 1
        tid = f"tu-{{turn_n}}"
        items = (msg.get("params") or {{}}).get("input") or []
        text_in = " ".join(i.get("text", "") for i in items if isinstance(i, dict))
        print(json.dumps({{"jsonrpc": "2.0", "id": mid, "result": {{"turn": {{"id": tid}}}}}}), flush=True)
        print(json.dumps({{"jsonrpc": "2.0", "method": "turn/started", "params": {{"threadId": "th-codex-1", "turn": {{"id": tid}}}}}}), flush=True)
        if "HOLD_FOREVER" in text_in:
            continue
        out = "NO_REPLY" if "job-codex-1" in text_in else "Codex turn 2 ok"
        print(json.dumps({{"jsonrpc": "2.0", "method": "item/completed", "params": {{
            "threadId": "th-codex-1",
            "item": {{"id": f"m-{{turn_n}}", "type": "agentMessage", "text": out}},
        }}}}), flush=True)
        print(json.dumps({{"jsonrpc": "2.0", "method": "turn/completed", "params": {{
            "threadId": "th-codex-1",
            "turn": {{"id": tid, "status": "completed", "durationMs": 20}},
        }}}}), flush=True)
""",
)


def start_fake_opencode_script() -> Path:
    """Fake OpenCode 2.x `opencode serve` emitting a delayed trailing `session.idle`
    after Turn 1's `session.execution.succeeded`."""
    return write_executable(
        TMP / "fake-opencode",
        f"""#!{sys.executable}
import http.server, json, queue, sys, threading, time

args = sys.argv[1:]
port = int(args[args.index("--port") + 1])
sse_clients = []
lock = threading.Lock()
turn_count = 0

def push(ev):
    data = f"data: {{json.dumps(ev)}}\\n\\n".encode("utf-8")
    with lock:
        for q in list(sse_clients):
            q.put(data)

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        route = self.path.split("?", 1)[0]
        if route == "/api/info":
            self._json(200, {{"data": {{"version": "2.5.1"}}}})
            return
        if route == "/api/agent":
            self._json(200, {{"data": [{{"id": "loam-persona"}}]}})
            return
        if route == "/api/mcp":
            self._json(200, {{"data": []}})
            return
        if route == "/api/session/active":
            self._json(200, {{"data": {{}}}})
            return
        if route.startswith("/api/session/"):
            self._json(200, {{"data": {{"id": "ses_oc_1"}}}})
            return
        if route == "/api/event":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(b": connected\\n\\n")
            self.wfile.flush()
            q = queue.Queue()
            with lock:
                sse_clients.append(q)
            try:
                while True:
                    chunk = q.get()
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except OSError:
                pass
            finally:
                with lock:
                    if q in sse_clients:
                        sse_clients.remove(q)
            return
        self._json(404, {{"error": "not found"}})

    def do_POST(self):
        global turn_count
        route = self.path.split("?", 1)[0]
        n = int(self.headers.get("Content-Length") or "0")
        body = json.loads(self.rfile.read(n) or b"{{}}")
        if route == "/api/session":
            self._json(200, {{"data": {{"id": "ses_oc_1"}}}})
            return
        if route.endswith("/prompt"):
            if body.get("resume") is False:
                self._json(200, {{"data": {{"id": "inb_steer"}}}})
                return
            turn_count += 1
            num = turn_count
            self._json(200, {{"data": {{"id": f"msg_{{num}}"}}}})
            def run():
                sid = "ses_oc_1"
                if num == 1:
                    push({{"type": "session.execution.started", "data": {{"sessionID": sid}}}})
                    push({{"type": "session.step.started", "data": {{"sessionID": sid, "assistantMessageID": "m1", "model": {{"providerID": "opencode-go", "id": "glm-5"}}}}}})
                    push({{"type": "session.text.ended", "data": {{"sessionID": sid, "assistantMessageID": "m1", "ordinal": 0, "text": "NO_REPLY"}}}})
                    push({{"type": "session.step.ended", "data": {{"sessionID": sid, "assistantMessageID": "m1", "finish": "stop", "cost": 0, "tokens": {{"input": 10, "output": 2, "reasoning": 0, "cache": {{"read": 0, "write": 0}}}}}}}})
                    push({{"type": "session.execution.succeeded", "data": {{"sessionID": sid}}}})
                    # Emit a trailing session.idle AFTER a tiny pause so it lands right as Turn 2 starts!
                    time.sleep(0.05)
                    push({{"type": "session.idle", "data": {{"sessionID": sid}}}})
                else:
                    # Wait past Turn 1's trailing session.idle, then emit Turn 2's reply.
                    time.sleep(0.10)
                    push({{"type": "session.execution.started", "data": {{"sessionID": sid}}}})
                    push({{"type": "session.step.started", "data": {{"sessionID": sid, "assistantMessageID": "m2", "model": {{"providerID": "opencode-go", "id": "glm-5"}}}}}})
                    push({{"type": "session.text.ended", "data": {{"sessionID": sid, "assistantMessageID": "m2", "ordinal": 0, "text": "OpenCode turn 2 ok"}}}})
                    push({{"type": "session.step.ended", "data": {{"sessionID": sid, "assistantMessageID": "m2", "finish": "stop", "cost": 0, "tokens": {{"input": 10, "output": 5, "reasoning": 0, "cache": {{"read": 0, "write": 0}}}}}}}})
                    push({{"type": "session.execution.succeeded", "data": {{"sessionID": sid}}}})
                    push({{"type": "session.idle", "data": {{"sessionID": sid}}}})
            threading.Thread(target=run, daemon=True).start()
            return
        self._json(200, {{"data": {{}}}})

    def do_DELETE(self):
        self.send_response(204)
        self.end_headers()

server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
server.serve_forever()
""",
    )


async def test_antigravity_back_to_back() -> None:
    saved_agy = agy.AGY
    saved_login = agy.login_state
    saved_grace = ps.AntigravitySession.TURN_EXIT_GRACE_S
    saved_defaults = threads.persona_defaults
    agy.AGY = str(FAKE_AGY)
    agy.login_state = lambda fresh=False: {"connected": True, "reason": None, "models": []}
    ps.AntigravitySession.TURN_EXIT_GRACE_S = 0.35
    threads.persona_defaults = lambda persona, override=None: {
        "provider": override or "antigravity",
        "model": "gemini-4-neon-high",
        "effort": None,
    }
    broker = RealSessionBroker()
    eng = engine_mod.ThreadEngine(broker)
    try:
        # 1a. Silent NO_REPLY receipt followed immediately by second queued receipt
        meta = threads.create("ada", "Agy B2B")
        tid = meta["id"]
        threads.update(tid, engines={"ada": "antigravity"})

        eng.schedule(engine_mod.Turn(tid, "ada", 0, "job:job-b2b-1", note="[Loam: job-b2b-1 finished. Reply NO_REPLY if nothing.]"))
        eng.schedule(engine_mod.Turn(tid, "ada", 0, "job:job-b2b-2", note="[Loam: job-b2b-2 finished.]"))
        await wait_idle(eng, tid, "ada")

        _, msgs, _ = threads.read(tid)
        marks = eng.marks_for(tid)
        check("antigravity: back-to-back queued receipts produce zero error marks", marks, [])
        check("antigravity: silent NO_REPLY Turn 1 posts nothing; Turn 2 posts cleanly with resumed conv",
              [m["text"] for m in msgs], ["Second receipt handled (conv=conv-b2b)."])

        # 1b. Whitespace-only silent receipt followed immediately by a queued owner message
        eng.schedule(engine_mod.Turn(tid, "ada", 0, "job:job-b2b-ws", note="[Loam: job-b2b-ws finished.]"))
        await asyncio.sleep(0.05)
        eng.post_person(tid, "Did both receipts land?")
        await wait_idle(eng, tid, "ada")

        _, msgs2, _ = threads.read(tid)
        check("antigravity: whitespace silent turn + immediate owner message produce zero marks",
              eng.marks_for(tid), [])
        check("antigravity: owner follow-up after whitespace silent turn answered cleanly",
              msgs2[-1]["text"], "Follow-up answered (conv=conv-b2b).")

        # 1c. Warm process exiting unexpectedly after emitting result recovers cleanly on next queued turn
        eng.schedule(engine_mod.Turn(tid, "ada", 0, "job:job-b2b-drop", note="[Loam: job-b2b-drop finished.]"))
        eng.schedule(engine_mod.Turn(tid, "ada", 0, "job:job-b2b-2", note="[Loam: job-b2b-2 after drop.]"))
        await wait_idle(eng, tid, "ada")

        _, msgs3, _ = threads.read(tid)
        calls = [json.loads(ln) for ln in AGY_LOG.read_text().splitlines() if ln.strip()]
        check("antigravity: first 5 turns reused one warm process PID",
              len({c["pid"] for c in calls[:5]}), 1)
        check("antigravity: unexpected exit after result recovers with resumed conversation and zero marks",
              (eng.marks_for(tid), calls[5]["conversation"]), ([], "conv-b2b"))
        check("antigravity: turn queued behind dropped process still succeeds",
              msgs3[-1]["text"], "Second receipt handled (conv=conv-b2b).")
        check("antigravity: all 6 back-to-back turns reused the exact same session",
              len(broker.sessions), 1)
    finally:
        await broker.stop_all()
        agy.AGY = saved_agy
        agy.login_state = saved_login
        ps.AntigravitySession.TURN_EXIT_GRACE_S = saved_grace
        threads.persona_defaults = saved_defaults


async def test_claude_back_to_back() -> None:
    saved_argv = ps.Session.argv
    saved_defaults = threads.persona_defaults
    ps.Session.argv = lambda self, resume: [str(FAKE_CLAUDE)]
    threads.persona_defaults = lambda persona, override=None: {
        "provider": override or "claude-code", "model": None, "effort": None,
    }
    broker = RealSessionBroker()
    eng = engine_mod.ThreadEngine(broker)
    try:
        meta = threads.create("ada", "Claude B2B")
        tid = meta["id"]
        threads.update(tid, engines={"ada": "claude-code"})
        eng.schedule(engine_mod.Turn(tid, "ada", 0, "job:job-claude-1", note="[Loam: job-claude-1]"))
        eng.schedule(engine_mod.Turn(tid, "ada", 0, "job:job-claude-2", note="[Loam: job-claude-2]"))
        await wait_idle(eng, tid, "ada")
        _, msgs, _ = threads.read(tid)
        check("claude-code: back-to-back silent + spoken receipts produce zero marks",
              eng.marks_for(tid), [])
        check("claude-code: silent NO_REPLY Turn 1 suppressed, Turn 2 posted",
              [m["text"] for m in msgs], ["Claude turn 2 ok"])
    finally:
        await broker.stop_all()
        ps.Session.argv = saved_argv
        threads.persona_defaults = saved_defaults


async def test_codex_back_to_back() -> None:
    saved_codex = codex.CODEX
    saved_login = codex.login_state
    saved_defaults = threads.persona_defaults
    codex.CODEX = str(FAKE_CODEX)
    codex.login_state = lambda fresh=False: {"connected": True, "reason": None}
    threads.persona_defaults = lambda persona, override=None: {
        "provider": override or "codex", "model": None, "effort": None,
    }
    broker = RealSessionBroker()
    eng = engine_mod.ThreadEngine(broker)
    try:
        meta = threads.create("ada", "Codex B2B")
        tid = meta["id"]
        threads.update(tid, engines={"ada": "codex"})
        eng.schedule(engine_mod.Turn(tid, "ada", 0, "job:job-codex-1", note="[Loam: job-codex-1]"))
        eng.schedule(engine_mod.Turn(tid, "ada", 0, "job:job-codex-2", note="[Loam: job-codex-2]"))
        await wait_idle(eng, tid, "ada")
        _, msgs, _ = threads.read(tid)
        check("codex: back-to-back silent + spoken receipts produce zero marks",
              eng.marks_for(tid), [])
        check("codex: silent NO_REPLY Turn 1 suppressed, Turn 2 posted",
              [m["text"] for m in msgs], ["Codex turn 2 ok"])

        # Concurrent send_message on Codex while a turn is genuinely in flight raises 409 in_flight.
        sess = next(iter(broker.sessions.values()))
        await sess.send_message("HOLD_FOREVER")
        got_err = None
        try:
            await sess.send_message("second concurrent")
        except ps.BrokerError as exc:
            got_err = (exc.status, exc.detail.get("in_flight"))
        check("codex: overlapping send_message raises 409 with in_flight detail",
              got_err, (409, True))
    finally:
        await broker.stop_all()
        codex.CODEX = saved_codex
        codex.login_state = saved_login
        threads.persona_defaults = saved_defaults


async def test_opencode_back_to_back() -> None:
    fake_oc = start_fake_opencode_script()
    saved_bin = opencode.OPENCODE
    saved_login = opencode.login_state
    saved_write = opencode.write_instructions
    saved_defaults = threads.persona_defaults
    opencode.OPENCODE = str(fake_oc)
    opencode.login_state = lambda fresh=False: {"connected": True, "reason": None}
    opencode.write_instructions = lambda *_a, **_kw: None
    threads.persona_defaults = lambda persona, override=None: {
        "provider": override or "opencode", "model": "opencode-go/glm-5", "effort": None,
    }
    broker = RealSessionBroker()
    eng = engine_mod.ThreadEngine(broker)
    try:
        meta = threads.create("ada", "OpenCode B2B")
        tid = meta["id"]
        threads.update(tid, engines={"ada": "opencode"})
        eng.schedule(engine_mod.Turn(tid, "ada", 0, "job:job-oc-1", note="[Loam: job-oc-1]"))
        eng.schedule(engine_mod.Turn(tid, "ada", 0, "job:job-oc-2", note="[Loam: job-oc-2]"))
        await wait_idle(eng, tid, "ada")
        _, msgs, _ = threads.read(tid)
        check("opencode: back-to-back turns with trailing session.idle produce zero marks",
              eng.marks_for(tid), [])
        check("opencode: silent Turn 1 suppressed and Turn 2 not prematurely closed",
              [m["text"] for m in msgs], ["OpenCode turn 2 ok"])
    finally:
        await broker.stop_all()
        opencode.OPENCODE = saved_bin
        opencode.login_state = saved_login
        opencode.write_instructions = saved_write
        threads.persona_defaults = saved_defaults


async def test_transient_in_flight_retry_and_dispatch_eviction() -> None:
    # 5a. Session.dispatch evicts failed tasks so retrying the same dispatch_id succeeds.
    sess = ps.Session("ada", session_id="s-dispatch-evict")
    attempts = 0

    async def flaky_send(text, attachments=None, *, dispatch_id=None):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ps.BrokerError(409, f"session {sess.id} has a turn in flight", {"in_flight": True})
        return 42

    sess.send_message = flaky_send
    err1 = None
    try:
        await sess.dispatch("d-retry", "hello")
    except ps.BrokerError as exc:
        err1 = exc.status
    seq2 = await sess.dispatch("d-retry", "hello")
    seq3 = await sess.dispatch("d-retry", "hello")
    check("Session.dispatch evicts failed 409 task and caches subsequent success",
          (err1, seq2, seq3, attempts), (409, 42, 42, 2))

    # 5b. ThreadEngine retries transient 409 in_flight without dropping input or posting a mark.
    saved_delays = engine_mod.IN_FLIGHT_DELAYS
    saved_defaults = threads.persona_defaults
    engine_mod.IN_FLIGHT_DELAYS = (0.02, 0.02, 0.02)
    threads.persona_defaults = lambda persona, override=None: {
        "provider": override or "antigravity", "model": None, "effort": None,
    }

    class FlakySession:
        def __init__(self) -> None:
            self.id = "sess-flaky"
            self.agent = "ada"
            self.provider = "antigravity"
            self.model = "gemini-4-neon-high"
            self.state = "running"
            self.subs: set = set()
            self.background_tasks: list = []
            self.seq = 0
            self.turns: list = []
            self.calls = 0

        def save(self):
            pass

        def is_live(self):
            return True

        def working_behind(self):
            return False

        def status(self):
            return "done"

        def watch(self, q):
            self.subs.add(q)

        def unwatch(self, q):
            self.subs.discard(q)

        async def send_message(self, prompt, attachments=None):
            self.calls += 1
            if self.calls <= 2:
                raise ps.BrokerError(409, f"session {self.id} has a turn in flight", {"in_flight": True})

            async def play():
                await asyncio.sleep(0.01)
                for ev in (
                    {"type": "assistant", "parent_tool_use_id": None,
                     "message": {"id": "a1", "role": "assistant", "model": self.model,
                                 "content": [{"type": "text", "text": "Recovered after race"}]}},
                    {"type": "result", "parent_tool_use_id": None, "subtype": "success",
                     "is_error": False, "result": "Recovered after race"},
                ):
                    self.seq += 1
                    for q in list(self.subs):
                        q.put_nowait({**ev, "seq": self.seq})

            asyncio.create_task(play())

    class FlakyBroker:
        def __init__(self) -> None:
            self.sess = FlakySession()
            self.sessions = {self.sess.id: self.sess}
            self.stopping = False

        def load(self, sid):
            return self.sessions[sid]

        async def start_session(self, agent, sid=None, **kw):
            return self.sess

    broker = FlakyBroker()
    eng = engine_mod.ThreadEngine(broker)
    try:
        meta = threads.create("ada", "Transient 409")
        tid = meta["id"]
        threads.update(tid, engines={"ada": "antigravity"})
        eng.schedule(engine_mod.Turn(tid, "ada", 0, "job:job-race", note="[Loam: job-race]"))
        await wait_idle(eng, tid, "ada")
        _, msgs, _ = threads.read(tid)
        check("transient 409 in-flight retries cleanly (3 calls, 0 marks)",
              (broker.sess.calls, eng.marks_for(tid)), (3, []))
        check("transient 409 queued job receipt was not dropped",
              [m["text"] for m in msgs], ["Recovered after race"])
    finally:
        engine_mod.IN_FLIGHT_DELAYS = saved_delays
        threads.persona_defaults = saved_defaults


async def test_non_user_failure_copy_and_silent_draft() -> None:
    saved_delays = engine_mod.IN_FLIGHT_DELAYS
    saved_defaults = threads.persona_defaults
    engine_mod.IN_FLIGHT_DELAYS = (0.01,)
    threads.persona_defaults = lambda persona, override=None: {
        "provider": override or "antigravity", "model": None, "effort": None,
    }

    class FailingSession:
        def __init__(self) -> None:
            self.id = "sess-fail"
            self.agent = "ada"
            self.provider = "antigravity"
            self.model = "gemini-4-neon-high"
            self.state = "running"
            self.subs: set = set()
            self.background_tasks: list = []
            self.seq = 0
            self.turns: list = []

        def save(self):
            pass

        def is_live(self):
            return True

        def working_behind(self):
            return False

        def status(self):
            return "done"

        def watch(self, q):
            self.subs.add(q)

        def unwatch(self, q):
            self.subs.discard(q)

        async def send_message(self, prompt, attachments=None):
            raise ps.BrokerError(502, "upstream gateway exploded")

    class FailingBroker:
        def __init__(self) -> None:
            self.sess = FailingSession()
            self.sessions = {self.sess.id: self.sess}
            self.stopping = False

        def load(self, sid):
            return self.sessions[sid]

        async def start_session(self, agent, sid=None, **kw):
            return self.sess

    broker = FailingBroker()
    eng = engine_mod.ThreadEngine(broker)
    try:
        # 6a. Failed background job receipt emits honest source="job", retryable absent
        meta = threads.create("ada", "Job Failure Copy")
        tid = meta["id"]
        threads.update(tid, engines={"ada": "antigravity"})
        eng.schedule(engine_mod.Turn(tid, "ada", 0, "job:20261204-deadbeef", note="[Loam: receipt]"))
        await wait_idle(eng, tid, "ada")
        marks = eng.marks_for(tid)
        check("failed job receipt emits 1 mark with source='job' and no retryable",
              (len(marks), marks[0].get("source"), marks[0].get("retryable")),
              (1, "job", None))
        check("failed job receipt mark text names background job update",
              "background job update failed" in marks[0]["text"], True)

        # 6b. Failed internal unkept-image wakeup emits source="background", retryable absent
        meta2 = threads.create("ada", "Bg Failure Copy")
        tid2 = meta2["id"]
        threads.update(tid2, engines={"ada": "antigravity"})
        eng.schedule(engine_mod.Turn(tid2, "ada", 0, "unkept-image:m1", note="[Loam: image note]"))
        await wait_idle(eng, tid2, "ada")
        marks2 = eng.marks_for(tid2)
        check("failed background wakeup emits source='background' and no retryable",
              (len(marks2), marks2[0].get("source"), marks2[0].get("retryable")),
              (1, "background", None))

        # 6c. Failed owner message keeps source absent and retryable=True with message_id
        meta3 = threads.create("ada", "Owner Failure Copy")
        tid3 = meta3["id"]
        threads.update(tid3, engines={"ada": "antigravity"})
        msg = eng.post_person(tid3, "Hello Ada")
        await wait_idle(eng, tid3, "ada")
        marks3 = eng.marks_for(tid3)
        check("failed owner message preserves retryable=True, message_id, and no non-owner source",
              (len(marks3), marks3[0].get("source"), marks3[0].get("retryable"), marks3[0].get("message_id")),
              (1, None, True, msg["id"]))

        # 7. Silent NO_REPLY withholding during streaming + handoff prompt copy
        job_turn = engine_mod.Turn(tid, "ada", 0, "job:j1", note="n")
        owner_turn = engine_mod.Turn(tid, "ada", 0, "m1")
        r = engine_mod.Reply()
        for partial in ("N", "NO", "NO_", "NO_REPLY", "NO_REPLY\n"):
            r.draft = partial
            check(f"shown_draft withholds {partial!r} on quiet job turn",
                  eng.shown_draft(job_turn, r), None)
        r.draft = "No, it failed."
        shown = eng.shown_draft(job_turn, r)
        check("shown_draft immediately streams non-NO_REPLY text starting with 'No'",
              shown is not None and shown.get("text") == "No, it failed.", True)

        r2 = engine_mod.Reply()
        r2.draft = "NO_REPLY"
        shown_owner = eng.shown_draft(owner_turn, r2)
        check("shown_draft does NOT withhold NO_REPLY on an owner message turn",
              shown_owner is not None and shown_owner.get("text") == "NO_REPLY", True)

        handoff = loam_waiters.handoff_text({"job": "j", "job_dir": "/tmp/j", "result": {"outcome": "completed", "stage": "done"}})
        check("handoff_text includes NO_REPLY option beside silent exit",
              "NO_REPLY" in handoff and "end your turn without writing anything" in handoff, True)
    finally:
        engine_mod.IN_FLIGHT_DELAYS = saved_delays
        threads.persona_defaults = saved_defaults


async def main() -> None:
    try:
        await test_antigravity_back_to_back()
        await test_claude_back_to_back()
        await test_codex_back_to_back()
        await test_opencode_back_to_back()
        await test_transient_in_flight_retry_and_dispatch_eviction()
        await test_non_user_failure_copy_and_silent_draft()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


asyncio.run(main())
passed = sum(results)
total = len(results)
print(f"\n{passed}/{total} passed")
sys.exit(0 if total and passed == total else 1)
