#!/usr/bin/env python3
"""Verify provider-equal MCP thread context, token-free scoped plugin cards on
plugin-gateway, cross-surface SSE sync, and auto-resume across all four
providers (claude-code, codex, antigravity, opencode)."""

from __future__ import annotations

import asyncio
import http.client
import importlib.machinery
import importlib.util
import json
import os
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

AGENTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AGENTS / "lib"))

import loam_antigravity_wake as agy_wake  # noqa: E402
import loam_broker as cfg  # noqa: E402
import loam_cards as cards  # noqa: E402
import loam_codex_wake as codex_wake  # noqa: E402
import loam_config as lc  # noqa: E402
import loam_contributions as contributions  # noqa: E402
import loam_opencode_wake as oc_wake  # noqa: E402
import loam_plugin_servers as pservers  # noqa: E402
import loam_plugins as plugins_mod  # noqa: E402
import loam_provider_session as psess  # noqa: E402
import loam_session_host as shost  # noqa: E402
import loam_thread_engine as engine_mod  # noqa: E402
import loam_threads as threads  # noqa: E402
import loam_waiters as waiters  # noqa: E402

fails = 0


def check(label: str, cond: bool, detail: str = "") -> None:
    global fails
    fails += not cond
    print(f"{'PASS' if cond else 'FAIL'}  {label}{'' if cond else '  | ' + detail}")


def _load_script(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _http_req(port: int, method: str, path: str, body: dict | None = None,
              headers: dict[str, str] | None = None) -> tuple[int, dict]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    hdrs = dict(headers or {})
    raw = None
    if body is not None:
        raw = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    try:
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(data) if data.strip() else {}
        except ValueError:
            parsed = {"_raw": data}
        return int(resp.status), parsed
    finally:
        conn.close()


def _setup_persona(name: str, provider: str) -> Path:
    ws = threads.AI_LABS / name
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "agent.json").write_text(json.dumps({
        "name": name.title(),
        "provider": provider,
    }) + "\n", encoding="utf-8")
    (ws / "CLAUDE.md").write_text(f"# {name.title()}\n", encoding="utf-8")
    return ws


def _setup_demo_plugin(pid: str) -> Path:
    folder = lc.PLUGINS / pid
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "PLUGIN.md").write_text(
        f"---\n"
        f"id: {pid}\n"
        f"name: {pid.title()}\n"
        f"version: 0.1.0\n"
        f"api: 0\n"
        f"kind: extension\n"
        f"default_on: true\n"
        f"server:\n"
        f"  run: python3 server.py\n"
        f"contributes:\n"
        f"  agent.tool:\n"
        f"    - name: {pid}\n"
        f"      run: python3 tool.py\n"
        f"      lanes: [persona]\n"
        f"---\n"
        f"Demo plugin {pid}.\n",
        encoding="utf-8",
    )
    return folder


def main() -> int:
    prov = _load_script("provision_cards_test", AGENTS / "bin" / "provision")
    gw = _load_script("plugin_gateway_cards_test", AGENTS / "bin" / "plugin-gateway")
    bmod = _load_script("session_broker_cards_test", AGENTS / "bin" / "session-broker")

    # Prepare 4 personas (one per provider) + 2 plugins
    plugins_mod.CONTRIBUTIONS_FOLLOW = False
    _setup_demo_plugin("alpha")
    _setup_demo_plugin("beta")
    plugins_mod.set_on("alpha", True)
    plugins_mod.set_on("beta", True)
    provider_personas = {
        "claude-code": "ada",
        "codex": "ben",
        "antigravity": "cora",
        "opencode": "dev",
    }
    for engine, who in provider_personas.items():
        ws = _setup_persona(who, engine)
        # Provision all 4 provider configs for each persona with a stale env var
        # set during render to confirm render-time leakage never occurs.
        old_tid = os.environ.get("LOAM_THREAD_ID")
        old_wake = os.environ.get("LOAM_WAKE")
        os.environ["LOAM_THREAD_ID"] = "t-render-should-not-leak"
        os.environ["LOAM_WAKE"] = "engineer:render-should-not-leak"
        try:
            mcp_doc = prov.mcp_config(who, ws)
            (ws / ".mcp.json").write_text(json.dumps(mcp_doc, indent=2) + "\n", encoding="utf-8")
            (ws / ".codex").mkdir(exist_ok=True)
            (ws / ".codex" / "config.toml").write_text(prov.codex_config(who, ws), encoding="utf-8")
            (ws / ".agents").mkdir(exist_ok=True)
            (ws / ".agents" / "mcp_config.json").write_text(
                json.dumps(prov.antigravity_mcp(who, ws), indent=2) + "\n", encoding="utf-8"
            )
            (ws / ".opencode").mkdir(exist_ok=True)
            (ws / ".opencode" / "opencode.json").write_text(prov.opencode_config(who, ws), encoding="utf-8")
        finally:
            if old_tid is None:
                os.environ.pop("LOAM_THREAD_ID", None)
            else:
                os.environ["LOAM_THREAD_ID"] = old_tid
            if old_wake is None:
                os.environ.pop("LOAM_WAKE", None)
            else:
                os.environ["LOAM_WAKE"] = old_wake

    # 1. Verify rendered configs across all 4 providers
    ada_ws = threads.AI_LABS / "ada"
    codex_doc = tomllib.loads((ada_ws / ".codex" / "config.toml").read_text(encoding="utf-8"))
    alpha_codex = codex_doc["mcp_servers"]["alpha"]
    check("Codex config forwards LOAM_THREAD_ID/LOAM_SESSION_ID/LOAM_AGENT/LOAM_WAKE to plugin MCP servers",
          all(v in alpha_codex.get("env_vars", [])
              for v in ("LOAM_THREAD_ID", "LOAM_SESSION_ID", "LOAM_AGENT", "LOAM_WAKE"))
          and alpha_codex["env"].get("LOAM_PLUGIN_CARDS_URL") == pservers.cards_url("alpha"),
          repr(alpha_codex))

    agy_doc = json.loads((ada_ws / ".agents" / "mcp_config.json").read_text(encoding="utf-8"))
    alpha_agy_env = agy_doc["mcpServers"]["alpha"]["env"]
    check("Antigravity mcp_config exposes LOAM_PLUGIN_CARDS_URL and never freezes LOAM_THREAD_ID/LOAM_WAKE",
          alpha_agy_env.get("LOAM_PLUGIN_CARDS_URL") == pservers.cards_url("alpha")
          and "LOAM_THREAD_ID" not in alpha_agy_env
          and "LOAM_WAKE" not in alpha_agy_env,
          repr(alpha_agy_env))

    oc_doc = json.loads((ada_ws / ".opencode" / "opencode.json").read_text(encoding="utf-8"))
    alpha_oc_env = oc_doc["mcp"]["servers"]["alpha"]["environment"]
    check("OpenCode config exposes LOAM_PLUGIN_CARDS_URL and never freezes LOAM_THREAD_ID/LOAM_WAKE",
          alpha_oc_env.get("LOAM_PLUGIN_CARDS_URL") == pservers.cards_url("alpha")
          and "LOAM_THREAD_ID" not in alpha_oc_env
          and "LOAM_WAKE" not in alpha_oc_env,
          repr(alpha_oc_env))

    srv_env = pservers.environment("alpha", {"folder": lc.PLUGINS / "alpha"}, 9101)
    check("Plugin server environment includes LOAM_PLUGIN_CARDS_URL scoped to plugin id",
          srv_env.get("LOAM_PLUGIN_CARDS_URL") == "http://127.0.0.1:8933/v1/plugin-cards/alpha",
          repr(srv_env.get("LOAM_PLUGIN_CARDS_URL")))

    # 2. Verify wake/cron environments cleanly omit LOAM_THREAD_ID across all providers
    polluted = {**os.environ, "LOAM_THREAD_ID": "t-should-be-stripped", "LOAM_SESSION_ID": "sess-old"}
    for label, env_fn in (
        ("codex wake", codex_wake.env_for_lane),
        ("antigravity wake", agy_wake.env_for_lane),
        ("opencode wake", oc_wake.env_for_lane),
    ):
        cleaned = env_fn(polluted)
        check(f"{label} strips LOAM_THREAD_ID and LOAM_SESSION_ID",
              "LOAM_THREAD_ID" not in cleaned and "LOAM_SESSION_ID" not in cleaned,
              repr({k: cleaned.get(k) for k in ("LOAM_THREAD_ID", "LOAM_SESSION_ID")}))

    # 3. Verify Session._apply_thread_env + SessionHost thread binding/switching across all 4 providers
    async def test_provider_env_and_switching():
        captured: list[tuple[str, dict]] = []

        class _FakeProc:
            def __init__(self, *, agy_stream: bool = False):
                self.pid = 424242
                self.returncode = None
                self._closed = asyncio.Event()
                self._lines = (
                    [(json.dumps({"event": "init", "init": {
                        "conversation_id": "conv-fake", "model": "gemini-x", "tools": [],
                    }}) + "\n").encode("utf-8")]
                    if agy_stream else []
                )
                self._agy_stream = agy_stream
                self.stdin = SimpleNamespace(
                    write=lambda _b: None, drain=self._noop, close=self._close)
                self.stdout = SimpleNamespace(readline=self._readline)
                self.stderr = SimpleNamespace(readline=self._eof)

            def _close(self):
                self.returncode = 0
                self._closed.set()

            async def _noop(self):
                return None

            async def _readline(self):
                if self._lines:
                    return self._lines.pop(0)
                if self._agy_stream:
                    await self._closed.wait()
                return b""

            async def _eof(self):
                return b""

            def terminate(self):
                self.returncode = 0
                self._closed.set()

            def kill(self):
                self.returncode = -9
                self._closed.set()

            async def wait(self):
                if self.returncode is None:
                    self.returncode = 0
                self._closed.set()
                return self.returncode

        orig_exec = asyncio.create_subprocess_exec
        orig_agy_login = psess.agy.login_state
        orig_oc_login = psess.opencode.login_state
        orig_codex_trust = psess.codex.write_trust
        orig_codex_instr = psess.codex.write_instructions
        orig_codex_models = psess.codex.write_models
        orig_oc_instr = psess.opencode.write_instructions

        async def fake_exec(*args, **kwargs):
            captured.append((str(args[0]), dict(kwargs.get("env") or {})))
            return _FakeProc(agy_stream="--input-format" in args)

        psess.agy.login_state = lambda: {"connected": True, "reason": None, "models": []}
        psess.opencode.login_state = lambda: {"connected": True, "reason": None}
        psess.codex.write_trust = lambda *a, **k: None
        psess.codex.write_instructions = lambda *a, **k: None
        psess.codex.write_models = lambda *a, **k: None
        psess.opencode.write_instructions = lambda *a, **k: None
        asyncio.create_subprocess_exec = fake_exec

        # Patch Codex JSON-RPC handshake and OpenCode HTTP/SSE handshake on classes
        orig_codex_req = psess.CodexSession.request
        orig_codex_not = psess.CodexSession.notify
        orig_oc_http_sync = psess.OpenCodeSession._http_sync
        orig_oc_sse = psess.OpenCodeSession._sse_reader_thread

        async def fake_codex_req(self, method, params=None):
            if method == "thread/start":
                return {"thread": {"id": f"codex-thr-{self.id[:6]}"}}
            if method == "thread/resume":
                return {"thread": {"id": self.thread_id or f"codex-thr-{self.id[:6]}"}}
            return {"data": []}

        async def fake_codex_not(self, method, params=None):
            return None

        def fake_oc_http_sync(self, method, path, body=None, timeout=10.0):
            if path == "/api/info":
                return 200, {"data": {"version": "2.5.1"}}
            if path == "/api/agent":
                return 200, {"data": [{"id": psess.opencode.PERSONA_AGENT}]}
            if path == "/api/mcp":
                return 200, {"data": []}
            if path == "/api/session" and method == "POST":
                return 200, {"data": {"id": f"oc-sess-{self.id[:6]}"}}
            return 200, {"data": {}}

        def fake_oc_sse(self, loop, queue, stop_ev, ready_ev):
            loop.call_soon_threadsafe(ready_ev.set)

        psess.CodexSession.request = fake_codex_req
        psess.CodexSession.notify = fake_codex_not
        psess.OpenCodeSession._http_sync = fake_oc_http_sync
        psess.OpenCodeSession._sse_reader_thread = fake_oc_sse

        try:
            host = shost.SessionHost()
            # Exercise all 4 providers starting with loam_thread_id
            for engine, who in provider_personas.items():
                captured.clear()
                tid = f"t-{engine}-1"
                sess = await host.start_session(who, provider=engine, loam_thread_id=tid)
                check(f"{engine}: spawns with LOAM_THREAD_ID={tid}, LOAM_AGENT={who}, LOAM_SESSION_ID",
                      len(captured) >= 1
                      and captured[-1][1].get("LOAM_THREAD_ID") == tid
                      and captured[-1][1].get("LOAM_AGENT") == who
                      and captured[-1][1].get("LOAM_SESSION_ID") == sess.id
                      and "LOAM_WAKE" not in captured[-1][1],
                      repr(captured[-1][1] if captured else "no spawn"))

                # Thread switch / rebind: never stale on any provider!
                captured.clear()
                tid2 = f"t-{engine}-2"
                sess._turn_active = False
                sess2 = await host.start_session(who, sess.id, resume=True, provider=engine, loam_thread_id=tid2)
                check(f"{engine}: rebinding session to {tid2} delivers updated LOAM_THREAD_ID (never stale)",
                      len(captured) >= 1
                      and captured[-1][1].get("LOAM_THREAD_ID") == tid2,
                      repr(captured[-1][1].get("LOAM_THREAD_ID") if captured else "no respawn"))

                # Cleanly stop session
                await sess2.stop(reason="test")

            # Threadless session cleanly omits LOAM_THREAD_ID even if parent env had one
            os.environ["LOAM_THREAD_ID"] = "t-parent-leak"
            try:
                captured.clear()
                s_none = await host.start_session("ada", provider="claude-code")
                check("threadless session strips inherited LOAM_THREAD_ID",
                      len(captured) >= 1 and "LOAM_THREAD_ID" not in captured[-1][1],
                      repr(captured[-1][1].get("LOAM_THREAD_ID") if captured else "none"))
                await s_none.stop(reason="test")
            finally:
                os.environ.pop("LOAM_THREAD_ID", None)
        finally:
            asyncio.create_subprocess_exec = orig_exec
            psess.agy.login_state = orig_agy_login
            psess.opencode.login_state = orig_oc_login
            psess.codex.write_trust = orig_codex_trust
            psess.codex.write_instructions = orig_codex_instr
            psess.codex.write_models = orig_codex_models
            psess.opencode.write_instructions = orig_oc_instr
            psess.CodexSession.request = orig_codex_req
            psess.CodexSession.notify = orig_codex_not
            psess.OpenCodeSession._http_sync = orig_oc_http_sync
            psess.OpenCodeSession._sse_reader_thread = orig_oc_sse

    asyncio.run(test_provider_env_and_switching())

    # 4. Token-free plugin cards via plugin-gateway + strict isolation + SSE sync +
    #    double-tap idempotency + auto-resume across ALL FOUR providers!
    async def test_gateway_cards_and_auto_resume():
        # Set up real session-broker HTTP server and real plugin-gateway HTTP server
        token = "test-broker-secret-token"
        cfg.TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
        cfg.TOKEN_PATH.write_text(token + "\n", encoding="utf-8")

        broker = bmod.Broker()
        broker.token = token
        broker_srv = bmod.Server(broker)

        # Track actual run_turn -> start_session calls across all 4 providers!
        resumed_calls: list[dict] = []

        class _AutoFakeSession:
            def __init__(self, agent: str, sid: str, provider: str, loam_thread_id: str | None):
                self.id = sid
                self.agent = agent
                self.provider = provider
                self.loam_thread_id = loam_thread_id
                self.model = None
                self.effort = None
                self.state = "running"
                self.seq = 0
                self.incarnation = f"inc-{sid[:6]}"
                self.last_activity = 0.0
                self.subscribers = set()
                self.pending = {}
                self.background_tasks = []
                self.STEERS = False
                self.title = None
                self.title_source = None
                self.tell_time = False
                self.idle_timeout_s = 0
                self._events = []

            def save(self):
                pass

            def status(self):
                return "idle"

            def busy(self):
                return False

            def is_live(self):
                return True

            def working_behind(self):
                return False

            def watch(self, q):
                self.subscribers.add(q)

            def unwatch(self, q):
                self.subscribers.discard(q)

            def replay(self, since=0):
                return [e for e in self._events if e.get("seq", 0) > since]

            async def dispatch(self, dispatch_id, text, attachments=None, *, steer=False):
                self.seq += 1
                ev_user = {"seq": self.seq, "type": "broker.user_message", "dispatch_id": dispatch_id, "text": text}
                self._events.append(ev_user)
                self.seq += 1
                ev_msg = {
                    "seq": self.seq, "type": "assistant",
                    "message": {"content": [{"type": "text", "text": f"Resumed on {self.provider} for {self.loam_thread_id}!"}]},
                }
                self._events.append(ev_msg)
                self.seq += 1
                ev_res = {"seq": self.seq, "type": "result", "subtype": "success", "is_error": False,
                          "result": f"Resumed on {self.provider} for {self.loam_thread_id}!"}
                self._events.append(ev_res)
                for q in list(self.subscribers):
                    for ev in (ev_user, ev_msg, ev_res):
                        q.put_nowait(ev)
                resumed_calls.append({
                    "agent": self.agent,
                    "provider": self.provider,
                    "loam_thread_id": self.loam_thread_id,
                    "prompt": text,
                })
                return ev_user["seq"]

        async def fake_start_session(agent, session_id=None, resume=False, provider=None,
                                     model=None, effort=None, loam_thread_id=None):
            sid = session_id or f"sid-{agent}-{provider}"
            sess = _AutoFakeSession(agent, sid, provider or "claude-code", loam_thread_id)
            broker.sessions[sid] = sess
            return sess

        broker.start_session = fake_start_session

        b_server = await asyncio.start_server(broker_srv.handle, "127.0.0.1", 0)
        b_port = b_server.sockets[0].getsockname()[1]

        old_burl = os.environ.get("LOAM_BROKER_URL")
        old_btok = os.environ.get("LOAM_BROKER_TOKEN_FILE")
        os.environ["LOAM_BROKER_URL"] = f"http://127.0.0.1:{b_port}"
        os.environ["LOAM_BROKER_TOKEN_FILE"] = str(cfg.TOKEN_PATH)

        sup = gw.GatewaySupervisor(managed_fn=lambda: False)
        g_server = await asyncio.start_server(
            lambda r, w: gw.handle(r, w, supervisor=sup), "127.0.0.1", 0
        )
        g_port = g_server.sockets[0].getsockname()[1]

        try:
            # --- Part A: Token-free CRUD + strict cross-plugin isolation ---
            meta_iso = threads.create("ada", "Isolation test thread")
            tid_iso = meta_iso["id"]

            # Create as alpha (no broker token!)
            st_c, body_c = await asyncio.to_thread(
                _http_req, g_port, "POST", "/v1/plugin-cards/alpha",
                {
                    "external_id": "op-1",
                    "thread_id": tid_iso,
                    "persona": "ada",
                    "title": "Approve alpha action",
                    "kicker": "Alpha · Approval",
                    "html": "<div class='ask'>Approve alpha?</div>",
                    "callback_url": "/x/alpha/api/callback",
                    "notify": False,
                },
            )
            check("plugin alpha creates card via gateway without broker token",
                  st_c == 201 and body_c["card"]["plugin"] == "alpha" and body_c["card"]["id"].startswith("pc-"),
                  repr((st_c, body_c)))
            alpha_cid = body_c["card"]["id"]

            # Dedupe by (plugin, external_id)
            st_dup, body_dup = await asyncio.to_thread(
                _http_req, g_port, "POST", "/v1/plugin-cards/alpha",
                {"external_id": "op-1", "html": "<div class='ask'>Updated alpha?</div>", "notify": False},
            )
            check("gateway dedupes by (plugin, external_id)",
                  st_dup == 201 and body_dup["card"]["id"] == alpha_cid
                  and "Updated alpha?" in body_dup["card"]["html"],
                  repr((st_dup, body_dup)))

            # Create as beta
            st_b, body_b = await asyncio.to_thread(
                _http_req, g_port, "POST", "/v1/plugin-cards/beta",
                {"external_id": "op-b1", "html": "<div class='ask'>Beta card</div>", "notify": False},
            )
            beta_cid = body_b["card"]["id"]
            check("plugin beta creates its own card", st_b == 201 and body_b["card"]["plugin"] == "beta")

            # Alpha lists only alpha's cards
            st_la, body_la = await asyncio.to_thread(_http_req, g_port, "GET", "/v1/plugin-cards/alpha")
            check("alpha list returns only alpha cards (no beta, no inline)",
                  st_la == 200 and [c["id"] for c in body_la["cards"]] == [alpha_cid],
                  repr((st_la, body_la)))

            # Beta CANNOT spoof, list, get, patch, resolve, close, or delete alpha's card
            st_spoof, _ = await asyncio.to_thread(
                _http_req, g_port, "POST", "/v1/plugin-cards/beta",
                {"plugin": "alpha", "html": "<p>spoof</p>", "notify": False},
            )
            st_cb_spoof, _ = await asyncio.to_thread(
                _http_req, g_port, "POST", "/v1/plugin-cards/beta",
                {"html": "<p>spoof cb</p>", "callback_url": "/x/alpha/steal", "notify": False},
            )
            st_q_spoof, _ = await asyncio.to_thread(
                _http_req, g_port, "GET", "/v1/plugin-cards/beta?plugin=alpha"
            )
            st_get_x, _ = await asyncio.to_thread(
                _http_req, g_port, "GET", f"/v1/plugin-cards/beta/{alpha_cid}"
            )
            st_patch_x, _ = await asyncio.to_thread(
                _http_req, g_port, "PATCH", f"/v1/plugin-cards/beta/{alpha_cid}",
                {"title": "Hijacked"},
            )
            st_res_x, _ = await asyncio.to_thread(
                _http_req, g_port, "POST", f"/v1/plugin-cards/beta/{alpha_cid}/resolve",
                {"status": "answered", "summary": "Hijacked"},
            )
            st_del_x, _ = await asyncio.to_thread(
                _http_req, g_port, "DELETE", f"/v1/plugin-cards/beta/{alpha_cid}"
            )
            check("cross-plugin card read/mutate/spoof rejected with 403",
                  all(s == 403 for s in (st_spoof, st_cb_spoof, st_q_spoof, st_get_x, st_patch_x, st_res_x, st_del_x)),
                  repr((st_spoof, st_cb_spoof, st_q_spoof, st_get_x, st_patch_x, st_res_x, st_del_x)))

            # Browser Origin / non-loopback Host rejected with 403
            st_origin, _ = await asyncio.to_thread(
                _http_req, g_port, "GET", "/v1/plugin-cards/alpha",
                headers={"Origin": "https://evil.example"},
            )
            st_host, _ = await asyncio.to_thread(
                _http_req, g_port, "GET", "/v1/plugin-cards/alpha",
                headers={"Host": "evil.example"},
            )
            check("gateway rejects browser Origin and non-loopback Host on plugin-cards with 403",
                  st_origin == 403 and st_host == 403, repr((st_origin, st_host)))

            # Alpha can update, close, reopen, delete its own card
            st_pa, body_pa = await asyncio.to_thread(
                _http_req, g_port, "PATCH", f"/v1/plugin-cards/alpha/{alpha_cid}",
                {"title": "Renamed alpha"},
            )
            st_cl, body_cl = await asyncio.to_thread(
                _http_req, g_port, "POST", f"/v1/plugin-cards/alpha/{alpha_cid}/close", {}
            )
            st_re, body_re = await asyncio.to_thread(
                _http_req, g_port, "POST", f"/v1/plugin-cards/alpha/{alpha_cid}/reopen", {}
            )
            st_db, _ = await asyncio.to_thread(
                _http_req, g_port, "DELETE", f"/v1/plugin-cards/beta/{beta_cid}"
            )
            check("plugin can patch/close/reopen/delete its own cards via gateway",
                  st_pa == 200 and body_pa["card"]["title"] == "Renamed alpha"
                  and st_cl == 200 and body_cl["card"]["closed"] is True
                  and st_re == 200 and body_re["card"]["closed"] is False
                  and st_db == 200,
                  repr((st_pa, st_cl, st_re, st_db)))

            # --- Part B: Auto-resume + SSE sync + double-tap idempotency across ALL 4 providers ---
            for engine, who in provider_personas.items():
                resumed_calls.clear()
                tmeta = threads.create(who, f"Approval test ({engine})")
                tid = tmeta["id"]
                threads.update(tid, engines={who: engine})
                # Multi-agent check: add a second member to prove target_persona stays pinned to `who`
                other = next(p for p in provider_personas.values() if p != who)
                threads.update(tid, add=[other])

                thread_q = broker_srv.threads.listen(tid)
                list_q = broker_srv.threads.listen_list()
                try:
                    secret_note = f"INTERNAL_RESUME_{engine}: retry calendar_update_event now."
                    st_new, body_new = await asyncio.to_thread(
                        _http_req, g_port, "POST", "/v1/plugin-cards/alpha",
                        {
                            "external_id": f"cal-{engine}",
                            "thread_id": tid,
                            "persona": who,
                            "title": f"Update Calendar event ({engine})",
                            "kicker": "Google Calendar · Approval",
                            "html": "<div class='ask'>Allow update?</div>",
                            "notify": False,
                            "resume": {
                                "persona": who,
                                "prompt": secret_note,
                                "post_receipt": True,
                                "wake": True,
                                "on_statuses": ["answered"],
                            },
                        },
                    )
                    cid = body_new["card"]["id"]
                    check(f"{engine}: created pending card with has_resume=True",
                          st_new == 201 and body_new["card"].get("has_resume") is True
                          and "resume" not in body_new["card"],
                          repr((st_new, body_new)))

                    # Drain creation SSE events
                    while not thread_q.empty():
                        thread_q.get_nowait()
                    while not list_q.empty():
                        list_q.get_nowait()

                    # Concurrent double-tap resolve (simulates Settings + thread or fast double-click)!
                    # Include @other in summary to verify card_receipt target_persona is NOT hijacked.
                    res_payload = {
                        "status": "answered",
                        "summary": f"Approved calendar edit with @{other}",
                        "kind": "approve",
                    }
                    r1, r2 = await asyncio.gather(
                        asyncio.to_thread(_http_req, g_port, "POST", f"/v1/plugin-cards/alpha/{cid}/resolve", res_payload),
                        asyncio.to_thread(_http_req, g_port, "POST", f"/v1/plugin-cards/alpha/{cid}/resolve", res_payload),
                    )
                    statuses = sorted([r1[0], r2[0]])
                    ok_body = r1[1] if r1[0] == 200 else r2[1]
                    check(f"{engine}: concurrent double-tap resolves once (200) and rejects duplicate (409)",
                          statuses == [200, 409] and ok_body.get("woke") is True,
                          repr((statuses, r1[1], r2[1])))

                    # Wait for the scheduled turn to run through ThreadEngine on `engine`
                    for _ in range(60):
                        if resumed_calls:
                            break
                        await asyncio.sleep(0.05)

                    # Collect SSE events on BOTH thread and global list streams
                    t_events = []
                    while not thread_q.empty():
                        t_events.append(thread_q.get_nowait())
                    l_events = []
                    while not list_q.empty():
                        l_events.append(list_q.get_nowait())

                    has_t_sse = any(
                        e.get("type") == "card.updated"
                        and (e.get("card") or {}).get("id") == cid
                        and (e.get("card") or {}).get("status") == "answered"
                        and e.get("pending_cards") == []
                        for e in t_events
                    )
                    has_l_sse = any(
                        e.get("type") == "card.updated"
                        and (e.get("card") or {}).get("id") == cid
                        and (e.get("card") or {}).get("status") == "answered"
                        for e in l_events
                    )
                    check(f"{engine}: resolve syncs BOTH thread and global SSE streams",
                          has_t_sse and has_l_sse,
                          repr((len(t_events), len(l_events))))

                    md_text = threads.record_path(tid).read_text(encoding="utf-8")
                    check(f"{engine}: auto-resumes target persona on {engine} with private prompt hidden from Markdown",
                          len(resumed_calls) == 1
                          and resumed_calls[0]["agent"] == who
                          and resumed_calls[0]["provider"] == engine
                          and resumed_calls[0]["loam_thread_id"] == tid
                          and secret_note in resumed_calls[0]["prompt"]
                          and secret_note not in md_text
                          and f"✓ Approved calendar edit with @{other}" in md_text,
                          repr((resumed_calls, md_text[-200:])))
                finally:
                    broker_srv.threads.unlisten(tid, thread_q)
                    broker_srv.threads.unlisten_list(list_q)

            # Silent resume (post_receipt=False, wake=True): wakes without visible receipt line
            resumed_calls.clear()
            tmeta_s = threads.create("cora", "Silent resume test")
            tid_s = tmeta_s["id"]
            threads.update(tid_s, engines={"cora": "antigravity"})
            _, body_s = await asyncio.to_thread(
                _http_req, g_port, "POST", "/v1/plugin-cards/alpha",
                {
                    "external_id": "silent-1",
                    "thread_id": tid_s,
                    "persona": "cora",
                    "title": "Silent approval",
                    "html": "<div class='ask'>Approve silently?</div>",
                    "notify": False,
                    "resume": {
                        "persona": "cora",
                        "prompt": "SILENT_CONTINUE_TOKEN",
                        "post_receipt": False,
                        "wake": True,
                    },
                },
            )
            st_sr, body_sr = await asyncio.to_thread(
                _http_req, g_port, "POST", f"/v1/plugin-cards/alpha/{body_s['card']['id']}/resolve",
                {"status": "answered", "summary": "Silent OK"},
            )
            for _ in range(60):
                if resumed_calls:
                    break
                await asyncio.sleep(0.05)
            check("silent auto-resume wakes agent without posting visible receipt",
                  st_sr == 200 and body_sr.get("woke") is True and "message" not in body_sr
                  and len(resumed_calls) == 1
                  and resumed_calls[0]["agent"] == "cora"
                  and "SILENT_CONTINUE_TOKEN" in resumed_calls[0]["prompt"],
                  repr((st_sr, body_sr, resumed_calls)))
        finally:
            g_server.close()
            await g_server.wait_closed()
            b_server.close()
            await b_server.wait_closed()
            if old_burl is None:
                os.environ.pop("LOAM_BROKER_URL", None)
            else:
                os.environ["LOAM_BROKER_URL"] = old_burl
            if old_btok is None:
                os.environ.pop("LOAM_BROKER_TOKEN_FILE", None)
            else:
                os.environ["LOAM_BROKER_TOKEN_FILE"] = old_btok

    asyncio.run(test_gateway_cards_and_auto_resume())

    print(f"\n{'OK' if not fails else 'FAILED'}: {fails} failure(s)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
