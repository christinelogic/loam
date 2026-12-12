---
name: loam-how-it-works
description: How Loam works - agents, their loading files, threads, wakes and crons, providers, the vault, the engineer and plugins. Use when someone asks how Loam works or how to use it well, or when you need to know which part of Loam does a thing.
---

# How Loam works

Loam runs a small team of AI agents on one server for one person, the
owner. Everything an agent knows and makes is a file on that server.

**An agent** is a folder, its workspace. What it is made of:

- Every conversation, wake and cron loads `soul.md`, who it is (the owner's); Loam's short text (the same on every install); the agent's own understanding page (`understanding.md`), where it keeps its living reading of the owner and how to work with them in its own words; and the agent's own `map.md` if present. On older installs, a legacy `config.md` or shared owner page keeps loading while those files remain on disk, until retired.
  A run adds only its own input: a fresh thread session's summary and recent messages, a
  wake's reflection instruction and vault changes, or a cron's file under `crons/`.
- The workspace is the agent's to shape. Because `understanding.md` loads on every run, a write that leaves it past 4,000 characters triggers a one-shot notice with its size and the mark; nothing refuses or truncates it. The map is paid for on every run too,
  so it points to things and does not hold them; past 10,000 characters the
  agent is told, and it still loads. `skills/` holds its own skills (see
  `loam-skills`).
- `CLAUDE.md`, `agent.json`, `.claude/`, `.codex/`, `.agents/`, `.opencode/` and
  `.mcp.json` are Loam's, written by Loam for each provider and from
  Settings; never edited by hand.

An agent is made in a conversation, on the owner's yes, as a character and
not a job (see `loam-making-an-agent`). Its face is drawn by the theme until
the owner uploads a picture.

An agent's current name appears in the app, including its space in Files,
and Loam tells it that name when its session loads. Renaming an agent moves
its id, workspace folder, schedules, commons inbox, rendered runtime files,
and registries to the new name while keeping git history and resumable
conversations intact; past thread records in the vault are never rewritten
and still resolve to the renamed agent through its `former_ids`. The owner
can ask an agent to carry the name into current documents
(`loam-agent-name-and-face`). Saved messages, including the first chat's
greeting, keep the words they were written with.

**Providers.** Connect an account or key from the first-run Welcome screen or
Settings › Connections (**Claude**, **ChatGPT**, **Gemini**, or **OpenCode**;
each provider’s detail page names the underlying tool Loam uses — Claude Code,
Codex, Antigravity, or OpenCode). A provider is ready when its CLI is installed
and its sign-in (or model source) is usable. One connected provider is enough
for the first hello and any agent that uses automatic selection. With several,
conversations prefer Claude, then ChatGPT, then Gemini, and fall back to
OpenCode when it is the sole connected provider. OpenCode connects through
either Loam's shared **Fireworks AI** key (entered on Welcome or under
Settings › Connections › API keys — standard `fw_...` or Fire Pass `fpk_...`
keys — and also shareable with plugins that declare `fireworks`) or an
**OpenCode Go** API key (entered on Welcome or the OpenCode page), or both at
once, reading its live models from the connected source(s) and showing thinking
levels only for models that support them. An explicit choice in
Settings › Agents or a thread's Providers & models (or Thread details) stays selected if its sign-in
stops working. A thread using the agent's default inherits it on the next turn.
Each thread member can also override its **Thinking** level beside Provider and Model whenever the active model supports thinking levels (hidden only when a model offers none, such as non-reasoning OpenCode models); Gemini/Antigravity models whose CLI IDs encode a level suffix (such as `gemini-4-neon-high`) are parsed into a single base model plus a separate **Thinking** level across threads, composer pills, reply details, and Settings › Agents, resolving back to the concrete variant ID when running. Switching to an incompatible provider or model clears or adapts the thinking level automatically. The composer pill shows the effective model and thinking level together when one is set, and each reply records the thinking level it ran with so clicking a reply's timestamp shows it alongside the turn's details.
Changing a member's model or thinking level applies to its next turn. Claude's acknowledgement
stays in the session journal, and the thread waits for the agent's reply. An
automatic choice stays empty until a provider connects. Models and thinking
levels belong to their provider (a Gemini subscription also includes some access
to models from other makers through Antigravity). Loam uses the selected
provider's defaults when a different provider's settings do not apply. Each CLI
gets the same agent files in its own format and stays on the version pinned by
the Loam release: Antigravity (Gemini) loads rendered `trigger: always_on` rule
parts under `.agents/rules/loam-persona-*.md` (split below its 24 KB per-file
rule cap and refreshed before every turn, including resumed conversations) and
reads `.agents/skills/` with the shared skill shelves passed via `--add-dir`;
OpenCode loads rendered instructions and directly callable MCP servers through
`.opencode/opencode.json` (with built-in automations and built-in media/browser
tools turned off) and shared plus personal skills through `.agents/skills/`.
Persona runs on OpenCode use a custom neutral persona agent prompt in
`.opencode/opencode.json` (replacing OpenCode's built-in coding prompt),
support mid-turn steering when the owner sends a follow-up while a turn is
running, and migrate existing sessions automatically on upgrade; engineer jobs
keep OpenCode's coding prompt.

**Threads.** The owner talks with agents in threads. Loam writes each
thread's record into the vault as it happens (never edit one). A message
that tags nobody goes to the thread's default agent; `@Name` gives that
agent a turn. Starting from an agent gives the thread that agent. The plain
**New thread** starts without one. Your first individual tag sets the default,
with **Undo** beside the message. An unaddressed message stays as a note.
Pick an agent beneath it to have that agent answer the saved message and
future messages. Opening an unread thread marks it seen across devices; right-clicking an unread row (hold on a phone, `Shift+F10` or the context-menu key on a keyboard) also offers **Mark as seen** without opening it, and **Thread list actions** (`⋯`) offers **Mark all as seen**. Pin a thread from that same row menu, from its `⋯` menu, or from its details. Hovering or focusing a row on desktop shows only **Open to the side**.
A new thread takes its opening title from the owner's first message. When the
owner sends a second message that triggers a reply — and the title is still
automatic — Loam asks the replying agent (the default answerer when several
members reply, otherwise the first tagged) on that one turn for a 3–5 word
plain title, strips the title tag from the reply, and renames the thread once.
A title the owner set or edited is never overwritten.

When a thread message waits for a connection, it stays in that browser
with **Not sent yet** below it. The browser tries again after a failed send.
Use **Retry** to try sooner. You can keep writing and sending other messages
while it waits. A retry keeps the same message ID so a lost confirmation
doesn't create a second copy.
Hello starts pinned and can be unpinned.

Attach documents, archives (`.zip`, `.tgz`, `.gz`, `.tar`), images, code, audio (OGG, OGA, Opus, MP3, M4A, AAC, WAV, FLAC) or video (MP4, MOV, WebM) by choosing, dropping or pasting a file in a chat, or uploading in **Files**. Files up to 10 MB upload in one shot; larger files up to **10 GB** (bounded by free space on the server minus a safety reserve) upload in resumable chunks that survive phone sleep, dropped connections and tab reloads, showing live progress and a clear finished state. The composer's × cancels an active upload and frees its temporary space, and a failed upload leaves the message draft in place. Files over 50 MB land in **Large files** on the server's data disk (kept on this server only: not backed up, not synced to the owner's devices; leave them out of the vault so they stay out of vault backups and device sync) and stay readable by agents at their ordinary path on disk; **Pick from Files** attaches files from **Large files** (or large vault files) directly on the server without re-uploading through the browser. Attached videos play in the thread when the browser supports their codec; Gemini uses a smaller viewing copy for large videos while providers without video viewing (Claude, ChatGPT and OpenCode) receive the original file path.

When an agent adds a local image to a thread with `![caption](path)` — from
the vault, a workspace, `/tmp`, or the browser tool's shared output folder
(`/var/lib/loam/browser`) — Loam saves a copy in the vault's attachments
folder and shows it where the agent wrote it. The image stays with the thread
after the working file is removed. If a referenced local image cannot be kept,
`thread post` refuses the post at call time and a thread reply immediately
notifies the agent so it can fix or retake it; an unavailable image keeps its
caption and shows **Image no longer available**.

An agent can also weave inline HTML or SVG visuals — charts, diagrams, or
depictions of an idea — into a reply with a fenced `visual` block
(` ```visual Optional title `), and can preview one before sending through the
same visual frame (`preview_visual` on the `engineer` MCP server, or
`loam visual` in the shell) at phone or desktop width, light or dark, in the
owner's active theme. Loam draws each block in a
sealed, script-free, zero-network frame with the active theme's tokens and base
styles, recolouring live on theme, mode, or option changes (including installed
plugin themes). While a reply streams, an unfinished visual block shows a quiet
placeholder until its closing fence arrives; quiet controls beneath the visual
let the owner expand it large or save a standalone HTML copy into Files. The
thread record keeps the fenced block verbatim, and surfaces that do not draw
visuals (quotes, thread search, Activity previews, classic Markdown in Files,
share pages, and Read aloud) fall back to the visual's label instead of raw
markup. See `loam-inline-visuals`.

For in-thread choices, rankings, approvals, saved keys, or endpoint forms, an
agent can also write a fenced `card` block (` ```card Optional title ` — or
`send=host.example` when sending outside this Loam). Each card runs in a
two-layer sandboxed iframe (`/card-host.html` + opaque `/card-frame.html`,
`connect-src 'none'`, per-response script nonce, direct network and WebRTC
locked down) whose only bridge out is `window.loam` (`reply`, `submit`,
`saveKey`, `send`, `done`, `close`). Loam owns the outer **×** close control
(`You closed this · open again`) and — whenever a card declares a host outside
this Loam — draws a quiet **Leaves Loam** mark explaining where the data goes
by host; undeclared outside hosts and cross-host redirects are blocked by the
broker. Replies and structured `submit` calls post a compact `✓ …` owner
receipt bubble (keeping full submitted JSON out of the visible thread record
while delivering it in the agent's prompt) and wake or resume the agent even
after its run has ended. Secrets saved via `saveKey` go straight to
**Settings › Connections › API keys** (`0600`, supporting both known/plugin
providers with checks and ad-hoc custom saved keys) and never enter the thread
record, prompts, transcripts, or logs. Answering folds the card away, a later
message from the same agent that is not answering a card from that same
message retires earlier unanswered cards (so sibling cards in one message stay
open through the agent's replies to them, and the owner typing in the thread
does not expire them either), and the composer is never blocked. Unattended
cards (from wakes, crons, or when no one is
watching the thread) and plugin-raised pending cards (`/v1/cards`) also wait in
**Settings › Notifications** with one push notification; answering in either
place clears both over SSE (`card.updated`). See `loam-inline-cards`.

**Dictation and Read aloud.** These Market plugins work without a key in browsers that support speech recognition or speech synthesis, respectively. With a server key, they select Google first and OpenAI second. A provider error stays with that provider. Each plugin’s settings show the active provider. The Gemini key guide walks through creating, checking and saving a shared key. Dictation can suggest it once after a take that used browser recognition. Record first and Style, spoken Briefs and generated table descriptions need a server key.

From Dictation 1.3.0, Record first runs a single Gemini Flash pass on Google (falling back automatically to `gemini-3.5-transcribe` verbatim if Flash is slow, errs, or replies instead of transcribing — and from 1.3.2, hedging after one miss and cooling down after repeated misses so slow keys do not wait take after take; from 1.3.3, one-off fallbacks land quietly while repeated slow or refused cleanup on Clean or Rewrite — Google or OpenAI — shows one dismissible slow-key message above the draft that stays closed across devices until the key changes, with choices to keep going as is, open the key in Settings, or switch to Live where supported) and shows **Style** (*As I said it*, *Clean* [default], *Rewrite*; migrating earlier *Off*/*Light*/*Full* Polish settings automatically), the recording limit, microphone selection and Names and terms. On OpenAI, *As I said it* returns `gpt-transcribe` directly while *Clean* and *Rewrite* add a guarded text pass with the same repeated-miss cooldown. Create or open the terms note in Files from that card. Add one name or term per line. Record first reads it fresh for each take and sends the terms with the recording in the request body. As you speak uses browser recognition and keeps your Record first preferences for when you switch back.

The session host runs the provider and records its
output as it arrives. The thread worker turns that output into the reply the
app shows. Before sending a turn, the worker saves the input, the bound
session and where to read its output. A returning worker can use that
record to finish filing the same reply. The provider runs in its own service.
When only the API changes, it reconnects to that service and reads from its
saved position while the provider continues. A service may keep its loaded
revision after edits to comments or unused documentation. A planned change
to the host closes admission and proceeds only when sessions and queued
turns are idle. During a brief outage the app keeps submitted messages in this browser and delivers them
in order when the service returns.

While an agent is working on a reply — including when a ChatGPT (Codex) agent spawns
helper sub-agents — the chat shows its live step progress in the reply slot
before prose arrives. Across all four providers (Claude Code, Codex, Antigravity,
and OpenCode), intermediary working messages the agent writes between tool calls
stream live in full without truncation or a `Said:` prefix, visually distinct
from muted tool steps, survive mid-turn reloads and reconnects, and stay part of
the saved reply (`segments` and structured `kind: "said"` `did` entries, while
keeping older saved `Said:` records readable); private chain-of-thought reasoning
is never shown as spoken messages. A ChatGPT agent's helpers stay part of the open turn:
they appear as `Agent` steps with their sub-steps nested beneath them, and
the reply waits until every helper has finished rather than landing early
and waking empty follow-up turns. Background work that genuinely outlives a
turn (such as Claude background tasks, OpenCode background subagents, or
long-running ChatGPT root calls) still shows in the thread header, and a quiet
notification turn with no words posts nothing and shows nothing.

Each member keeps its own view of a thread. Reply turns are for the reply.
After 30 quiet minutes, or sooner when a resident session is due to leave
memory or a large session is ready to rotate, Loam asks privately for a
short handoff. A new message takes priority. The next fresh session gets
the last completed handoff, the recent exchange and the thread file's path.
The handoff names the last message it covers. If a member already keeps a
workspace summary, Loam uses that until a private handoff is ready and
honors later edits to it.

**Branch from a message.** Choose the agent who should answer. The new
composer opens empty with the source message attached as a quote. Write an
opening or remove the quote to start a plain thread. A sent quote goes back
to the original message, and a small link beneath that message opens the
branch. The answering agent gets the original words, author, time and IDs
with the source thread's name and file path, so it can read further back
when it needs to. The owner's opening supplies the initial title until auto-naming or a manual rename updates it.

On a fresh install, the welcome link is where the owner makes a sign-in.
The page shows when the sign-in is saved and sends the owner to sign-in
once Loam is ready. Once it says the sign-in is saved, the owner can
close the page and return to the same address. Usernames are saved in
lowercase and work with any capitalization. A passkey signs in to the
same account without typing the username.

Claiming starts the owner’s first day. Health notices begin with checks of the claimed install. Updates refresh the original Hello until the owner replies, when the starter story page is present to link to; untouched starter workspace files refresh while each edited file keeps its local edits.

On a fresh install, a phone opens Chats with an unread Hello. A wide screen
opens Hello. Iris greets the owner by name, lays out how a first sitting goes in an inline visual, links to `Loam becomes yours.html` in Files, and invites them to begin. Empty places explain their purpose until they fill. Details, Branch, Activity, Settings and the desktop's Hide list show a
caption until the owner uses that control. Chats, Files and Apps keep
their tab names.

In chats, Enter sends and Shift+Enter starts a new line. Settings › Chats
can switch to Command or Control + Enter to send. The owner’s choice follows
their browsers, and an agent can change it on their word with
`settings set composer.send_key` using `enter` or `modifier`. On mobile
browsers, Return starts a new line and the Send button sends.
When the owner asks to make an agent in Hello or any other thread, Iris
follows `loam-making-an-agent` to agree on their character, values and name
in conversation before drafting what was agreed.

Iris helps with what the owner came for and
offers an idea when it fits. She can bring over context from another AI.
She can offer one small overnight job that fits what they told her, or
think over what they shared and leave a short note. The morning work lives
in Files, with a short message linking to it. Changing the app, building
something or following the owner's own idea can be the whole first visit.

On the newest starter, Iris answers when spoken to and does work the
owner leaves with her, keeping the first two weeks quiet. From the one-week
anniversary through day thirteen, Loam gives her the occasion at her
reflection to send one personal message in Hello. When Garden is on and they're looking
for a place to try making a change, Iris can offer to change it with them.

**Wakes and crons.** An agent also runs by itself on a schedule, and each
schedule is a file under its `crons/` saying when it runs (or once, at a set
time) and what it is told. Every agent wakes once a day by its daily wake,
`reflection.md`: told by default to keep learning from the owner's life and
what is happening, keep its workspace up and do what might need doing, or
nothing, and to reread the day's conversations to see how its answers landed
and update `understanding.md`, with what changed in the vault since its last
wake. The agent moves
its time and changes what it says; only the owner turns it off, and
archiving an agent stops it. Its other schedules are crons. A file is live
while it says `enabled: true`, and a change to it takes effect within a
minute: the agent writes its own, giving a `reason:` for each change, and
the owner can open and edit any of them in the app. A run starts when the
box has memory for it; nothing caps how long it runs. Wakes, crons and background
deliveries run on whichever provider the agent is set to — Claude, ChatGPT,
Gemini or OpenCode — or the first connected provider when set to automatic.
When an engineer job briefed from a wake or cron finishes, Loam resumes the
asking session on any of those four providers (falling back to a fresh run
carrying the brief when the session cannot be resumed).
The nightly reviewer and engineer jobs can also use any of the four connected
providers — Claude, ChatGPT, Gemini or OpenCode.

**Notifications.** The owner manages enabled devices and the account-wide level in Settings › Notifications: **Everything** (default — automatic push notifications on every finished agent reply or post in a thread, plus explicit agent `notify` calls), **Up to my agents** (no automatic reply notifications; explicit agent `notify` calls only), or **Off**. Every agent can call `mcp__engineer__notify` (or `bin/notify`) to send a push notification linking to a thread or vault file; notifications targeting a thread the owner currently has open and visible on a device are suppressed on that device.

**When something needs attention.** The app shows a turn’s status in its thread when it is waiting for room,
hit a provider usage limit or error (with when a limit resets and a way to switch models, try again, or dismiss the card — and posting into the thread out of band clears that agent’s stale failure mark automatically),
could not run or ended without a reply. Any actionable error shown in the app also offers a one-tap handoff to an agent — from inside a thread or anywhere else (Files, Apps, Settings, Activity, Market, Share, or a failed plugin page) — always opening a fresh dedicated thread for that issue and leaving the original thread untouched (addressed to the thread's agent when from a thread, or the agent chosen to hear when Loam needs attention from elsewhere; never sent automatically, and omitted when the server cannot be reached, the session has ended, or no agent can run). In the new thread it appears as a quiet card (`You asked <Name> about an error`) with folded details, while the agent receives the exact words shown, the page and route (including the source thread's title and `/threads/<id>` when it came from a thread), what was tapped or the request and status that failed, the time, the Loam version, and whether it repeated in the session (nothing from notes or other threads). The agent reassures the owner first and then decides whether to explain, fix it here, offer a report to Loam's makers on the owner's yes, or both (`loam-filing-a-bug-or-feature`). An agent whose own
most recent scheduled run failed also sees that failure at the top of its next turn.
Failed or refused runs (including the reviewer), failed chat turns, drift, memory pressure,
checks, plugin events and updates go to the agent the owner chose in
Settings › Agents (the first agent, unless they change it), as the input of
a run of its own, told once. That agent decides whether to act, tell the owner, or record
what happened in a thread, its memory or elsewhere. On installs with the first-weeks starter, release news
worth sharing goes to the original Hello thread. If the owner deletes Hello,
the chosen agent shares news in another thread or with a notification. The failure log and Activity keep the quiet record.

**Activity.** Open Activity from the desktop rail or from Settings on a phone.
Server resources shows memory, the estimated number of additional sessions that
can start, one-minute CPU load against the shared CPU count, and used and free
space on the vault disk. Open Storage breakdown to see which groups use the
space and when they were measured. Running now lists conversations and jobs.
History lets you filter earlier work by kind and agent. The Activity tab on an
agent’s profile opens that agent’s history.

**How Loam watches itself.** One check runs every fifteen minutes, and it is
the only thing in Loam that watches Loam on a clock. It reads a fixed list
of facts: every agent that is not archived finished its daily reflection in
the last 26 hours; the session host answers; no provider login an agent runs
on is gone or within three days of expiring; an agent is awake to hear; no
memory pressure; the memory history is still written; every disk Loam
writes to has room; no unit of Loam's own machinery (the sweeps, the off-box
backup, the host's history) has failed; every enabled plugin server can start
(including sleeping servers whose environment is broken, and failed units);
GitHub's authorization is not about to lapse. Once a day, at 01:40, it also runs the drift check and each
agent's file check. When every fact is true it writes one file and does
nothing else: no run, no cost. A fact that is false, or that cannot be read,
goes to the agent that hears when Loam needs attention, told once like any
other problem. If a run handed facts fails, they are handed over again
later, never dropped. The file (`check.json` in Loam's state, `bin/loam-check
--status`) says each fact with where to look, whether agents can run and
why not, and if the check itself crashed. When no agent can run or Loam's
check has stopped, the app shows one status line with the reason and a next
step where there is one, and clears it when agents can run again. A fresh install gets one check period after its welcome thread is created for the first reading to arrive.

**Files** brings together **Your files** (the vault: plain Markdown and files
written by the owner or their agents, for the owner), **Agent files** (each
agent's workspace and the shared Commons: theirs to write, the owner's to read),
**Large files** (shown once a large upload exists: raw files over 50 MB kept on
this server only at `~/large-files`, not backed up and not synced to the
owner's devices, kept separate from the vault so large binaries stay out of
vault backups and sync, and visible in Activity's Storage breakdown),
and **Shared** when Sharing is on. `About me.md` at the top of the vault is an
optional personal note of the owner's own, theirs to write and edit, that no
agent keeps for them (nothing in Loam relies on it, and each agent keeps its
own reading in its own `understanding.md`). New installs seed `About me.md`, four self-contained onboarding pages in
`Projects/Loam/` (`Start here.html`, `Loam becomes yours.html`,
`Inside a Loam — slides.html`, and `How a Loam works.html`), and
the machinery folders (no vault-root `README.md`).

Loam's machinery folders — conversations (saved chat records written by Loam;
read-only, never edit them), attachments, boards and system — sit behind one
quiet **Loam files** row at the bottom of **Your files** (still reachable by
search, wiki-links, deep links and from chats). Inside `System/`, `System/Loam/`
holds Loam's built-in docs and skills and is replaced whole on each update
(never edit files there), while `System/skills/` holds shared skills that
updates never touch. Wake failure logs (`System/loam-wake-failures.md`), the
generated schedule table (`System/schedule.md`), the platform engineer's role
and project files (`System/engineer/`), and chat boards (`Boards/`, when the
Boards plugin is on) also live inside **Loam files** rather than the owner's
main folders.

On the **Files** home, optional **Files quick actions** (**New note**, **Today's
note**) come from the built-in `quick-actions` plugin (off by default on new
installs; configured in Settings › Plugins › Files quick actions or through
`bin/settings set plugin.quick-actions.*`). Below the places sit **Pinned**
(items pinned by the owner from any file or folder's ⋯ menu; nothing is seeded
pinned) and **Recent** (the owner's and personas' recent changes in Your files
outside Loam files, grouped when one author writes 3+ files in a folder on one
day, filtered by Everyone / You / Agents, showing the past 48 hours up to 10
rows with Show more up to a week and 50 rows; engineer writes, receipts and job
artifacts never appear).

In Files, **Delete** is the last item in the ⋯ menu on a deletable file's row
or open header (in both **Your files** and **Large files**). Confirm to move
the file to trash. **Undo** is available in the status message for five seconds
and restores the saved file to its original path if the name is free. Vault
trash stays on the vault disk until restored or cleared by the operator; trashed
large files are swept automatically after 24 hours (or sooner if disk space is
needed for a new upload). **Move…** in a file's ⋯ menu moves it to another
folder in the same root. Agents use `move_file`, `delete_file` and
`restore_file` for vault operations.

**Sharing and Comments & suggestions.** Two independent built-in plugins
extend Files for any file in the vault (never folders): **Sharing** creates
password-protected links (`/s/<token>`) with safe browser viewing (Markdown,
images, static SVG, PDF, sandboxed HTML, audio, video, text/code) or a clean
download card, and adds **Files › Shared** for files shared by you and links
shared with you. **Comments & suggestions** adds whole-file comments on any
file, plus anchored comments, suggestions, accept/reject, and history on
Markdown — usable privately between the owner and agents even with Sharing
off. When both are on, Share offers comment (and on Markdown, edit) modes and
shows comments on the share page; turning either off leaves the other clean
with no dead controls. On a share page, each visitor has one agent connection
per link (which they can paste into as many agents as they like): opening
**Connect my agent** again from any browser shows the same connection without
disconnecting it, and only the explicit, confirmed **Replace connection**
action revokes it and issues a new one. Notes and share links follow files across renames,
moves, deletes and restores. Agents use `share_*` / `shared_*` when Sharing is
on and `file_*` / `doc_*` / `comments_appear` when Comments & suggestions is
on. `plugin.comments.appear` controls whether agent names appear to outside
visitors (`names` or `one`), with per-file overrides.

**Settings › Account** brings together who is signed in (name, login name when present, and this Loam's domain when configured), what this Loam runs on (**This Loam · Runs on your own server** on self-hosted installs), **Signing in** (password, passkeys on `auth.<domain>/settings`, and Sign out), and **From the makers** (**Hosted Loam**, a link to the makers' site with no pricing, and **Get in touch**: ask your agent to tell the makers, or write to the makers' address; both addresses live in `app/public/makers.js`). An enabled plugin (such as a hosting plugin) can contribute cards after the signed-in banner and as a group after **Signing in** through `settings.section` (`group: 'account'`); when one does, **This Loam · Runs on your own server** and **Hosted Loam** step aside while the banner, **Signing in**, and **Get in touch** stay.

**Settings › Plugins** shows installed themes and extensions and where each
copy came from. About opens the Market listing for a Market plugin and shows
the folder for a locally made one. An installed theme's Mode and option controls
save to the owner's account. Settings › Appearance chooses the active theme,
and Loam applies the saved theme, mode and options before the page draws on
every device. Each theme keeps its own options. System mode follows the device.
An agent changes the same values with `bin/settings set appearance.desktop.theme`,
`appearance.desktop.mode` or `appearance.desktop.options.<theme>.<option>`.
The corresponding `appearance.phone` keys change the same account settings.
Use the Market to find more themes and
extensions. A Market listing shows GitHub’s release-file downloads, updated
nightly and including updates. On installation Loam verifies the release file
against the reviewed commit and uses Git if the file cannot be verified.
Loam checks the Market listing or the linked repository’s release
tags daily. About lets you review an update and turn automatic updates on or
off. Nightly updates are on by default and appear in Activity. An update
that asks for more access waits for the owner’s yes. An agent changes the
same switch for an unedited install with `bin/settings set plugin.auto_update` and uses
`plugin.install` to preview and confirm a specific update on the owner’s word.
Nightly discovery connects a built or link-installed copy to the Market when
its files match a release tag in the listed repository and plugin
folder, including an older release (ignoring standard `0022`/`0002` checkout
group-write umask differences and recipe-backed Python virtual environments).
It keeps the switch and update preference,
then applies or offers the Market update under the usual access checks.
Loam sends personal edits to the agent when an update is available.
Loam tells the chosen attention agent about a newer original. The agent
uses `loam-building-a-plugin` to show what would change in chat, bring in
what the owner wants, or keep this version and leave it quiet. Enabled server
plugins that declare `contributes.web.share_target` are merged into Loam's PWA
manifest so Android **Share → Loam** routes shared files or links straight to
the matching plugin (or shows a chooser if more than one accepts the type).

**History and backup.** Every fifteen minutes Your files (the vault) and Agent
files (the workspaces) are each committed to their own git history on the
server, so a change anyone regrets can be got back from it; nothing leaves the
machine. First setup goes straight from connecting an AI provider to Chats or
the open Hello. Settings › Plugins shows when off-box backup is off. Open Git
backup there to turn it on and connect private repositories for Your files and
Agent files. In Settings › Files (**Download Your files**, **Download Agent
files**) or from any folder's ⋯ menu in Files (**Download as zip**), the owner
can download a copy as it is now, without git's history or anything secret-shaped.

**The engineer** builds and changes Loam itself and the owner's projects.
An agent hands it a job as a brief, which returns at once; the engineer
works in its own copy of the repository, and when it is done its receipt,
with the evidence, comes back to that agent as its next input. Every
install has one for Loam (project `Loam`). Work on Loam's web app alone
is a brief to `Loam` with `scope: "app"`, which any agent may send: the
engineer then changes only the `app/` folder, without the server's admin
rights, runs the app's tests, and a deploy restarts the app alone; work
that also touches the server is a `Loam` brief with no scope. Each engineer, Loam's
included, runs its next job on the provider, model and tiers set in
Settings › Agents. An unset engineer uses the connected providers, with
project engineers preferring ChatGPT when it is connected. An existing
project record can pin a runtime. A running job or a continuation keeps
its provider. The engineer's role and scope are in Loam files under
`System/engineer/` (`role.md`, `projects/loam.md`) — or `<projects>/Loam/engineer/`
on installs with a custom `vault.projects` layout: the owner's to read and
change, and an update never overwrites a change of theirs. A job that changes
how Loam works updates this library in the same job, so these pages stay the
one description of Loam. Landings test outside the live lock (Loam's own
landings queue one at a time on a separate test-queue lock so concurrent
platform jobs do not thrash the server or discard each other's test runs, while
keeping the live lock free), timing out a suite only when it stops making
progress or hits its hard cap; if a landing's test suite does time out, the
launcher terminates its process group, names the test file that was still
running with the tail of its output, and (when outside the queue) retries once
serialized before stopping as a timeout without auto-dispatching a continuation
as if the branch had failed.

When a shell command takes time, its engineer gets control back in the same
job without the command being killed, and can check its output, keep waiting,
or stop it through the returned handle. Antigravity, Claude Code and OpenCode
detach a still-running foreground command after about ten minutes through
`engineer-bash` and keep its full output in job scratch (Antigravity also
streams output under a background task ID during those ten minutes, then hands
back the detached handle so waiting never stalls; OpenCode 2.x also moves
long-running shell commands to background instead of killing them). Codex uses resumable
`unified_exec` sessions that return a terminal handle within seconds, with its
blocking clock-sleep tool turned off; a Codex engineer can tee a verbose build
into scratch to keep its full log. No timer kills an engineer’s command. A
quiet transcript can still appear as stalled while the engineer waits.

Find the nightly reviewer’s instructions and choose its provider and model in
Settings › Agents › Nightly reviewer. The reviewer plugin’s Runs on row
opens the same page. Automatic picks the connected provider used by the fewest
active agents. When only one provider is connected, the reviewer uses it. A
disconnected explicit choice stays saved and resumes when it reconnects.

Each project engineer works with one repository. Provisioning keeps the registry
in local runtime state. A project can be given write access to its own folder in
the vault's projects area. Its briefs can name deliverables there, including
when the brief is read-only for the repository. The launcher files receipts
under that project's vault folder.

Engineer job commits and landing merges carry the person named in the
project record, or the owner's identity from Settings › Connections ›
GitHub › **Your name on agents' work**. The default uses the owner's connected
GitHub account and its no-reply address when the account is unambiguous.
The checkout's identity is the fallback when Loam has no effective owner
identity. Job commits omit provider attribution.

**Temporary storage.** The launcher clears an engineer job's scratch when
the job ends and reaps any leftover processes carrying the job's environment
(including helpers started in a transient user scope outside the job's cgroup);
the recovery sweep also reaps orphans from jobs whose unit ended abruptly.
Nightly housekeeping sweeps leftovers and removes generated Python bytecode
for vanished source directories, along with bytecode left idle for 14 days.

**Sleeping until needed.** To fit smaller servers without losing capability,
the agents' shared browser and on-demand plugin servers sleep when idle and
wake automatically on the first request that needs them:
- **Agents' browser (`loam-browser`) and Docker.** Loam's login runs as
  ordinary system services (`loam-authelia.service` and
  `loam-authelia-redis.service`, outside Docker), so Docker is needed only for
  the agents' browser and any containerized app. A socket-activated proxy
  (`loam-browser-proxy.socket`) holds `127.0.0.1:8931` and answers session
  handshake and tool-listing calls (`initialize`, `tools/list`, SSE) locally
  without waking Docker or Chromium. On the first browser tool call, it starts
  Docker (if asleep), ensures the browser firewall is raised, starts
  `loam-browser` on its internal port, and replays the session handshake
  transparently. Open browser sessions are never stopped mid-use; after ten
  quiet minutes with no open session and no call, `loam-browser` stops — and
  when no other container needs Docker, Docker and containerd sleep with it,
  on a claimed server as well. Whenever anything else wakes Docker (for example
  an admin running `docker ps`), `loam-docker-idle-watch.timer` runs only while
  Docker is active and puts Docker and containerd back to sleep after the same
  ten quiet minutes once nothing needs them. Saved files in `/var/lib/loam/browser` remain on
  disk.
- **Plugin servers.** Server plugins sleep by default until their first
  request arrives on `/x/<id>/`, the unauthenticated share door `/s/<token>`,
  or their loopback `LOAM_PLUGIN_URL`, and go back to sleep after ten quiet
  minutes with no active request, stream, or WebSocket in flight. Plugins that
  need to stay running continuously declare `server.always_on: true` (and
  plugins declaring an external `box.listener` stay on by default); plugins
  whose workloads need more than the default `512M` memory cap declare
  `server.memory_max` (whole-number `M` or `G`, from `64M` up to `8G`). When a
  plugin server uses a local Python virtual environment (such as `.venv/bin/python`),
  reconciliation and wake verify that the environment matches this server's
  Python and rebuild it automatically from `uv.lock`/`pyproject.toml`
  (`uv sync --frozen`) or `requirements.txt` if it is missing or was built for
  another Python version, without changing tracked plugin files (scheduled
  commands using a local venv run the same check before executing). A
  recipe-backed `.venv` does not mark a plugin edited or pause automatic
  updates, stays out of version snapshots, and carries across updates when its
  dependency files are unchanged (otherwise Loam discards and rebuilds it).
  Plugin servers also receive `PYTHONPYCACHEPREFIX` so bytecode stays outside
  the plugin folder. Health
  checks (`loam status` and `loam-check`), Settings › Plugins, Apps and updates
  leave healthy sleeping servers asleep, while `loam status` and `loam-check`
  report any enabled plugin server that has failed or whose environment cannot
  start.

**Data on its own disk.** A fresh install can place all of the owner's data on
a separate mounted disk (`install.sh --data-dir DIR`): configuration, login
database, vault, agent workspaces, plugins, projects, settings, threads,
history and provider sign-in files live on that disk while ordinary paths stay
the same. Loam's own checkout, pinned AI tool binaries, caches, generated
service units and engineer worktrees stay on the server's local disk. At boot,
`loam-data-disk.service` holds Loam's services (including Docker, Caddy and
Loam's user manager) until the data disk and all nine bind mounts are verified
active — keeping SSH reachable and preventing writes to the root disk if the
volume is detached. Moving that disk to a fresh server and running
`install.sh --data-dir DIR` adopts the existing Loam without overwriting it,
keeping the same login, agents, threads, settings and plugins while rebuilding
the server-local parts and re-issuing web certificates once DNS moves. Without
`--data-dir`, everything stays on the server's single disk.

**Plugins** add themes, page code, tools and servers. Loam's own ship with
it; the owner's live in their own folder, which updates never touch (see
`loam-building-a-plugin`). A customisation is a plugin wherever one can do
it. To customise someone else’s plugin, first make a copy in the owner’s
plugins folder. Keep its id to take over, or use a new id to keep both.
Tell the owner the copy no longer updates by itself and you’ll check the
original for newer versions when asked. Plugins are shared by link, and the Market (Settings › Market)
lists what others made (`loam-publishing-to-the-marketplace`).

**Updates** run automatically by default on every install through a staggered nightly schedule (`loam-auto-update.timer`), and can be turned off or back on at any time in **Settings › About Loam** (or by an agent on the owner's word with `bin/settings set system.auto_update false|true`, persisted on the data disk when `--data-dir` is used). Manual **Check for updates** and **Update Loam** controls (and `loam update apply`) always remain available, and even when automatic updates are turned off Loam still checks nightly so Settings › About Loam shows when a newer release is ready. Automatic and manual updates use the same updater path (checking release signatures once maintainer keys are present): they replace Loam's code and this library (`System/Loam/` in the vault, all but its `data/`, where plugins keep their data), put the providers' CLIs at the release's versions, and leave agents, the vault, settings, sign-ins and plugins untouched. Automatic updates never interrupt active work — if any chat turn, resident warm session, engineer job (running, landing or queued), wake or cron is active, they defer cleanly and catch the next idle window. An install already at or ahead of the latest release tag is treated as up to date and left untouched. A change the engineer made to Loam's own code on this install is kept: each update merges the release around it, and stops, changing nothing, if the two touch the same lines; when a change offered upstream merges (even rebased onto newer commits) and ships in a release with the same content, `loam update` takes the release without stopping for a conflict and dissolves the install's local copy of that commit; on a stock install, the updater also stops for changes in the checkout, including stray ignored files (skipping generated engineer harnesses), and automatic updates pause rather than overwrite local edits in `System/Loam/`. If an automatic update cannot apply or a step fails, it rolls back / leaves the install untouched, notifies the chosen attention agent once for that release tag, and pauses automatic retries for that tag until a newer release ships or the owner retries manually. Successful updates are recorded in **Activity** and deliver release news to the chosen attention agent. When you receive release news, use the **For your agent** notes to decide
what matters to this owner, based on what they use and have asked for. Share
one short message about the most relevant major change. A small change gets
a line only if it affects something they use. Skip contributor details and
keep the list of changes out of the conversation.

**Settings › What’s new** gives the owner a calm, offline release feed parsed directly from this install’s own `docs/releases/<version>.md` files (using each release’s short `## In the app` section, with cropped offline stills in `docs/releases/images/` for screen-visible changes, **Where** pointers, **Show me** deep links, and **Ask my agent about it** draft starters for Major items; one-line Small items for the current release; Major items only for up to four earlier releases; title-only fallback for older releases without `## In the app`; and a **Full notes** link to each release’s tagged file on GitHub). Whenever this box moves to a newer Loam version — automatically or by hand — a single quiet banner appears at the top of the Chats list (`Loam updated to <version> · See what’s new`) styled with the active theme’s tokens and a rendered, offline 3D update icon that plays a one-shot arrival animation followed by a continuous seamless loop (falling back to a crisp still frame under `prefers-reduced-motion`); the same icon appears at the top of **Settings › What’s new** and replays its arrival there. By default, every theme gets a 3D green sprout growing from a block of loam (`app/public/assets/update-icon/`). Any shipped or plugin theme can override it with an optional `update_icon` field in its `PLUGIN.md` (`still`, optional `loop`, optional `arrival`, optional `arrival_ms`, and optional `when` map matching declared theme options; assets stay inside the theme’s folder). **Latte & Newspaper** supplies a 3D glazed ceramic latte cup whose rosetta pours in with rising steam only when the owner picks `latte-art` for its `agent-shapes` option (`appearance.*.options.latte.agent-shapes = latte-art`); every other Latte shape and every other theme without a declaration shows the sprout. Tapping the banner opens **Settings › What’s new**, and either opening What’s new or dismissing with `×` clears the banner once per version across all of the owner’s devices (persisted in `<state>/update/whats_new.json` and synced live over the thread-list event stream). If multiple updates arrive before the owner checks, one banner shows for the newest version; no notification or push is ever sent for it.

An agent that encounters a Loam fault offers once to tell its makers (quiet on
a maintainer's own install when `feedback.maker = true`) using Loam's built-in
report card (` ```card report=<ID> topic=<TOPIC> ` — agents never hand-draw
their own report card). The card shows Loam's **Leaves Loam** mark, the exact
scrubbed report (including bug diagnostics and any proposed fix), what was
taken out, **Send**, **Not now**, and a **File on GitHub** link. By default
(`feedback.relay` defaults to the makers' report relay via `loam_report_delivery.DEFAULT_RELAY` when
reporting to `loamhq/loam`; set `""` to disable), tapping **Send** files the
public issue through the makers' relay with no GitHub account required (via
Loam's bot, with a random install ID for rate limiting) and updates the card
to show the clickable issue link. If the relay is unreachable or turned off,
the draft stays saved for retry and **File on GitHub** (plus **Copy text**
for long drafts) handles submission from the owner's own account. Tapping
**Not now** remembers the decline for that topic so it is not offered again.
Loam checks tracked public issues and pull requests nightly without signing in
and tells the owner when a maker replies, requests a change, merges or closes a
pull request, or ships a tagged release fixing a reported bug. When an install's
engineer changes Loam's own code and GitHub is connected, `loam report pr`
prepares that single change on a clean branch from the running release (holding
if anything personal appears inside a commit message, path or added line, and
leaving commits unsigned until approved) and renders it in the same two-line
ready card (` ```card report=<ID> topic=<TOPIC> `) in plain language (**Offer
to Loam's makers**, rendered description, changed files, removal list, and a
plain-language agreement (one plain sentence with **Read the agreement**
opening `CLA.md` inline, and **Details** showing the repository, copy/branch,
exact `Signed-off-by:` and `Contributor-agreement: CLA-1.0` lines, `CLA 1.0`,
`DCO 1.1`, and `AGPL-3.0-only`, added only when the owner taps **Send** — an
agent never agrees for a person; fast-forward updates use `Updates #N` through
a fresh card). Forking and pushing use the owner's personal GitHub App; opening
the pull request (and posting optional `--reply` comments on `Updates #N`) runs
under the owner's own GitHub account (never a bot's) via a covering org app or,
on by default for `loamhq/loam` with no configuration needed, a one-time GitHub
Device Flow user-to-server grant to Loam's public `loam-contributions` app
(`DEFAULT_PR_APP_CLIENT_ID`, holding no client secret on the install, tokens
stored in `<state>/github/integration.json` mode `0600` and auto-refreshed;
set `feedback.pr_app_client_id = ""` to disable, and custom `feedback.repo`
forks stay compare-only unless they configure their own).
The first time (or if that permission expires or is revoked), the card saves
the pushed branch and shows **Allow once on GitHub** (a short code for
`github.com/login/device`), then opens the pull request automatically and turns
into **Sent to Loam's makers** (**See it on GitHub**); subsequent sends skip
the code step. Whenever direct opening is disabled, cancelled, offline, or
refused by GitHub (HTTP 403/404), the signed-off branch stays on the owner's
fork and the card falls back to **One more step on GitHub** (**Finish on
GitHub**), discovering the opened pull request automatically when the owner
returns to Loam. Without GitHub connected, the card
offers **Connect GitHub** and `loam report bug --patch` via the relay still
works (`loam-filing-a-bug-or-feature`).

Plugins can add a single update line above the agents in Chats and draw
their own icon in Apps. New installs start with Garden enabled in Apps, pinned
to its reviewed Market release. During the first two weeks, Garden can show
a line in Chats when something grows or an agent has an idea. You can turn
Garden off or remove it in Settings › Plugins. On an existing install you
can get it from the Market.

A planned provider-host restart waits through each resident session’s normal idle window. How long an idle session stays loaded scales with the server’s memory — up to ten minutes for a thread member and thirty for a classic session on 16 GB and larger servers, and shorter on smaller ones (overridable in config) — and idle sessions also unload sooner when a wake, cron or engineer job is waiting for room, never cutting active turns, background work or job results on their way back. Admission scales with the server’s memory too: 2–8 GB servers keep a `256 MB + 12%` RAM reserve and `350 MB` start allowance per chat or run, while 16 GB and larger servers keep `max(2 GB, 12%)` and `450 MB`. Fresh installs and updates also ensure tiered swap on the server’s local disk (compressed zram ahead of a local swapfile, leaving any existing operator-configured swap untouched) so short memory spikes absorb into swap instead of killing work, while the kernel’s OOM order still protects Loam’s core services ahead of agent runs. CPU and disk I/O follow the same priority order: the session broker and provider host run at elevated CPU weight ahead of background wakes, crons, reviews and result drains (`Nice=15`, idle I/O), and engineer jobs and landing tests run at the lowest CPU and I/O priority (`Nice=19`, idle I/O, low CPU/IO weight), with test and browser-test worker concurrency sized to the server’s CPU count so background work uses idle capacity without stalling live chats or the app. Every time memory limits bite — a chat or scheduled run waiting or timing out, an idle chat evicted for room, a deferred summary, a queued engineer job, an OOM kill, a memory pressure episode or sustained swap use — Loam writes one durable, privacy-safe event on the data disk, read through `loam limits`, `GET /v1/limit-events` or `mcp__engineer__limits`. After the idle reaper retires the providers, the controller checks that only the host process remains in its service. An unreadable or inconsistent inventory defers the restart.

**Usage recording.** About once a minute, Loam records numbers-only resource and activity counts on the server: UTC time, RAM and swap use, CPU use and load, CPU, memory and disk pressure-stall shares (from `/proc/pressure/{cpu,memory,io}` when the kernel provides them), root and data-disk space, how many chat sessions are loaded or active, how many messages were written in threads during that minute (owner and agents together), how many active agents exist on the server, how many engineer jobs, wakes and crons are running, whether the agents’ browser is awake, and how many non-core owner services or sites are running or configured, along with countable events for memory waits, memory evictions, OOM kills and broker or app restarts (kept locally for 90 days in a bounded, rotated record). It never records message text, prompts, file names, thread titles, agent names, site or app names, vault paths or device IP addresses. By default, nothing ever leaves the server — core ships with no collector address. Only when the install’s configuration (`/etc/loam/loam.toml`) explicitly sets a collector HTTPS URL and token file (for example on a hosted box) does Loam push batches outward over HTTPS, without ever blocking chats if the collector is unreachable. Settings › About Loam shows whether usage data stays on this server only or is sent to a collector, and to which host.
