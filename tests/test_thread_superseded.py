#!/usr/bin/env python3
"""Verify superseded thread sessions are closed cleanly across all four providers."""

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-superseded-"))
os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(TMP / "ai-labs")
os.environ["LOAM_THREADS_STATE"] = str(TMP / "state" / "threads")
os.environ["LOAM_STATE"] = str(TMP / "state")
for who in ("ada", "iris"):
    ws = TMP / "ai-labs" / who
    ws.mkdir(parents=True)
    (ws / "agent.json").write_text(json.dumps({"name": who, "display": who.capitalize()}))
(TMP / "vault" / "15_CONVERSATIONS").mkdir(parents=True)
(TMP / "vault" / "00_INBOX" / "from-agents").mkdir(parents=True)

sys.path.insert(0, str(AGENTS / "lib"))
import loam_broker as cfg  # noqa: E402
cfg.SESSION_DIR = TMP / "state" / "sessions"
cfg.SESSION_DIR.mkdir(parents=True, exist_ok=True)
cfg.VAULT = TMP / "vault"
cfg.ATTACHMENT_ROOT = cfg.VAULT / "98_ATTACHMENTS"
cfg.memory = lambda: {"available": 16000, "cgroup_room": None,
                      "reserve": cfg.MEMORY_RESERVE_MB}

import loam_threads as threads  # noqa: E402
cfg.roster = threads.roster
cfg.roster_cards = lambda: [{"id": p} for p in threads.roster()]

from loam_provider_session import (  # noqa: E402
    AntigravitySession, CodexSession, OpenCodeSession, Session,
)
from loam_session_client import RemoteRegistry  # noqa: E402
from loam_session_host import SessionHost, own_session_store  # noqa: E402
from loam_session_socket import listen  # noqa: E402

loader = importlib.machinery.SourceFileLoader(
    "session_broker", str(AGENTS / "bin" / "session-broker"))
spec = importlib.util.spec_from_loader(loader.name, loader)
broker_mod = importlib.util.module_from_spec(spec)
loader.exec_module(broker_mod)
engine_mod = broker_mod.loam_thread_engine

results = []


def check(label, got, want):
    ok = got == want
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label:72} got={got!r}")
    if not ok:
        print(f"      wanted {want!r}")


class FakeWriter:
    def __init__(self):
        self.chunks = []

    def write(self, data):
        self.chunks.append(data)

    async def drain(self):
        return None

    def json(self):
        text = b"".join(self.chunks).decode()
        return int(text.split()[1]), json.loads(text.split("\r\n\r\n", 1)[1])


async def call(server, method, path, payload=None, params=None):
    w = FakeWriter()
    try:
        await server.route(method, path, params or {}, payload or {}, w)
    except (broker_mod.BrokerError, threads.ThreadError) as exc:
        return exc.status, {"error": exc.message}
    return w.json()


async def settle(server, tid, rounds=400):
    for _ in range(rounds):
        await asyncio.sleep(0.01)
        if server.threads.settled(tid):
            return
    raise AssertionError(f"thread {tid} did not settle")


# Real provider subclasses (Claude Code, Codex, Antigravity, OpenCode) that
# inherit each provider's real stop(), is_live(), busy(), status() and save(),
# backed by a real sleep child process for all four resident providers.

NEXT_CONTEXT: dict[str, dict | None] = {}


def _make_stub_provider(base_cls, provider_name: str, *, resident: bool):
    class StubProviderSession(base_cls):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.provider = provider_name
            self.prompts = []

        async def start(self, resume: bool = False) -> None:
            self.resumed = resume
            self._restored_status = None
            self._stop_requested = False
            self._stop_reason = None
            self._stopping_event = None
            self._turn_active = False
            self._clear_background()
            self.last_activity = time.time()
            self.images_tool = False
            if resident:
                self.proc = await asyncio.create_subprocess_exec(
                    sys.executable, "-c",
                    "import signal, time; signal.signal(signal.SIGTERM, lambda *_: exit(0)); time.sleep(60)",
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                    start_new_session=True,
                )
            else:
                self.proc = None
            self.state = "running"
            self.save()

        async def set_choices(self, changes: dict) -> list[str]:
            for field in ("model", "effort"):
                if field in changes:
                    setattr(self, field, changes[field])
            self.save()
            return []

        async def send_message(self, text: str, attachments=None, *, dispatch_id=None) -> int:
            if self.state != "running" or self._stop_requested:
                raise self._not_running_error()
            self._turn_active = True
            self.prompts.append(text)
            ev = {"type": "broker.user_message", "session_id": self.id, "text": text}
            if dispatch_id:
                ev["dispatch_id"] = dispatch_id
            await self.emit(ev)
            self.last_activity = time.time()
            self.save()

            async def _reply():
                await asyncio.sleep(0.01)
                if self._stop_requested:
                    return
                await self.emit({
                    "type": "assistant", "parent_tool_use_id": None,
                    "message": {"content": [{"type": "text", "text": f"ok from {provider_name}"}]},
                })
                ctx = NEXT_CONTEXT.pop(self.provider, None)
                turn_rec = {"ts": "2026-12-08T20:00:00Z", "subtype": "success"}
                if ctx is not None:
                    turn_rec["context"] = ctx
                self.turns.append(turn_rec)
                self._turn_active = False
                self.last_activity = time.time()
                await self.emit({"type": "result", "parent_tool_use_id": None, "num_turns": 1})
                self.save()

            asyncio.get_running_loop().create_task(_reply())
            return ev["seq"]

    StubProviderSession.__name__ = f"Stub_{provider_name}"
    return StubProviderSession


STUB_CLASSES = {
    "claude-code": _make_stub_provider(Session, "claude-code", resident=True),
    "codex": _make_stub_provider(CodexSession, "codex", resident=True),
    "antigravity": _make_stub_provider(AntigravitySession, "antigravity", resident=True),
    "opencode": _make_stub_provider(OpenCodeSession, "opencode", resident=True),
}


def stub_session_class(provider: str | None):
    return STUB_CLASSES[provider or "claude-code"]


async def wait_until(pred, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        await asyncio.sleep(0.01)
    return bool(pred())


async def main():
    os.chdir(TMP)  # keep Unix socket path short
    sock_dir = TMP / "private"
    sock_dir.mkdir(mode=0o700, exist_ok=True)
    sock_path = sock_dir / "host.sock"

    def fake_persona_defaults(persona, explicit=None):
        eng = explicit or "claude-code"
        return {"provider": eng, "model": None, "effort": None}

    with (
        own_session_store(),
        patch("loam_session_host.session_class", side_effect=stub_session_class),
        patch("loam_threads.persona_defaults", side_effect=fake_persona_defaults),
        patch("loam_threads.default_engine", return_value="claude-code"),
        patch("loam_threads.member_engine", side_effect=lambda meta, p: meta.get("engines", {}).get(p) or "claude-code"),
        patch("loam_provider_defaults.effort_fits", return_value=False),
        patch("loam_provider_memory.pin_claude", lambda: None),
        patch("loam_provider_memory.pin_env", lambda: None),
        patch("loam_provider_memory.check", lambda engine: ([], [])),
    ):
        host = SessionHost()
        async with listen(host, sock_path):
            remote = RemoteRegistry(sock_path)
            ready = asyncio.Event()
            listener = asyncio.create_task(remote.listen_registry(ready))
            await asyncio.wait_for(ready.wait(), 5)
            await remote.synchronize()

            server = broker_mod.Server.__new__(broker_mod.Server)
            server.broker = remote
            server.threads = engine_mod.ThreadEngine(remote)
            server.threads.handoffs.closed = True  # no background summary forks

            try:
                # 1. Context rollover across all four providers -----------------
                for provider in ("claude-code", "codex", "antigravity", "opencode"):
                    status, created = await call(server, "POST", "/v1/threads", {
                        "persona": "ada", "title": f"Rollover {provider}",
                    })
                    assert status == 201, (status, created)
                    tid = created["id"]
                    await call(server, "PATCH", f"/v1/threads/{tid}",
                               {"engines": {"ada": provider}})
                    NEXT_CONTEXT[provider] = {"used": 191_824, "window": 1_000_000}
                    await call(server, "POST", f"/v1/threads/{tid}/messages", {"text": "turn one"})
                    await settle(server, tid)
                    s1_id = threads.session_for(tid, "ada")["session_id"]
                    s1 = host.sessions[s1_id]
                    s1_proc = s1.proc

                    await call(server, "POST", f"/v1/threads/{tid}/messages", {"text": "turn two"})
                    await settle(server, tid)
                    s2_id = threads.session_for(tid, "ada")["session_id"]
                    s2 = host.sessions[s2_id]

                    await wait_until(lambda: s1_id not in remote.sessions)
                    view = server.live_view()
                    thread_rows = [r for r in view["sessions"]
                                   if r.get("thread_id") == tid and r.get("agent") == "ada"]
                    host_running = [s.id for s in host.sessions.values()
                                    if s.agent == "ada" and s.state == "running"
                                    and s.loam_thread_id == tid]
                    check(f"{provider} rollover: new session replaced old",
                          s2_id != s1_id, True)
                    check(f"{provider} rollover: old session stopped cleanly",
                          (s1.state, s1.is_live(), s1._stop_reason,
                           s1_proc is None or s1_proc.returncode is not None),
                          ("exited", False, "superseded", True))
                    check(f"{provider} rollover: only replacement running in host & remote",
                          (host_running, s1_id in remote.sessions, s2_id in remote.sessions),
                          ([s2_id], False, True))
                    check(f"{provider} rollover: Activity shows no duplicate session",
                          [r["id"] for r in thread_rows], [s2_id])

                    # Clean up for next provider check.
                    await call(server, "DELETE", f"/v1/threads/{tid}")
                    await wait_until(lambda: s2.state == "exited")

                # 2. Provider switch chain across all four providers ------------
                _, created = await call(server, "POST", "/v1/threads", {
                    "persona": "ada", "title": "Provider switch",
                })
                tid = created["id"]
                chain = ("claude-code", "codex", "opencode", "antigravity", "claude-code")
                prev_id = None
                for idx, provider in enumerate(chain):
                    await call(server, "PATCH", f"/v1/threads/{tid}",
                               {"engines": {"ada": provider}})
                    await call(server, "POST", f"/v1/threads/{tid}/messages",
                               {"text": f"switch {idx} to {provider}"})
                    await settle(server, tid)
                    cur_id = threads.session_for(tid, "ada")["session_id"]
                    if prev_id is not None:
                        prev = host.sessions[prev_id]
                        await wait_until(lambda: prev_id not in remote.sessions)
                        running_for_thread = [
                            s.id for s in host.sessions.values()
                            if s.agent == "ada" and s.state == "running"
                            and s.loam_thread_id == tid
                        ]
                        live_rows = [r["id"] for r in server.live_view()["sessions"]
                                     if r.get("thread_id") == tid and r.get("agent") == "ada"]
                        check(f"switch -> {provider}: old {prev.provider} closed cleanly",
                              (prev.state, prev.is_live(), prev._stop_reason,
                               running_for_thread, live_rows),
                              ("exited", False, "superseded", [cur_id], [cur_id]))
                    prev_id = cur_id

                # 3. Safe teardown when old session is still busy ---------------
                # Suppose old session has background work when provider switches:
                # never kill it mid-work; close it cleanly the moment it finishes.
                busy_old = host.sessions[prev_id]
                busy_old.background_tasks = [{"task_id": "bg-1", "description": "still working"}]
                busy_old.save()
                await call(server, "PATCH", f"/v1/threads/{tid}",
                           {"engines": {"ada": "codex"}})
                await call(server, "POST", f"/v1/threads/{tid}/messages",
                           {"text": "switch while old has background work"})
                await settle(server, tid)
                new_id = threads.session_for(tid, "ada")["session_id"]
                check("busy superseded session is NOT killed while background work runs",
                      (busy_old.state, busy_old.is_live(), busy_old.id in host._superseded),
                      ("running", True, True))
                # Finish the background work -> record_changed closes it immediately.
                busy_old.background_tasks = []
                busy_old.save()
                closed_after_idle = await wait_until(
                    lambda: busy_old.state == "exited" and busy_old.id not in remote.sessions
                )
                check("deferred superseded session closes immediately once idle",
                      (closed_after_idle, busy_old.state, busy_old.is_live(),
                       busy_old._stop_reason, busy_old.id in host._superseded),
                      (True, "exited", False, "superseded", False))

                # Also verify reap_once backstop (e.g., _awaiting settled without save()).
                backstop_old = host.sessions[new_id]
                backstop_old._turn_active = True
                await call(server, "PATCH", f"/v1/threads/{tid}",
                           {"engines": {"ada": "opencode"}})
                await call(server, "POST", f"/v1/threads/{tid}/messages",
                           {"text": "switch while old is working"})
                await settle(server, tid)
                check("working superseded session is deferred, not killed",
                      (backstop_old.state, backstop_old.id in host._superseded),
                      ("running", True))
                backstop_old._turn_active = False
                await host.reap_once(time.time())
                check("reap_once backstop closes deferred superseded session once idle",
                      (backstop_old.state, backstop_old.is_live(),
                       backstop_old._stop_reason, backstop_old.id in host._superseded),
                      ("exited", False, "superseded", False))

                # Legacy session without loam_thread_id (resolved via sessions.json)
                # is still recognized and closed on rollover.
                cur_opencode = host.sessions[threads.session_for(tid, "ada")["session_id"]]
                cur_opencode.loam_thread_id = None
                cur_opencode.save()
                kept_oc = threads.session_for(tid, "ada")
                threads.remember_session(tid, "ada", kept_oc["session_id"], kept_oc["engine"],
                                         kept_oc["through"], seq=kept_oc.get("seq"),
                                         context={"used": 180_000, "window": 1_000_000})
                await call(server, "POST", f"/v1/threads/{tid}/messages",
                           {"text": "rotate legacy session without loam_thread_id"})
                await settle(server, tid)
                check("legacy session without loam_thread_id closes on rollover via sessions.json",
                      (cur_opencode.state, cur_opencode.is_live(), cur_opencode._stop_reason),
                      ("exited", False, "superseded"))

                # Clean up this thread before isolation & room tests.
                await call(server, "DELETE", f"/v1/threads/{tid}")

                # 4. Isolation: other thread, other persona, classic chat untouched
                _, t_a = await call(server, "POST", "/v1/threads", {"persona": "ada", "title": "Thread A"})
                _, t_b = await call(server, "POST", "/v1/threads", {"persona": "ada", "title": "Thread B"})
                tid_a, tid_b = t_a["id"], t_b["id"]
                await call(server, "PATCH", f"/v1/threads/{tid_a}", {"add": ["iris"]})
                classic = await host.start_session("ada", provider="claude-code")

                NEXT_CONTEXT["claude-code"] = {"used": 180_000, "window": 1_000_000}
                await call(server, "POST", f"/v1/threads/{tid_a}/messages", {"text": "@ada start A"})
                await settle(server, tid_a)
                await call(server, "POST", f"/v1/threads/{tid_a}/messages", {"text": "@iris start A"})
                await settle(server, tid_a)
                await call(server, "POST", f"/v1/threads/{tid_b}/messages", {"text": "start B"})
                await settle(server, tid_b)

                ada_a1 = host.sessions[threads.session_for(tid_a, "ada")["session_id"]]
                iris_a = host.sessions[threads.session_for(tid_a, "iris")["session_id"]]
                ada_b = host.sessions[threads.session_for(tid_b, "ada")["session_id"]]

                # Rotate (tid_a, ada) -> only ada_a1 should close.
                await call(server, "POST", f"/v1/threads/{tid_a}/messages", {"text": "@ada rotate A"})
                await settle(server, tid_a)
                ada_a2 = host.sessions[threads.session_for(tid_a, "ada")["session_id"]]
                check("isolation: rollover closes only (tid_a, ada), leaving others live",
                      (ada_a1.state, ada_a2.is_live(), iris_a.is_live(),
                       ada_b.is_live(), classic.is_live()),
                      ("exited", True, True, True, True))

                # 5. Member removal and thread deletion close idle sessions -----
                await call(server, "PATCH", f"/v1/threads/{tid_a}", {"remove": ["iris"]})
                await wait_until(lambda: iris_a.state == "exited")
                check("removing a member closes its idle session",
                      (iris_a.state, iris_a.is_live(), iris_a._stop_reason),
                      ("exited", False, "superseded"))

                await call(server, "DELETE", f"/v1/threads/{tid_b}")
                await wait_until(lambda: ada_b.state == "exited")
                check("deleting a thread closes its idle sessions",
                      (ada_b.state, ada_b.is_live(), ada_b._stop_reason),
                      ("exited", False, "superseded"))

                await call(server, "DELETE", f"/v1/threads/{tid_a}")
                await wait_until(lambda: ada_a2.state == "exited")
                await classic.stop()

                # 6. Room admission: superseded session freed BEFORE make_room --
                old_max = cfg.MAX_SESSIONS
                try:
                    cfg.MAX_SESSIONS = 1
                    _, t_cap = await call(server, "POST", "/v1/threads",
                                          {"persona": "ada", "title": "Cap 1"})
                    tid_cap = t_cap["id"]
                    NEXT_CONTEXT["claude-code"] = {"used": 200_000, "window": 1_000_000}
                    await call(server, "POST", f"/v1/threads/{tid_cap}/messages",
                               {"text": "fill cap"})
                    await settle(server, tid_cap)
                    cap_s1_id = threads.session_for(tid_cap, "ada")["session_id"]
                    cap_s1 = host.sessions[cap_s1_id]
                    # Just active (0s idle, well inside EVICT_GRACE_S = 15s),
                    # so make_room would raise 429 if close_superseded didn't run first.
                    cap_s1.last_activity = time.time()
                    await call(server, "POST", f"/v1/threads/{tid_cap}/messages",
                               {"text": "rotate at cap=1"})
                    await settle(server, tid_cap)
                    cap_s2_id = threads.session_for(tid_cap, "ada")["session_id"]
                    check("rollover at MAX_SESSIONS=1 frees old seat before make_room",
                          (cap_s2_id != cap_s1_id, cap_s1.state, len(host.live())),
                          (True, "exited", 1))
                    await call(server, "DELETE", f"/v1/threads/{tid_cap}")
                finally:
                    cfg.MAX_SESSIONS = old_max

                # 7. Rolling-upgrade / fallback teardown in ThreadEngine --------
                class MinimalSession:
                    def __init__(self, sid, agent, provider):
                        self.id = sid
                        self.agent = agent
                        self.provider = provider
                        self.state = "running"
                        self.model = None
                        self.effort = None
                        self.seq = 0
                        self.turns = []
                        self.background_tasks = []
                        self.stopped_with = []
                        self._subs = set()

                    def is_live(self):
                        return self.state == "running"

                    def busy(self):
                        return None

                    def working_behind(self):
                        return False

                    def save(self):
                        pass

                    def watch(self, q):
                        self._subs.add(q)

                    def unwatch(self, q):
                        self._subs.discard(q)

                    def replay(self, since):
                        return []

                    async def stop(self, reason=None):
                        self.stopped_with.append(reason)
                        self.state = "exited"

                    async def send_message(self, prompt, attachments=None):
                        async def _go():
                            await asyncio.sleep(0.005)
                            for ev in (
                                {"type": "assistant", "parent_tool_use_id": None,
                                 "message": {"content": [{"type": "text", "text": "hi"}]}},
                                {"type": "result", "parent_tool_use_id": None, "num_turns": 1},
                            ):
                                self.seq += 1
                                for q in list(self._subs):
                                    q.put_nowait({**ev, "seq": self.seq})
                        asyncio.get_running_loop().create_task(_go())
                        return 1

                class LegacyBroker:
                    def __init__(self):
                        self.sessions = {}
                        self.n = 0

                    async def start_session(self, agent, session_id=None, resume=False,
                                            provider=None, model=None, effort=None):
                        if session_id and session_id in self.sessions:
                            return self.sessions[session_id]
                        self.n += 1
                        s = MinimalSession(f"leg-{self.n}", agent, provider or "claude-code")
                        self.sessions[s.id] = s
                        return s

                leg_broker = LegacyBroker()
                leg_server = broker_mod.Server.__new__(broker_mod.Server)
                leg_server.broker = leg_broker
                leg_server.threads = engine_mod.ThreadEngine(leg_broker)
                leg_server.threads.handoffs.closed = True

                _, t_leg = await call(leg_server, "POST", "/v1/threads",
                                      {"persona": "ada", "title": "Legacy fallback"})
                tid_leg = t_leg["id"]
                await call(leg_server, "POST", f"/v1/threads/{tid_leg}/messages", {"text": "one"})
                await settle(leg_server, tid_leg)
                leg1 = leg_broker.sessions[threads.session_for(tid_leg, "ada")["session_id"]]
                leg1.turns = [{"context": {"used": 175_000, "window": 1_000_000}}]
                await call(leg_server, "POST", f"/v1/threads/{tid_leg}/messages", {"text": "two"})
                await settle(leg_server, tid_leg)
                leg2 = leg_broker.sessions[threads.session_for(tid_leg, "ada")["session_id"]]
                check("fallback: ThreadEngine closes old session when host did not",
                      (leg2.id != leg1.id, leg1.state, leg1.stopped_with),
                      (True, "exited", ["superseded"]))
                leg_server.threads.stop_all_tails()
            finally:
                server.threads.stop_all_tails()
                listener.cancel()
                await asyncio.gather(listener, return_exceptions=True)
                for s in list(host.live()):
                    await s.stop()


try:
    asyncio.run(asyncio.wait_for(main(), 30))
finally:
    shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
