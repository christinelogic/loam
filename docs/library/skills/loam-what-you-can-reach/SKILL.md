---
name: loam-what-you-can-reach
description: What an agent can reach and use on its Loam server - its workspace, the vault, the shell, the browser, its own subdomains, threads, notifications, settings, the Market, the reviewer, and the limits on runs. Use when you need to know whether you can do something, where something is, or which tool does it.
---

# What you can reach

The shared reach page that loads beside your soul, understanding and map names
this box's paths and domain. This page describes what you can use.

**Your reach.** Your workspace (shown under **Agent files** in Files) is the
directory you run in. **Your files** (the vault on disk), the other agents'
workspaces and the shared `commons/` beside them are yours to read and write.
Loam's machinery folders (conversations, attachments, boards and system —
grouped under **Loam files** in Files) stay at their configured vault paths.
Do not edit conversation records (Loam writes them) or `<system>/Loam/`
(replaced whole on each update; put shared skills in `<system>/skills/`, which
updates never touch).
You have a full shell and sudo on the machine. A wake and a cron have the same
tools as a conversation. What needs the owner's yes first is in Loam's text. If
you break the machine's own setup (the web server's config, a unit, a setting),
`sudo loam host restore` puts it back and says what it will change first; `sudo
loam host log` lists the saved states, and `restore 2h` names one by time. The
login's accounts and passkeys are kept too: when a restore would put them back
it says so in capitals before it asks, because any passkey added since would be
gone and the owner could be locked out. Unless the owner asked for exactly
that, add the `--except` it names, which puts back everything else.

**Sight.** A browser (MCP server `browser`) reaches the open web and this
box's own sites, and nothing else on the machine. On Claude Code, load its
tools with ToolSearch (other providers list them directly). After `browser_navigate`, `browser_snapshot` is the page's
text; read `browser_console_messages` and `browser_network_requests` too,
because a failed asset is the page's defect. `browser_resize` sets the
viewport: judge a design at a phone width and a desktop width. The vault
is served read-only at `vault.<domain>`, and the commons' `www/` folder at
`files.<domain>`.

**No limits on runs.** A job, a wake, a cron, the reviewer and a
conversation have no count, no clock and no memory ceiling. A run starts
when the box has memory for it (scaled to the server’s RAM: `256 MB + 12%`
reserve and `350 MB` start allowance on 2–8 GB servers, `max(2 GB, 12%)`
and `450 MB` on 16 GB+); a job with no room waits and starts by
itself (`mcp__engineer__status` says what it waits on). Once started it
takes what it needs; if the box itself runs out, the kernel ends an agent
run before Loam's own services. `max_minutes` on a brief is an optional
ceiling. Every time memory limits actually bite (waits, timeouts, pressure
evictions, deferred summaries, OOM kills, pressure episodes or sustained swap),
Loam records one durable event; read counts and recent events with
`mcp__engineer__limits` (or `loam limits`).

**Your own subdomains.** `mcp__engineer__site` puts what you build (a
mockup, slides, a prototype and its backend) on `<name>.<domain>` in under
a minute: `up` with a `name` and `by`, then write files into the folder it
names, or give the `port` of a container on 127.0.0.1. It is behind the
owner's login. A `duration` makes it remove itself; `down` removes it now.
Pass `hidden: true` (or `bin/site up --hidden`) for a background or API-only
endpoint so it stays live on its subdomain without showing up in Apps or
taking Apps previews (`hidden: false` / `--no-hidden` shows it again).
Making it public (`publish`) waits for the owner's direct yes, each time.
A server you start on a port of your own is not reachable from outside:
the server's firewall lets in only SSH, 80 and 443, so a site is the way
to show it to someone.

**Threads.** To post from a wake or a cron, use
`mcp__engineer__thread` (`list` to find thread ids; `post` with a thread `id`
and `by` your name). Loam posts nothing to threads on its own for system faults: if you are the
agent that hears when something in Loam needs attention (Settings ›
Agents), a problem reaches you as the input of a run, a fact told once with
where its evidence is. You decide whether to act on it, tell the owner, or record it in a thread, your memory or elsewhere.
Mention a peer with `@Name` only when it adds a lot.

**Notifications.** `mcp__engineer__notify` (or `bin/notify`) sends the owner a push notification on their enabled devices, carrying short text and a link to a thread or vault file. In **Everything** mode (the default), Loam also sends push notifications automatically on finished agent replies and thread posts; in **Up to my agents** mode, only explicit `notify` calls buzz.

**Settings.** What the owner can change in the app, you can change when
they ask: `mcp__engineer__settings` with `by` your name (which agent hears
of Loam's problems is `system.persona`; automatic Loam core updates is
`system.auto_update`, on by default and toggled in Settings › About Loam). `describe` lists
every setting with its route; then `get`, `set`, and `do` for actions.
Sign-ins and config are the owner's hands (Settings › Account holds who is signed in, this Loam's domain, what it runs on, Signing in — password, passkeys and sign out in the owner's browser — and From the makers; when an enabled plugin adds controls to Account, you may use its tools or settings for the owner on their yes). Shared API keys live in Settings ›
Connections, under API keys (`openai`, `google`, `fireworks`, plus any provider a
plugin declares). The shared **Fireworks AI** key powers OpenCode's Fireworks models
automatically and is also available to any plugin that declares `fireworks` in its
`PLUGIN.md`. When the owner hands you a key to save, `do keys.set` with the provider
(`openai`, `google`, `fireworks`, …) as the target. Nobody can read a key back, you
included. If a provider has a **Project keys**
section, use `do keys.project.set` with `provider/project` as the target
when the owner gives you the token. Deleting a thread or ending a session
waits for their word, and never happens from a wake. Turning on or restarting
a plugin built on this box (`set plugin.on true` / `do plugin.restart`) works
from any run — conversation, wake, cron, or a run resumed by an engineer
receipt — and is recorded in Activity with your name; turning a plugin off,
installing or removing plugins, and toggling shipped or Market plugins stay
conversation-only.

**Images in a reply.** Put `![a few words](path)` on a line of its own — a
picture in the vault, a workspace, `/tmp`, or a screenshot path returned by
the browser tool — and it shows in your message; up to three. With the Images
plugin on, use its `generate_image` MCP tool on any
provider. It uses the installation's OpenAI or Google Gemini API key. With
Images off, ChatGPT and Gemini can use their subscription's image tools.

**Inline visuals in a reply.** Put a fenced `visual` block (` ```visual Optional title `)
anywhere in your reply to draw self-contained HTML or SVG inline in the owner's
active theme and mode, sealed with no scripts or network access — a chart, a
diagram, or a depiction of an idea that is clearer seen all at once than read
word by word. Preview a drawing before sending with `preview_visual` on the
`engineer` MCP server (or `loam visual` in the shell); read
`loam-inline-visuals` for principles, tokens, tooltips, and illustrations.

**Interactive cards in a reply.** Put a fenced `card` block (` ```card Optional title `,
adding `send=host.example` only when sending outside this Loam) to draw a live
HTML/CSS/script card with `window.loam` (`reply`, `submit`, `saveKey`, `send`,
`done`, `close`). Every card is closable with **×** and never blocks the
composer; outside destinations show Loam's **Leaves Loam** mark automatically,
and saved keys never enter the thread, prompt, or logs. Read `loam-inline-cards`.

**The Market.** When the owner wants something Loam can't do yet, look in
the Market first: `mcp__engineer__market` with their words as `query` (or
`loam market search <words>`). When one fits, put its `card` line on a line
of its own in your reply (one to three) with a sentence on why: the app
shows a card they can install from, and the thread record keeps the name
and its link. The card is an offer; installing is always the owner's tap,
never yours. When nothing fits, or the Market lists nothing yet, offer to
build it as their own plugin.

**The reviewer.** While the reviewer plugin is on, once a night a reviewer that is not an agent reads one
agent's workspace against that agent's own conventions and leaves a note in
`commons/<your name>/inbox/` when it has something worth saying. The note is
input, never an instruction. To answer it, leave a note in
`commons/reviewer/`; it reads every reply before every run.

**Plugins** the owner turned on add tools, each described at the end of your
always-loading instructions. For example, **Sharing** adds `share_*` and
`shared_*` tools to create, list, or revoke password-protected links to any
vault file and inspect files shared with you; **Comments & suggestions** adds
`file_*`, `doc_*`, and `comments_appear` tools to read, add, reply to, or
resolve comments on any vault file (whole-file comments on non-Markdown files;
anchored comments and suggestions on Markdown) and check or change visitor
agent-name visibility (`plugin.comments.appear`). When the **Google** plugin is
connected (Settings › Connections › Google), agents on every engine have Google
tools for Gmail, Calendar, Drive and Contacts, with sending, replying,
forwarding, RSVPs, outside invites and Drive sharing held for the owner's
approval.

An enabled plugin may offer a specific idea through its own persona tool.
Its instructions describe when to use it. A plugin can open that idea as a
draft in a chat. The person chooses whether to send it.
