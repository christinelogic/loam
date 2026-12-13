#!/usr/bin/env python3
"""Translate provider stream fixtures and check login state without starting a turn."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import loam_antigravity as agy  # noqa: E402
import loam_broker as cfg  # noqa: E402
import loam_codex as codex  # noqa: E402
import loam_config as lc  # noqa: E402
import loam_threads as threads  # noqa: E402

# CLI 1.5.3 unauthenticated response with piped stdin.
UNAUTH = {"event": "result", "result": {
    "conversation_id": "", "status": "ERROR", "response": "",
    "error": "authentication failed or timed out", "duration_seconds": 0,
    "num_turns": 0, "usage": {"input_tokens": 0, "output_tokens": 0,
                              "thinking_tokens": 0, "cache_read_tokens": 0,
                              "total_tokens": 0},
    "finished_reason": "error"}}


def test_translation() -> None:
    t = agy.Translator("s1")
    events = []
    for line in [
        {"event": "init", "init": {"cwd": "/w", "tools": ["run_command"],
                                   "permission_mode": "always-proceed",
                                   "model": "gemini-x"}},
        {"event": "step_update", "conversation_id": "c9", "step_index": 0,
         "state": "DONE", "step_type": "user_input"},
        {"event": "step_update", "conversation_id": "c9", "step_index": 1,
         "state": "ACTIVE", "step_type": "tool", "tool_name": "run_command",
         "tool_info": {"args": {"command": "ls"}}},
        {"event": "step_update", "conversation_id": "c9", "step_index": 1,
         "state": "DONE", "step_type": "tool", "tool_name": "run_command",
         "tool_info": {"args": {"command": "ls"}, "output": "a\nb"}},
        {"event": "step_update", "conversation_id": "c9", "step_index": 2,
         "state": "ACTIVE", "step_type": "agent_response", "text_delta": "Hel"},
        {"event": "step_update", "conversation_id": "c9", "step_index": 2,
         "state": "DONE", "step_type": "agent_response", "text_delta": "lo"},
        {"event": "result", "result": {"conversation_id": "c9",
                                       "status": "SUCCESS", "response": "Hello",
                                       "duration_seconds": 1.5, "num_turns": 1,
                                       "usage": {"input_tokens": 10}}},
    ]:
        events += t.feed(line)
    kinds = [e["type"] for e in events]
    assert kinds[0] == "system" and events[0]["subtype"] == "init", kinds
    calls = [b for e in events if e["type"] == "assistant"
             for b in e["message"]["content"] if b["type"] == "tool_use"]
    assert calls == [{"type": "tool_use", "id": "agy-1", "name": "run_command",
                      "input": {"command": "ls"}}], calls
    results = [b for e in events if e["type"] == "user"
               for b in e["message"]["content"]]
    assert results[0]["content"] == "a\nb", results
    deltas = "".join(e["event"]["delta"]["text"] for e in events
                     if e["type"] == "stream_event"
                     and e["event"]["type"] == "content_block_delta")
    assert deltas == "Hello", deltas
    texts = [b["text"] for e in events if e["type"] == "assistant"
             for b in e["message"]["content"] if b["type"] == "text"]
    assert texts == ["Hello"], texts
    last = events[-1]
    assert last["type"] == "result" and last["subtype"] == "success"
    assert last["is_error"] is False and last["duration_ms"] == 1500
    assert t.conversation_id == "c9"
    assert all(e["session_id"] == "s1" for e in events)


def test_unauthenticated_result() -> None:
    [res] = agy.Translator("s2").feed(UNAUTH)
    assert res["is_error"] and res["subtype"] == "error_during_execution"
    assert res["result"] == "authentication failed or timed out"
    assert agy.is_poisoned_result(res) is False


def test_turn_duration_uses_turn_clock() -> None:
    import time
    # A resumed Antigravity turn's result.duration_seconds spans from conversation
    # creation (days ago); Translator with started_at reports this turn's span.
    t = agy.Translator("s3", started_at=time.monotonic() - 0.25)
    [res] = t.feed({"event": "result", "result": {
        "conversation_id": "c9", "status": "SUCCESS", "response": "ok",
        "duration_seconds": 316107.5, "num_turns": 4, "usage": {"input_tokens": 1},
    }})
    assert 150 <= res["duration_ms"] < 5000, res["duration_ms"]


def test_error_classification_and_poisoning() -> None:
    assert agy.is_not_found_error("NOT_FOUND (code 404): Requested entity was not found.")
    assert agy.is_not_found_error('conversation "abc" not found')
    assert not agy.is_not_found_error("authentication failed or timed out")

    # Interrupted error text maps to error_interrupted and does not poison the conversation.
    [interrupted] = agy.Translator("s4").feed({"event": "result", "result": {
        "conversation_id": "c9", "status": "ERROR", "error": "interrupted",
        "duration_seconds": 1.0, "num_turns": 3,
    }})
    assert interrupted["subtype"] == "error_interrupted", interrupted
    assert agy.is_poisoned_result(interrupted) is False

    # A terminal execution error on a conversation poisons future resumptions.
    [not_found] = agy.Translator("s5").feed({"event": "result", "result": {
        "conversation_id": "c9", "status": "ERROR",
        "error": "NOT_FOUND (code 404): Requested entity was not found.",
        "duration_seconds": 138.2, "num_turns": 1,
    }})
    assert not_found["subtype"] == "error_during_execution"
    assert agy.is_poisoned_result(not_found) is True


def test_session_records_poisoned_and_turn_duration() -> None:
    import asyncio
    import time
    import loam_provider_session as ps  # noqa: PLC0415

    with tempfile.TemporaryDirectory() as tmp:
        saved_dir = cfg.SESSION_DIR
        cfg.SESSION_DIR = Path(tmp)
        try:
            sess = ps.AntigravitySession("alpha", session_id="s-agy-test")
            sess._agy = agy.Translator(sess.id, started_at=time.monotonic() - 0.15)
            asyncio.run(sess._handle({"event": "result", "result": {
                "conversation_id": "conv-bad", "status": "ERROR",
                "error": "NOT_FOUND (code 404): Requested entity was not found.",
                "duration_seconds": 316107.5, "num_turns": 4,
                "usage": {"input_tokens": 10},
            }}))
            assert sess.thread_id == "conv-bad"
            last = sess.turns[-1]
            assert 50 <= last["duration_ms"] < 5000, last["duration_ms"]
            assert last.get("poisoned") is True, last
            assert "NOT_FOUND" in (last.get("error") or ""), last
            assert sess._conversation_poisoned("conv-bad") is True

            # An interrupted turn does not mark the conversation poisoned.
            sess2 = ps.AntigravitySession("alpha", session_id="s-agy-int")
            sess2._agy = agy.Translator(sess2.id, started_at=time.monotonic() - 0.05)
            asyncio.run(sess2._handle({"event": "result", "result": {
                "conversation_id": "conv-int", "status": "ERROR",
                "error": "interrupted",
                "duration_seconds": 9999.0, "num_turns": 3,
            }}))
            assert sess2.turns[-1]["subtype"] == "error_interrupted"
            assert not sess2.turns[-1].get("poisoned")
            assert sess2._conversation_poisoned("conv-int") is False
        finally:
            cfg.SESSION_DIR = saved_dir


def test_argv() -> None:
    line = agy.argv("hi there", None, None, None)
    assert line[1] == "--print=hi there"
    assert "--dangerously-skip-permissions" in line
    assert "--conversation" not in line
    assert "--add-dir" not in line
    line = agy.argv("-p looks like a flag", "c9", "m", "high",
                    extra_dirs=[Path("/s/one"), Path("/s/two")])
    assert line[1] == "--print=-p looks like a flag"
    assert line[line.index("--conversation") + 1] == "c9"
    assert line[line.index("--model") + 1] == "m"
    assert line[line.index("--effort") + 1] == "high"
    add_dirs = [line[i + 1] for i, tok in enumerate(line) if tok == "--add-dir"]
    assert add_dirs == ["/s/one", "/s/two"], add_dirs


def test_stream_argv_and_user_input_message() -> None:
    line = agy.stream_argv(None, None, None)
    assert "--input-format" in line and line[line.index("--input-format") + 1] == "stream-json"
    assert "--output-format" in line and line[line.index("--output-format") + 1] == "stream-json"
    assert "--dangerously-skip-permissions" in line
    assert "--print" not in " ".join(line)
    assert "--conversation" not in line
    line2 = agy.stream_argv("c9", "m", "high", extra_dirs=[Path("/s/one")])
    assert line2[line2.index("--conversation") + 1] == "c9"
    assert line2[line2.index("--model") + 1] == "m"
    assert line2[line2.index("--effort") + 1] == "high"
    assert line2[line2.index("--add-dir") + 1] == "/s/one"
    msg = agy.user_input_message("hello world")
    assert msg == {"event": "user", "message": {"content": "hello world"}}


def test_batched_tools_share_round_message_id_and_ignore_system_message() -> None:
    import loam_session  # noqa: PLC0415

    t = agy.Translator("s-batch")
    events = []
    for line in [
        {"event": "init", "init": {"conversation_id": "c-batch", "model": "gemini-x", "tools": ["search_web"]}},
        {"event": "step_update", "step_update": {
            "conversation_id": "c-batch", "step_index": 0, "state": "DONE", "step_type": "system_message"}},
        {"event": "step_update", "step_update": {
            "conversation_id": "c-batch", "step_index": 1, "state": "DONE", "step_type": "user_input"}},
        # Round 1: planner step 2 dispatches 3 batched search_web calls (steps 3, 4, 5)
        {"event": "step_update", "step_update": {
            "conversation_id": "c-batch", "step_index": 2, "state": "DONE", "step_type": "agent_response"}},
        {"event": "step_update", "step_update": {
            "conversation_id": "c-batch", "step_index": 3, "state": "ACTIVE", "step_type": "tool",
            "tool_name": "search_web", "tool_info": {"args": {"query": "q1"}}}},
        {"event": "step_update", "step_update": {
            "conversation_id": "c-batch", "step_index": 3, "state": "DONE", "step_type": "tool",
            "tool_name": "search_web", "tool_info": {"output": "r1"}}},
        {"event": "step_update", "step_update": {
            "conversation_id": "c-batch", "step_index": 4, "state": "ACTIVE", "step_type": "tool",
            "tool_name": "search_web", "tool_info": {"args": {"query": "q2"}}}},
        {"event": "step_update", "step_update": {
            "conversation_id": "c-batch", "step_index": 4, "state": "DONE", "step_type": "tool",
            "tool_name": "search_web", "tool_info": {"output": "r2"}}},
        {"event": "step_update", "step_update": {
            "conversation_id": "c-batch", "step_index": 5, "state": "ACTIVE", "step_type": "tool",
            "tool_name": "search_web", "tool_info": {"args": {"query": "q3"}}}},
        {"event": "step_update", "step_update": {
            "conversation_id": "c-batch", "step_index": 5, "state": "DONE", "step_type": "tool",
            "tool_name": "search_web", "tool_info": {"error": {"type": "timeout", "message": "timed out"}}}},
        # Round 2: final response step 6
        {"event": "step_update", "step_update": {
            "conversation_id": "c-batch", "step_index": 6, "state": "ACTIVE", "step_type": "agent_response",
            "text_delta": "Done."}},
        {"event": "step_update", "step_update": {
            "conversation_id": "c-batch", "step_index": 6, "state": "DONE", "step_type": "agent_response"}},
        {"event": "result", "result": {
            "conversation_id": "c-batch", "status": "SUCCESS", "response": "Done.",
            "duration_seconds": 3.0, "num_turns": 2}},
    ]:
        events += t.feed(line)

    assert t.conversation_id == "c-batch"
    tool_events = [
        (e["message"]["id"], b["id"], b["name"])
        for e in events if e["type"] == "assistant"
        for b in e["message"]["content"] if b["type"] == "tool_use"
    ]
    # No fake system_message tool_use; all 3 batched searches share round message.id "agy-2".
    assert tool_events == [
        ("agy-2", "agy-3", "search_web"),
        ("agy-2", "agy-4", "search_web"),
        ("agy-2", "agy-5", "search_web"),
    ], tool_events

    # Structured dict error in tool_info surfaces cleanly.
    tool_results = [
        (b["tool_use_id"], b["content"])
        for e in events if e["type"] == "user"
        for b in e["message"]["content"] if b["type"] == "tool_result"
    ]
    assert tool_results == [("agy-3", "r1"), ("agy-4", "r2"), ("agy-5", "timeout: timed out")], tool_results

    # Distinct assistant message.ids equal true model rounds (2), not tool count (5).
    with tempfile.TemporaryDirectory() as tmp:
        proj = Path(tmp) / "p"
        proj.mkdir()
        (proj / "s-batch.jsonl").write_text(
            "\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
        saved_sessions = loam_session.SESSIONS_DIR
        loam_session.SESSIONS_DIR = Path(tmp)
        try:
            assert loam_session.round_trips("s-batch") == 2
        finally:
            loam_session.SESSIONS_DIR = saved_sessions

    # begin_turn resets per-turn state while keeping model and conversation_id.
    t.begin_turn(started_at=100.0)
    assert t.model == "gemini-x" and t.conversation_id == "c-batch" and t.done is False


def test_resident_warm_session_lifecycle_and_timestamps() -> None:
    import asyncio
    import re
    import stat
    import loam_provider_session as ps  # noqa: PLC0415

    ts_ms_re = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
    ts_sec_re = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        ws = root / "ai-labs" / "alpha"
        (ws / ".agents").mkdir(parents=True)
        (ws / ".agents" / "mcp_config.json").write_text('{"mcpServers":{}}\n', encoding="utf-8")
        (ws / "CLAUDE.md").write_text("You are Alpha.\n", encoding="utf-8")
        (ws / "agent.json").write_text('{"name":"Alpha"}\n', encoding="utf-8")
        calls_log = root / "calls.jsonl"
        fake_agy = root / "fake-agy"
        fake_agy.write_text(
            f"""#!{sys.executable}
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
conv = args[args.index("--conversation") + 1] if "--conversation" in args else None
model = args[args.index("--model") + 1] if "--model" in args else "gemini-default"
log = Path({str(calls_log)!r})

def record(item):
    rows = [json.loads(l) for l in log.read_text().splitlines() if l.strip()] if log.exists() else []
    rows.append(item)
    log.write_text("\\n".join(json.dumps(r) for r in rows) + "\\n")

active_conv = conv or f"conv-{{os.getpid()}}"
record({{"kind": "start", "pid": os.getpid(), "conv": conv, "model": model}})
print(json.dumps({{"event": "init", "init": {{
    "conversation_id": active_conv, "model": model, "permission_mode": "always-proceed", "tools": ["search_web"],
}}}}), flush=True)

step = 0
for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    msg = json.loads(line)
    prompt = str((msg.get("message") or {{}}).get("content") or "")
    record({{"kind": "turn", "pid": os.getpid(), "conv": active_conv, "model": model, "prompt": prompt}})
    step += 1
    if "POISON" in prompt:
        print(json.dumps({{"event": "result", "result": {{
            "conversation_id": active_conv, "status": "ERROR",
            "error": "NOT_FOUND (code 404): Requested entity was not found.",
            "duration_seconds": 0.1, "num_turns": 1,
        }}}}), flush=True)
        continue
    reply = f"reply:{{model}}:{{os.getpid()}}"
    print(json.dumps({{"event": "step_update", "step_update": {{
        "conversation_id": active_conv, "step_index": step, "step_type": "agent_response",
        "state": "ACTIVE", "text_delta": reply,
    }}}}), flush=True)
    print(json.dumps({{"event": "step_update", "step_update": {{
        "conversation_id": active_conv, "step_index": step, "step_type": "agent_response",
        "state": "DONE",
    }}}}), flush=True)
    print(json.dumps({{"event": "result", "result": {{
        "conversation_id": active_conv, "status": "SUCCESS", "response": reply,
        "duration_seconds": 0.05, "num_turns": 1, "usage": {{"input_tokens": 12, "output_tokens": 4}},
    }}}}), flush=True)
""",
            encoding="utf-8",
        )
        fake_agy.chmod(fake_agy.stat().st_mode | stat.S_IXUSR)

        saved_dir = cfg.SESSION_DIR
        saved_labs = cfg.AI_LABS
        saved_agy = agy.AGY
        saved_login = agy.login_state
        cfg.SESSION_DIR = root / "sessions"
        cfg.AI_LABS = root / "ai-labs"
        agy.AGY = str(fake_agy)
        agy.login_state = lambda fresh=False: {"connected": True, "reason": None, "models": []}

        async def scenario() -> None:
            sess = ps.AntigravitySession("alpha", session_id="s-warm-1", model="gemini-a")
            await sess.start()
            try:
                # Warm process is live and idle (not falsely marked working by startup init).
                assert sess.is_live() is True
                assert sess.status() == "idle"
                pid1 = sess.proc.pid
                conv1 = sess.thread_id
                assert conv1 == f"conv-{pid1}"

                async def run_turn(prompt: str) -> dict:
                    q: asyncio.Queue = asyncio.Queue()
                    sess.subscribers.add(q)
                    try:
                        await sess.send_message(prompt)
                        while True:
                            ev = await asyncio.wait_for(q.get(), timeout=5.0)
                            if ev is not None and ev.get("type") == "result":
                                return ev
                    finally:
                        sess.subscribers.discard(q)

                # Turn 1 and Turn 2 reuse the exact same warm PID; process_start flips True -> False.
                r1 = await run_turn("first turn")
                assert r1["is_error"] is False and sess.is_live() is True and sess.status() == "done"
                r2 = await run_turn("second turn")
                assert r2["is_error"] is False and sess.proc.pid == pid1
                assert [t["process_start"] for t in sess.turns] == [True, False], sess.turns

                # Model switch recycles the warm process on the next turn, resuming conv1.
                await sess.set_choices({"model": "gemini-b"})
                r3 = await run_turn("third turn on model b")
                assert r3["is_error"] is False
                pid2 = sess.proc.pid
                assert pid2 != pid1
                assert sess.thread_id == conv1
                assert sess.turns[-1]["process_start"] is True

                # Poisoned error recycles on the next turn WITHOUT resuming the poisoned conversation.
                r4 = await run_turn("trigger POISON")
                assert r4["is_error"] is True and sess.turns[-1].get("poisoned") is True
                r5 = await run_turn("recover after poison")
                assert r5["is_error"] is False
                pid3 = sess.proc.pid
                assert pid3 != pid2
                assert sess.thread_id == f"conv-{pid3}" != conv1
            finally:
                await sess.stop(reason="idle")

            assert sess.state == "exited" and sess.is_live() is False
            assert ts_sec_re.match(sess.last_event_at or ""), sess.last_event_at

            # Every event in the session journal carries millisecond UTC ISO `ts`,
            # and broker.exit was emitted exactly once.
            journal = [json.loads(ln) for ln in sess.log_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            assert journal and all(ts_ms_re.match(e.get("ts") or "") for e in journal), journal[:5]
            exits = [e for e in journal if e.get("type") == "broker.exit"]
            assert len(exits) == 1 and exits[0].get("reason") == "idle", exits

            # Verify start arguments for the 3 processes (fresh -> resumed on model switch -> fresh after poison).
            starts = [json.loads(ln) for ln in calls_log.read_text(encoding="utf-8").splitlines()
                      if json.loads(ln)["kind"] == "start"]
            assert len(starts) == 3, starts
            assert starts[0]["conv"] is None and starts[0]["model"] == "gemini-a"
            assert starts[1]["conv"] == conv1 and starts[1]["model"] == "gemini-b"
            assert starts[2]["conv"] is None and starts[2]["model"] == "gemini-b"

        try:
            asyncio.run(scenario())
        finally:
            cfg.SESSION_DIR = saved_dir
            cfg.AI_LABS = saved_labs
            agy.AGY = saved_agy
            agy.login_state = saved_login


def test_split_rules_and_sync_instructions() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        ws = Path(tmp) / "alpha"
        ws.mkdir()
        (ws / "agent.json").write_text('{"name": "alpha", "display": "Alpha"}\n')
        (ws / "soul.md").write_text("# Soul\n\nSTART_CANARY\n" + ("s" * 7000 + "\n\n") * 2)
        (ws / "map.md").write_text("# Map\n\n" + ("é" * 500 + "\n") * 25 + "TAIL_CANARY\n")
        (ws / "CLAUDE.md").write_text("You are Alpha.\n\n@soul.md\n\n@map.md\n")

        # Plant obsolete untriggered rule file, a stale extra part, and an unrelated rule file.
        rules_dir = ws / agy.RULES_DIR
        rules_dir.mkdir(parents=True)
        legacy = ws / agy.LEGACY_RULES_FILE
        legacy.write_text("old untriggered rule\n")
        stale = rules_dir / "loam-persona-99.md"
        stale.write_text("---\ntrigger: always_on\n---\nstale\n")
        custom = rules_dir / "custom.md"
        custom.write_text("---\ntrigger: always_on\n---\ncustom\n")

        issues_before = agy.rule_file_issues(ws)
        assert any("obsolete" in i for i in issues_before), issues_before

        paths, changed = agy.sync_instructions(ws)
        assert changed is True
        assert len(paths) >= 2, paths
        assert paths[0] == ws / agy.RULES_FILE
        assert not legacy.exists()
        assert not stale.exists()
        assert custom.is_file()
        assert agy.rule_file_issues(ws) == []

        combined = ""
        for p in paths:
            raw = p.read_bytes()
            text = raw.decode("utf-8")
            assert len(raw) <= agy.RULE_MAX_BYTES < agy.AGY_RULE_LIMIT_BYTES, (p, len(raw))
            assert agy.RULE_TRIGGER_RE.match(text), (p, text[:120])
            combined += text
        assert "You are Alpha." in combined
        assert "START_CANARY" in combined
        assert "TAIL_CANARY" in combined
        assert "Your current name in Loam is “Alpha”." in combined

        # Second sync is a no-op.
        paths2, changed2 = agy.sync_instructions(ws)
        assert paths2 == paths and changed2 is False

        # Shrinking back down removes excess parts.
        (ws / "soul.md").write_text("# Soul\n\nshort\n")
        (ws / "map.md").write_text("# Map\n\nshort\n")
        paths3, changed3 = agy.sync_instructions(ws)
        assert changed3 is True and len(paths3) == 1
        assert [p.name for p in agy.managed_rule_files(ws)] == ["loam-persona-01.md"]
        assert custom.is_file()

        # Oversized single line splits safely on UTF-8 boundaries.
        long_parts = agy.split_rules("€" * 1000, max_bytes=600)
        assert len(long_parts) > 1
        for _rel, body in long_parts:
            assert len(body.encode("utf-8")) <= 600
            assert agy.RULE_TRIGGER_RE.match(body)

        # rule_file_issues catches missing frontmatter and oversized files.
        paths3[0].write_text("no frontmatter\n")
        assert any("always_on" in i for i in agy.rule_file_issues(ws))
        paths3[0].write_text("---\ntrigger: always_on\n---\n" + ("x" * (agy.AGY_RULE_LIMIT_BYTES + 1)))
        assert any("per-file cap" in i for i in agy.rule_file_issues(ws))


def test_skill_dirs() -> None:
    import loam_skills as sk  # noqa: PLC0415
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        vault = root / "vault"
        sys_dir = vault / lc.vault_folder("system")
        own_shelf = sys_dir / sk.OWN_DIR
        loam_shelf = sys_dir / sk.LOAM_DIR / "skills"
        external = root / "external-skill"
        ws = root / "ai-labs" / "alpha"
        for d in (own_shelf / "shared-one", loam_shelf / "loam-one",
                  external, ws / "skills" / "mine", ws / ".agents" / "skills"):
            d.mkdir(parents=True)
            (d / "SKILL.md").write_text(f"---\nname: {d.name}\ndescription: d\n---\n")
        (ws / ".agents" / "skills" / "mine").symlink_to("../../skills/mine")
        (ws / ".agents" / "skills" / "shared-one").symlink_to(str(own_shelf / "shared-one"))
        (ws / ".agents" / "skills" / "loam-one").symlink_to(str(loam_shelf / "loam-one"))
        (ws / ".agents" / "skills" / "ext").symlink_to(str(external))

        dirs = agy.skill_dirs(ws, vault=vault)
        assert dirs == [own_shelf.resolve(), loam_shelf.resolve(), external.resolve()], dirs

        # Missing shelves are omitted cleanly.
        empty_vault = root / "empty-vault"
        assert agy.skill_dirs(vault=empty_vault) == []


def test_provision_antigravity_and_files_authority() -> None:
    import loam_files  # noqa: PLC0415
    assert loam_files.visible("spaces", ["alpha"], ".agents") is True
    assert loam_files.authority("spaces", ["alpha", ".agents", "rules", "loam-persona-01.md"]) == "runtime"

    loader = importlib.machinery.SourceFileLoader(
        "provision_agy_test", str(ROOT / "bin" / "provision"))
    spec = importlib.util.spec_from_loader("provision_agy_test", loader)
    provision = importlib.util.module_from_spec(spec)
    loader.exec_module(provision)

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        labs = root / "ai-labs"
        ws = labs / "beta"
        (ws / "skills").mkdir(parents=True)
        (ws / "agent.json").write_text(json.dumps({
            "name": "beta", "display": "Beta", "workspace": str(ws),
            "vault": str(root / "vault"),
        }))
        (ws / "soul.md").write_text("# Soul\n\n" + ("word " * 4000) + "\n")
        (ws / "map.md").write_text("# Map\n\n" + ("item " * 2500) + "\nEND_MARKER\n")
        (ws / "CLAUDE.md").write_text("You are Beta.\n\n@soul.md\n\n@map.md\n")
        (ws / ".agents" / "rules").mkdir(parents=True)
        legacy = ws / agy.LEGACY_RULES_FILE
        legacy.write_text("stale untriggered file\n")

        saved_labs = provision.AI_LABS
        provision.AI_LABS = labs
        try:
            provision.provision_antigravity(["beta"])
        finally:
            provision.AI_LABS = saved_labs

        assert not legacy.exists()
        parts = agy.managed_rule_files(ws)
        assert len(parts) >= 2, parts
        assert agy.rule_file_issues(ws) == []
        joined = "\n".join(p.read_text(encoding="utf-8") for p in parts)
        assert "You are Beta." in joined and "END_MARKER" in joined


def test_instructions_same_sources() -> None:
    workspace = cfg.workspace(lc.LEAD_AGENT)
    if not (workspace / "CLAUDE.md").is_file():
        print(f"SKIP instructions: no {lc.LEAD_AGENT} workspace")
        return
    mine = agy.instructions(workspace)
    theirs = codex.instructions(workspace)
    assert mine.startswith(agy.PROVIDER_LINE)
    assert mine[len(agy.PROVIDER_LINE):] == theirs[len(codex.PROVIDER_LINE):]


def test_mcp_matches_claude() -> None:
    loader = importlib.machinery.SourceFileLoader(
        "provision", str(ROOT / "bin" / "provision"))
    spec = importlib.util.spec_from_loader("provision", loader)
    provision = importlib.util.module_from_spec(spec)
    loader.exec_module(provision)
    workspace = provision.AI_LABS / lc.LEAD_AGENT
    if not (workspace / "agent.json").is_file():
        print(f"SKIP mcp: no {lc.LEAD_AGENT} workspace")
        return
    claude = provision.mcp_config(lc.LEAD_AGENT, workspace)["mcpServers"]
    mine = provision.antigravity_mcp(lc.LEAD_AGENT, workspace)["mcpServers"]
    assert set(mine) == set(claude), (set(mine), set(claude))
    for name, spec in claude.items():
        if spec.get("type") == "http":
            assert mine[name] == {"serverUrl": spec["url"]}
        else:
            assert mine[name]["command"] == spec["command"]
            assert mine[name]["args"] == spec.get("args", [])
            for key, value in (spec.get("env") or {}).items():
                assert mine[name]["env"][key] == value


def test_wired_and_engines() -> None:
    assert "antigravity" in cfg.WIRED_PROVIDERS
    assert cfg.PROVIDER_NAMES["antigravity"] == "Gemini"
    assert "Antigravity" in cfg.PROVIDER_ABOUT["antigravity"]
    assert "antigravity" in threads.ENGINES


def test_prompt_arg_spills_long_text() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        before = agy.PROMPTS_DIR
        agy.PROMPTS_DIR = Path(tmp)
        try:
            assert agy.prompt_arg("s", "short") == "short"
            said = agy.prompt_arg("s", "x" * (agy.ARG_MAX_CHARS + 1))
            [path] = list(Path(tmp).iterdir())
            assert str(path) in said and path.read_text() == "x" * (agy.ARG_MAX_CHARS + 1)
        finally:
            agy.PROMPTS_DIR = before


def test_login_cache_serves_and_reasks_behind() -> None:
    """After expiry, serve cached login state immediately and refresh it for the next read."""
    import threading
    import time
    saved = (agy._probe, agy._login_cache)
    answers = iter([{"connected": False}, {"connected": True}])
    gate = threading.Event()

    def probe():
        out = next(answers)
        if out["connected"]:
            gate.wait(5)
        return out
    try:
        agy._probe, agy._login_cache = probe, None
        assert agy.login_state() == {"connected": False}       # first: in line
        agy._login_cache = (time.monotonic() - agy.LOGIN_CACHE_S - 1, *agy._login_cache[1:])
        started = time.monotonic()
        assert agy.login_state() == {"connected": False}       # stale, served now
        assert time.monotonic() - started < 1
        gate.set()
        for _ in range(50):
            if agy._login_cache[2] == {"connected": True}:
                break
            time.sleep(0.05)
        assert agy.login_state() == {"connected": True}        # the re-ask landed
    finally:
        agy._probe, agy._login_cache = saved


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for test in tests:
        test()
        print(f"ok {test.__name__}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
