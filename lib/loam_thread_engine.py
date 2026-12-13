"""Run a queue for each thread member on its configured provider. Persist input
before scheduling it. Bind dispatch to a session and journal position so a
returning worker can file the reply without sending the input twice.

Members can answer concurrently. Within a member, compatible input can join
the active turn or take over a session waiting on background work. Other
input stays ordered. See the thread protocol in broker/README.md."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import os
import re
import time
from itertools import groupby

import loam_agents
import loam_antigravity as agy
import loam_config as lc
import loam_lane_notice as lane_notice
import loam_limits as limits
import loam_provider_memory as provider_memory
import loam_broker as cfg
from loam_provider_session import RECLAIM_REASONS, configure_thread
import loam_thread_steps as steps
from loam_thread_summaries import Summaries, prior as prior_summary
import loam_session_fence as fence
import loam_thread_inputs as inputs
import loam_threads as threads
import loam_waiters

# How long a turn waits for room (memory, lib/loam_broker.py) before it gives up
# with a system line, and how often it asks. Five minutes since 2026-11-09:
# the wait is said in the thread now, and a seat is only ever this short when
# every session on the box is mid-turn or asking.
CAP_WAIT_S = 300
# System turns (2026-11-17): a notice's key is remembered this long, and the
# same line for the same agent in one thread is not given again within
# SYSTEM_REPEAT_S, under any key. The record is in the threads' state.
SYSTEM_TURNS = "system-turns.json"
# A turn's mark (2026-11-19, batch B step 5): what the app shows on a turn
# that could not run or ended without a reply, kept here and never in the
# thread's record. One per (thread, member); "" is the thread's own (nobody
# to reach). Cleared when that member's next turn starts.
MARKS = "marks.json"
SYSTEM_KEEP_S = 30 * 86400
SYSTEM_REPEAT_S = 3600
CAP_RETRY_S = 5
# A turn has no clock (2026-11-10, the owner: "I don't want any limitations at
# all"). `TURN_TIMEOUT_S` (1800) ended the watch on a turn at 30 minutes and
# posted a system line saying so while the session worked on; a turn is now
# watched until its `result`, and after it for as long as the session lives.

# What a fresh session is handed from the record (2026-11-11): the recent
# exchange (`loam_threads.recent_window`), not the last 200 messages.
#
# Sessions rotate instead of growing (2026-11-11). A member's session for a
# thread is resumed while its context is small; once the last turn's
# `context.used` -- the broker's own sum over the CLI's numbers, the same on
# Claude Code, Codex and Antigravity (`loam_broker.context_used`) -- reaches
# ROTATE_SHARE of the model's window, or ROTATE_TOKENS whichever is smaller
# (and ROTATE_TOKENS alone when the window is not stated, as on Antigravity),
# the next turn starts a fresh session handed the persona's summary, the
# recent exchange and the file. 150k is the cap because the windows here are
# 1M: 40% of one is 400k tokens re-read on every request of every turn, which
# is the cost this replaces. A session with work still out (background
# tasks, a notification still to land) is never rotated: its replies would
# land in a session nobody reads.
ROTATE_SHARE = 0.4
ROTATE_TOKENS = 150_000


def reply_images_checked(text: str, extra: dict) -> tuple[str, dict, list[dict]]:
    """Collect up to three images in reading order while retaining their
    positions in the reply text, plus any local image references that could
    not be kept."""
    said = [seg["text"] for seg in extra.get("segments") or []
            if isinstance(seg, dict) and isinstance(seg.get("text"), str)]
    _, found, unkept = threads.reply_images_checked("\n\n".join([*said, text or ""]))
    if found:
        extra = {**extra, "attachments": found}
    return text, extra, unkept


def reply_images(text: str, extra: dict) -> tuple[str, dict]:
    """Collect up to three images in reading order while retaining their positions in the reply text."""
    text, extra, _ = reply_images_checked(text, extra)
    return text, extra


def session_context(session, override: dict | None = None) -> dict | None:
    """The session's last stated ``{used, window}``: an explicit turn-end reading
    if supplied, else a live ``RemoteSession`` result reading not yet reflected
    in ``turns``, else the last turn record whose ``context.used`` is a number.
    None when none has been stated."""
    for candidate in (override, getattr(session, "_last_context", None)):
        if isinstance(candidate, dict) and isinstance(candidate.get("used"), int):
            return {"used": candidate["used"], "window": candidate.get("window")}
    for record in reversed(getattr(session, "turns", None) or []):
        context = record.get("context") if isinstance(record, dict) else None
        if isinstance(context, dict) and isinstance(context.get("used"), int):
            return {"used": context["used"], "window": context.get("window")}
    return None


def rotate_at(context: dict | None) -> int:
    """The context size at which a session is rotated."""
    window = (context or {}).get("window")
    if isinstance(window, int) and window > 0:
        return min(ROTATE_TOKENS, int(window * ROTATE_SHARE))
    return ROTATE_TOKENS


def over_threshold(context: dict | None) -> bool:
    return bool(context) and isinstance(context.get("used"), int) \
        and context["used"] >= rotate_at(context)


NUMBERS = ("no", "one", "two", "three", "four", "five", "six", "seven",
           "eight", "nine", "ten")


def _count(n: int) -> str:
    return NUMBERS[n] if 0 <= n < len(NUMBERS) else str(n)


def _others(persona: str, detail: dict) -> str:
    """Describe the other busy sessions reported when admission is refused."""
    busy = [b for b in (detail.get("busy") or []) if isinstance(b, dict)]
    asking = sorted({threads.display(b["agent"]) for b in busy
                     if b.get("status") == "needs_input" and b.get("agent")})
    mid = sum(1 for b in busy if b.get("status") != "needs_input")
    parts = []
    if mid:
        parts.append(f"{_count(mid)} {'other is' if mid == 1 else 'others are'} mid-turn")
    if asking:
        who = (", ".join(asking[:-1]) + " and " + asking[-1]) if len(asking) > 1 else asking[0]
        parts.append(f"{who} {'is' if len(asking) == 1 else 'are'} waiting on you")
    return " and ".join(parts) or "every session on the box is busy"


def waiting_sentence(persona: str, detail: dict) -> str:
    return (f"{threads.display(persona)} is waiting for a free seat: "
            f"{_others(persona, detail)}. I'll post as soon as one frees up.")


def no_seat_sentence(persona: str, detail: dict) -> str:
    minutes = max(1, round(CAP_WAIT_S / 60))
    return (f"{threads.display(persona)} couldn't get a seat: the box stayed "
            f"full for {_count(minutes)} "
            f"minute{'s' if minutes != 1 else ''} ({_others(persona, detail)}). "
            f"Tag @{threads.display(persona)} to try again.")


class NoSeat(Exception):
    """The cap stayed full for the whole wait. Its text is the person's
    sentence the thread posts."""


def step_label(block: dict) -> str:
    name = block.get("name") or "tool"
    args = block.get("input") if isinstance(block.get("input"), dict) else {}
    for key in ("description", "command", "file_path", "path", "pattern",
                "url", "query", "prompt"):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            if key == "command":
                from loam_provider_session import command_description  # noqa: PLC0415
                desc = command_description(value, limit=80)
                return f"{name}: {desc}" if desc else name
            value = " ".join(value.split())
            return f"{name}: {value[:80]}{'…' if len(value) > 80 else ''}"
    if name == "apply_patch" and isinstance(args.get("changes"), list):
        paths = [os.path.basename(str(c["path"])) for c in args["changes"]
                 if isinstance(c, dict) and c.get("path")]
        if paths:
            shown = ", ".join(paths[:3]) + (f" (+{len(paths) - 3})" if len(paths) > 3 else "")
            return f"{name}: {shown[:80]}{'…' if len(shown) > 80 else ''}"
    return name


# Bounded self-healing retries when Loam's own unload (room/idle/pressure)
# raced an arriving turn before any reply or tool step ran.
RECLAIM_RETRIES = 3
FRESH_RETRIES = 1
IN_FLIGHT_DELAYS = (0.25, 0.5, 1.0, 1.5, 2.0, 2.0)
SILENT_REPLY_TOKEN = "NO_REPLY"


class _Reclaimed(Exception):
    """The session was intentionally unloaded by Loam before this turn replied."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _RetryFresh(Exception):
    """A provider turn failed on a stale/broken conversation before replying;
    retry once on a fresh session carrying the thread summary and recent window."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _TurnInFlight(Exception):
    """The session host reported a transient in-flight turn during back-to-back
    queued dispatch; keep the durable input and retry after a short pause."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class Turn:
    def __init__(self, thread_id: str, persona: str, chain: int,
                 reason: str, model: str | None = None,
                 attachments: list[dict] | None = None,
                 note: str | None = None,
                 briefed_at: float | None = None,
                 auto_title: bool = False) -> None:
        self.thread_id = thread_id
        # Its entry in the member's input list on disk (2026-11-19, batch B
        # step 2, lib/loam_thread_inputs.py), and when it was queued.
        self.input_id: str | None = None
        self.dispatch: dict | None = None
        self.cursor: int | None = None
        self.settle = True
        self.queued_at: str | None = None
        # Given again after a broker restart: its prompt says when it was
        # queued, so the persona can judge whether it still matters.
        self.held = False
        # A job's result: when its brief was accepted (epoch seconds). It
        # may be steered only into a turn that was already under way then,
        # the turn that briefed it (``ThreadEngine._claim``).
        self.briefed_at = briefed_at
        # Ask this one turn (owner's 2nd message, automatic title still active)
        # to emit a 3-5 word `<thread-title>...</thread-title>` (2026-11-27).
        self.auto_title = bool(auto_title)
        # Inputs steered into this turn while it ran (their input ids),
        # settled with its own when it ends; and how it ended, for that.
        self.carried: list[str] = []
        self.steered_messages: list[str] = []
        self.steered_results: bool = False
        self.sent = False
        self.posted = False
        self.completed = False
        self.reclaims = 0
        self.reclaim_started_mono: float | None = None
        self.reclaim_started_at: str | None = None
        self.reclaim_reason: str | None = None
        self.reclaim_memory: dict | None = None
        self.reclaim_recorded = False
        self.fresh_retries = 0
        self.force_fresh = False
        self.in_flight_retries = 0
        # Words for this persona alone, after the thread in its prompt
        # (2026-11-12): a job's receipt the persona is to read
        # (`ThreadEngine.deliver_job`). Never posted in the thread.
        self.note = note
        self.persona = persona
        self.chain = chain          # agent-triggered turns since the owner spoke
        self.reason = reason
        self.model = model          # this turn's model, over the member's
        self.attachments = attachments or []   # carried to the harness
        # The last message id this turn's prompt was shown (2026-11-10): what
        # the session has read, kept as its `through`. A reply's own id is not
        # it -- with members in parallel, another member's message can land
        # between what a turn read and what it posted, and it is news to this
        # member next time.
        self.read_through: str | None = None

    @property
    def key(self) -> tuple[str, str]:
        return (self.thread_id, self.persona)

    def entry(self) -> dict:
        """What the input list on disk keeps to make this turn again."""
        out = {"reason": self.reason, "chain": self.chain}
        for name in ("model", "note", "briefed_at"):
            if getattr(self, name) is not None:
                out[name] = getattr(self, name)
        if self.attachments:
            out["attachments"] = self.attachments
        if self.auto_title:
            out["auto_title"] = True
        return out

    @classmethod
    def of_entry(cls, thread_id: str, persona: str, item: dict) -> "Turn":
        turn = cls(thread_id, persona, int(item.get("chain") or 0),
                   str(item.get("reason") or "mention"), model=item.get("model"),
                   attachments=item.get("attachments") or None,
                   note=item.get("note"), briefed_at=item.get("briefed_at"),
                   auto_title=bool(item.get("auto_title")))
        turn.input_id, turn.queued_at, turn.held = item["id"], item.get("at"), True
        turn.dispatch = item.get("dispatch")
        return turn


def briefed_epoch(record: dict) -> float | None:
    """When a job's brief was accepted, epoch seconds: the waiter record's
    ``since_ts``, else its ``since`` (ISO, to the second) as the end of that
    second, so a turn started within it counts as under way. None unknown."""
    if isinstance(record.get("since_ts"), (int, float)):
        return float(record["since_ts"])
    from datetime import datetime  # noqa: PLC0415
    try:
        return datetime.fromisoformat(
            str(record.get("since")).replace("Z", "+00:00")).timestamp() + 1
    except (TypeError, ValueError):
        return None


def is_result(turn: "Turn") -> bool:
    reason = str(getattr(turn, "reason", ""))
    return reason.startswith(("job:", "card:"))


def _accepts_kwarg(fn, name: str) -> bool:
    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(
        p.kind == inspect.Parameter.VAR_KEYWORD or p.name == name
        for p in params
    )


def held_line(turn: "Turn") -> str | None:
    """For input given again after a broker restart: when it was queued."""
    if not turn.held or not turn.queued_at:
        return None
    return (f"[Loam: this input was queued for you at "
            f"{threads.local_stamp(turn.queued_at)} and was still waiting when "
            f"Loam's session host restarted; it is given to you now. Judge "
            f"whether it still matters.]")


def result_steer_text(turn: "Turn") -> str:
    """A job's result or resolved card continuation steered into the turn in flight."""
    if str(getattr(turn, "reason", "")).startswith("card:"):
        head = (f"[Loam: a pending card in this thread was resolved while you were "
                f"working. Continue with the action now.]")
    else:
        head = (f"[Loam: a result for work you briefed in this turn came in while "
                f"you were working, delivered at this step. It is not from "
                f"{lc.OWNER_NAME}, and nothing is posted for it. Take it into what "
                f"you are doing.]")
    return "\n".join(x for x in (head, held_line(turn), turn.note or "") if x)


def background_list(session, origins: dict | None = None) -> list[dict]:
    """Describe pending tasks with their first journal position, arrival time and originating thread message."""
    if session is None:
        return []
    out = []
    started = getattr(session, "task_started_at", None)
    origins = origins or {}
    for task in getattr(session, "background_tasks", None) or []:
        if not isinstance(task, dict):
            continue
        tid = task.get("task_id") or task.get("id")
        origin = origins.get(tid) or {}
        out.append({"id": tid, "description": task.get("description"),
                    "started_at": started(tid) if callable(started) and tid else None,
                    "message": origin.get("message"),
                    "launched_at_seq": origin.get("seq")})
    return out


# The thread events that change a row of the thread list, and so are told to
# the list's stream (`listen_list`) as that row (2026-11-09).
LIST_EVENTS = ("message.done", "turn.started", "turn.finished", "thread.changed",
               "member.joined", "turn.waiting", "members")

# The events after which a thread's members may read differently -- who is
# mid-turn, how many background tasks each has out -- so the engine works the
# members array out again and publishes `members` when it changed.
MEMBER_EVENTS = ("turn.started", "turn.finished", "member.joined")

WAITING_LABEL = "Waiting on a background task"

# The engines whose live session takes a new message while its background
# work runs (2026-11-10). Claude Code: the CLI reads stdin between turns and
# a task's notification later hands the persona a turn of its own. Codex:
# the root thread's turn is over (its subagents are other threads), so
# `turn/start` is accepted; a subagent that ends while that turn is in
# flight has its report handed to that turn by Codex, one that ends after
# it wakes the root as its own reply (`CodexSession._wake`). Antigravity
# runs one process per turn and states no background tasks, so a member on
# it is never parked; were one ever to be, the message would wait.
TAKES_INPUT_WHILE_BACKGROUND = {"claude-code": True, "codex": True,
                                "antigravity": False, "opencode": False}

# The engine's own event, put on a parked turn's watch queue to say a
# message for its member has arrived (2026-11-10). Never on a session's
# stream and never in a record.
HAND_OVER = "loam.hand_over"

WILL_ANSWER_AFTER_BACKGROUND = "will answer when its background task returns"
WILL_ANSWER_AFTER_TURN = "will answer when this turn ends"

# Steering (2026-11-14). The owner, 11-14: a message sent while a persona was
# mid-task "gets queued up, but it doesn't always go to the agent once
# they're done"; what he asked for is that "when the current action ... is
# done before it moves on to the next action, it actually sees my new
# message". A message for a member whose turn is generating is now sent
# into that turn (`ThreadEngine._steer`) on an engine whose session takes
# input mid-turn (`Session.STEERS`: Claude Code and Codex, probed
# 2026-11-14; not Antigravity), at the harness's next safe boundary: a
# running tool finishes and keeps its result, nothing is cancelled. Where
# the engine cannot take it, or refuses it (Codex's `expectedTurnId`), the
# message keeps its place in the member's queue and has a turn of its own
# when this one ends, as before.
#
# How long a turn keeps watching after its `result` when it was steered
# (per engine): Claude Code answers a message written after the model's
# last words in a second harness turn whose `init` follows the `result` at
# once (0.1 s on 2.1.325), and that answer is still this turn's. Codex
# answers an accepted steer inside the same turn, so it waits for nothing.
STEER_FOLLOW_S = {"claude-code": 5.0}
WILL_SEE_AT_NEXT_STEP = "will see it at its next step"

# How long a turn keeps watching after an empty `result` (2026-11-10): a
# resumed Claude Code session can open with a `result` of `num_turns: 0` that
# answers nothing -- it closes the background tasks the last process left --
# and the real turn follows at once. m13 in t-6daf5a6f was that `result`
# taken for the end of the turn: "(no reply)" was posted, the watcher let go,
# and the real answer went unwatched.
EMPTY_RESULT_GRACE_S = 30

# How often a turn parked on its background tasks asks the session whether
# anything is still out (2026-11-10): the broker's settle backstop clears a
# stale entry with no event, and a turn waiting for an event waited forever.
PARKED_CHECK_S = 5

# Why a turn ended, said in the thread's system line when it ended without
# its `result` (2026-11-10). Before, a turn that died wrote a persona message
# reading "(no reply: the turn ended by timeout)". Only real causes: there is
# no time-based one since 2026-11-10.
ENDED_WHY = {
    "exit": "its session exited",
    "closed": "its session closed",
    "stopping": "the broker restarted",
}


def ended_sentence(persona: str, why: str) -> str:
    """Format the reason a member's turn ended, including a result with no reply."""
    if why == "result":
        return f"{threads.display(persona)}'s turn ended without a reply"
    return (f"{threads.display(persona)}'s turn ended: "
            f"{ENDED_WHY.get(why, why)}")


_AUTH_ERROR_RE = re.compile(
    r"authenticat|oauth|expired|unauthori[sz]ed|\b401\b|\b403\b|"
    r"api[_ ]?key|not logged in|log ?in again|sign ?in again|"
    r"please run /login|credential|account (?:is )?on hold|account_on_hold|forbidden",
    re.I,
)
_LIMIT_ERROR_RE = re.compile(
    r"rate[_ ]?limit|usage[_ ]?limit|usagelimitexceeded|spend limit|"
    r"usage credits|out of usage|out of credits|hit your (?:usage |monthly spend )?limit|"
    r"usage exceeded|insufficient_quota|credit balance|\bquota\b|"
    r"resource_exhausted|exhausted your capacity|\b429\b|"
    r"billing_error|\bbilling\b|\bentitlement\b|\bsubscribe\b",
    re.I,
)


def _turn_message_id(reason: str | None) -> str | None:
    """Original message id for a message turn or a retry turn."""
    raw = str(reason or "")
    if threads.is_message_id(raw):
        return raw
    if raw.startswith("retry:") and threads.is_message_id(raw[6:]):
        return raw[6:]
    return None


def _turn_failure_source(reason: str | None) -> str | None:
    """Classify non-owner turn triggers so failure marks stay honest about what failed."""
    raw = str(reason or "")
    if raw.startswith("job:"):
        return "job"
    if raw == "notification" or raw.startswith("unkept-image:"):
        return "background"
    if raw in ("mention", "post"):
        return "mention"
    return None


def _is_in_flight_error(exc: Exception) -> bool:
    detail = getattr(exc, "detail", None)
    if isinstance(detail, dict) and detail.get("in_flight") is True:
        return True
    if getattr(exc, "status", None) == 409:
        msg = str(getattr(exc, "message", None) or exc).lower()
        if "has a turn in flight" in msg:
            return True
    return False


def _status_is_limited(status) -> bool:
    if not isinstance(status, str):
        return False
    low = status.strip().lower()
    return bool(low) and low not in ("allowed", "allowed_warning", "ok", "none")


def _window_reset(window: dict) -> tuple[float | None, str | None]:
    """Return ``(epoch, iso_utc)`` for a usage/rate-limit window, or ``(None, None)``."""
    if not isinstance(window, dict):
        return None, None
    for key in ("resets_at_epoch", "resetsAt"):
        val = window.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
            iso = window.get("resets_at")
            if not isinstance(iso, str) or not iso.strip():
                iso = cfg.epoch_iso(val)
            return float(val), iso
    raw_iso = window.get("resets_at")
    if isinstance(raw_iso, str) and raw_iso.strip():
        from datetime import datetime  # noqa: PLC0415
        try:
            dt = datetime.fromisoformat(raw_iso.strip().replace("Z", "+00:00"))
            return dt.timestamp(), raw_iso.strip()
        except ValueError:
            return None, None
    return None, None


def _windows_from_usage(info: dict | None) -> list[dict]:
    if not isinstance(info, dict):
        return []
    unified = info.get("unifiedWindows")
    if isinstance(unified, dict):
        return [w for w in unified.values() if isinstance(w, dict)]
    out: list[dict] = []
    for key, val in info.items():
        if key in ("buckets", "credits", "spend") or not isinstance(val, dict):
            continue
        if "utilization" in val or "resets_at" in val or "resets_at_epoch" in val or "resetsAt" in val:
            out.append(val)
    buckets = info.get("buckets")
    if isinstance(buckets, dict):
        for val in buckets.values():
            if isinstance(val, dict):
                out.append(val)
    return out


def _usage_indicates_limit(info: dict | None) -> bool:
    if not isinstance(info, dict):
        return False
    if _status_is_limited(info.get("status")):
        return True
    for win in _windows_from_usage(info):
        util = win.get("utilization")
        if isinstance(util, (int, float)) and not isinstance(util, bool) and util >= 0.995:
            return True
    return False


def _pick_reset_iso(info: dict | None, *, now: float, require_future: bool) -> str | None:
    if not isinstance(info, dict):
        return None
    windows = _windows_from_usage(info)
    exhausted: list[tuple[float, str]] = []
    other_future: list[tuple[float, str]] = []
    for win in windows:
        epoch, iso = _window_reset(win)
        if epoch is None or not iso:
            continue
        if require_future and epoch <= now:
            continue
        util = win.get("utilization")
        if isinstance(util, (int, float)) and not isinstance(util, bool) and util >= 0.995:
            exhausted.append((epoch, iso))
        elif epoch > now:
            other_future.append((epoch, iso))
    if exhausted:
        # When multiple windows are at 100%, the latest reset is when replies unblock.
        return max(exhausted, key=lambda item: item[0])[1]
    top_epoch, top_iso = _window_reset(info)
    if top_epoch is not None and top_iso and (not require_future or top_epoch > now):
        return top_iso
    if _status_is_limited(info.get("status")) and other_future:
        return min(other_future, key=lambda item: item[0])[1]
    return None


def _plan_from_usage(info: dict | None) -> str | None:
    if not isinstance(info, dict):
        return None
    for key in ("planType", "subscription_type", "plan"):
        val = info.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _stored_provider_usage(engine: str | None) -> dict | None:
    """Read the provider's cached usage file without spawning any CLI."""
    try:
        if engine == "codex":
            import loam_codex  # noqa: PLC0415
            return loam_codex.row_usage()
        if engine == "claude-code":
            return cfg.read_usage()
        if engine == "antigravity":
            import loam_antigravity  # noqa: PLC0415
            return loam_antigravity.read_usage()
    except Exception:  # noqa: BLE001 - best-effort enrichment only
        return None
    return None


def _raw_error_text(result_event: dict | None, provider_error: str | None,
                    synthetic_text: str | None) -> str:
    candidates: list[str] = []
    if isinstance(result_event, dict):
        res = result_event.get("result")
        if isinstance(res, str) and res.strip():
            candidates.append(res.strip())
        errs = result_event.get("errors")
        if isinstance(errs, list):
            joined = "; ".join(str(e).strip() for e in errs if str(e).strip())
            if joined:
                candidates.append(joined)
    if isinstance(provider_error, str) and provider_error.strip():
        candidates.append(provider_error.strip())
    if isinstance(synthetic_text, str) and synthetic_text.strip():
        candidates.append(synthetic_text.strip())
    if candidates:
        return candidates[0]
    if isinstance(result_event, dict):
        sub = result_event.get("subtype")
        if isinstance(sub, str) and sub.strip() and sub != "success":
            return sub.strip()
    return "provider error"


def classify_turn_failure(
    persona: str,
    engine: str | None,
    *,
    result_event: dict | None = None,
    provider_error: str | None = None,
    rate_limit: dict | None = None,
    api_retry_error: str | None = None,
    synthetic_error: str | None = None,
    synthetic_text: str | None = None,
    stored_usage: dict | None = None,
    message_id: str | None = None,
    retryable: bool = False,
    source: str | None = None,
    now: float | None = None,
) -> dict:
    """Classify a failed turn into structured mark metadata plus a plain fallback line."""
    at_now = time.time() if now is None else now
    raw = _raw_error_text(result_event, provider_error, synthetic_text)
    category = (synthetic_error or api_retry_error or "").strip().lower()
    if _usage_indicates_limit(rate_limit) or category in ("rate_limit", "billing_error"):
        kind = "limit"
    elif category in ("authentication_failed", "account_on_hold") or _AUTH_ERROR_RE.search(raw):
        kind = "signin"
    elif _LIMIT_ERROR_RE.search(raw):
        kind = "limit"
    else:
        kind = "provider_error"

    resets_at = None
    plan = None
    if kind == "limit":
        resets_at = _pick_reset_iso(rate_limit, now=at_now, require_future=False)
        if resets_at is None:
            resets_at = _pick_reset_iso(stored_usage, now=at_now, require_future=True)
        plan = _plan_from_usage(rate_limit) or _plan_from_usage(stored_usage)

    # Background wakeups (job receipts, internal follow-ups) have no owner
    # thread message to resend through /retry.
    effective_retryable = retryable and (source not in ("job", "background") or bool(message_id))

    extra: dict = {
        "kind": kind,
        "provider": engine,
        "error": raw,
        "plan": plan,
        "resets_at": resets_at,
        "message_id": message_id,
        "source": source,
        "retryable": True if effective_retryable else None,
    }
    extra = {k: v for k, v in extra.items() if v is not None}
    who = threads.display(persona)
    if source == "job":
        text = f"{who}'s background job update failed: {raw}"
    elif source == "background":
        text = f"{who}'s background update failed: {raw}"
    else:
        text = f"{who}'s turn failed: {raw}"
    return {"kind": kind, "text": text, "error": raw, "extra": extra}


def quiet_turn(turn: "Turn") -> bool:
    """A silent turn triggered by a job result or card continuation has no required thread message."""
    return str(getattr(turn, "reason", "")).startswith(("job:", "card:"))


def is_silent_reply(turn: "Turn", text: str) -> bool:
    """True when a quiet turn used the explicit no-reply sentinel instead of empty output."""
    return quiet_turn(turn) and text.strip() == SILENT_REPLY_TOKEN


def _spoken_for_turn(turn: "Turn", reply: "Reply") -> str:
    text = reply.spoken()
    return "" if is_silent_reply(turn, text) else text


def working_now(session) -> bool:
    """A resident session mid-turn on its own: its `status()` says
    ``working``. False for none."""
    status = getattr(session, "status", None) if session is not None else None
    try:
        return callable(status) and status() == "working"
    except Exception:  # noqa: BLE001 - a read for a row, never a failure
        return False


def used_model(reply: "Reply", session, chosen: str | None) -> str | None:
    """Prefer the model reported by the reply, then session init, then the requested model."""
    said = getattr(session, "_init_model", None)
    return reply.model or (said if isinstance(said, str) and said else None) or chosen


def used_effort(reply: "Reply", session, engine: str, model: str | None,
                chosen: str | None) -> str | None:
    """Prefer the effort reported by the reply, then the requested/session effort,
    or the thinking level encoded in an Antigravity variant model ID."""
    import loam_provider_defaults as providers  # noqa: PLC0415
    effort = getattr(reply, "effort", None) or chosen or getattr(session, "effort", None)
    if engine == "antigravity":
        _, encoded = agy.split_model(model)
        if encoded:
            return encoded
    if not isinstance(effort, str) or not effort.strip():
        return None
    effort = effort.strip()
    return effort if providers.effort_fits(engine, model, effort) else None


def mark(session, thread_id: str) -> None:
    """Mark every id the session goes by for the transcript hook: the
    broker's, a fork's ``cli_session_id``, and ``thread_id`` -- the Codex
    thread id, which is the ``session_id`` Codex's Stop hook payload carries
    (verified 2026-11-10: every Codex record's transcript sidecar,
    ``state/transcripts/<id>.json``, is under its ``thread_id``, none under
    the broker's id). Antigravity's ``thread_id`` is its conversation id."""
    ids = [session.id]
    for name in ("cli_session_id", "thread_id"):
        other = getattr(session, name, None)
        if isinstance(other, str) and other and other not in ids:
            ids.append(other)
    for sid in ids:
        steps.mark_session(sid, thread_id)


class Reply:
    """One harness turn's reply as it is heard: its steps (``did``), its
    speech in order (``ordered``: ``{"text"}`` and ``{"did": [...]}`` runs),
    what it said since its last top-level step (the message's text), and
    every event it emitted for the full record."""

    def __init__(self) -> None:
        self.did: list[dict] = []
        self.ordered: list[dict] = []
        self.segments: list[str] = []
        self.events: list[dict] = []
        self._block_draft = ""
        self.draft = ""
        # The reply's ``↩ m12`` as its stream decided it (2026-11-17,
        # ``ThreadEngine.shown_draft``): None until the opening words are
        # known, "" for none, else the id; ``mark_run`` while the draft is
        # still the run of words that opened with it; ``shown``, the draft
        # last sent.
        self.mark: str | None = None
        self.mark_run = False
        self.shown = ""
        # Background tasks this harness turn launched (2026-11-10): ids, so
        # the reply's message id can be written onto them when it is posted.
        self.launched: list[str] = []
        # The model the engine says it ran this reply on (2026-11-10): the
        # `model` of its `system/init`, else of its top-level assistant
        # messages. All three engines state it there (Codex and Antigravity
        # through their translators). The concrete id, never the alias.
        self.model: str | None = None
        self.effort: str | None = None
        self.context: dict | None = None

    @classmethod
    def of(cls, events: list[dict]) -> "Reply":
        reply = cls()
        for event in events:
            reply.keep(event)
            if event.get("type") != "assistant":
                continue
            top = event.get("parent_tool_use_id") is None
            for block in (event.get("message") or {}).get("content") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text" and top:
                    reply.said(block.get("text") or "")
                elif block.get("type") == "tool_use":
                    label = step_label(block)
                    reply.step(label if top else "↳ " + label, top)
        return reply

    def keep(self, event) -> None:
        if steps.keep(event):
            self.events.append(event)
        if not isinstance(event, dict):
            return
        said = None
        if event.get("type") == "system" and event.get("subtype") == "init":
            said = event.get("model")
        elif event.get("type") == "assistant" and event.get("parent_tool_use_id") is None:
            said = (event.get("message") or {}).get("model")
        if isinstance(said, str) and said.strip():
            self.model = said.strip()
        if event.get("type") in ("system", "result") and event.get("parent_tool_use_id") is None:
            eff = event.get("effort")
            if isinstance(eff, str) and eff.strip():
                self.effort = eff.strip()
        if event.get("type") == "result" and event.get("parent_tool_use_id") is None:
            ctx = event.get("context")
            if isinstance(ctx, dict) and isinstance(ctx.get("used"), int):
                self.context = {"used": ctx["used"], "window": ctx.get("window")}

    def add_delta(self, chunk: str) -> None:
        """Append a live text delta to the open text block, separating
        consecutive top-level text blocks with a blank line when no tool step
        intervened."""
        if not chunk:
            return
        self._block_draft += chunk
        prefix = self.text()
        self.draft = f"{prefix}\n\n{self._block_draft}" if prefix else self._block_draft

    def said(self, text: str) -> None:
        self.segments.append(text)
        self._block_draft = ""
        if text.strip():
            self.ordered.append({"text": text.strip()})
        full = self.text()
        if full and self.draft.strip() != full:
            self.draft = full

    def step(self, label: str, top: bool = True, ends: bool | None = None) -> str:
        """A step. Only a top-level one ends what was said before it: a
        subagent still working after the persona spoke must not wipe the
        reply's text (2026-11-10). ``ends=False`` is a step of the broker's
        own -- "Waiting on a background task" -- which ends nothing either:
        m11 in t-6daf5a6f lost "Status only: …" to one (2026-11-10).

        Returns the full untruncated intermediary text closed by this step, or
        ``""`` when none was closed."""
        ends = top if ends is None else ends
        closed_said = ""
        if ends:
            if self._block_draft.strip():
                self.said(self._block_draft)
            if self.segments:
                said = self.text()
                if said:
                    closed_said = said
                    self.did.append({"kind": "said", "text": said, "label": said})
                self.segments = []
        self.did.append({"label": label})
        if not ends and (self.segments or self._block_draft):
            return ""
        if self.ordered and "did" in self.ordered[-1]:
            self.ordered[-1]["did"].append({"label": label})
        else:
            self.ordered.append({"did": [{"label": label}]})
        self._block_draft = ""
        self.draft = ""
        self.shown = ""
        self.mark_run = False
        return closed_said

    def text(self) -> str:
        return "\n\n".join(s.strip() for s in self.segments if s.strip()).strip()

    def _last_said(self) -> int:
        return max((i for i, seg in enumerate(self.ordered) if "text" in seg),
                   default=-1)

    def spoken(self) -> str:
        """The message's text: what was said since the last step, else the
        last thing said before the steps that followed it, else nothing --
        and a reply that said nothing is not a message (2026-11-10)."""
        if self.text():
            return self.text()
        last = self._last_said()
        return self.ordered[last]["text"] if last >= 0 else ""

    def before(self) -> list[dict]:
        """Everything before the message's text, whole: its `segments`. The
        steps after the last words, when there are some, are in `did`."""
        if self.text() or self._last_said() < 0:
            last = max((i for i, seg in enumerate(self.ordered) if "did" in seg),
                       default=-1)
            return self.ordered[:last + 1]
        return self.ordered[:self._last_said()]


def _strip_title_from_did(did: list[dict]) -> list[dict]:
    """Strip ``<thread-title>...</thread-title>`` from structured ``kind="said"``
    entries and legacy ``Said: `` labels in ``did``."""
    cleaned_did: list[dict] = []
    for item in did:
        if not isinstance(item, dict):
            cleaned_did.append(item)
            continue
        if item.get("kind") == "said":
            raw_body = (item.get("text") if isinstance(item.get("text"), str)
                        else str(item.get("label") or ""))
            body, _ = threads.take_thread_title(raw_body)
            body = body.strip()
            if body:
                cleaned_did.append({**item, "text": body, "label": body})
            continue
        label = item.get("label")
        if isinstance(label, str) and label.startswith("Said: "):
            body, _ = threads.take_thread_title(label[6:])
            body = body.strip()
            if body:
                cleaned_did.append({**item, "label": f"Said: {body}"})
            continue
        cleaned_did.append(item)
    return cleaned_did


def _visible_segment_text(turn: "Turn", reply: Reply, text: str,
                          *, first_text: bool = False) -> str:
    """Return the owner-visible portion of a live intermediary text segment,
    removing any auto-title tag, quiet-turn NO_REPLY sentinel, or leading
    validated reply marker."""
    if not isinstance(text, str):
        return ""
    cleaned = text
    if turn.auto_title:
        cleaned, _ = threads.take_thread_title(cleaned)
    if quiet_turn(turn) and cleaned.strip() == SILENT_REPLY_TOKEN:
        return ""
    if first_text and reply.mark:
        rest, target = threads.take_reply_mark(cleaned)
        if target == reply.mark:
            cleaned = rest
    return cleaned.strip()


def _live_segments(turn: "Turn", reply: Reply, *, max_tools: int = 250) -> list[dict]:
    """Ordered settled prefix of an in-flight turn (through its latest top-level
    tool step): every spoken intermediary message in full, interleaved with
    tool-label runs. Trims only the oldest tool labels when exceeding
    ``max_tools``; spoken messages are never dropped or truncated."""
    last_did = max((i for i, seg in enumerate(reply.ordered) if "did" in seg),
                   default=-1)
    if last_did < 0:
        return []
    out: list[dict] = []
    seen_text = False
    tool_total = 0
    for seg in reply.ordered[:last_did + 1]:
        if "text" in seg:
            cleaned = _visible_segment_text(
                turn, reply, seg.get("text") or "", first_text=not seen_text)
            if cleaned:
                seen_text = True
                if out and "text" in out[-1]:
                    out[-1] = {"text": f"{out[-1]['text']}\n\n{cleaned}"}
                else:
                    out.append({"text": cleaned})
        elif "did" in seg:
            items = [dict(d) for d in seg.get("did") or [] if isinstance(d, dict)]
            if items:
                tool_total += len(items)
                if out and "did" in out[-1]:
                    out[-1]["did"].extend(items)
                else:
                    out.append({"did": items})
    excess = tool_total - max_tools
    if excess > 0:
        trimmed: list[dict] = []
        for seg in out:
            if "did" in seg and excess > 0:
                drop = min(excess, len(seg["did"]))
                excess -= drop
                rest = seg["did"][drop:]
                if rest:
                    trimmed.append({"did": rest})
            else:
                trimmed.append(seg)
        out = trimmed
    return out


def _sync_live_turn(active: dict | None, turn: "Turn", reply: Reply) -> None:
    """Keep the live turn snapshot carrying full interleaved segments and the
    currently open visible draft for page reloads and SSE reconnects."""
    if active is None:
        return
    segs = _live_segments(turn, reply)
    if segs:
        active["segments"] = segs
    else:
        active.pop("segments", None)
    if reply.shown:
        active["draft"] = reply.shown
    else:
        active.pop("draft", None)
    if reply.mark:
        active["reply_to"] = reply.mark
    else:
        active.pop("reply_to", None)


class ThreadEngine:
    """Serialize turns per thread member while letting different members answer concurrently."""

    def __init__(self, broker) -> None:
        self.broker = broker
        self.handoffs = Summaries(self)
        self._system_turns: dict | None = None   # read on first use
        self._marks: dict | None = None          # read on first use
        self.queues: dict[tuple[str, str], asyncio.Queue] = {}
        self.workers: dict[tuple[str, str], asyncio.Task] = {}
        self.listeners: dict[str, set[asyncio.Queue]] = {}
        # (thread id, persona) -> that member's turn in flight, in the order
        # the turns started; and the session each runs on.
        self.turns: dict[tuple[str, str], dict] = {}
        self.turn_sessions: dict[tuple[str, str], object] = {}
        # (thread id, persona) -> the `Turn` in flight (2026-11-14): its
        # `read_through` is what a steer moves on.
        self.turn_live: dict[tuple[str, str], Turn] = {}
        self.list_listeners: set[asyncio.Queue] = set()
        # (thread id, persona) -> the watch kept on that member's session
        # after its turn's `result` (2026-11-10): {"task", "queue", "session"}.
        self.tails: dict[tuple[str, str], dict] = {}
        self.members_sent: dict[str, list] = {}   # thread id -> last `members`
        # (thread id, persona) -> the watch queue of that member's turn in
        # flight, where a hand-over is said (2026-11-10).
        self.turn_watch: dict[tuple[str, str], asyncio.Queue] = {}
        # (thread id, persona) -> {task id: {"message", "seq"}}: the reply
        # that launched each background task (2026-11-10), read by
        # `background_list`. Kept to the tasks still out.
        self.task_origins: dict[tuple[str, str], dict[str, dict]] = {}
        # (thread id, persona) -> the lock one steer at a time holds
        # (2026-11-14), so rapid messages go in in their order.
        self.steer_locks: dict[tuple[str, str], asyncio.Lock] = {}

    # -- the turns in flight ---------------------------------------------------

    def live_turns(self, thread_id: str) -> list[dict]:
        """Every turn in flight in a thread, earliest started first."""
        return [turn for (tid, _), turn in self.turns.items() if tid == thread_id]

    @property
    def active(self) -> dict[str, dict]:
        """Thread id -> its earliest turn in flight: the singular ``turn`` a
        read and the snapshot carry, kept for the clients that read one."""
        out: dict[str, dict] = {}
        for (tid, _), turn in self.turns.items():
            out.setdefault(tid, turn)
        return out

    @property
    def sessions(self) -> dict[str, object]:
        """Thread id -> the session of its earliest turn in flight."""
        out: dict[str, object] = {}
        for key in self.turns:
            if key in self.turn_sessions:
                out.setdefault(key[0], self.turn_sessions[key])
        return out

    def settled(self, thread_id: str) -> bool:
        """No member of the thread has a turn queued or running."""
        for key, worker in self.workers.items():
            if key[0] == thread_id and not worker.done():
                return False
        return all(q.empty() for key, q in self.queues.items() if key[0] == thread_id)

    def running(self) -> dict[str, list[str]]:
        """Thread id -> the members whose turns are in flight there."""
        out: dict[str, list[str]] = {}
        for tid, persona in self.turns:
            out.setdefault(tid, []).append(persona)
        return out

    def summary(self, thread_id: str) -> dict:
        """A thread's row with its running members marked (2026-11-09), and
        each member's ``background``, ``background_tasks`` and ``working``
        (2026-11-10)."""
        return self.decorate(threads.summary(thread_id,
                                             self.running().get(thread_id, [])))

    def listing(self, archived: bool = False) -> list[dict]:
        kept = threads.load_state("sessions.json")
        return [self.decorate(row, kept.get(row["id"]) or {})
                for row in threads.listing(self.running(), archived=archived)]

    # -- who is working, and on what (2026-11-10) -----------------------------

    def live_session(self, thread_id: str, persona: str, kept: dict | None = None):
        """The member's session for this thread when it is resident, else
        None: the one a turn or a watch holds, else the broker's own by the
        id ``sessions.json`` remembers."""
        tail = self.tails.get((thread_id, persona))
        if tail is not None:
            return tail["session"]
        if (thread_id, persona) in self.turns and (thread_id, persona) in self.turn_sessions:
            return self.turn_sessions[(thread_id, persona)]
        row = (kept if kept is not None else
               (threads.load_state("sessions.json").get(thread_id) or {})).get(persona)
        sid = (row or {}).get("session_id")
        session = (getattr(self.broker, "sessions", None) or {}).get(sid) if sid else None
        if session is None:
            return None
        live = getattr(session, "is_live", None)
        if callable(live) and not live():
            return None
        return session

    @staticmethod
    def background_of(session) -> int:
        """Background tasks or subagents out behind a session: the harness's
        own list, as `background_tasks` on its record counts it; and 1 while
        the list has emptied but its notification has not landed yet
        (`working_behind`), so this is never 0 while `GET /v1/sessions/live`
        says ``state: background`` for the same session."""
        if session is None:
            return 0
        count = len(getattr(session, "background_tasks", None) or [])
        if count:
            return count
        behind = getattr(session, "working_behind", None)
        return 1 if callable(behind) and behind() and not working_now(session) else 0

    def decorate(self, row: dict, kept: dict | None = None) -> dict:
        """``background``, ``background_tasks`` and ``working`` on each
        member, the counts summed on the row. ``working`` on a member is its
        turn being in flight or its session mid-turn on its own (a background
        task's notification); ``busy`` and ``running`` stay what they were,
        the turn in flight. ``busy`` and not ``working`` is a member whose
        words are done and who waits on ``background_tasks``."""
        if kept is None:
            kept = threads.load_state("sessions.json").get(row["id"]) or {}
        for member in row.get("members") or []:
            session = self.live_session(row["id"], member["persona"], kept)
            turn = self.turns.get((row["id"], member["persona"])) or {}
            member["background"] = self.background_of(session)
            member["background_tasks"] = background_list(
                session, self.task_origins.get((row["id"], member["persona"])))
            # The turn in flight is working unless it is parked on its
            # background tasks after its own turn closed; then, as any other
            # member, its session says.
            member["working"] = (bool(member.get("running"))
                                 and (not turn.get("on_background")
                                      or bool(turn.get("turn_open")))) \
                or working_now(session)
            # Messages waiting for this member's turn to end (2026-11-10),
            # and what the member will do about them, in words.
            queue = self.queues.get((row["id"], member["persona"]))
            member["queued"] = queue.qsize() if queue is not None else 0
            member["note"] = None
            if turn.get("steering") and not member["queued"]:
                # Being sent into the turn in flight (2026-11-14).
                member["note"] = WILL_SEE_AT_NEXT_STEP
            if member["queued"] and turn and not turn.get("handing"):
                # No turn in flight, or one handing over: the next turn is
                # starting, and there is nothing to wait for.
                if not (turn.get("on_background") and not member["working"]):
                    member["note"] = WILL_ANSWER_AFTER_TURN
                elif not TAKES_INPUT_WHILE_BACKGROUND.get(turn.get("engine"), False):
                    member["note"] = WILL_ANSWER_AFTER_BACKGROUND
        row["background"] = sum(m["background"] for m in row.get("members") or [])
        row["working"] = sum(1 for m in row.get("members") or [] if m["working"])
        return row

    def members_changed(self, thread_id: str) -> None:
        """Publish ``members{members, background, working}`` when the
        members array differs from the one last published."""
        try:
            row = self.summary(thread_id)
        except (threads.ThreadError, OSError, KeyError):
            return
        members = row.get("members") or []
        if self.members_sent.get(thread_id) == members:
            return
        self.members_sent[thread_id] = members
        self.publish(thread_id, {"type": "members", "members": members,
                                 "background": row["background"],
                                 "working": row["working"]})

    # -- streams ---------------------------------------------------------------

    def listen(self, thread_id: str) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue()
        self.listeners.setdefault(thread_id, set()).add(queue)
        return queue

    def unlisten(self, thread_id: str, queue: asyncio.Queue) -> None:
        self.listeners.get(thread_id, set()).discard(queue)

    def pending(self, thread_id: str) -> list[dict]:
        """The requests the turns in flight are waiting on, each in the shape
        the stream publishes it live: ``broker.permission_request`` with
        ``persona`` and ``session_id``. For the opening ``thread.snapshot``,
        so a page that connects after the question was asked can draw the
        card (2026-11-08). Empty when no turn is running."""
        out = []
        for key, turn in list(self.turns.items()):
            if key[0] != thread_id:
                continue
            session = self.turn_sessions.get(key)
            events = getattr(session, "pending_events", None)
            if session is None or not callable(events):
                continue
            out.extend({**event, "thread": thread_id, "persona": turn["persona"],
                        "session_id": session.id}
                       for event in events())
        return out

    def publish(self, thread_id: str, event: dict) -> None:
        event.setdefault("thread", thread_id)
        for queue in list(self.listeners.get(thread_id, ())):
            queue.put_nowait(event)
        if event.get("type") in LIST_EVENTS:
            self.publish_row(thread_id)
        if event.get("type") in MEMBER_EVENTS:
            self.members_changed(thread_id)

    # -- the thread list's stream (2026-11-09) --------------------------------

    def listen_list(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue()
        self.list_listeners.add(queue)
        return queue

    def unlisten_list(self, queue: asyncio.Queue) -> None:
        self.list_listeners.discard(queue)

    def publish_row(self, thread_id: str) -> None:
        """The thread's row, to every open list: ``thread.changed`` with
        ``summary``. Nothing is read when no list is open."""
        if not self.list_listeners:
            return
        try:
            event = {"type": "thread.changed", "thread": thread_id,
                     "summary": self.summary(thread_id)}
        except (threads.ThreadError, OSError, KeyError):
            return
        for queue in list(getattr(self, "list_listeners", None) or ()):
            queue.put_nowait(event)

    def publish_removed(self, thread_id: str) -> None:
        for queue in list(self.list_listeners):
            queue.put_nowait({"type": "thread.removed", "thread": thread_id})

    def publish_card(self, thread_id: str | None, detail: dict | None = None) -> None:
        """Broadcast a card state change to both the open thread stream and
        global list stream so threads and Settings stay synced live."""
        event = {"type": "card.updated", **(detail or {})}
        if thread_id:
            event["thread"] = thread_id
            self.publish(thread_id, event)
        for queue in list(getattr(self, "list_listeners", None) or ()):
            queue.put_nowait(event)

    def publish_whats_new(self, detail: dict | None = None) -> None:
        """Broadcast What's new banner state to every open thread list stream."""
        event = {"type": "update.whats_new", **(detail or {})}
        for queue in list(getattr(self, "list_listeners", None) or ()):
            queue.put_nowait(event)

    def on_agent_renamed(self, old: str, new: str) -> list[str]:
        """Synchronize in-memory thread engine state after ``old`` was renamed to ``new``."""
        if not old or not new or old == new:
            return []
        # Re-read marks and system_turns from disk (already migrated by loam_rename)
        # so in-memory caches never write stale old keys back out.
        self._marks = None
        self._system_turns = None
        for mapping in (self.queues, self.workers, self.turns, self.turn_sessions,
                        self.turn_live, self.tails, self.turn_watch,
                        self.task_origins, self.steer_locks):
            for key in [k for k in list(mapping) if isinstance(k, tuple) and len(k) == 2 and k[1] == old]:
                val = mapping.pop(key)
                if mapping is self.tails and isinstance(val, dict):
                    task = val.get("task")
                    if task is not None and not task.done():
                        task.cancel()
                    continue
                if mapping is self.workers and hasattr(val, "done") and val.done():
                    continue
                if mapping is self.queues and hasattr(val, "empty") and val.empty():
                    continue
                mapping.setdefault((key[0], new), val)
        for key in [k for k in list(getattr(self.handoffs, "timers", {}))
                    if isinstance(k, tuple) and len(k) == 2 and k[1] == old]:
            handle = self.handoffs.timers.pop(key, None)
            if handle is not None:
                handle.cancel()
        threads.clear_cache()
        touched: list[str] = []
        for tid in list(threads.index()):
            try:
                meta, _, _ = threads.read(tid)
            except (threads.ThreadError, OSError):
                continue
            if new in (meta.get("members") or []) or meta.get("default") == new:
                self.members_sent.pop(tid, None)
                self.members_changed(tid)
                self.publish_row(tid)
                touched.append(tid)
        return touched

    # -- messages --------------------------------------------------------------

    def post_person(self, thread_id: str, text: str,
                    attachments: list[dict] | None = None,
                    model: str | None = None,
                    reply_to: str | None = None, submission_id: str | None = None,
                    signature: str | None = None, reply_thread: str | None = None,
                    error_handoff: dict | None = None,
                    card_receipt: dict | None = None,
                    card_data: object = None,
                    has_card_data: bool = False,
                    card_note: str | None = None,
                    target_persona: str | None = None) -> dict:
        """Store the message and attachments before scheduling its recipients. Mentions
        take precedence over the default member. A thread with neither retains the
        message for future turns. A per-message model overrides the member choice."""
        raw_handoff = error_handoff
        handoff = (threads.normalize_error_handoff(error_handoff)
                   if error_handoff is not None else None)
        text = (text or "").strip()
        attachments = attachments or []
        if not text and handoff is None and (reply_thread is not None or not attachments):
            raise threads.ThreadError(400, "a `text` is required")
        self.finish_pending_submission(thread_id)
        meta, msgs, _ = threads.read(thread_id)
        awake = threads.roster()
        target = (target_persona or "").strip().lower() if handoff is None else ""
        if target and (threads.is_owner(target) or target not in awake):
            target = ""
        # A card receipt explicitly bound to a persona must not be hijacked or
        # fanned out by accidental @text (e.g. an email or title) in its summary.
        if card_receipt is not None and target:
            named = []
            fanout = False
            recipients = [target]
        else:
            named = threads.mentions(text) if handoff is None else []
            recipients = named or ([target] if target else ([meta["default"]] if meta.get("default") else []))
            fanout = threads.mentions_all(text) if handoff is None else False
        if fanout:
            pool = dict.fromkeys([*named, *meta["members"], meta.get("default")])
            recipients = [p for p in pool if p and not threads.is_owner(p)]
        if handoff is not None:
            requested_agent = handoff.get("agent")
            if requested_agent and requested_agent in awake:
                recipients = [requested_agent]
            elif not recipients or recipients[0] not in awake:
                import loam_attention as attention_mod  # noqa: PLC0415
                fallback = attention_mod.persona()
                recipients = [fallback] if fallback and fallback in awake else (awake[:1] if awake else [])
            if recipients and not handoff.get("agent"):
                handoff["agent"] = recipients[0]
            if not text:
                label = threads.display(recipients[0]) if recipients else "your agent"
                text = f"You asked {label} about an error"
        owner_before = sum(1 for m in msgs if threads.is_owner(m.get("author")))
        auto_title_for = None
        if owner_before == 1 and recipients and threads.can_auto_title(thread_id, meta):
            default = meta.get("default")
            auto_title_for = default if default in recipients else recipients[0]
        join_members = named if handoff is None else [p for p in recipients if p in awake]
        if card_receipt is not None and target and target not in meta["members"]:
            join_members = [target]
        request = {"thread": thread_id, "text": text, "model": model, "reply_to": reply_to,
                   "attachments": attachments, "submission_id": submission_id, "named": join_members,
                   "recipients": recipients, "fanout": fanout,
                   "first": owner_before == 0,
                   **({"error_handoff": handoff} if handoff is not None else {}),
                   **({"card_receipt": card_receipt} if card_receipt else {}),
                   **({"card_data": card_data, "has_card_data": True} if has_card_data else {}),
                   **({"card_note": card_note.strip()} if isinstance(card_note, str) and card_note.strip() else {}),
                   **({"auto_title_for": auto_title_for} if auto_title_for else {})}
        if handoff is None and not meta.get("default") and named and not any(m.get("first_tag") for m in msgs):
            request["first_tag"] = named[0]
        if not recipients and not fanout:
            request["unaddressed"] = True
        if submission_id:
            request["submission_hash"] = signature or self.submission_hash(
                text, [f["path"] for f in attachments], reply_to, model, reply_thread,
                raw_handoff)
            prior = self.accepted_submission(msgs, submission_id, request["submission_hash"])
            if prior:
                return prior
            if request["first"] and meta["title"] == "New thread" and text.startswith("@"):
                clean = re.sub(r"^(?:@[\w-]+\s*)+", "", text).strip()
                request["opening_title"] = (clean[:59].rstrip() + "…" if len(clean) > 60
                                            else clean or "New thread")
            if reply_to and reply_thread is None:
                threads.check_reply_to(msgs, reply_to, thread_id)
        if reply_thread is not None:
            if not isinstance(reply_thread, str) or not reply_thread or reply_thread == thread_id:
                raise threads.ThreadError(400, "Choose a source message in another thread.")
            if not request["first"]:
                raise threads.ThreadError(409, "A branch quote belongs on the opening message.")
            request["reply_source"] = threads.branch_quote(reply_thread, reply_to)
        if submission_id:
            threads._write_atomic(self._submission_path(thread_id), json.dumps(request))
        return self._finish_submission(request)

    @staticmethod
    def _submission_path(thread_id):
        name = hashlib.sha256(thread_id.encode()).hexdigest()
        return threads.STATE / "submissions" / f"{name}.json"

    def finish_pending_submission(self, thread_id):
        pending = self._submission_path(thread_id)
        if pending.exists():
            self._finish_submission(json.loads(pending.read_text()))

    @staticmethod
    def submission_hash(text, paths, reply_to, model, reply_thread=None,
                        error_handoff=None):
        fields = [text.strip(), paths, reply_to or None, model]
        if reply_thread is not None or error_handoff is not None:
            fields.append(reply_thread)
        if error_handoff is not None:
            fields.append(error_handoff)
        data = json.dumps(fields, separators=(",", ":"), ensure_ascii=False,
                          sort_keys=(error_handoff is not None))
        return hashlib.sha256(data.encode()).hexdigest()

    @staticmethod
    def accepted_submission(messages, key, signature):
        for msg in messages:
            if msg.get("submission_id") == key and threads.is_owner(msg.get("author")):
                if msg.get("submission_hash") != signature:
                    raise threads.ThreadError(409, "This message ID was used for different input.")
                return msg
        return None

    def answer_note(self, thread_id, message_id, persona):
        self.finish_pending_submission(thread_id)
        meta, messages, _ = threads.read(thread_id)
        note = threads.check_reply_to(messages, message_id, thread_id)
        prior = next((m for m in messages if m.get("answer_for") == message_id), None)
        if prior and prior.get("persona") == persona:
            return self.summary(thread_id)
        if prior or meta.get("default") or not note.get("unaddressed"):
            raise threads.ThreadError(409, "This message or thread already has an agent.")
        if not isinstance(persona, str) or persona not in threads.roster():
            raise threads.ThreadError(400, "Choose an available agent.")
        request = {"thread": thread_id, "answer_for": message_id, "persona": persona,
                   "attachments": note.get("attachments", [])}
        threads._write_atomic(self._submission_path(thread_id), json.dumps(request))
        self._finish_submission(request)
        return self.summary(thread_id)

    def retry_turn(self, thread_id: str, persona: str,
                   message_id: str | None = None) -> dict:
        """Retry a member's failed turn on the thread's current provider/model
        without posting a duplicate message."""
        self.finish_pending_submission(thread_id)
        meta, msgs, _ = threads.read(thread_id)
        if not isinstance(persona, str) or persona not in meta["members"]:
            raise threads.ThreadError(400, "Choose a member of this thread.")
        key = (thread_id, persona)
        if key in self.turns:
            raise threads.ThreadError(409, f"{threads.display(persona)} is already replying.")
        if loam_agents.is_archived(persona, threads.AI_LABS):
            raise threads.ThreadError(409, f"{threads.display(persona)} is archived.")
        existing = (self._marks_all().get(thread_id) or {}).get(persona) or {}
        target_id = message_id or existing.get("message_id")
        target = None
        if isinstance(target_id, str) and target_id:
            target = next((m for m in msgs if m.get("id") == target_id), None)
        if target is None:
            target = next(
                (m for m in reversed(msgs)
                 if m.get("kind") != "system" and m.get("author") != persona),
                None,
            )
        if target is None:
            raise threads.ThreadError(409, "There is no message to try again.")
        self.clear_mark(thread_id, persona)
        reason = f"retry:{target['id']}"
        ask_title = (
            threads.can_auto_title(thread_id, meta)
            and not any(m.get("kind") != "system" and m.get("author") == persona for m in msgs)
        )
        turn = Turn(
            thread_id, persona, 0, reason,
            attachments=list(target.get("attachments") or []),
            auto_title=ask_title,
        )
        self.schedule(turn)
        steps.log(f"{thread_id} {persona}: retrying {target['id']}")
        return self.summary(thread_id)

    def _finish_submission(self, request, *, enqueue=True):
        if request.get("answer_for"):
            tid, mid, persona = request["thread"], request["answer_for"], request["persona"]
            threads.update(tid, default=persona)
            line = threads.append(tid, "system", f"{threads.display(persona)} now answers this thread.",
                                  kind="system", answer_for=mid, persona=persona,
                                  submission_id=f"answer-{mid}")
            turn = self.message_input(Turn(tid, persona, 0, mid, attachments=request["attachments"]), mid)
            self.publish(tid, {"type": "message.done", "message": line})
            self.publish(tid, {"type": "thread.changed", "summary": self.summary(tid)})
            self._submission_path(tid).unlink()
            if turn and enqueue:
                self.schedule(turn, persist=False)
            return line
        thread_id, text = request["thread"], request["text"]
        attachments = request["attachments"]
        key = request["submission_id"]
        extra = {"attachments": attachments} if attachments else {}
        for field in ("unaddressed", "first_tag"):
            if request.get(field):
                extra[field] = request[field]
        if request["reply_to"]:
            extra["reply_to"] = request["reply_to"]
        if request.get("reply_source"):
            extra["reply_source"] = request["reply_source"]
        if request.get("error_handoff"):
            extra["error_handoff"] = request["error_handoff"]
        if request.get("card_receipt"):
            extra["card_receipt"] = request["card_receipt"]
        if key:
            extra.update(submission_id=key, submission_hash=request["submission_hash"])
        msg = threads.append(thread_id, threads.OWNER, text, **extra)
        if request.get("has_card_data"):
            import loam_cards  # noqa: PLC0415
            cid = str((request.get("card_receipt") or {}).get("card_id") or "")
            loam_cards.save_submission_data(thread_id, msg["id"], cid, request.get("card_data"))
        elif request.get("card_note"):
            import loam_cards  # noqa: PLC0415
            cid = str((request.get("card_receipt") or {}).get("card_id") or "")
            loam_cards.save_card_note(thread_id, msg["id"], cid, request["card_note"])
        meta = threads.read(thread_id)[0]
        self.publish(thread_id, {"type": "message.done", "message": msg})
        self.clear_mark(thread_id, "")
        threads.clear_opening_draft(thread_id)
        if meta.get("archived") and meta.get("imported_from"):
            # A classic chat imported as an archived thread (2026-11-11) is
            # history until the owner writes in it; then it is a thread like
            # any other, back on the list, answered by its persona.
            threads.update(thread_id, archived=False)
            meta = threads.read(thread_id)[0]
            self.publish(thread_id, {"type": "thread.changed",
                                     "summary": self.summary(thread_id)})
            steps.log(f"{thread_id}: imported chat {meta['imported_from'][:8]} "
                      f"continued by {lc.OWNER_NAME}; out of the archive")
        named, answer = request["named"], request["recipients"]
        self._join(thread_id, meta, named, by=threads.OWNER)
        if request.get("first_tag") and not meta.get("default"):
            threads.update(thread_id, default=request["first_tag"])
            self.publish(thread_id, {"type": "thread.changed", "summary": self.summary(thread_id)})
        if request["fanout"]:
            if not answer:
                self.mark(thread_id, "", "Nobody to reach: bring someone in first")
            steps.COUNTS["fanout"] += len([p for p in answer if p not in named])
            steps.log(f"{thread_id}: @all from {lc.OWNER_NAME}, {len(answer)} turn(s) "
                      f"({', '.join(answer) or 'nobody'})")
        deliveries = []
        auto_title_for = request.get("auto_title_for")
        for persona in answer:
            turn = Turn(thread_id, persona, 0, msg["id"], model=request["model"],
                        attachments=attachments,
                        auto_title=(persona == auto_title_for))
            if key:
                delivery = self.message_input(turn, msg["id"])
                if delivery:
                    deliveries.append(delivery)
            else:
                self.schedule(turn)
        if request["first"]:
            before = meta["title"]
            if (request.get("opening_title") and before == "New thread"
                    and threads.can_auto_title(thread_id, meta)):
                src = ("placeholder" if request["opening_title"] == "New thread"
                       else "first_message")
                threads.update(thread_id, title=request["opening_title"],
                               title_source=src)
            else:
                threads.title_from_first(thread_id, text)
            after = threads.read(thread_id)[0]
            if after["title"] != before:
                self.publish(thread_id, {"type": "thread.changed",
                                         "thread": thread_id,
                                         "summary": self.summary(thread_id)})
        if key:
            self._submission_path(thread_id).unlink()
            if enqueue:
                for turn in deliveries:
                    self.schedule(turn, persist=False)
        return msg

    def _join(self, thread_id: str, meta: dict, named: list[str], by: str) -> None:
        new = [p for p in named if p not in meta["members"]]
        if not new:
            return
        threads.update(thread_id, add=new)
        for persona in new:
            line = threads.append(
                thread_id, "system",
                f"{threads.display(by)} brought in {threads.display(persona)}",
                kind="system")
            self.publish(thread_id, {"type": "member.joined", "persona": persona,
                                     "engine": threads.default_engine(persona),
                                     "by": by})
            self.publish(thread_id, {"type": "message.done", "message": line})

    def schedule(self, turn: Turn, persist: bool = True) -> None:
        """Queue a turn behind that member's own, never behind another
        member's (2026-11-10). With that member's turn in flight, the
        message is handed over at once when the turn only waits on its
        background work, or steered into the turn when it is generating
        (2026-11-14); otherwise it waits its turn.

        The input is written to the member's list on disk first
        (2026-11-19, ``loam_thread_inputs``), so a restart loses none of it;
        ``persist`` is False only for input read back from that list."""
        self.handoffs.preempt(turn.key)
        if persist and turn.input_id is None:
            turn.queued_at = threads.now_iso()
            try:
                turn.input_id = inputs.add(turn.thread_id, turn.persona,
                                           {**turn.entry(), "at": turn.queued_at})
            except OSError as exc:  # still queued in memory: lost only to a restart
                steps.log(f"{turn.thread_id} {turn.persona}: {turn.reason} could "
                          f"not be written to its input list ({exc})")
        queue = self.queues.setdefault(turn.key, asyncio.Queue())
        queue.put_nowait(turn)
        if not self._ensure_worker(turn.key):
            if not self.hand_over(turn.key):
                self.steer_soon(turn.key)
            self.members_changed(turn.thread_id)

    def message_input(self, turn, message_id):
        """Durable, stable delivery for this message and member."""
        turn.input_id = f"{turn.thread_id}-{message_id}-{turn.persona}"
        prior = next((item for item in inputs.items(*turn.key) if item["id"] == turn.input_id), None)
        if prior:
            return Turn.of_entry(*turn.key, prior)
        through = (threads.session_for(*turn.key) or {}).get("through")
        if threads._num(through) >= threads._num(message_id):
            return None
        turn.queued_at = threads.now_iso()
        inputs.add(*turn.key, {**turn.entry(), "id": turn.input_id, "at": turn.queued_at})
        return turn

    def _ensure_worker(self, key: tuple[str, str]) -> bool:
        """Start the member's worker when none is running; True when this
        started one."""
        worker = self.workers.get(key)
        if worker is None or worker.done():
            self.workers[key] = asyncio.create_task(self._work(key))
            return True
        return False

    # -- steering (2026-11-14) -------------------------------------------------

    def steer_soon(self, key: tuple[str, str]) -> None:
        """A steer, off the caller's stack (``schedule`` is not async)."""
        turn = self.turns.get(key)
        if turn is None or self.turn_watch.get(key) is None:
            return
        session = self.turn_sessions.get(key)
        if not getattr(session, "STEERS", False):
            return
        asyncio.get_running_loop().create_task(self._steer(key))

    def joins(self, key: tuple[str, str], queued: Turn,
              model: str | None) -> bool:
        """Steer a message only when its model is compatible with the running turn.
        A job result can join the turn that requested it, keeping unrelated results queued."""
        if threads.is_message_id(queued.reason):
            return queued.model in (None, model)
        if is_result(queued):
            started = (self.turns.get(key) or {}).get("started_ts")
            return (queued.briefed_at is not None and started is not None
                    and started <= queued.briefed_at)
        return False

    def _claim(self, key: tuple[str, str], model: str | None) -> list[Turn]:
        """Take the leading run of queued turns that can go into the turn in
        flight (``joins``). A turn that cannot -- a result about other work,
        a notice, a message asking for another model -- and everything
        behind it keep their place, so nothing overtakes anything."""
        queue = self.queues.get(key)
        if queue is None:
            return []
        rest = []
        while not queue.empty():
            rest.append(queue.get_nowait())
        taken = []
        while rest and self.joins(key, rest[0], model):
            taken.append(rest.pop(0))
        for t in rest:
            queue.put_nowait(t)
        return taken

    def _unclaim(self, key: tuple[str, str], taken: list[Turn]) -> None:
        """Claimed turns back at the front of the queue, in their order, and
        a worker to run them should the turn in flight have ended since."""
        if not taken:
            return
        queue = self.queues.setdefault(key, asyncio.Queue())
        rest = []
        while not queue.empty():
            rest.append(queue.get_nowait())
        for t in taken + rest:
            queue.put_nowait(t)
        self._ensure_worker(key)

    async def _steer(self, key: tuple[str, str]) -> bool:
        """Claim compatible messages before steering to exclude a second worker.
        Restore their queue position on refusal. Advance read_through only after acceptance."""
        lock = self.steer_locks.setdefault(key, asyncio.Lock())
        async with lock:
            turn = self.turns.get(key)
            session = self.turn_sessions.get(key)
            live = self.turn_live.get(key)
            if turn is None or session is None or live is None \
                    or self.turn_watch.get(key) is None:
                return False
            if turn.get("on_background") and not working_now(session):
                # Parked and not generating: the hand-over's to deliver.
                self.hand_over(key)
                return False
            if not working_now(session) or turn.get("ended_by"):
                return False
            taken = self._claim(key, turn.get("model"))
            if not taken:
                return False
            thread_id, persona = key
            try:
                meta, msgs, _ = threads.read(thread_id)
            except threads.ThreadError:
                self._unclaim(key, taken)
                return False
            cut = threads._num(live.read_through)
            news, parts, results = [], [], []
            steered_auto_title = False
            for jobs, group in groupby(taken, key=is_result):
                if jobs:
                    for job in group:
                        parts.append(result_steer_text(job))
                        results.append(job)
                    continue
                group_list = list(group)
                # Include intervening context only through the last message
                # this group claimed. Later inputs may require another model.
                end = max(threads._num(t.reason) for t in group_list)
                batch = [m for m in msgs if cut < threads._num(m.get("id")) <= end
                         and m.get("author") != persona]
                if batch:
                    ask_title = (not live.auto_title and not steered_auto_title
                                 and any(t.auto_title for t in group_list)
                                 and threads.can_auto_title(thread_id, meta))
                    parts.append(threads.steer_prompt(meta, persona, batch,
                                                      record=msgs,
                                                      auto_title=ask_title))
                    if ask_title:
                        steered_auto_title = True
                    news.extend(batch)
                cut = max(cut, end)
            ids = {t.reason for t in taken}
            if not parts:
                # Every claimed message was already in what the turn read.
                steps.COUNTS["already_heard"] += len(taken)
                steps.log(f"{thread_id} {persona}: {', '.join(sorted(ids))} already "
                          f"in what its turn in flight read; not sent again")
                self._settle_inputs(key, taken, done=True)
                self.members_changed(thread_id)
                return False
            attachments = [a for t in taken for a in t.attachments]
            text = "\n\n".join(parts)
            turn["steering"] = True
            self.members_changed(thread_id)
            descriptor = None
            try:
                if live.dispatch:
                    descriptor = {"id": inputs.new_id(), "inputs": [t.input_id for t in taken],
                                  "messages": [m["id"] for m in news],
                                  "text": text, "attachments": attachments,
                                  **({"auto_title": True} if steered_auto_title else {})}
                    live.dispatch["steers"].append(descriptor)
                    inputs.bind(*key, live.input_id, live.dispatch)
                    seq = await session.dispatch(descriptor["id"], text, attachments,
                                                 steer=True)
                else:
                    seq = await session.steer(text, attachments or None)
            except Exception as exc:  # noqa: BLE001 - a refused steer is a queued message
                steps.log(f"{thread_id} {persona}: steer failed ({exc!r})")
                seq = None
                if descriptor:
                    since = live.dispatch["since"]
                    events = await session.history(since) if hasattr(session, "history") else session.replay(since)
                    seq = next((e["seq"] for e in events if e.get("dispatch_id") == descriptor["id"]), None)
            finally:
                turn.pop("steering", None)
            if seq is None:
                if descriptor:
                    live.dispatch["steers"].remove(descriptor)
                    inputs.bind(*key, live.input_id, live.dispatch)
                steps.COUNTS["steer_refused"] += 1
                steps.log(f"{thread_id} {persona}: {', '.join(sorted(ids))} could "
                          f"not go into the turn in flight; kept in order for a "
                          f"turn of its own")
                self._unclaim(key, taken)
                self.members_changed(thread_id)
                return False
            heard = [m["id"] for m in news]
            if heard:
                live.read_through = threads.max_id(live.read_through, threads.latest_id(news))
                turn.setdefault("steered", []).extend(heard)
                live.steered_messages.extend(heard)
            if results:
                live.steered_results = True
            if steered_auto_title:
                live.auto_title = True
            # On disk the steered inputs are the turn in flight's now, settled
            # with its own when it ends.
            carried = [t.input_id for t in taken if t.input_id]
            live.carried.extend(carried)
            try:
                inputs.mark_sent(thread_id, persona, carried)
            except OSError as exc:
                steps.log(f"{thread_id} {persona}: input list not marked ({exc})")
            steps.COUNTS["steered"] += len(heard) + len(results)
            named = heard + [t.reason for t in results]
            steps.log(f"{thread_id} {persona}: {', '.join(named)} steered into its "
                      f"turn in flight (session {session.id[:8]}, seq {seq}); "
                      f"answered in this turn")
            self.publish(thread_id, {"type": "turn.steered", "persona": persona,
                                     "messages": heard, "seq": seq,
                                     **({"results": [t.reason for t in results]}
                                        if results else {})})
            self.members_changed(thread_id)
            return True

    def already_heard(self, turn: Turn) -> bool:
        """Skip a queued message already covered by the previous turn’s prompt or accepted steering input."""
        if not threads.is_message_id(turn.reason):
            return False
        kept = threads.session_for(turn.thread_id, turn.persona) or {}
        if threads._num(kept.get("through")) < threads._num(turn.reason):
            return False
        steps.COUNTS["already_heard"] += 1
        steps.log(f"{turn.thread_id} {turn.persona}: {turn.reason} was already "
                  f"in what its last turn read (through {kept.get('through')}); "
                  f"no second turn for it")
        return True

    def hand_over(self, key: tuple[str, str]) -> bool:
        """Yield a background-only turn to new input if the provider can receive it while its tasks run."""
        turn = self.turns.get(key)
        watch = self.turn_watch.get(key)
        queue = self.queues.get(key)
        if turn is None or watch is None or queue is None or queue.empty():
            return False
        # A message or a job's result hands over (a result since 2026-11-19,
        # batch B step 2: a turn parked on background work is not mid-answer,
        # so the result is taken now, in the same session). A notice alone
        # waits for the turn to end, and the queue keeps its order.
        if not any(threads.is_message_id(t.reason) or is_result(t)
                   for t in list(queue._queue)):  # noqa: SLF001
            return False
        if not turn.get("on_background") or turn.get("handing"):
            return False
        if working_now(self.turn_sessions.get(key)) or turn.get("turn_open"):
            return False
        if not TAKES_INPUT_WHILE_BACKGROUND.get(turn.get("engine"), False):
            if not turn.get("said_later"):
                turn["said_later"] = True
                steps.log(f"{key[0]} {key[1]}: a message waits; {turn.get('engine')} "
                          f"cannot take input while its background work runs, so "
                          f"{key[1]} {WILL_ANSWER_AFTER_BACKGROUND}")
            return False
        turn["handing"] = True
        watch.put_nowait({"type": HAND_OVER})
        return True

    def _settle_inputs(self, key: tuple[str, str], turns: list[Turn],
                       done: bool | None = None) -> None:
        """Each turn's input on disk, and what was steered into it: removed
        once dealt with, or kept to be given again when the broker stopping
        cut the turn before it said or finished anything (``done`` None:
        decide from the turn). Fail-soft."""
        stopping = getattr(self.broker, "stopping", False)
        for turn in turns:
            ids = [i for i in [turn.input_id, *turn.carried] if i]
            if not ids:
                continue
            finished = done if done is not None else \
                (not stopping or turn.posted or turn.completed)
            try:
                if finished:
                    inputs.remove(key[0], key[1], ids)
                else:
                    inputs.keep(key[0], key[1], ids)
                    steps.log(f"{key[0]} {key[1]}: {turn.reason} "
                              f"{'cut before a word' if turn.sent else 'not started'} "
                              f"as the broker stops; kept for when it starts again"
                              + (f" (and {len(turn.carried)} steered into it)"
                                 if turn.carried else ""))
            except OSError as exc:
                steps.log(f"{key[0]} {key[1]}: input list not settled ({exc})")

    def resume_inputs(self) -> dict:
        """At the broker's start (2026-11-19): every member's input still on
        disk scheduled again, once each and in order, its prompt saying when
        it was queued. An input a crash left marked as given that is not a
        message (a result, a notice) is not given twice; a message's is,
        unless the member's ``through`` has passed it (``already_heard``).
        Input for a thread that is gone is dropped. Returns the counts."""
        for pending in (threads.STATE / "submissions").glob("*.json"):
            request = json.loads(pending.read_text())
            try:
                self._finish_submission(request, enqueue=False)
            except threads.ThreadError as exc:
                if exc.status != 404:
                    raise
                pending.unlink(missing_ok=True)
        counts = {"members": 0, "scheduled": 0, "dropped": 0}
        for tid, persona, items in inputs.pending():
            try:
                threads.read(tid)
            except threads.ThreadError:
                counts["dropped"] += len(items)
                inputs.drop_member(tid, persona)
                steps.log(f"{tid} {persona}: {len(items)} input(s) for a thread "
                          f"that is gone; dropped")
                continue
            counts["members"] += 1
            carried = {input_id for parent in items
                       for steer in (parent.get("dispatch") or {}).get("steers", [])
                       for input_id in steer["inputs"]}
            for item in items:
                if item["id"] in carried:
                    continue
                turn = Turn.of_entry(tid, persona, item)
                if item.get("sent") and not turn.dispatch and not threads.is_message_id(turn.reason):
                    inputs.remove(tid, persona, [turn.input_id])
                    counts["dropped"] += 1
                    steps.log(f"{tid} {persona}: {turn.reason} was given to the "
                              f"session at {item['sent']} before the broker "
                              f"stopped; not given twice")
                    continue
                counts["scheduled"] += 1
                steps.log(f"{tid} {persona}: {turn.reason}, queued at "
                          f"{item.get('at')}, scheduled again after the broker "
                          f"restarted")
                self.schedule(turn, persist=False)
        return counts

    async def _work(self, key: tuple[str, str]) -> None:
        queue = self.queues[key]
        while not queue.empty():
            with fence.admission() as admitted:
                if admitted:
                    await self._work_one(key, queue.get_nowait())
            if not admitted:
                await asyncio.sleep(.25)

    def _record_turn_retried(self, turn: Turn, outcome: str, *,
                             session=None, provider: str | None = None,
                             reason: str | None = None) -> None:
        if turn.reclaims <= 0 or turn.reclaim_recorded:
            return
        turn.reclaim_recorded = True
        dur = (round(max(0.0, time.monotonic() - turn.reclaim_started_mono), 1)
               if turn.reclaim_started_mono is not None else None)
        subj = {"agent": turn.persona, "thread": turn.thread_id}
        sid = getattr(session, "id", None)
        if sid:
            subj["session"] = sid
        detail: dict = {
            "reason": reason or turn.reclaim_reason,
            "retries": turn.reclaims,
            "attempts": turn.reclaims + 1,
        }
        if provider:
            detail["provider"] = provider
        limits.record_safe(
            "turn_retried",
            outcome=outcome,
            subject=subj,
            duration_s=dur,
            started_at=turn.reclaim_started_at,
            memory=turn.reclaim_memory,
            detail=detail,
        )

    async def _work_one(self, key, turn):
        thread_id = key[0]
        try:
            if getattr(self.broker, "stopping", False):
                # No session starts once the broker is stopping
                # (2026-11-10): the 11-10 stop hung on a start it began
                # after SIGTERM. The input stays on disk and is given
                # when the broker starts again (2026-11-19); nothing is
                # posted.
                self._record_turn_retried(turn, "cancelled")
                return
            if loam_agents.is_archived(turn.persona, threads.AI_LABS):
                # Asleep (2026-11-14): a thread's default or member that
                # was archived answers nothing; its threads stay readable
                # and go on with another agent.
                self.mark(thread_id, turn.persona, (
                    f"{threads.display(turn.persona)} is archived, so it "
                    f"won't answer. Tag another agent, or restore "
                    f"{threads.display(turn.persona)} in Settings › Agents › "
                    f"Archived."))
                return
            if not turn.dispatch and self.already_heard(turn):
                return
            await self.run_turn(turn)
            if turn.reclaims > 0 and not turn.reclaim_recorded:
                self._record_turn_retried(
                    turn, "replied" if turn.posted else "completed")
        except _Reclaimed as exc:
            # Loam unloaded this session for room/idle/pressure before the turn
            # produced any reply or tool step. Keep the durable input and start
            # again on a fresh/resumed session (showing the ordinary waiting
            # line if the box is currently full).
            turn.settle = False
            steps.log(f"{thread_id} {turn.persona}: session was unloaded "
                      f"({exc.reason}) before reply; retrying turn")
            started_mono = (turn.reclaim_started_mono
                            if turn.reclaim_started_mono is not None
                            else time.monotonic())
            started_at = turn.reclaim_started_at or limits.now_iso()
            reclaim_reason = turn.reclaim_reason or exc.reason
            reclaim_memory = turn.reclaim_memory or limits.snapshot_memory()
            retry_turns: list[Turn] = []
            if turn.input_id:
                ids = [turn.input_id, *turn.carried]
                inputs.keep(thread_id, turn.persona, ids)
                by_id = {e["id"]: e for e in inputs.items(*key)}
                for idx, iid in enumerate(ids):
                    item = by_id.get(iid)
                    if item is not None:
                        t = Turn.of_entry(*key, item)
                        t.held = turn.held
                        t.reclaims = turn.reclaims + 1
                        if idx == 0:
                            t.reclaim_started_mono = started_mono
                            t.reclaim_started_at = started_at
                            t.reclaim_reason = reclaim_reason
                            t.reclaim_memory = reclaim_memory
                        retry_turns.append(t)
            else:
                t = Turn(turn.thread_id, turn.persona, turn.chain, turn.reason,
                         model=turn.model, attachments=list(turn.attachments),
                         note=turn.note, briefed_at=turn.briefed_at,
                         auto_title=turn.auto_title)
                t.held = turn.held
                t.reclaims = turn.reclaims + 1
                t.reclaim_started_mono = started_mono
                t.reclaim_started_at = started_at
                t.reclaim_reason = reclaim_reason
                t.reclaim_memory = reclaim_memory
                retry_turns.append(t)
            if retry_turns and not getattr(self.broker, "stopping", False):
                self._unclaim(key, retry_turns)
        except _RetryFresh as exc:
            # Antigravity failed with NOT_FOUND before replying. Re-queue the
            # durable input(s) once on a fresh session carrying the thread
            # summary and recent exchange so the turn neither errors forever nor
            # silently posts nothing.
            turn.settle = False
            steps.log(f"{thread_id} {turn.persona}: Antigravity turn failed "
                      f"before reply ({exc.reason}); retrying once on a fresh session")
            retry_turns: list[Turn] = []
            if turn.input_id:
                ids = [turn.input_id, *turn.carried]
                inputs.keep(thread_id, turn.persona, ids)
                by_id = {e["id"]: e for e in inputs.items(*key)}
                for idx, iid in enumerate(ids):
                    item = by_id.get(iid)
                    if item is not None:
                        t = Turn.of_entry(*key, item)
                        t.held = turn.held
                        t.fresh_retries = turn.fresh_retries + 1
                        if idx == 0:
                            t.force_fresh = True
                        retry_turns.append(t)
            else:
                t = Turn(turn.thread_id, turn.persona, turn.chain, turn.reason,
                         model=turn.model, attachments=list(turn.attachments),
                         note=turn.note, briefed_at=turn.briefed_at,
                         auto_title=turn.auto_title)
                t.held = turn.held
                t.fresh_retries = turn.fresh_retries + 1
                t.force_fresh = True
                retry_turns.append(t)
            if retry_turns and not getattr(self.broker, "stopping", False):
                self._unclaim(key, retry_turns)
        except _TurnInFlight as exc:
            # The session host was still clearing the previous turn's teardown.
            # Keep the durable input(s) at the head of the queue and retry once
            # the host finishes settling instead of dropping the queued input.
            turn.settle = False
            attempt = turn.in_flight_retries + 1
            delay = IN_FLIGHT_DELAYS[min(turn.in_flight_retries, len(IN_FLIGHT_DELAYS) - 1)]
            steps.log(f"{thread_id} {turn.persona}: session still finishing previous "
                      f"turn ({exc.reason}); retrying dispatch ({attempt}/{len(IN_FLIGHT_DELAYS)})")
            if not getattr(self.broker, "stopping", False):
                await asyncio.sleep(delay)
            retry_turns: list[Turn] = []
            if turn.input_id:
                ids = [turn.input_id, *turn.carried]
                inputs.keep(thread_id, turn.persona, ids)
                by_id = {e["id"]: e for e in inputs.items(*key)}
                for idx, iid in enumerate(ids):
                    item = by_id.get(iid)
                    if item is not None:
                        t = Turn.of_entry(*key, item)
                        t.held = turn.held
                        t.in_flight_retries = attempt
                        retry_turns.append(t)
            else:
                t = Turn(turn.thread_id, turn.persona, turn.chain, turn.reason,
                         model=turn.model, attachments=list(turn.attachments),
                         note=turn.note, briefed_at=turn.briefed_at,
                         auto_title=turn.auto_title)
                t.held = turn.held
                t.in_flight_retries = attempt
                retry_turns.append(t)
            if retry_turns and not getattr(self.broker, "stopping", False):
                self._unclaim(key, retry_turns)
        except OSError as exc:
            if not turn.dispatch and not getattr(self.broker, "remote", False):
                self._record_turn_retried(turn, "failed")
                active_engine = (self.turns.get(key) or {}).get("engine")
                failure = classify_turn_failure(
                    turn.persona, active_engine,
                    provider_error=str(exc),
                    stored_usage=_stored_provider_usage(active_engine),
                    message_id=_turn_message_id(turn.reason),
                    retryable=not turn.posted,
                    source=_turn_failure_source(turn.reason),
                )
                self.mark(thread_id, turn.persona, failure["text"], **failure["extra"])
                return
            # A failed cursor or markdown write is retryable. Keep the
            # same intent at the head, even if a shutdown interrupts us.
            turn.settle = False
            steps.log(f"{thread_id} {turn.persona}: retrying dispatch "
                      f"{turn.input_id} after IO failure ({exc})")
            await asyncio.sleep(1)
            entries = inputs.items(*key)
            item = next((entry for entry in entries if entry["id"] == turn.input_id), None)
            if item and not getattr(self.broker, "stopping", False):
                self._unclaim(key, [Turn.of_entry(*key, item)])
        except asyncio.CancelledError:
            turn.settle = False
            self._record_turn_retried(turn, "cancelled")
            raise
        except Exception as exc:  # noqa: BLE001 - one turn must not end the queue
            self._record_turn_retried(
                turn, "cancelled" if getattr(self.broker, "stopping", False) else "failed")
            if getattr(self.broker, "stopping", False):
                # Its input is kept for the next start, unless the turn
                # had already posted words.
                text = (ended_sentence(turn.persona, "stopping")
                        if turn.posted else None)
                if text:
                    self.mark(thread_id, turn.persona, text)
            elif isinstance(exc, NoSeat):
                self.mark(thread_id, turn.persona, str(exc))
            else:
                active_engine = (self.turns.get(key) or {}).get("engine")
                raw_exc = str(getattr(exc, "message", None) or exc)
                failure = classify_turn_failure(
                    turn.persona, active_engine,
                    provider_error=raw_exc,
                    stored_usage=_stored_provider_usage(active_engine),
                    message_id=_turn_message_id(turn.reason),
                    retryable=not turn.posted,
                    source=_turn_failure_source(turn.reason),
                )
                self.mark(thread_id, turn.persona, failure["text"], **failure["extra"])
        finally:
            if turn.settle:
                self._settle_inputs(key, [turn])
            self.turns.pop(key, None)
            self.turn_sessions.pop(key, None)
            self.turn_live.pop(key, None)
            # The row's `running` went false; the list hears it.
            self.publish(thread_id, {"type": "turn.finished",
                                     "persona": turn.persona})

    # -- ending a turn from the app (2026-11-10) -------------------------------

    def turn_of(self, session_id: str) -> str | None:
        """The thread whose turn in flight runs on this session, or None."""
        key = self.turn_key_of(session_id)
        return key[0] if key else None

    def turn_key_of(self, session_id: str) -> tuple[str, str] | None:
        for key, session in list(self.turn_sessions.items()):
            if getattr(session, "id", None) == session_id and key in self.turns:
                return key
        return None

    def mark_ended(self, session_id: str, by: str = threads.OWNER) -> str | None:
        """Record who stopped an active turn so it can keep the partial reply and post the stop as a system line."""
        key = self.turn_key_of(session_id)
        if key is None:
            return None
        self.turns[key]["ended_by"] = by
        return key[0]

    def ended_line(self, thread_id: str, persona: str, by: str) -> dict:
        return threads.append(
            thread_id, "system",
            f"{threads.display(by)} ended {threads.display(persona)}'s turn",
            kind="system")

    # -- one turn --------------------------------------------------------------

    def rotation(self, turn: Turn, engine: str) -> dict | None:
        """Whether this turn starts a fresh session because the member's
        session has grown past the threshold (2026-11-11): the context it
        last stated, or None to resume as before. Never while that session
        has anything out."""
        kept = threads.session_for(turn.thread_id, turn.persona)
        if not kept or kept.get("engine") != engine:
            return None          # fresh anyway
        live = self.live_session(turn.thread_id, turn.persona)
        record = live or (getattr(self.broker, "sessions", None) or {}).get(
            kept.get("session_id"))
        context = session_context(record) or kept.get("context")
        if not over_threshold(context):
            return None
        busy = getattr(live, "busy", None)
        if live is not None and (self.background_of(live) or working_now(live)
                                 or (callable(busy) and busy())):
            steps.log(f"{turn.thread_id} {turn.persona}: session "
                      f"{str(kept.get('session_id'))[:8]} is past the threshold "
                      f"({context['used']} tokens) but has work out; resumed")
            return None
        return context

    def agy_conversation_gone(self, turn: Turn, engine: str, inspected=None) -> str | None:
        """The Antigravity conversation this member's kept session would
        resume, when its files were cleared (lib/loam_agy_files.py
        ``clear_idle``, a week idle; 2026-11-16): the turn then starts a fresh
        session that is given the thread, since ``agy`` asked to resume a
        conversation it no longer has starts an empty one. None otherwise."""
        if engine != "antigravity":
            return None
        kept = threads.session_for(turn.thread_id, turn.persona)
        if not kept or kept.get("engine") != engine or not kept.get("session_id"):
            return None
        sid = kept["session_id"]
        live = (getattr(self.broker, "sessions", None) or {}).get(sid)
        conversation = getattr(inspected or live, "thread_id", None)
        if conversation is None and not getattr(self.broker, "remote", False):
            try:
                conversation = json.loads((cfg.SESSION_DIR / f"{sid}.json")
                                          .read_text(encoding="utf-8")).get("thread_id")
            except (OSError, ValueError, AttributeError):
                return None
        if not conversation:
            return None
        import loam_agy_files  # noqa: PLC0415
        db = loam_agy_files.root() / "conversations" / f"{conversation}.db"
        return None if db.exists() else conversation

    def agy_conversation_poisoned(self, turn: Turn, engine: str, inspected=None) -> tuple[str, str] | None:
        """``(conversation_or_session_id, reason)`` when a kept Antigravity
        session's conversation carries a terminal error step or ended its last
        turn with a poisoning error (such as ``NOT_FOUND``): ``agy`` 1.5.12
        would otherwise emit ``status: "ERROR"`` on every subsequent turn
        forever. Starting a fresh session hands the persona its thread summary
        and recent exchange cleanly."""
        if engine != "antigravity":
            return None
        kept = threads.session_for(turn.thread_id, turn.persona)
        if not kept or kept.get("engine") != engine or not kept.get("session_id"):
            return None
        sid = kept["session_id"]
        live = (getattr(self.broker, "sessions", None) or {}).get(sid)
        source = inspected or live
        conversation = getattr(source, "thread_id", None)
        turns = getattr(source, "turns", None)
        if (conversation is None or turns is None) and not getattr(self.broker, "remote", False):
            try:
                disk = json.loads((cfg.SESSION_DIR / f"{sid}.json").read_text(encoding="utf-8"))
            except (OSError, ValueError, AttributeError):
                disk = None
            if isinstance(disk, dict):
                if conversation is None:
                    conversation = disk.get("thread_id")
                if turns is None:
                    turns = disk.get("turns")
        if isinstance(turns, list) and turns and isinstance(turns[-1], dict):
            last = turns[-1]
            if last.get("poisoned") or agy.is_not_found_error(last.get("error")):
                return (conversation or sid,
                        "previous Antigravity turn failed and poisoned the conversation")
        if conversation:
            import loam_agy_files  # noqa: PLC0415
            if loam_agy_files.has_terminal_error(conversation):
                return (conversation,
                        "carries a terminal error step in its trajectory")
        return None

    async def _close_superseded_session(self, thread_id: str, persona: str,
                                        old_sid: str) -> None:
        """Close a superseded idle session if the host did not already close it
        during ``start_session`` (e.g., an in-process test broker, thread
        deletion, member removal, or a session host awaiting restart)."""
        sessions = getattr(self.broker, "sessions", None)
        if not isinstance(sessions, dict):
            return
        old = sessions.get(old_sid)
        if old is None:
            return
        is_live = getattr(old, "is_live", None)
        running = (callable(is_live) and is_live()) or getattr(old, "state", None) == "running"
        if not running:
            return
        busy = getattr(old, "busy", None)
        if (callable(busy) and busy()) or self.background_of(old) or working_now(old):
            return
        stop = getattr(old, "stop", None)
        if not callable(stop):
            return
        try:
            if getattr(self.broker, "remote", False):
                if _accepts_kwarg(stop, "superseded"):
                    await stop(superseded=True)
                else:
                    await stop()
                if getattr(old, "state", None) != "running":
                    sessions.pop(old_sid, None)
            elif _accepts_kwarg(stop, "reason"):
                await stop(reason="superseded")
            else:
                await stop()
        except Exception as exc:  # noqa: BLE001 - teardown must never fail the replacement turn
            if getattr(exc, "status", None) not in (404, 409):
                steps.log(f"{thread_id} {persona}: failed to close superseded "
                          f"session {old_sid[:8]} ({exc})")

    async def close_thread_sessions(self, thread_id: str,
                                    personas: list[str] | None = None,
                                    kept_map: dict | None = None) -> None:
        """Close idle resident sessions for ``thread_id`` (all members, or only
        ``personas``) when a thread is deleted or members are removed."""
        kept = kept_map if kept_map is not None else (
            threads.load_state("sessions.json").get(thread_id) or {})
        targets = set(personas) if personas is not None else None
        sids: list[tuple[str, str]] = []
        for persona, row in kept.items():
            if targets is not None and persona not in targets:
                continue
            sid = row.get("session_id") if isinstance(row, dict) else None
            if sid:
                sids.append((persona, sid))
        sessions = getattr(self.broker, "sessions", None)
        if isinstance(sessions, dict):
            seen = {sid for _, sid in sids}
            for sid, sess in list(sessions.items()):
                if sid in seen:
                    continue
                if getattr(sess, "loam_thread_id", None) != thread_id:
                    continue
                persona = getattr(sess, "agent", "")
                if targets is not None and persona not in targets:
                    continue
                sids.append((persona, sid))
        for persona, sid in sids:
            self.stop_tail(thread_id, persona)
            await self._close_superseded_session(thread_id, persona, sid)

    async def _session(self, turn: Turn, meta: dict, engine: str,
                       model: str | None = None, fresh: bool = False,
                       effort: str | None = None):
        kept = threads.session_for(turn.thread_id, turn.persona)
        old_sid = kept.get("session_id") if isinstance(kept, dict) else None
        resume = bool(kept and kept.get("engine") == engine) and not fresh
        deadline = time.monotonic() + CAP_WAIT_S
        said_wait = False
        wait_start: float | None = None
        wait_started_at: str | None = None
        wait_retries = 0
        wait_reason = "memory"
        wait_mem: dict | None = None
        recorded_wait = False
        start_key = f"{turn.thread_id}/{turn.persona}/{turn.input_id}/{engine}"
        if getattr(turn, "fresh_retries", 0):
            start_key += f"/fresh-{turn.fresh_retries}"
        try:
            while True:
                try:
                    start_kw = {}
                    if getattr(self.broker, "remote", False):
                        start_kw["start_key"] = start_key
                    if model:
                        start_kw["model"] = model
                    if effort:
                        start_kw["effort"] = effort
                    if _accepts_kwarg(self.broker.start_session, "loam_thread_id"):
                        start_kw["loam_thread_id"] = turn.thread_id
                    session = await self.broker.start_session(
                        turn.persona, kept["session_id"] if resume else None,
                        resume=resume, provider=engine, **start_kw)
                    if wait_retries > 0 and not recorded_wait:
                        recorded_wait = True
                        dur = round(time.monotonic() - (wait_start or time.monotonic()), 1)
                        limits.record_safe(
                            "chat_wait",
                            outcome="started",
                            subject={"agent": turn.persona, "thread": turn.thread_id,
                                     "session": getattr(session, "id", None)},
                            duration_s=dur,
                            started_at=wait_started_at,
                            memory=wait_mem,
                            detail={"reason": wait_reason, "retries": wait_retries,
                                    "provider": engine},
                        )
                    # In the background: the check never holds a turn up.
                    asyncio.get_running_loop().create_task(
                        self._memory_pins(turn.thread_id, engine))
                    break
                except Exception as exc:  # noqa: BLE001
                    status = getattr(exc, "status", None)
                    if status == 429:
                        detail = getattr(exc, "detail", None) or {}
                        if wait_retries == 0:
                            wait_start = time.monotonic()
                            wait_started_at = limits.now_iso()
                            wait_reason = detail.get("reason") or "memory"
                            dmem = detail.get("memory") or {}
                            wait_mem = limits.snapshot_memory(
                                available_mb=dmem.get("available_mb"),
                                reserve_mb=dmem.get("reserve_mb"),
                                start_mb=dmem.get("need_mb"),
                            )
                        wait_retries += 1
                        if time.monotonic() >= deadline:
                            if not recorded_wait:
                                recorded_wait = True
                                dur = round(time.monotonic() - (wait_start or time.monotonic()), 1)
                                limits.record_safe(
                                    "chat_timeout",
                                    outcome="timed_out",
                                    subject={"agent": turn.persona, "thread": turn.thread_id},
                                    duration_s=dur,
                                    started_at=wait_started_at,
                                    memory=wait_mem,
                                    detail={"reason": wait_reason, "retries": wait_retries,
                                            "provider": engine},
                                )
                            raise NoSeat(no_seat_sentence(turn.persona, detail)) from exc
                        if not said_wait:
                            # Said once, in the thread and on the stream, so the
                            # wait is something a person can see happening.
                            said_wait = True
                            text = waiting_sentence(turn.persona, detail)
                            active = self.turns.get(turn.key)
                            if active is not None:
                                active["waiting"] = text
                            # State on the turn, never a line in the record
                            # (2026-11-19): the app draws `waiting`.
                            self.publish(turn.thread_id, {
                                "type": "turn.waiting", "persona": turn.persona,
                                "text": text})
                        await asyncio.sleep(CAP_RETRY_S)
                        continue
                    if resume and status in (404, 409):
                        resume = False
                        continue
                    raise
        except BaseException:
            if wait_retries > 0 and not recorded_wait:
                recorded_wait = True
                dur = round(time.monotonic() - (wait_start or time.monotonic()), 1)
                limits.record_safe(
                    "chat_wait",
                    outcome="cancelled",
                    subject={"agent": turn.persona, "thread": turn.thread_id},
                    duration_s=dur,
                    started_at=wait_started_at,
                    memory=wait_mem,
                    detail={"reason": wait_reason, "retries": wait_retries,
                            "provider": engine},
                )
            raise
        active = self.turns.get(turn.key)
        if active is not None:
            active.pop("waiting", None)
        if old_sid and getattr(session, "id", None) != old_sid:
            await self._close_superseded_session(turn.thread_id, turn.persona, old_sid)
        title = f"Thread · {meta['title']}"
        configure = getattr(session, "configure_thread", None)
        if configure is None:
            await configure_thread(session, title, model, effort)
        else:
            await configure(title, model, effort)
            await session.attach(session.seq)
        return session, (kept if resume else None)

    async def _prepare_turn(self, turn, meta, engine, model, effort):
        rotated = self.rotation(turn, engine)
        if rotated is not None:
            old = threads.session_for(turn.thread_id, turn.persona) or {}
            # Nothing of the old session's is lost: a reply it made that no
            # watch heard is posted now, as at any resumed turn.
            prior = self.live_session(turn.thread_id, turn.persona) or \
                (getattr(self.broker, "sessions", None) or {}).get(old.get("session_id"))
            if prior is not None:
                await self.recover_late(turn, prior, old, engine, model)
            steps.COUNTS["rotated"] += 1
            steps.log(f"{turn.thread_id} {turn.persona}: session "
                      f"{str(old.get('session_id'))[:8]} holds {rotated['used']} "
                      f"tokens (rotates at {rotate_at(rotated)}); this turn starts "
                      f"a fresh one")
        force_fresh = bool(getattr(turn, "force_fresh", False))
        inspected = None
        if rotated is None and not force_fresh and engine == "antigravity" and getattr(self.broker, "remote", False):
            kept = threads.session_for(*turn.key) or {}
            sid = kept.get("session_id")
            if sid and kept.get("engine") == engine and sid not in self.broker.sessions:
                try:
                    inspected = await self.broker.inspect(sid)
                except Exception as exc:
                    if getattr(exc, "status", None) != 404:
                        raise
        gone = None if (rotated is not None or force_fresh) else self.agy_conversation_gone(turn, engine, inspected)
        if gone:
            steps.log(f"{turn.thread_id} {turn.persona}: Antigravity conversation "
                      f"{gone[:8]} was cleared after a week idle; this turn "
                      f"starts a fresh session")
        poisoned = (None if (rotated is not None or force_fresh or gone)
                    else self.agy_conversation_poisoned(turn, engine, inspected))
        if poisoned:
            cid, why = poisoned
            steps.log(f"{turn.thread_id} {turn.persona}: Antigravity conversation "
                      f"{cid[:8]} {why}; this turn starts a fresh session")
        fresh_start = rotated is not None or force_fresh or bool(gone) or bool(poisoned)
        if rotated is None:
            old = threads.session_for(turn.thread_id, turn.persona) or {}
            if old.get("session_id") and (fresh_start or old.get("engine") != engine):
                prior = self.live_session(turn.thread_id, turn.persona) or \
                    (getattr(self.broker, "sessions", None) or {}).get(old.get("session_id"))
                if prior is not None:
                    await self.recover_late(turn, prior, old,
                                            old.get("engine") or engine, model)
        session, kept = await self._session(
            turn, meta, engine, model,
            fresh=fresh_start,
            effort=effort)
        # The thread as it stands now the session is open: another member may
        # have spoken while this one waited for its seat.
        meta, msgs, _ = threads.read(turn.thread_id)
        # What a persona carries into a turn (2026-11-11): the recent
        # exchange, and on a fresh session its own summary too; on a resumed
        # one, what in that exchange is new to it.
        window = threads.recent_window(msgs)
        summary, summary_through, unshown = None, None, 0
        if kept:
            cut = threads._num(kept.get("through"))
            unseen = [m for m in msgs if threads._num(m.get("id")) > cut
                      and m.get("author") != turn.persona]
            if not unseen and str(turn.reason).startswith("retry:"):
                retry_id = _turn_message_id(turn.reason)
                if retry_id:
                    retry_num = threads._num(retry_id)
                    unseen = [m for m in msgs if threads._num(m.get("id")) >= retry_num
                              and m.get("author") != turn.persona]
            shown = {m.get("id") for m in window}
            news = [m for m in unseen if m.get("id") in shown]
            unshown = len(unseen) - len(news)
        else:
            news = window
            summary, summary_through, _ = prior_summary(turn.key)
        ask_title = bool(turn.auto_title and threads.can_auto_title(turn.thread_id, meta))
        turn.auto_title = ask_title
        prompt = threads.turn_prompt(meta, turn.persona, news, fresh=kept is None,
                                     record=msgs, summary=summary, unshown=unshown,
                                     summary_through=summary_through,
                                     auto_title=ask_title)
        if turn.note:
            prompt += "\n\n" + turn.note
        held = held_line(turn)
        if held:
            prompt += "\n\n" + held
        # A scheduled run of this persona's that failed since it last heard
        # (2026-11-18): one line, once, at the top of its next turn on any
        # thread and any provider; cleared by that lane's next good run.
        dark = lane_notice.take(turn.persona)
        if dark:
            prompt = dark + "\n\n" + prompt
            steps.log(f"{turn.thread_id} {turn.persona}: told of a failed "
                      f"scheduled run: {dark[:200]}")
        through = threads.latest_id(msgs) or "m0"
        return session, kept, prompt, through

    async def _restore_steers(self, turn, session, history):
        """Reconcile claimed FIFO batches before the replacement reader runs."""
        intent = turn.dispatch
        receipts = {e["dispatch_id"] for e in history if e.get("dispatch_id")}
        entries = {i["id"]: i for i in inputs.items(*turn.key)}
        refused = []
        for steer in list(intent["steers"]):
            accepted = steer["id"] in receipts
            if not accepted and session.incarnation == intent["incarnation"]:
                seq = await session.dispatch(steer["id"], steer["text"],
                                             steer["attachments"], steer=True)
                accepted = seq is not None
            if accepted:
                turn.carried.extend(steer["inputs"])
                turn.steered_messages.extend(steer.get("messages") or [])
                if any(entries.get(i, {}).get("kind") == "result"
                       or str(entries.get(i, {}).get("reason") or "").startswith("job:")
                       for i in (steer.get("inputs") or [])):
                    turn.steered_results = True
                if steer.get("auto_title"):
                    turn.auto_title = True
            else:
                refused.extend(Turn.of_entry(*turn.key, entries[i])
                               for i in steer["inputs"] if i in entries)
                intent["steers"].remove(steer)
        if refused:
            inputs.bind(*turn.key, turn.input_id, intent)
            self._unclaim(turn.key, refused)

    async def run_turn(self, turn: Turn) -> dict | None:
        meta, msgs, _ = threads.read(turn.thread_id)
        if turn.persona not in meta["members"]:
            return None
        # A watch kept on this member's session since its last turn lets
        # go: this turn reads the session from here.
        self.stop_tail(turn.thread_id, turn.persona)
        if turn.dispatch:
            engine, model, effort = (turn.dispatch[key] for key in ("engine", "model", "effort"))
        else:
            from loam_provider_defaults import SETUP, effort_fits  # noqa: PLC0415
            choice = await asyncio.to_thread(threads.persona_defaults, turn.persona,
                                             meta["engines"].get(turn.persona))
            engine = choice["provider"]
            if not engine:
                self.mark(turn.thread_id, turn.persona, SETUP)
                return None
            model = turn.model or (meta.get("models") or {}).get(turn.persona) or choice["model"]
            raw_effort = (meta.get("efforts") or {}).get(turn.persona) or choice["effort"]
            effort = raw_effort if effort_fits(engine, model, raw_effort) else None
            if engine == "antigravity" and model:
                model, effort = agy.resolve_variant(model, effort)
        others = [t["persona"] for t in self.live_turns(turn.thread_id)
                  if t["persona"] != turn.persona]
        if others:
            # Started while another member's turn runs (2026-11-10): before,
            # it waited for that turn to finish.
            steps.COUNTS["parallel"] = steps.COUNTS.get("parallel", 0) + 1
            steps.log(f"{turn.thread_id} {turn.persona}: turn starts while "
                      f"{', '.join(others)} {'is' if len(others) == 1 else 'are'} "
                      f"mid-turn; they run in parallel")
        self.turns[turn.key] = {"persona": turn.persona, "engine": engine,
                                "model": model, "effort": effort,
                                "started_at": threads.now_iso(),
                                "started_ts": time.time()}
        self.clear_mark(turn.thread_id, turn.persona)
        self.publish(turn.thread_id, {"type": "turn.started", "persona": turn.persona,
                                      "engine": engine, "model": model,
                                      **({"effort": effort} if effort else {})})
        recovering = turn.dispatch is not None
        same_host = False
        if recovering:
            intent = turn.dispatch
            remote = getattr(self.broker, "remote", False)
            if remote:
                session = await self.broker.inspect(intent["session_id"])
                await session.attach(intent["since"])
            else:
                session = self.broker.load(intent["session_id"])
            if session.agent != turn.persona or session.provider != engine:
                raise ValueError("dispatch belongs to another provider session")
            kept, prompt, through = intent["previous"], intent["prompt"], intent["through"]
            history = session.replay(intent["since"])
            receipt = next((e["seq"] for e in history if e.get("type") == "broker.user_message"
                            and e.get("dispatch_id") == turn.input_id), None)
            same_host = session.incarnation == intent["incarnation"]
            if receipt is None and not same_host:
                # The old host exited before its journalled write. A new
                # process can take this intent with its original binding.
                retry_kw = {"model": model, "effort": intent["effort"]}
                if _accepts_kwarg(self.broker.start_session, "loam_thread_id"):
                    retry_kw["loam_thread_id"] = turn.thread_id
                session = await self.broker.start_session(
                    turn.persona, session.id, resume=bool(kept), provider=engine,
                    **retry_kw)
                if remote:
                    await session.configure_thread(f"Thread · {meta['title']}", model, intent["effort"])
                    await session.attach(intent["since"])
                else:
                    session.tell_time = False
                    session.idle_timeout_s = cfg.THREAD_IDLE_S
                history = session.replay(intent["since"])
                intent["incarnation"] = session.incarnation
                inputs.bind(*turn.key, turn.input_id, intent)
            self.turns[turn.key].update(engine=engine, model=model,
                                        started_ts=intent["started_ts"])
        else:
            session, kept, prompt, through = await self._prepare_turn(
                turn, meta, engine, model, effort)
            receipt = None
            if hasattr(session, "dispatch"):
                if turn.input_id is None:
                    raise OSError("turn must have a durable input before dispatch")
                turn.dispatch = {
                    "session_id": session.id, "incarnation": session.incarnation,
                    "engine": engine, "model": model, "effort": effort,
                    "previous": kept, "through": through, "since": session.seq,
                    "prompt": prompt, "started_ts": self.turns[turn.key]["started_ts"],
                    "steers": [],
                }
                inputs.bind(*turn.key, turn.input_id, turn.dispatch)
        turn.read_through = through

        queue: asyncio.Queue = asyncio.Queue()
        if recovering:
            for event in history:
                queue.put_nowait(event)
            if receipt is not None and (not same_host or session.state != "running"):
                queue.put_nowait(None)
        session.watch(queue)
        self.turn_sessions[turn.key] = session
        self.turn_live[turn.key] = turn
        follow_s = STEER_FOLLOW_S.get(engine, 0.0)
        steered_since = False   # a steer went in since the last `result`
        # The new writer is behind this session from here: the transcript
        # hook stops filing a second copy of its turns (2026-11-10).
        mark(session, turn.thread_id)
        # Replies the last turn's watcher never saw, posted before this one.
        if kept and not turn.dispatch:
            await self.recover_late(turn, session, kept, engine, model)

        reply = Reply()
        posted: list[dict] = []
        ended = None
        exit_reason = None
        waiting = False
        turn_open = True
        rate_limit_info: dict | None = None
        provider_error: str | None = None
        api_retry_error: str | None = None
        synthetic_error: str | None = None
        synthetic_text: str | None = None
        has_real_output = False
        result_error: dict | None = None
        last_context: dict | None = None
        self.turns[turn.key]["turn_open"] = True

        def emit_draft() -> None:
            shown = self.shown_draft(turn, reply)
            if shown is not None:
                active = self.turns.get(turn.key)
                if active is not None:
                    active.pop("step", None)
                    _sync_live_turn(active, turn, reply)
                self.publish(turn.thread_id, {
                    "type": "message.delta", "persona": turn.persona,
                    **shown})

        def step(label: str, top: bool = True, ends: bool | None = None,
                 **extra) -> None:
            prev_did = max((i for i, seg in enumerate(reply.ordered) if "did" in seg),
                           default=-1)
            was_first = not any("text" in seg for seg in reply.ordered[:prev_did + 1])
            closed_said = reply.step(label, top, ends)
            closed_visible = (_visible_segment_text(
                turn, reply, closed_said, first_text=was_first)
                if closed_said else "")
            active = self.turns.get(turn.key)
            if active is not None and not extra.get("waiting"):
                active["step"] = label
                active["steps"] = len(reply.did)
                active["did"] = [dict(d) for d in reply.did[-50:]]
                _sync_live_turn(active, turn, reply)
            self.publish(turn.thread_id, {
                "type": "turn.step", "persona": turn.persona,
                "label": label, "steps": len(reply.did),
                **({"said": closed_visible} if closed_visible else {}),
                **extra})

        def parked_done() -> bool:
            """A parked turn whose session has nothing out and is not
            mid-turn: what the last `result` was waiting for has settled."""
            if turn_open:
                return False
            behind = getattr(session, "working_behind", None)
            return not (callable(behind) and behind()) and not working_now(session)

        def park(on: bool) -> None:
            """The turn is parked on its background tasks, or back from them."""
            nonlocal waiting
            waiting = on
            active = self.turns.get(turn.key)
            if active is not None:
                active["on_background"] = on
                if on:
                    # A message that arrived while this turn was generating
                    # is answered now its words are done (2026-11-10).
                    self.hand_over(turn.key)
            self.members_changed(turn.thread_id)

        def waiting_on(tasks: list) -> str:
            named = [t.get("description") for t in tasks
                     if isinstance(t, dict) and t.get("description")]
            return WAITING_LABEL + (f": {named[0][:80]}" if named else "")

        def flush(why: str, more: bool) -> None:
            """One harness turn, one message (2026-11-10). Until then a turn
            that went on after its own `result` -- a background task's
            notification handing the session another turn -- was one
            message whose text was the LAST reply's, and every reply before
            it survived only as a 160-character `Said:` step.

            A harness turn that said nothing is not a message: its steps go
            on to the reply that does say something, or, when none comes,
            into the full record alone (the end of ``run_turn``)."""
            nonlocal reply, has_real_output
            if not _spoken_for_turn(turn, reply):
                if reply.did and more:
                    steps.COUNTS["carried"] += 1
                    steps.log(f"{turn.thread_id} {turn.persona}: a harness turn said "
                              f"nothing; its {len(reply.did)} step(s) carry on")
                return
            msg = self.post_reply(turn, session, reply, engine, model, why, effort=effort)
            posted.append(msg)
            reply = Reply()
            has_real_output = False
            active = self.turns.get(turn.key)
            if active is not None:
                active.pop("step", None)
                active.pop("steps", None)
                active.pop("did", None)
                active.pop("segments", None)
                active.pop("draft", None)
                active.pop("reply_to", None)

        import loam_recent  # noqa: PLC0415
        try:
            vault_snap = await asyncio.to_thread(loam_recent.snapshot_vault)
        except Exception:  # noqa: BLE001
            vault_snap = {}
        snap_started = time.time()
        try:
            restored_steers = {}
            if recovering:
                await self._restore_steers(turn, session, history)
                restored_steers = {s["id"]: s for s in turn.dispatch["steers"]}
            try:
                if turn.dispatch:
                    if receipt is None or (same_host and session.state == "running"):
                        receipt = await session.dispatch(turn.input_id, prompt, turn.attachments)
                    if kept:
                        await self.recover_late(turn, session, kept, engine, model, before=receipt)
                elif turn.attachments:
                    await session.send_message(prompt, turn.attachments)
                else:
                    await session.send_message(prompt)
            except Exception as exc:  # noqa: BLE001
                detail = getattr(exc, "detail", None)
                reclaimed = detail.get("reclaimed") if isinstance(detail, dict) else None
                exited_before_send = (
                    isinstance(detail, dict) and detail.get("exited") is True
                )
                retry_reason = (
                    reclaimed if reclaimed in RECLAIM_REASONS
                    else ("exited" if exited_before_send else None)
                )
                if (retry_reason is not None
                        and not getattr(self.broker, "stopping", False)):
                    if turn.reclaims < RECLAIM_RETRIES:
                        raise _Reclaimed(retry_reason) from exc
                    self._record_turn_retried(turn, "exhausted", session=session,
                                              provider=engine, reason=retry_reason)
                if (_is_in_flight_error(exc)
                        and not getattr(self.broker, "stopping", False)
                        and turn.in_flight_retries < len(IN_FLIGHT_DELAYS)):
                    raise _TurnInFlight(str(getattr(exc, "message", None) or exc)) from exc
                raise
            # The once-only mark, with no await between the send and it.
            turn.sent = True
            if turn.input_id:
                try:
                    inputs.mark_sent(turn.thread_id, turn.persona, [turn.input_id])
                except OSError as exc:
                    steps.log(f"{turn.thread_id} {turn.persona}: input list not "
                              f"marked ({exc})")
            self.turn_watch[turn.key] = queue
            queued = self.queues.get(turn.key)
            if queued is not None and not queued.empty():
                self.steer_soon(turn.key)
            heard = False        # an assistant event since the last result
            empty_until = None   # watching on past an empty result, until
            # No deadline (2026-11-10): the watch ends on the turn's
            # `result`, its session's exit or close, or a person ending it.
            while ended is None:
                if empty_until is not None and time.monotonic() >= empty_until:
                    ended = "result"   # the empty result was the end after all
                    break
                # Parked, a look every PARKED_CHECK_S at whether anything is
                # still out; otherwise the next event, however long it takes.
                wait = (PARKED_CHECK_S if waiting else None) \
                    if empty_until is None else \
                    max(0.01, empty_until - time.monotonic())
                try:
                    async with asyncio.timeout(wait):
                        event = await queue.get()
                except TimeoutError:
                    if waiting and parked_done():
                        # Parked on background work that has since settled
                        # with no event to say so: the turn is over.
                        steps.log(f"{turn.thread_id} {turn.persona}: nothing is "
                                  f"out any more; the parked turn ends")
                        ended = "result"
                    elif waiting:
                        # A message refused the hand-over while the turn was
                        # still generating is asked again at every look
                        # (2026-11-14): before, it was asked once, and m6 in
                        # t-232b9184 waited 90 s for the owner's next message.
                        self.hand_over(turn.key)
                    continue
                if isinstance(event, Exception):
                    raise OSError(str(event)) from event
                if event is None:
                    ended = "closed"
                    break
                if event.get("type") == HAND_OVER:
                    active = self.turns.get(turn.key) or {}
                    if waiting and not working_now(session):
                        ended = "handed"
                        break
                    # Back from its background work since: it is generating
                    # again, and the message waits for this turn's next
                    # park or its end.
                    active["handing"] = False
                    continue
                if receipt is not None and event.get("seq", receipt) < receipt:
                    # A previous background reply can arrive between saving
                    # the intent and the host accepting this prompt.
                    continue
                turn.cursor = event.get("seq", turn.cursor)
                reply.keep(event)
                kind = event.get("type")
                top = event.get("parent_tool_use_id") is None
                if kind == "broker.user_message" and event.get("steered"):
                    steered_since = True
                    restore = restored_steers.pop(event.get("dispatch_id"), None)
                    if restore and restore["messages"]:
                        turn.read_through = threads.max_id(turn.read_through, *restore["messages"])
                        self.turns[turn.key].setdefault("steered", []).extend(restore["messages"])
                        turn.steered_messages.extend(restore["messages"])
                    continue
                if kind == "rate_limit_event":
                    info = event.get("rate_limit_info") or event.get("rate_limit")
                    if isinstance(info, dict):
                        rate_limit_info = info
                elif kind == "system" and event.get("subtype") == "provider_error":
                    msg_text = event.get("message")
                    if isinstance(msg_text, str) and msg_text.strip():
                        provider_error = msg_text.strip()
                elif kind == "system" and event.get("subtype") == "api_retry":
                    err_cat = event.get("error")
                    if isinstance(err_cat, str) and err_cat.strip():
                        api_retry_error = err_cat.strip()
                elif kind == "stream_event" and top:
                    inner = event.get("event") or {}
                    delta = inner.get("delta") or {}
                    if inner.get("type") == "content_block_delta" and \
                            delta.get("type") == "text_delta":
                        chunk = delta.get("text") or ""
                        if turn.reclaims > 0 and not turn.reclaim_recorded and chunk.strip():
                            self._record_turn_retried(
                                turn, "replied", session=session, provider=engine)
                        reply.add_delta(chunk)
                        emit_draft()
                elif kind == "assistant":
                    heard = True
                    empty_until = None
                    msg_obj = event.get("message") or {}
                    is_synthetic = top and msg_obj.get("model") == "<synthetic>"
                    if is_synthetic and isinstance(event.get("error"), str) and event["error"].strip():
                        synthetic_error = event["error"].strip()
                    for block in msg_obj.get("content") or []:
                        if not isinstance(block, dict):
                            continue
                        if block.get("type") == "text" and top:
                            text = block.get("text") or ""
                            if is_synthetic:
                                if text.strip():
                                    synthetic_text = text.strip()
                                if not synthetic_error:
                                    reply.said(text)
                                    if text.strip() and reply.draft.strip() != reply.shown.strip():
                                        emit_draft()
                            else:
                                if text.strip():
                                    has_real_output = True
                                if turn.reclaims > 0 and not turn.reclaim_recorded and text.strip():
                                    self._record_turn_retried(
                                        turn, "replied", session=session, provider=engine)
                                reply.said(text)
                                if text.strip() and reply.draft.strip() != reply.shown.strip():
                                    emit_draft()
                        elif block.get("type") == "tool_use":
                            has_real_output = True
                            label = step_label(block)
                            step(label if top else "↳ " + label, top)
                elif kind in ("broker.permission_request",
                              "broker.permission_resolved"):
                    self.publish(turn.thread_id, {
                        **event, "persona": turn.persona,
                        "session_id": session.id})
                elif kind == "broker.background_tasks" and event.get("count"):
                    self.note_launched(turn.key, event, reply, posted)
                    # The harness says work it launched is still running
                    # (2026-11-09): an explicit waiting state on the stream.
                    if not waiting:
                        park(True)
                        step(waiting_on(event.get("tasks") or []), ends=False,
                             waiting=True, tasks=event.get("tasks") or [])
                    else:
                        self.members_changed(turn.thread_id)
                elif kind == "result" and top and not heard \
                        and event.get("num_turns") == 0 \
                        and not event.get("is_error"):
                    # An empty result: nothing was asked of the model in it.
                    # The real turn is still to come; keep watching a while.
                    empty_until = time.monotonic() + EMPTY_RESULT_GRACE_S
                    steps.log(f"{turn.thread_id} {turn.persona}: an empty result "
                              f"(num_turns 0) is not the end of the turn")
                elif kind == "result" and top:
                    ctx = event.get("context")
                    if isinstance(ctx, dict) and isinstance(ctx.get("used"), int):
                        last_context = {"used": ctx["used"], "window": ctx.get("window")}
                    heard = False
                    empty_until = None
                    turn_open = False
                    active = self.turns.get(turn.key)
                    if active is not None:
                        active["turn_open"] = False
                    ended_by_now = (active or {}).get("ended_by")
                    subtype = event.get("subtype")
                    is_err = (
                        bool(event.get("is_error"))
                        or (subtype not in (None, "success")
                            and not (ended_by_now and subtype == "error_interrupted"))
                        or (bool(synthetic_error) and not has_real_output)
                    )
                    if is_err and not ended_by_now:
                        result_error = event
                        if not has_real_output:
                            if not synthetic_text and reply.spoken():
                                synthetic_text = reply.spoken()
                            reply.segments.clear()
                            reply.ordered.clear()
                            reply._block_draft = ""
                            reply.draft = ""
                            reply.shown = ""
                    behind = getattr(session, "working_behind", None)
                    more = (event["working_behind"] if "working_behind" in event
                            else bool(callable(behind) and behind()))
                    follow = steered_since and follow_s > 0
                    steered_since = False
                    flush("result", more or follow)
                    self.members_changed(turn.thread_id)
                    if more:
                        # The turn's result came with its children still
                        # out; the CLI hands the persona another turn when
                        # they report. That turn is its own message.
                        if not waiting:
                            park(True)
                            step(waiting_on(getattr(session, "background_tasks", [])),
                                 ends=False, waiting=True)
                        else:
                            # Parked since before this result (a task launched
                            # mid-turn): a message the hand-over refused while
                            # the turn generated is delivered now (2026-11-14).
                            self.hand_over(turn.key)
                        continue
                    if follow:
                        # A steer may have landed after the model's last
                        # words: Claude Code answers it in a harness turn of
                        # its own that opens at once. Watch for it a moment;
                        # its answer is this turn's next message.
                        empty_until = time.monotonic() + follow_s
                        continue
                    ended = "result"
                elif kind == "broker.background_tasks":
                    self.members_changed(turn.thread_id)
                elif kind == "system" and event.get("subtype") == "init":
                    turn_open = True
                    active = self.turns.get(turn.key)
                    if active is not None:
                        active["turn_open"] = True
                    if empty_until is not None and not waiting:
                        empty_until = None   # the steered message's own turn
                    if waiting:
                        park(False)          # the follow-up turn has begun
                elif kind == "broker.exit":
                    ended = "exit"
                    exit_reason = event.get("reason")
            lock = self.steer_locks.get(turn.key)
            if lock is not None and lock.locked():
                # Close this turn to new steers, but keep reading while the
                # last write is acknowledged. Events arriving in that gap
                # belong in the queue inherited by the after-result watch.
                self.turn_watch.pop(turn.key, None)
                async with lock:
                    pass
        finally:
            session.unwatch(queue)
            if self.turn_watch.get(turn.key) is queue:
                self.turn_watch.pop(turn.key, None)
            # Schedule attribution diff in the thread pool without awaiting
            # here so remember_session(..., watch=...) runs synchronously on
            # the same tick after flush().
            if vault_snap is not None:
                try:
                    asyncio.get_running_loop().run_in_executor(
                        None,
                        lambda: loam_recent.record_diff(
                            vault_snap, kind="agent", actor=turn.persona,
                            source="turn", started_at=snap_started))
                except Exception:  # noqa: BLE001
                    pass
        # What this turn read is what it has seen -- its prompt and anything
        # steered into it -- unless it died before a word came back: then
        # what it was shown is still news to the next turn, and nothing reads
        # as answered that was not (2026-11-14).
        ended_by = (self.turns.get(turn.key) or {}).get("ended_by")
        failure = None
        if not ended_by and (
            result_error is not None
            or (provider_error and not posted and not _spoken_for_turn(turn, reply))
            or (synthetic_error and not posted and not has_real_output)
        ):
            failure = classify_turn_failure(
                turn.persona, engine,
                result_event=result_error,
                provider_error=provider_error,
                rate_limit=rate_limit_info,
                api_retry_error=api_retry_error,
                synthetic_error=synthetic_error,
                synthetic_text=synthetic_text,
                stored_usage=_stored_provider_usage(engine),
                message_id=_turn_message_id(turn.reason),
                retryable=not posted and not _spoken_for_turn(turn, reply),
                source=_turn_failure_source(turn.reason),
            )
        through = turn.read_through or through
        seen = through
        if (ended in ("exit", "closed") or failure is not None) \
                and not posted and not _spoken_for_turn(turn, reply) \
                and not ended_by:
            seen = (kept or {}).get("through") or "m0"
            if (ended == "exit" and exit_reason in RECLAIM_REASONS
                    and not reply.did
                    and not getattr(self.broker, "stopping", False)):
                if turn.reclaims < RECLAIM_RETRIES:
                    threads.remember_session(turn.thread_id, turn.persona, session.id,
                                             engine, seen, seq=turn.cursor,
                                             context=session_context(session), watch=False)
                    raise _Reclaimed(exit_reason)
                self._record_turn_retried(turn, "exhausted", session=session,
                                          provider=engine, reason=exit_reason)
            if (engine == "antigravity"
                    and failure is not None
                    and agy.is_not_found_error(failure.get("error"))
                    and not getattr(self.broker, "stopping", False)):
                if turn.fresh_retries < FRESH_RETRIES:
                    threads.remember_session(turn.thread_id, turn.persona, session.id,
                                             engine, seen, seq=turn.cursor,
                                             context=session_context(session), watch=False)
                    raise _RetryFresh(failure["error"])
            why_unseen = failure["kind"] if failure is not None else ended
            steps.log(f"{turn.thread_id} {turn.persona}: turn ended ({why_unseen}) "
                      f"before any reply; its messages stay new to the next turn")
        turn_ctx = session_context(session, last_context)
        due = self.summary_due(turn, session, context=turn_ctx) if ended in ("result", "handed") else None
        threads.remember_session(turn.thread_id, turn.persona, session.id,
                                 engine, seen, seq=turn.cursor, summary_due=due,
                                 context=turn_ctx,
                                 watch=ended == "result" and getattr(self.broker, "remote", False))
        if ended == "handed":
            # Its words were posted at its `result`; what it waits on is the
            # next turn's to hear, on the same session (2026-11-10). No
            # system line, no after-result watch: the next turn is starting.
            if _spoken_for_turn(turn, reply):
                posted.append(self.post_reply(turn, session, reply, engine, model,
                                              "handed", effort=effort))
            elif reply.did:
                # Steps since its `result` and before the hand-over; nothing
                # at all is the usual case and writes nothing.
                self.keep_unspoken(turn, session, reply, posted, through, "handed", effort=effort)
            turn.completed, turn.posted = True, bool(posted)
            steps.COUNTS["delivered_while_waiting"] += 1
            tasks = [t.get("description") or t.get("id")
                     for t in background_list(session)]
            steps.log(f"{turn.thread_id} {turn.persona}: input arrived while "
                      f"its turn waited on background work "
                      f"({'; '.join(str(t) for t in tasks) or 'settling'}); "
                      f"delivered now into session {session.id[:8]}")
            mark(session, turn.thread_id)
            return posted[-1] if posted else None
        if ended_by and ended != "result":
            # Ended from the app (2026-11-10): what it said stays, nothing
            # pretends it was a reply, no mention in it starts a turn, and
            # one quiet line says who ended it.
            if _spoken_for_turn(turn, reply):
                self.post_reply(turn, session, reply, engine, model, "ended",
                                mentions=False, effort=effort)
            else:
                self.keep_unspoken(turn, session, reply, posted, through, "ended", effort=effort)
            turn.completed = True
            line = self.ended_line(turn.thread_id, turn.persona, ended_by)
            self.publish(turn.thread_id, {"type": "message.done", "message": line})
            return None
        if ended in ("exit", "closed") and getattr(self.broker, "stopping", False):
            ended = "stopping"
        if _spoken_for_turn(turn, reply):
            posted.append(self.post_reply(turn, session, reply, engine, model,
                                          ended or "result", effort=effort))
        else:
            # Steps and no words: the full record keeps them, the readable
            # record and the stream get no message (2026-11-10).
            self.keep_unspoken(turn, session, reply, posted, through,
                               ended or "result", effort=effort)
        turn.posted, turn.completed = bool(posted), ended == "result" and failure is None
        if ended == "result" and not posted and quiet_turn(turn):
            # A job's result read and left unsaid (2026-11-18): the
            # persona's choice, and nothing goes into the thread.
            steps.log(f"{turn.thread_id} {turn.persona}: {turn.reason} "
                      f"{'failed (' + failure['kind'] + ')' if failure else 'taken in with no words'}; nothing posted")
        elif ended == "stopping" and not posted:
            # Cut by the broker's stop before a word (2026-11-19): its input
            # is kept on disk and given again when the broker starts, so
            # there is nothing to tell anyone and no line.
            steps.log(f"{turn.thread_id} {turn.persona}: turn cut by the "
                      f"broker's stop before any reply; its input is given "
                      f"again at the next start")
        elif failure is not None:
            # A turn that hit a provider usage limit, sign-in issue or error:
            # state the cause on the mark instead of "ended without a reply".
            self.mark(turn.thread_id, turn.persona,
                      failure["text"], **failure["extra"])
        elif ended != "result" or not posted:
            # A turn that died, or finished saying nothing: a mark on the
            # turn in the app, never a line in the record (2026-11-19; a
            # system line since 2026-11-10).
            self.mark(turn.thread_id, turn.persona,
                      ended_sentence(turn.persona, ended or "result"))
        # Codex states its thread id once the session is open; mark it too.
        mark(session, turn.thread_id)
        if ended == "result":
            self.keep_watching(turn, session, engine, model, backlog=queue, effort=effort)
        return posted[-1] if posted else None

    # -- after the result (2026-11-10) -----------------------------------------

    async def restore_tails(self):
        """Resume after-result watches, including results journaled during an API outage."""
        bindings = threads.load_state("sessions.json")
        if not bindings:
            return
        pending = {(tid, persona) for tid, persona, items in inputs.pending() if items}
        for tid, members in bindings.items():
            for persona, kept in members.items():
                since = kept.get("seq")
                if not kept.get("watch") or (tid, persona) in pending or not isinstance(since, int):
                    continue
                turn = Turn(tid, persona, 0, "notification")
                turn.read_through = kept.get("through")
                try:
                    session = await self.broker.inspect(kept["session_id"])
                except Exception as exc:
                    if getattr(exc, "status", None) != 404:
                        raise
                    threads.finish_watch(tid, persona, kept["session_id"])
                    continue
                if not session.is_live() and session.seq <= since:
                    threads.finish_watch(tid, persona, session.id)
                    continue
                await session.attach(since)
                queue = asyncio.Queue()
                for event in session.replay(since):
                    queue.put_nowait(event)
                self.keep_watching(turn, session, kept["engine"], session.model,
                                   backlog=queue, effort=getattr(session, "effort", None))

    def keep_watching(self, turn: Turn, session, engine: str, model: str | None,
                      backlog: asyncio.Queue | None = None,
                      effort: str | None = None) -> None:
        """Keep a light watch on the member's session after its turn's
        `result`: a queue on the session, nothing polled, for as long as the
        session is alive (the reaper ends an idle thread session after
        ``THREAD_IDLE_S``; its exit ends the watch). A harness turn it hears
        to its top-level `result` -- a background task's notification handing
        the persona another turn after `working_behind()` said nothing was
        out -- is posted the moment it finishes, as its own message with its
        own ``message.done``, counted as ``late_prompt``. Before this it
        waited for the persona's next turn and came in marked ``late``;
        that path stays, for a broker restart."""
        if getattr(self.broker, "stopping", False):
            return
        live = getattr(session, "is_live", None)
        if callable(live) and not live() and (backlog is None or backlog.empty()):
            return
        key = (turn.thread_id, turn.persona)
        self.stop_tail(*key)
        queue = backlog if backlog is not None else asyncio.Queue()
        session.watch(queue)
        after = Turn(turn.thread_id, turn.persona, turn.chain, "notification",
                     model=turn.model)
        after.read_through = turn.read_through
        task = asyncio.create_task(self._tail(after, session, engine, model, queue, effort=effort))
        self.tails[key] = {"task": task, "queue": queue, "session": session}

    def stop_tail(self, thread_id: str, persona: str) -> None:
        tail = self.tails.pop((thread_id, persona), None)
        if tail is None:
            return
        tail["session"].unwatch(tail["queue"])
        if not tail["task"].done():
            tail["task"].cancel()

    def stop_all_tails(self) -> None:
        for key in list(self.tails):
            self.stop_tail(*key)

    async def _tail(self, turn: Turn, session, engine: str, model: str | None,
                    queue: asyncio.Queue, effort: str | None = None) -> None:
        reply = Reply()
        foreign = False   # a harness turn somebody else asked for
        key = (turn.thread_id, turn.persona)
        tail_posted: list[dict] = []   # replies this watch posted
        try:
            while True:
                event = await queue.get()
                if event is None:
                    if getattr(self.broker, "remote", False) and not self.broker.stopping:
                        threads.finish_watch(*key, session.id)
                    break
                if isinstance(event, Exception):
                    raise event
                kind = event.get("type")
                if kind == "broker.exit":
                    if getattr(self.broker, "remote", False):
                        threads.finish_watch(*key, session.id)
                    break
                reply.keep(event)
                top = event.get("parent_tool_use_id") is None
                if kind == "broker.user_message" and not event.get("steered"):
                    # A message sent into the session from elsewhere (the
                    # classic view): its answer is not the thread's. A
                    # thread's own steer (2026-11-14) is the thread's.
                    foreign = True
                elif kind == "stream_event" and top and not foreign:
                    inner = event.get("event") or {}
                    delta = inner.get("delta") or {}
                    if inner.get("type") == "content_block_delta" and \
                            delta.get("type") == "text_delta":
                        reply.add_delta(delta.get("text") or "")
                        shown = self.shown_draft(turn, reply)
                        if shown is not None:
                            self.publish(turn.thread_id, {
                                "type": "message.delta", "persona": turn.persona,
                                "after_result": True, **shown})
                elif kind == "assistant":
                    for block in (event.get("message") or {}).get("content") or []:
                        if not isinstance(block, dict):
                            continue
                        if block.get("type") == "text" and top:
                            text = block.get("text") or ""
                            reply.said(text)
                            if (not foreign and text.strip()
                                    and reply.draft.strip() != reply.shown.strip()):
                                shown = self.shown_draft(turn, reply)
                                if shown is not None:
                                    self.publish(turn.thread_id, {
                                        "type": "message.delta", "persona": turn.persona,
                                        "after_result": True, **shown})
                        elif block.get("type") == "tool_use":
                            label = step_label(block)
                            label = label if top else "↳ " + label
                            prev_did = max(
                                (i for i, seg in enumerate(reply.ordered) if "did" in seg),
                                default=-1)
                            was_first = not any(
                                "text" in seg for seg in reply.ordered[:prev_did + 1])
                            closed_said = reply.step(label, top)
                            closed_visible = (
                                _visible_segment_text(
                                    turn, reply, closed_said, first_text=was_first)
                                if closed_said and not foreign else "")
                            self.publish(turn.thread_id, {
                                "type": "turn.step", "persona": turn.persona,
                                "label": label, "steps": len(reply.did),
                                **({"said": closed_visible} if closed_visible else {}),
                                "after_result": True})
                elif kind == "broker.background_tasks" or (
                        kind == "system" and event.get("subtype") in (
                            "init", "task_notification")):
                    if kind == "broker.background_tasks" and event.get("count"):
                        self.note_launched(key, event, reply, tail_posted)
                    self.members_changed(turn.thread_id)
                elif kind == "result" and top:
                    behind = getattr(session, "working_behind", None)
                    more = bool(callable(behind) and behind())
                    if foreign:
                        steps.log(f"{turn.thread_id} {turn.persona}: a turn asked "
                                  f"outside the thread (session {session.id[:8]}); "
                                  f"not posted")
                        reply, foreign = Reply(), False
                    elif reply.spoken():
                        steps.COUNTS["late_prompt"] += 1
                        steps.log(f"{turn.thread_id} {turn.persona}: a reply after the "
                                  f"turn's result (session {session.id[:8]}) posted "
                                  f"as it finished")
                        tail_posted.append(self.post_reply(
                            turn, session, reply, engine, model, "notification", effort=effort))
                        reply = Reply()
                    elif reply.did and more:
                        steps.COUNTS["carried"] += 1
                    else:
                        if reply.did:
                            self.keep_unspoken(
                                turn, session, reply, [],
                                (threads.session_for(*key) or {}).get("through") or "m0",
                                "notification", effort=effort)
                        reply = Reply()
                    self.members_changed(turn.thread_id)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - a watch must never take the broker down
            steps.log(f"{turn.thread_id} {turn.persona}: the after-result watch "
                      f"failed ({exc!r})")
        finally:
            if self.tails.get(key, {}).get("queue") is queue:
                self.tails.pop(key, None)
                session.unwatch(queue)
                self.members_changed(turn.thread_id)

    # -- which reply launched a background task (2026-11-10) -----------------

    def note_launched(self, key: tuple[str, str], event: dict, reply: "Reply",
                      posted: list[dict] | None = None) -> None:
        """A `broker.background_tasks` event heard while a thread turn (or
        its after-result watch) reads the session: each task in it not seen
        before was launched by the harness turn being heard, whose reply is
        `reply` -- its message id is written on the task when that reply is
        posted (`post_reply`). A task listed before the turn has done or said
        anything (its tool call came in the reply already posted) belongs to
        the last reply posted, `posted[-1]`."""
        origins = self.task_origins.setdefault(key, {})
        live = {t.get("task_id") for t in event.get("tasks") or []
                if isinstance(t, dict)}
        for tid in [t for t in origins if t not in live
                    and origins[t].get("message") is not None]:
            origins.pop(tid, None)
        fresh = not (reply.did or reply.segments or reply.ordered or reply.draft)
        for tid in live:
            if not tid or tid in origins:
                continue
            if fresh and posted:
                origins[tid] = {"message": posted[-1]["id"], "seq": event.get("seq")}
            else:
                origins[tid] = {"message": None, "seq": event.get("seq")}
                reply.launched.append(tid)

    def stamp_launched(self, key: tuple[str, str], reply: "Reply", msg: dict) -> None:
        """The posted reply's id onto the tasks its harness turn launched."""
        origins = self.task_origins.get(key) or {}
        stamped = False
        for tid in reply.launched:
            if tid in origins and origins[tid].get("message") is None:
                origins[tid]["message"] = msg["id"]
                stamped = True
        reply.launched = []
        if stamped:
            self.members_changed(key[0])

    async def _memory_pins(self, thread_id: str, engine: str) -> None:
        """Every provider's own memory off, re-pinned and checked at each
        session start (first release L8; lib/loam_provider_memory.py): a CLI
        that updated itself can have turned one back on. A store that grew
        goes to the system persona through the attention queue. The turn
        proceeds while the persona handles the notice."""
        try:
            def run() -> list[str]:
                # Codex's pins ride CODEX_HOME/config.toml, which the broker
                # renders whole at every Codex thread start (trust_config).
                provider_memory.pin_claude()
                provider_memory.pin_env()
                grew = provider_memory.check(engine)[1]
                import loam_attention  # noqa: PLC0415
                for text in grew:
                    steps.log(f"{thread_id}: provider memory: {text}")
                    loam_attention.tell(
                        text, by="loam",
                        evidence="`lib/loam_provider_memory.py` (the broker's "
                                 "check at a session start)")
                return grew
            await asyncio.to_thread(run)
        except Exception as exc:  # noqa: BLE001 -- a check never costs a turn
            steps.log(f"{thread_id}: the provider memory check failed: {exc}")

    def system_line(self, thread_id: str, text: str) -> dict:
        """A line recording an act someone did in the thread (a draft made,
        an agent made). Never a report of Loam's own state: that is a mark
        (``mark``), since 2026-11-19."""
        line = threads.append(thread_id, "system", text, kind="system")
        self.publish(thread_id, {"type": "message.done", "message": line})
        return line

    # -- marks on a turn (2026-11-19, batch B step 5) ------------------------
    #
    # "Waiting for room", "X is archived", "X's turn failed: ...", "X's turn
    # ended without a reply": until 2026-11-19 each was a Loam line in the
    # thread's record. The record is conversation only now; these are state
    # the app draws on the member's turn, read with the thread
    # (``marks_for``) and streamed as ``turn.mark``.

    def _marks_all(self) -> dict:
        if getattr(self, "_marks", None) is None:
            try:
                self._marks = json.loads(
                    (threads.STATE / MARKS).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._marks = {}
            if not isinstance(self._marks, dict):
                self._marks = {}
        return self._marks

    def _marks_save(self) -> None:
        try:
            path = threads.STATE / MARKS
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f".{path.name}.{os.getpid()}")
            tmp.write_text(json.dumps(self._marks or {}), encoding="utf-8")
            tmp.replace(path)
        except OSError as exc:  # kept in memory still
            steps.log(f"marks: the record could not be written ({exc})")

    def mark(self, thread_id: str, persona: str, text: str, **extra) -> dict:
        """Put ``text`` on ``persona``'s turn in this thread ("" for the
        thread's own), replacing the one before. Nothing is written in the
        record."""
        row = {"persona": persona or None, "text": text, "at": threads.now_iso(),
               **{k: v for k, v in extra.items() if v is not None}}
        self._marks_all().setdefault(thread_id, {})[persona or ""] = row
        self._marks_save()
        steps.log(f"{thread_id} {persona or '-'}: mark: {text}")
        self.publish(thread_id, {"type": "turn.mark", **row})
        if persona:
            import loam_attention
            loam_attention.tell(text, by=f"thread {thread_id}/{persona}",
                                evidence=f"thread {thread_id}")
        return row

    def clear_mark(self, thread_id: str, persona: str) -> None:
        marks = self._marks_all().get(thread_id)
        if not marks or (persona or "") not in marks:
            return
        marks.pop(persona or "", None)
        if not marks:
            self._marks_all().pop(thread_id, None)
        self._marks_save()
        self.publish(thread_id, {"type": "turn.mark", "persona": persona or None,
                                 "text": None})

    def _clear_stale_mark_for_post(self, thread_id: str, persona: str,
                                   msg: dict | None = None) -> bool:
        """Clear a persona's persisted turn mark when that persona posts a
        message after (or at the same instant as) the mark. Never clears
        another persona's mark, a thread-level mark, or a mark created after
        an earlier post."""
        who = (persona or "").strip().lower()
        if not who:
            return False
        existing = (self._marks_all().get(thread_id) or {}).get(who)
        if not isinstance(existing, dict):
            return False
        if isinstance(msg, dict):
            mark_mid = existing.get("message_id")
            msg_mid = msg.get("id")
            if isinstance(mark_mid, str) and isinstance(msg_mid, str) \
                    and threads.is_message_id(mark_mid) and threads.is_message_id(msg_mid):
                if threads._num(msg_mid) < threads._num(mark_mid):
                    return False
            mark_at = existing.get("at")
            msg_at = msg.get("at")
            if isinstance(mark_at, str) and mark_at and isinstance(msg_at, str) and msg_at:
                if msg_at < mark_at:
                    return False
        self.clear_mark(thread_id, who)
        return True

    def dismiss_mark(self, thread_id: str, persona: str | None = None) -> dict:
        """Persistently clear a turn mark on a thread and notify SSE clients."""
        threads.read(thread_id)
        if persona is not None and not isinstance(persona, str):
            raise threads.ThreadError(400, "`persona` is a string or null")
        key = (persona or "").strip().lower()
        had = key in (self._marks_all().get(thread_id) or {})
        if had:
            self.clear_mark(thread_id, key)
            steps.log(f"{thread_id} {key or '-'}: mark dismissed")
        return {"ok": True, "cleared": had, "marks": self.marks_for(thread_id)}

    def marks_for(self, thread_id: str) -> list[dict]:
        rows = (self._marks_all().get(thread_id) or {}).values()
        return sorted((dict(r) for r in rows if isinstance(r, dict)),
                      key=lambda r: str(r.get("at")))

    # -- system turns: once each, never in a loop (2026-11-17) ---------------
    #
    # A notice the runtime leaves (an update's, a job's its waiting call could
    # not carry) posts a Loam line and gives an agent a turn on its own: no
    # person is there to notice a repeat, and each turn is a paid one. The
    # 0.2.0 walk found an update notice its source could not remove posted
    # and given a turn every 30 s without end. Whatever the source does, the
    # engine now delivers one notice once (its ``key``, kept on disk across
    # restarts), and the same line for the same agent in the same thread not
    # again within SYSTEM_REPEAT_S, under any key.

    def _system_seen(self) -> dict:
        if self._system_turns is None:
            try:
                self._system_turns = json.loads(
                    (threads.STATE / SYSTEM_TURNS).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._system_turns = {}
            if not isinstance(self._system_turns, dict):
                self._system_turns = {}
            self._system_turns.setdefault("keys", {})
            self._system_turns.setdefault("lines", {})
        return self._system_turns

    def system_turn_allowed(self, key: str, tid: str, persona: str,
                            line: str | None) -> str | None:
        """None when this notice may post its line and give its turn, and
        then it is recorded as given; otherwise why not (``already
        delivered``, ``repeat``), and nothing is posted."""
        seen = self._system_seen()
        now = time.time()
        for bucket, keep in (("keys", SYSTEM_KEEP_S), ("lines", SYSTEM_REPEAT_S)):
            seen[bucket] = {k: t for k, t in seen[bucket].items()
                            if isinstance(t, (int, float)) and now - t < keep}
        same = f"{tid} {persona} {line}"
        if key in seen["keys"]:
            return "already delivered"
        if line is None:
            # Nothing is posted (a job's result, 2026-11-18): once per key,
            # and no repeat-line rule, which keys on a posted line.
            seen["keys"][key] = now
            self._system_save()
            return None
        if same in seen["lines"]:
            seen["keys"][key] = now
            self._system_save()
            steps.log(f"{tid} {persona}: notice {key} repeats a line posted "
                      f"{int(now - seen['lines'][same])} s ago; not posted, no turn")
            return "repeat"
        seen["keys"][key], seen["lines"][same] = now, now
        self._system_save()
        return None

    def _system_save(self) -> None:
        try:
            path = threads.STATE / SYSTEM_TURNS
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f".{path.name}.{os.getpid()}")
            tmp.write_text(json.dumps(self._system_turns), encoding="utf-8")
            tmp.replace(path)
        except OSError as exc:  # kept in memory still: once per process
            steps.log(f"system turns: the record could not be written ({exc})")

    def deliver_job(self, record: dict, note: str) -> str:
        """Deliver the result once to the briefing member in its originating thread.
        Persist it as member input so a restart can recover it. It may join the requesting
        turn or a session parked on background work. Otherwise it waits in order."""
        tid, persona = record.get("thread"), record.get("persona")
        if not tid or not persona:
            return "no thread"
        try:
            meta = threads.read(tid)[0]
        except threads.ThreadError:
            return "thread gone"
        if persona not in meta["members"]:
            return "not a member"
        if (tid, persona) not in self.turns and threads.member_engine(meta, persona) is None:
            return "waiting for a provider"
        why = self.system_turn_allowed(f"job:{record.get('job')}", tid, persona, None)
        if why:
            return why
        steps.log(f"{tid} {persona}: job {record.get('job')} finished; its result "
                  f"queued as this persona's input, nothing posted")
        self.schedule(Turn(tid, persona, 0, f"job:{record.get('job')}", note=note,
                           briefed_at=briefed_epoch(record)))
        return "delivered"

    def resume_card_turn(self, thread_id: str, persona: str | None,
                         card_id: str, note: str) -> str:
        """Schedule a silent auto-resume turn for a resolved thread-attached
        plugin card across all four providers, guarded against duplicate wakes."""
        try:
            meta = threads.read(thread_id)[0]
        except threads.ThreadError:
            return "thread gone"
        awake = threads.roster()
        target = (persona or "").strip().lower()
        if target and (threads.is_owner(target) or target not in awake):
            target = ""
        if not target:
            target = meta.get("default") or ""
        if not target and meta.get("members"):
            target = next((m for m in meta["members"] if m in awake and not threads.is_owner(m)), "")
        if not target:
            return "no persona"
        if target not in meta["members"]:
            self._join(thread_id, meta, [target], by=threads.OWNER)
            meta = threads.read(thread_id)[0]
        if (thread_id, target) not in self.turns and threads.member_engine(meta, target) is None:
            return "waiting for a provider"
        why = self.system_turn_allowed(f"card:{card_id}", thread_id, target, None)
        if why:
            return why
        steps.log(f"{thread_id} {target}: card {card_id} resolved; continuation "
                  f"queued for {target}")
        self.schedule(Turn(thread_id, target, 0, f"card:{card_id}", note=note))
        return "scheduled"

    def deliver_note(self, note: dict) -> str:
        """Record an update notice once for the system persona, which decides whether to notify the owner."""
        import loam_attention  # noqa: PLC0415
        text = note.get("line") or "Loam's update."
        said = loam_attention.tell(text, by="loam update",
                                   key=f"update:{note.get('id')}",
                                   detail=note.get("note"))
        steps.log(f"update notice {note.get('id')} ({note.get('kind')}): "
                  f"{said} to the system persona; nothing posted")
        if said == "repeat":
            return "already delivered"
        return "delivered" if said == "told" else said

    def keep_unspoken(self, turn: Turn, session, reply: "Reply", posted: list[dict],
                      through: str, why: str, effort: str | None = None) -> None:
        """A harness turn's steps with nothing said after them, into the full
        record alone, as an entry with no message: ``"message": null,
        "unspoken": true`` and ``after``, the last message id it follows."""
        if not reply.events and not reply.did:
            return
        after = posted[-1]["id"] if posted else through
        engine = getattr(session, "provider", None)
        used = used_model(reply, session, turn.model)
        eff = used_effort(reply, session, engine, used, effort) if engine else None
        record = steps.entry({"id": None, "author": turn.persona,
                              "engine": engine,
                              "model": used,
                              **({"effort": eff} if eff else {}),
                              "at": threads.now_iso()},
                             turn.thread_id, session.id, reply.events,
                             ended=why, unspoken=True, after=after)
        steps.write(turn.thread_id, record)
        steps.log(f"{turn.thread_id} {turn.persona}: {len(reply.did)} step(s) and no "
                  f"words ({why}); kept in the full record only")

    def summary_due(self, turn, session, context: dict | None = None):
        # Once the threshold is known the next message can replace this session.
        now = time.time()
        due = now + threads.PAUSE_S
        # Floor the private handoff debounce at DEFAULT_THREAD_IDLE_S (600 s) so
        # shorter small-box idle unloads do not spawn a forked summary CLI on
        # every brief pause; ordinary unload/resume reads the CLI's durable
        # history directly without needing a handoff note.
        last = getattr(session, "last_activity", None)
        handoff_floor = max(cfg.THREAD_IDLE_S, cfg.DEFAULT_THREAD_IDLE_S)
        if isinstance(last, (int, float)):
            due = min(due, last + handoff_floor)
        if over_threshold(session_context(session, context)):
            due = now
        self.handoffs.arm(turn.key, due)
        return due

    def _card_reply_to(self, turn: Turn, steered: list[str] | None = None) -> str | None:
        """Return the agent's own message id when ``turn`` is answering one or
        more inline cards from that message (and not a non-card owner message
        or job result), so sibling cards in that message stay open."""
        if turn.note or getattr(turn, "steered_results", False):
            return None
        trigger_id = _turn_message_id(turn.reason)
        if not trigger_id:
            return None
        try:
            _, msgs, _ = threads.read(turn.thread_id)
        except threads.ThreadError:
            return None
        import loam_cards  # noqa: PLC0415
        by_id = {m.get("id"): m for m in msgs if m.get("id")}
        trigger = by_id.get(trigger_id)
        if not trigger or not threads.is_owner(trigger.get("author")):
            return None
        source_id = loam_cards.card_source_message_id(trigger)
        if not source_id:
            return None
        source = by_id.get(source_id)
        if not source or source.get("author") != turn.persona:
            return None
        steered_ids = set(steered or ()) | set(getattr(turn, "steered_messages", ()) or ())
        trig_num = threads._num(trigger_id)
        through_num = threads._num(turn.read_through) if turn.read_through else 0
        for m in msgs:
            mid = m.get("id")
            if not mid or m.get("kind") == "system" or m.get("author") == turn.persona:
                continue
            in_window = through_num >= trig_num and trig_num < threads._num(mid) <= through_num
            if mid in steered_ids:
                if not threads.is_owner(m.get("author")):
                    return None
                if loam_cards.card_source_message_id(m) != source_id:
                    return None
            elif in_window and threads.is_owner(m.get("author")):
                if loam_cards.card_source_message_id(m) != source_id:
                    return None
        return source_id

    def post_reply(self, turn: Turn, session, reply: "Reply", engine: str,
                   model: str | None, why: str, mentions: bool = True,
                   effort: str | None = None) -> dict:
        """One reply into the readable record, its full steps beside it, and
        on the stream as its own ``message.done``."""
        text = reply.spoken()
        extra = {"engine": engine}
        before = reply.before()
        if before and any("text" in seg for seg in before):
            extra["segments"] = before
        did = list(reply.did)
        text, extra, did, raw_title = self.reply_auto_title(turn, text, extra, did)
        text, extra = self.reply_mark(turn, text, extra)
        text, extra, unkept = reply_images_checked(text, extra)
        # The messages steered into this turn since its last reply
        # (2026-11-14): the record says which ones this reply took in.
        active = self.turns.get(turn.key) or {}
        if active.get("steered"):
            extra["steered"] = active.pop("steered")
        card_reply_to = self._card_reply_to(turn, extra.get("steered"))
        if card_reply_to:
            extra["card_reply_to"] = card_reply_to
        used = used_model(reply, session, model)
        if used:
            extra["model"] = used
        eff = used_effort(reply, session, engine, used, effort)
        if eff:
            extra["effort"] = eff
        seq = next((event["seq"] for event in reversed(reply.events)
                    if isinstance(event.get("seq"), int)), None)
        if seq is not None:
            extra["journal_reply"] = f"{session.id}/{seq}"
        msg, created = threads.append_once(turn.thread_id, turn.persona, text,
                                           did=did, **extra)
        if created:
            steps.COUNTS["replies"] += 1
        if created or not steps.read(turn.thread_id, msg["id"]):
            steps.write(turn.thread_id, steps.entry(
                msg, turn.thread_id, session.id, reply.events, ended=why,
                **({"auto_title": True} if raw_title is not None else {})))
        # `through` stays what the turn read: its own reply is not news to it
        # (the next turn skips its own messages), and another member's message
        # that landed while it ran is (2026-11-10). `seq` moves on.
        read = turn.read_through or (threads.session_for(*turn.key) or {}).get("through") \
            or msg["id"]
        ctx = session_context(session, getattr(reply, "context", None))
        threads.remember_session(turn.thread_id, turn.persona, session.id,
                                 engine, read, seq=seq if seq is not None else getattr(session, "seq", None),
                                 context=ctx, summary_due=self.summary_due(turn, session, context=ctx))
        self._clear_stale_mark_for_post(turn.thread_id, turn.persona, msg)
        self.publish(turn.thread_id, {"type": "message.done", "message": msg})
        if raw_title is not None and turn.auto_title:
            self._finish_auto_title(turn.thread_id, turn.persona, raw_title)
            turn.auto_title = False
        if created:
            card_notified = self._handle_message_cards(turn.thread_id, msg, external=False)
            if not active.pop("notified", False) and not card_notified:
                self._schedule_auto_notify(turn.thread_id, msg)
            seen_refs = {u["ref"] for u in unkept}
            for att in msg.get("attachments") or []:
                if isinstance(att, dict) and att.get("missing"):
                    ref = (att.get("refs") or [att.get("path") or ""])[0]
                    if ref and ref not in seen_refs:
                        seen_refs.add(ref)
                        unkept.append({"ref": ref, "path": att.get("path") or ref,
                                       "reason": "could not be copied when saving the message"})
            if unkept:
                detail = "; ".join(f"{u['ref']} ({u['reason']})" for u in unkept)
                steps.log(f"{turn.thread_id} {turn.persona}: {len(unkept)} image(s) in "
                          f"{msg['id']} could not be kept: {detail}")
                if not str(turn.reason).startswith("unkept-image:"):
                    self.schedule(Turn(turn.thread_id, turn.persona, turn.chain,
                                       f"unkept-image:{msg['id']}", model=turn.model,
                                       note=threads.unkept_image_note(msg["id"], unkept)))
        if reply.launched:
            self.stamp_launched(turn.key, reply, msg)
        if mentions:
            self.agent_mentions(turn, threads.read(turn.thread_id)[0], text, message_id=msg["id"])
        return msg

    def _finish_auto_title(self, thread_id: str, persona: str, raw_title: str) -> None:
        try:
            before = threads.read(thread_id)[0]["title"]
        except threads.ThreadError:
            return
        updated = threads.apply_auto_title(thread_id, raw_title)
        if updated is not None:
            steps.COUNTS["auto_titled"] = steps.COUNTS.get("auto_titled", 0) + 1
            steps.log(f"{thread_id} {persona}: auto-named thread {before!r} -> "
                      f"{updated['title']!r}")
            self.publish(thread_id, {"type": "thread.changed",
                                     "thread": thread_id,
                                     "summary": self.summary(thread_id)})

    def reply_auto_title(self, turn: Turn, text: str, extra: dict,
                         did: list[dict]) -> tuple[str, dict, list[dict], str | None]:
        """On a naming turn, extract and strip ``<thread-title>...</thread-title>``
        from the reply text, earlier segments and ``Said:`` steps."""
        if not turn.auto_title:
            return text, extra, did, None
        found: str | None = None
        segments = [dict(seg) for seg in extra.get("segments") or []]
        if segments:
            new_segments = []
            for seg in segments:
                if isinstance(seg.get("text"), str):
                    cleaned, raw = threads.take_thread_title(seg["text"])
                    if raw is not None and found is None:
                        found = raw
                    if cleaned.strip():
                        new_segments.append({**seg, "text": cleaned})
                else:
                    new_segments.append(seg)
            if new_segments and any("text" in seg for seg in new_segments):
                extra = {**extra, "segments": new_segments}
            else:
                extra = {k: v for k, v in extra.items() if k != "segments"}
        cleaned_text, raw = threads.take_thread_title(text)
        if raw is not None and found is None:
            found = raw
        text = cleaned_text
        if not text.strip() and extra.get("segments"):
            segs = list(extra["segments"])
            last_text = max((i for i, s in enumerate(segs)
                             if isinstance(s.get("text"), str) and s["text"].strip()),
                            default=-1)
            if last_text >= 0:
                text = segs[last_text]["text"]
                segs = segs[:last_text] + segs[last_text + 1:]
                if segs and any("text" in s for s in segs):
                    extra = {**extra, "segments": segs}
                else:
                    extra = {k: v for k, v in extra.items() if k != "segments"}
        if did and found is not None:
            did = _strip_title_from_did(did)
        return text, extra, did, found

    def shown_draft(self, turn: Turn, reply: "Reply") -> dict | None:
        """Withhold an incomplete leading title tag, reply marker, or quiet-turn NO_REPLY sentinel. Stream a valid target as reply_to and only the newly visible text as the delta."""
        draft = reply.draft
        if quiet_turn(turn):
            stripped = draft.lstrip()
            if (not stripped
                    or SILENT_REPLY_TOKEN.startswith(stripped)
                    or stripped.rstrip() == SILENT_REPLY_TOKEN):
                return None
        if turn.auto_title:
            draft, holding = threads.streamed_without_title(draft)
            if (holding and not draft) or (not draft and not reply.shown):
                return None
        if reply.mark is None:
            # The opening may be words already said: a reply whose first
            # words were the marker alone, then steps.
            said = None
            for seg in reply.ordered:
                if "text" not in seg:
                    continue
                piece = threads.take_thread_title(seg["text"])[0] if turn.auto_title else seg["text"]
                if piece.strip():
                    said = piece
                    break
            rest, target = (threads.take_reply_mark(said) if said is not None
                            else threads.streamed_opening(draft))
            if rest is None:
                return None
            if target and threads.find(threads.read(turn.thread_id)[1], target) is None:
                target = None
            reply.mark, reply.mark_run = target or "", bool(target)
        if reply.mark_run:
            rest, target = threads.take_reply_mark(draft)
            if target == reply.mark:
                draft = rest
        if draft == reply.shown:
            return None
        before, reply.shown = reply.shown, draft
        out = {"text": draft[len(before):] if draft.startswith(before) else draft,
               "draft": draft}
        if reply.mark:
            out["reply_to"] = reply.mark
        return out

    def reply_mark(self, turn: Turn, text: str, extra: dict) -> tuple[str, dict]:
        """Extract a leading reply target from the first text segment. Preserve the original words if the target is absent from the thread."""
        segments = [dict(seg) for seg in extra.get("segments") or []]
        first = next((seg for seg in segments
                      if isinstance(seg.get("text"), str) and seg["text"].strip()), None)
        opening = first["text"] if first is not None else text
        rest, target = threads.take_reply_mark(opening)
        if target is None:
            return text, extra
        msgs = threads.read(turn.thread_id)[1]
        if threads.find(msgs, target) is None:
            steps.log(f"{turn.thread_id} {turn.persona}: reply marker names "
                      f"{target}, which this thread does not hold; kept as text")
            return text, extra
        if first is not None:
            first["text"] = rest
            extra = {**extra, "segments": segments}
        else:
            text = rest
        steps.COUNTS["reply_to"] += 1
        return text, {**extra, "reply_to": target}

    async def recover_late(self, turn: Turn, session, kept: dict, engine: str,
                     model: str | None, before: int | None = None) -> None:
        """Post and count each reply journaled after the previous watcher finished as a separate late message."""
        since = kept.get("seq")
        replay = getattr(session, "replay", None)
        if not isinstance(since, int) or not callable(replay):
            return
        try:
            events = await session.history(since) if hasattr(session, "history") else replay(since)
            events = [e for e in events if isinstance(e, dict)
                      and (before is None or e.get("seq", before) < before)]
        except Exception as exc:  # noqa: BLE001 - recovery must not stop a turn
            steps.log(f"{turn.thread_id} {turn.persona}: late-reply check failed ({exc})")
            return
        for chunk in steps.split_replies(events):
            if not any(e.get("type") == "result" and e.get("parent_tool_use_id") is None
                       for e in chunk):
                continue
            if any(e.get("type") == "broker.user_message" for e in chunk):
                # Asked from outside the thread (the classic view): its
                # answer is not the thread's (2026-11-10).
                continue
            late = Reply.of(chunk)
            if not late.spoken():
                continue
            steps.COUNTS["late_recovered"] += 1
            steps.log(f"{turn.thread_id} {turn.persona}: a reply nobody was watching "
                      f"(session {session.id[:8]}, after seq {since}) recovered")
            said = late.spoken()
            late_extra: dict = {}
            before_segs = late.before()
            if before_segs and any("text" in seg for seg in before_segs):
                late_extra["segments"] = before_segs
            did = list(late.did)
            raw_title = None
            if threads.can_auto_title(turn.thread_id):
                late_turn = Turn(turn.thread_id, turn.persona, turn.chain,
                                 turn.reason, auto_title=True)
                said, late_extra, did, raw_title = self.reply_auto_title(
                    late_turn, said, late_extra, did)
            said, marked = self.reply_mark(turn, said, late_extra)
            said, marked = reply_images(said, marked)
            last = chunk[-1].get("seq")
            if last is not None:
                marked["journal_reply"] = f"{session.id}/{last}"
            used = used_model(late, session, model)
            eff = used_effort(late, session, engine, used, None)
            msg, created = threads.append_once(
                turn.thread_id, turn.persona, said, did=did, engine=engine,
                late=True, **marked,
                **({"model": used} if used else {}),
                **({"effort": eff} if eff else {}))
            if created or not steps.read(turn.thread_id, msg["id"]):
                steps.write(turn.thread_id, steps.entry(
                    msg, turn.thread_id, session.id, chunk, ended="late",
                    **({"auto_title": True} if raw_title is not None else {})))
            self._clear_stale_mark_for_post(turn.thread_id, turn.persona, msg)
            self.publish(turn.thread_id, {"type": "message.done", "message": msg})
            if raw_title is not None:
                self._finish_auto_title(turn.thread_id, turn.persona, raw_title)
            if created:
                active = self.turns.get(turn.key) or {}
                card_notified = self._handle_message_cards(turn.thread_id, msg, external=False)
                if not active.pop("notified", False) and not card_notified:
                    self._schedule_auto_notify(turn.thread_id, msg)

    def mark_turn_notified(self, thread_id: str | None, persona: str | None) -> bool:
        """Record that `persona` explicitly sent a notification for `thread_id`
        during its active turn so finishing that reply does not send a second
        automatic notification."""
        tid = (thread_id or "").strip()
        who = (persona or "").strip().lower()
        if not tid or not who:
            return False
        active = self.turns.get((tid, who))
        if active is None:
            return False
        active["notified"] = True
        return True

    def _handle_message_cards(self, thread_id: str, msg: dict, *, external: bool = False) -> bool:
        """Track inline ```card blocks on a persisted agent message. Clears any
        earlier waiting cards by the same author (moved on) and, when no one is
        watching (wake/cron bulletin, external post, or thread not open/visible),
        registers new cards in Settings with one deduplicated notification."""
        import loam_cards  # noqa: PLC0415

        if not isinstance(msg, dict) or msg.get("preset") or msg.get("kind") == "system":
            return False
        author = str(msg.get("author") or "").strip().lower()
        if not author or author == "system" or threads.is_owner(author):
            return False
        broker = getattr(self, "broker", None)
        presence = getattr(broker, "notification_presence", None)
        visible = bool(presence and presence.any_visible(thread_id))
        has_listeners = bool((getattr(self, "listeners", None) or {}).get(thread_id))
        is_bulletin = msg.get("kind") == "bulletin"
        unattended = (is_bulletin or external or (not visible and not has_listeners)) and not visible
        try:
            res = loam_cards.register_message_cards(thread_id, msg, unattended=unattended)
        except Exception as exc:  # noqa: BLE001
            steps.log(f"cards: register failed for {thread_id}: {exc}")
            return False
        if res.get("changed"):
            self.publish_card(thread_id, {
                "card_states": loam_cards.thread_card_states(thread_id),
                "message_id": msg.get("id"),
            })
        to_notify = res.get("to_notify") or []
        if not to_notify:
            return False
        # One notification for the message's first waiting card (deduplicated).
        first = to_notify[0]
        label = first.get("title") or (f"{len(to_notify)} cards" if len(to_notify) > 1 else "")

        sender = getattr(broker, "notification_sender", None)

        def _send() -> None:
            try:
                loam_cards.notify_waiting_card(
                    persona=author, title=label, thread_id=thread_id,
                    presence=presence, sender=sender,
                )
            except Exception as exc:  # noqa: BLE001
                steps.log(f"cards: notify failed for {thread_id}: {exc}")

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            _send()
            return True
        task = loop.create_task(asyncio.to_thread(_send))
        tasks = self.__dict__.setdefault("_notify_tasks", set())
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return True

    def _schedule_auto_notify(self, thread_id: str, msg: dict) -> None:
        """Fire an automatic push notification for a newly persisted agent
        message when level is `everything`, never blocking or failing the
        thread-message write path."""
        import loam_notifications  # noqa: PLC0415

        broker = getattr(self, "broker", None)
        presence = getattr(broker, "notification_presence", None)
        sender = getattr(broker, "notification_sender", None)

        def _deliver() -> None:
            try:
                out = loam_notifications.notify_thread_message(
                    thread_id, msg, presence=presence, sender=sender,
                )
                if out.get("delivered") or out.get("failed"):
                    steps.log(
                        f"notifications: auto thread={thread_id} by={msg.get('author') or '?'} "
                        f"delivered={out.get('delivered', 0)} "
                        f"suppressed={out.get('suppressed_visible', 0)} "
                        f"expired={len(out.get('removed_expired') or [])}"
                        + (f" failed={len(out['failed'])}" if out.get("failed") else "")
                    )
            except Exception as exc:  # noqa: BLE001 - push errors must never fail replies
                steps.log(f"notifications: auto failed for {thread_id}: {exc}")

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            _deliver()
            return
        task = loop.create_task(asyncio.to_thread(_deliver))
        tasks = self.__dict__.setdefault("_notify_tasks", set())
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    def posted(self, thread_id: str, message_id: str, by: str) -> dict:
        """Broadcast an external post after it is durable. Schedule its mentions once under
        the same chain cap as a reply, accounting for both the poster’s turn and intervening posts."""
        meta, msgs, _ = threads.read(thread_id)
        msg = next((m for m in msgs if m.get("id") == message_id), None)
        if msg is None:
            raise threads.ThreadError(404, f"{thread_id} has no message {message_id}")
        if msg.get("author") != by or by not in meta["members"]:
            raise threads.ThreadError(400, f"{message_id} is not {by}'s post")
        seen = self.__dict__.setdefault("_posted", set())
        if (thread_id, message_id) in seen:
            return {"woke": [], "already": True}
        seen.add((thread_id, message_id))
        self._clear_stale_mark_for_post(thread_id, by, msg)
        self.publish(thread_id, {"type": "message.done", "message": msg})
        active = self.turns.get((thread_id, by)) or {}
        card_notified = self._handle_message_cards(thread_id, msg, external=True)
        if not active.pop("notified", False) and not card_notified:
            self._schedule_auto_notify(thread_id, msg)
        if msg.get("kind") == "bulletin":
            steps.log(f"{thread_id} {by}: bulletin {message_id} outside a turn; no turn given")
            return {"woke": []}
        text = msg.get("text") or ""
        live = self.turn_live.get((thread_id, by))
        since = 0
        for m in reversed(msgs):
            if threads.is_owner(m.get("author")):
                break
            # Posts alone (a reply carries its `engine`): replies are
            # bounded by their turns' own chain, and two agents posting at
            # each other from other threads are bounded by this count.
            if m.get("kind") == "message" and not m.get("engine") \
                    and m.get("author") in meta["members"]:
                since += 1
        chain = max(live.chain if live else 0, since - 1)
        named = [p for p in threads.mentions(text) if p != by]
        self.agent_mentions(Turn(thread_id, by, chain, "post"), meta, text)
        woke = [p for p in named if chain + 1 <= threads.AGENT_CHAIN_CAP]
        steps.log(f"{thread_id} {by}: post {message_id} outside a turn; "
                  f"{'woke ' + ', '.join(woke) if woke else 'no turn given'}"
                  f"{' (chain cap)' if named and not woke else ''}")
        return {"woke": woke}

    def agent_mentions(self, turn: Turn, meta: dict, text: str, message_id=None) -> None:
        # `@all` from a persona is plain text: no fan-out (2026-11-10), so two
        # agents cannot set every member answering every other.
        named = [p for p in threads.mentions(text) if p != turn.persona]
        if not named:
            return
        chain = turn.chain + 1
        if chain > threads.AGENT_CHAIN_CAP:
            # The thread's own mark, cleared when the owner next writes.
            self.mark(turn.thread_id, "",
                      f"Paused after {threads.AGENT_CHAIN_CAP} turns between agents; "
                      f"{', '.join(threads.display(p) for p in named)} will answer "
                      f"when {lc.OWNER_NAME} next writes or tags them.")
            return
        self._join(turn.thread_id, meta, named, by=turn.persona)
        for persona in named:
            mention = Turn(turn.thread_id, persona, chain, "mention")
            if message_id:
                delivery = self.message_input(mention, message_id)
                if delivery and not delivery.held:
                    self.schedule(delivery, persist=False)
            else:
                self.schedule(mention)
