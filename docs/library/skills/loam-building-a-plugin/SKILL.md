---
name: loam-building-a-plugin
description: How to build a Loam plugin - a theme, page code, a server, tools or an app - its folder, its PLUGIN.md manifest, where it goes, and how to try it. Use when the owner wants Loam to look or behave differently in a way a plugin could provide, asks to build one, or wants to customise Loam at all (a plugin is the first way to try).
---

# Building a plugin

**A plugin first.** Any change the owner wants in how Loam looks or behaves
is a plugin when a plugin can do it, not a change to Loam's own code. A
plugin lives in the owner's plugins folder, survives every update, can be
turned off in one tap, and can be shared by link. A change to Loam's code
stays on this install, has to be merged with every release, and may stop an
update until someone sorts it out (`loam-filing-a-bug-or-feature`).

**Customising someone else’s plugin starts with a copy.** Find its current folder
in Settings › Plugins. For a shipped plugin, copy it to `<owner plugins>/<id>/`.
For a Market or link install, copy it to `<owner plugins>/_copies/<id>/`.
Keep the folder name and manifest id to take over. If the owner wants both
side by side, use a new folder directly under the owner’s plugins folder
and give its manifest the same new id. Run `loam plugin track COPY_ID ORIGINAL_ID`
as soon as you make the copy. This remembers the exact starting version for a
Market, linked, preinstalled or shipped original. For an older copy, use
`--link URL` with the exact starting release if the original has moved.
Keep its `forked_from: original-id@version` in the manifest when sharing it.
Loam recognises edits to an installed folder and same-id Market copies.
A renamed copy made before tracking needs its original identified.

**When a newer version is available**, Loam tells the owner's chosen attention
agent. Run `loam plugin prepare COPY_ID`. It returns the starting folder,
the person's folder as it was when you began, the incoming folder and a
separate editable `folder`. The file lists show each side's changes, overlap
and choices still to make. Read the files, using `git diff --no-index`
between the snapshots for detail. Separate changes are already in the draft.
For overlapping text, resolve the marked lines in the draft. For a binary,
deletion or type change that needs a choice, the draft starts with the person's
version. Preserve the copy's own id, theme selectors and settings. Try the
draft's normal entry point. Run `loam plugin preview COPY_ID` to validate it
and see any added access. Review that access with the owner too.

Bring this to the owner in one chat. Say what they would see, what would
stay theirs, and what you need them to choose. For example, “The new version
adds reading tips. You chose green paper and the maker chose lavender.
Shall I add the tips and keep your green, or leave everything as it is?”
On their yes, finish the agreed draft, preview again, and run
`loam plugin apply COPY_ID CONFIRM` with the returned token. Check the
plugin in Settings and try it. If the files changed since the conversation,
prepare or preview again and confirm any new choices. The response names
the recovery folder containing the exact previous plugin and its record.
On no, run `loam plugin skip COPY_ID VERSION`. The same version stays quiet.
Either choice keeps the connection to the original for future releases.

A plugin is a folder whose name is its id. Its `PLUGIN.md` is the manifest
(frontmatter) and the guide (the body, for a person and an agent).

```
my-plugin/
  PLUGIN.md        required
  theme.css        a theme's token values, light and dark
  page/main.js     an ES module the app imports; no build step
  server/main.py   a program Loam wakes on first use and sleeps when idle
  assets/          images, fonts, sounds
```

```yaml
---
id: my-plugin          # lower case, digits, dashes; the folder's name
name: My plugin
version: 1.0.0         # major.minor.patch
api: 0                 # the plugin interface version
kind: [extension]      # theme, extension, app, agent or skill
touches:               # what it reaches, shown before install
  network: []
  record: none         # none, read, write, bypass
  memory: none
---
What it does and how to use it.
```

`kind: theme` needs `theme.css`; an `app` is a server plugin that also has
a row in Apps (read `loam-designing-an-app` before designing or building one). A server plugin sleeps by default until the first request
arrives on `/x/<id>/`, the share door `/s/<token>`, or its loopback
`$LOAM_PLUGIN_URL`, and sleeps again after ten quiet minutes with no active
request, stream or WebSocket in flight. Bind the port given in `PORT` /
`LOAM_PLUGIN_PORT` and persist durable state to `$LOAM_PLUGIN_DATA` or
`$LOAM_PLUGIN_PRIVATE`. Use `contributes.schedule.kind` for periodic
background work. If a server genuinely needs to stay running continuously
(for example an outbound bot connection or long-lived in-memory state),
declare `server: { always_on: true }` in `PLUGIN.md` (plugins with an
external `contributes.box.listener` stay on by default). Each server runs
under a default `512M` memory cap (`MemoryMax=512M`, no swap); if a server
or a subprocess it spawns (for example a typesetter or media tool) genuinely
needs more, declare `server: { memory_max: 2G }` in `PLUGIN.md` (whole-number
`M` or `G` size, from `64M` up to `8G`; the effective limit is also passed to
the server in `$LOAM_PLUGIN_MEMORY_MAX`). If a Python server
runs from a local virtual environment (for example `server: { run: .venv/bin/python server/main.py }`),
keep `pyproject.toml` and `uv.lock` (or `requirements.txt`) in the plugin folder
and keep `.venv/` out of git: Loam automatically rebuilds `.venv` on reconcile,
scheduled run, or wake if it is missing or built for a different Python version
(after a server move, OS upgrade, or restore), excludes recipe-backed `.venv`
directories from update edit checks and version snapshots, carries `.venv`
across updates when its lock/recipe files are unchanged (and rebuilds it when
they change), and reports unrepairable environments in `loam status`
and the health check. A plugin that calls a paid service names its provider in
`keys:` (`- provider: openai`, with a `why`) instead of asking for a key of
its own: the owner enters each key once in Settings › Connections › API keys, and Loam
hands the plugin the keys it declared, in the file `$LOAM_PLUGIN_KEYS`
names. A plugin can also add tools for agents, timers and settings
through `contributes:`. The whole interface, field by field, is
`docs/plugins.md` in Loam's repository; a small working example is
`docs/examples/plugins/echo/`, and a real one with keys, an agent tool and
settings is Images, built into Loam at `plugins/images/`.

**Keep `agent.tool` servers light.** Every live conversation spawns its own
copy of every enabled `agent.tool` stdio MCP server, so memory multiplies by
open chats. Run the tool on plain `python3` and speak JSON-RPC 2.0 over
stdin/stdout with only the Python standard library (~5–10 MB PSS at rest) —
copy the pattern in `plugins/images/tools/images_mcp.py` or
`plugins/sharing/tools/sharing_mcp.py`. Do not import the `mcp` / `pydantic`
SDK (or run under `bin/mcp-python` just for it): that adds ~45 MB of private
memory per chat before a tool is ever called. Defer heavy per-call imports
(HTTP clients, parsers, SDKs) inside the tool handler so idle servers stay
under ~10 MB, and run slow tool calls in a worker thread so `ping` and
concurrent calls do not block each other.

**How it introduces itself.** `description:` is its promise, one plain line
about what someone gets from it; `screenshots:` are up to six pictures of it
at work in its folder (`{src, src_dark, caption}`); a theme's `palette:`
names its main colours (`{token, name, name_dark}`). Write the guide plain
first: what you can do, how to use it in at most three steps, what leaves
the server; then a `---` rule and `## Technical details`. Settings › Plugins
and its Market page show it in that order. Mark the settings that mean "set
up" with `setup: true` (an address it needs before it can work): the On/Off
switch sits right under the header, and once the plugin is on and set up,
"How it works" starts closed below its controls (otherwise it starts open
below them). `docs/plugins.md` has each field; Loam's demo world for
screenshots is `app/tools/capture-plugin-shots.mjs`.

**A file beside each thread.** The experimental `thread.file` contribution
registers one named Markdown document per thread, with an optional
`when: {setting: <key>, in: [<values>]}` guard. While active, its path appears
in the turn prompt, follows a rename, and is guarded from Files rename, move,
and delete; when `when:` is false (or the plugin is off), the path is omitted
from prompts and `owned_paths()`, so existing files stay untouched on disk as
ordinary vault files that can be deleted or moved freely (and are recreated on
demand if re-enabled). Read and save it with its revision through
`/api/threads/<id>/files/<plugin>`. The interface may change. See
`docs/plugins.md`.

**A standing thread.** The `thread.standing` contribution registers a named
thread that Loam creates and keeps in sync while the plugin is on: it can
auto-include every active agent (`all_agents: true`), pin it (`pinned: initial`
or `always`, with `pin_first: true` to lead the pinned list), guard mutations
(`locked: [rename, archive, unpin, delete, icon]`), and opt into runtime
setting-change notices (`notices: true`). When the plugin is turned off, the
thread's file, members, and history stay in the vault as an ordinary thread.
See `docs/plugins.md`.

**When it needs the owner to know something** (a check failed, a spend
passed a mark, a credential is about to expire), a plugin tells the agent
the owner chose in Settings › Agents. Call `loam tell "what happened" --by
<plugin id> --evidence "<where to look>"` from a command, or
`loam_attention.tell(...)` in Python. Say the fact, not what to do about
it; the same fact is told once. That agent decides whether the owner hears
of it. `docs/plugins.md`, "Telling an agent that something needs
attention".

**Where it goes.** The owner's plugins live in their own plugins folder
(`paths.plugins` in `bin/loam-config show`), a git repository committed
every 15 minutes, which updates never touch. A plugin there with the id of
one Loam ships wins over it. Put a new one there, then turn it on in
Settings › Plugins or with `mcp__engineer__settings` (`set plugin.on true`,
and `do plugin.restart` to restart its server). An agent can turn on and
restart a plugin built on this box from any run — a conversation, a wake,
a cron, or a run resumed by an engineer receipt — on every provider; the
owner sees the change with the agent's name in Activity and can turn it off
in one tap in Settings › Plugins. Turning a plugin off, toggling or
restarting a shipped or Market/link-installed plugin, installing from a
link, and removing a plugin stay conversation-only. A wrong manifest is
listed as broken with its reason, line by line, and breaks nothing else.

**A theme** is the quickest plugin to make. Copy one Loam ships (in
`app/public/themes/` of the checkout, `paths.root`; `plain` is the
simplest, `latte` a full one; a theme from the Market, such as Autumn,
whose repository its Market page links, also carries its own display font)
into the plugins folder under a new id,
change `id` and `name` in its `PLUGIN.md`, rename the id in every
`:root[data-look="…"]` selector of its `theme.css`, and change the token
values, light and dark. Keep to the tokens the original sets: the page drops
any it does not know. A theme may also supply its own offline post-update icon
(shown in the Chats update banner and at the top of **Settings › What’s new**)
via `update_icon` in `PLUGIN.md`: `{still, loop?, arrival?, arrival_ms?, when?}`,
where `still`, `loop`, and `arrival` are relative `.webp`/`.png`/`.avif`/`.jpg`
paths inside the theme folder (`still` is required for `prefers-reduced-motion`;
omitting `update_icon` or a non-matching `when: {option-id: choice-id}` falls
back to Loam’s default 3D sprout). It shows in Settings › Appearance to be chosen; look
at it at a phone width and a desktop width, light and dark, before calling
it done.

**Sharing it** with someone, by link (one plugin per repository, at its root — the repository's address is enough, because Loam finds the newest release) or in the marketplace, is
`loam-publishing-to-the-marketplace`.

If a change needs Loam itself to change, because no plugin can reach it, it
is a feature: report it to Loam's makers, and fix it here only if it cannot
wait (`loam-filing-a-bug-or-feature`).

A page plugin can add one compact update above the agents in Chats with
`thread.list.line`, draw its own Apps picture with `apps.icon`, and open a new
thread with an unsent, pre-filled composer via `loam.commands.run('chat.draft',
{ text })` (or `{ agent, text }` to pre-select an agent; up to 4,000 characters,
leaving agent choice and sending to the owner). A server can declare activity
groups under `touches.facts` and run `LOAM_PLUGIN_FACTS` to read their JSON.
These four interfaces are new and may change in a later release.
The full groups and the privacy declaration are in docs/plugins.md.

Chats shows its rows as soon as they are ready. While a returning line starts,
the host reserves its last measured height in that browser for the current
layout. The space closes if the plugin returns no line. Restore saved display
values during activation and refresh them in the background.

### Your Market downloads

A plugin declaring `public-work` in `touches.facts`, with `api.github.com`
and `raw.githubusercontent.com` in `touches.network`, can read
`public-work.publications`. Each listing in the owner’s chosen GitHub account
has an `id`, `name`, `url` and `downloads`. The total includes updates and
direct GitHub release-file downloads. Zero means none recorded. A missing or
null value means the total is unavailable. The Market refreshes it nightly.

## Thread controls, navigation actions, settings switches, and Markdown editing

These API 0 slots are new and may change.

- Register a `thread.header.action` with `slot: 'control'` to draw a button in the thread header. A side panel gives it `placement: 'menu'` in the thread actions menu. Call `closeMenu()` when choosing that item. Both placements receive the current `thread` and `wide`. A control can open an existing `panel.item` or call `selectView(name)` for a contributed view. A view can supply `dirty(context)` to protect a pending edit when its thread closes. These interfaces are experimental. Omitting the slot keeps an action below the header.
- Register a `thread.list.action` to draw an action button in the Chats list top bar (when not viewing Archived threads). Its `render({wide, archived, state})` returns a button node or `null`.
- Register a `thread.menu.item` to add items to a thread row's menu (right-click, touch long-press, or keyboard `ContextMenu`/`Shift+F10`, `source: 'row'`), the open thread's `⋯` menu (`source: 'header'`), and Thread details › Manage (`source: 'details'`). `render({thread, source, panel, wide, archived, anchor, group, close, openSurface, patch})` returns one or more `{id?, label, icon?, sub?, right?, className?, disabled?, danger?, chevron?, run}` descriptors (or DOM nodes). Inside `run`, call `openSurface({key?, title, heading?, width?, anchor?, initialFocus?, centered?, anchored?, fallbackPlacement?, render})` to open or chain a follow-on sheet on phones and anchored popover on desktop through Loam's native menu surface (`back()` returns to the prior surface, `close()` dismisses). Calling `run` without `openSurface` closes the menu.
- Register a `thread.list.group` to group active (non-archived, unsearched) threads under an expandable inline row drawn with Loam's own `threadRow` inside. `render({threads, wide, archived, query, state})` returns `[{id, title, threadIds, pinned?, pinFirst?, sortAt?, expanded?, pinChildren?, preserveOrder?, face?, titleView?, subtitle?, time?, unread?, className?, ariaDescription?, toggle?, menu?, menuTitle?, renderRow?}]`. Core ignores unknown, archived or already-claimed thread IDs, omits empty groups, leaves unclaimed threads as ordinary rows, flattens during search and in Archived, and restores the full flat list if the plugin fails or is turned off so no thread can be hidden. Set `pinChildren: false` when pinning belongs on the group rather than its members (hides core's Pin item on those threads across row menu, header menu and details). `menu({group, threads, anchor, wide, close, openSurface})` supplies right-click / long-press / keyboard items for the group row and animates pin moves automatically.
- For small per-owner data that syncs across devices without running a plugin server, use `loam.data.state.get(pluginId)` and `loam.data.state.put(pluginId, value, {base_revision?})` (`GET`/`PUT /api/plugins/<id>/data`, stored outside the plugin folder in `_data/<id>/state.json`, max 64 KiB JSON object, optional optimistic concurrency returning `409` with the current `{value, revision}`). Keep per-device UI state (such as expanded/collapsed groups) in `loam.settings`.
- **Thread context for plugin MCP tools (`LOAM_THREAD_ID`, `LOAM_AGENT`, `LOAM_SESSION_ID`).** During any thread turn on **Claude Code, Codex, Antigravity, or OpenCode**, Loam passes `LOAM_THREAD_ID`, `LOAM_AGENT`, and `LOAM_SESSION_ID` to every `contributes['agent.tool']` stdio MCP server (including via Codex `env_vars`). During unattended wakes or crons, `LOAM_THREAD_ID` is absent so tools know not to attach cards to a thread and instead target **Settings › Notifications** + plugin Settings.
- **Pending approval cards & auto-resume (`LOAM_PLUGIN_CARDS_URL`).** To raise an interactive pending card on an agent's behalf that stays synced between a thread, **Settings › Notifications**, and your plugin's Settings screen — without reading `LOAM_BROKER_TOKEN_FILE` — call the token-free, plugin-scoped loopback URL `$LOAM_PLUGIN_CARDS_URL` (`http://127.0.0.1:8933/v1/plugin-cards/<id>`): `POST` with `{html, title?, kicker?, thread_id?, message_id?, persona?, external_id?, dedupe_key?, send?, send_labels?, callback_url?, settings_path?, ttl_seconds?, notify?, resume?}` (deduped by `(plugin, external_id)` or `dedupe_key`), `GET` to list your own cards, `GET`/`PATCH`/`DELETE /<card_id>`, and `POST /<card_id>/resolve` with `{status?, summary?, kind?, post_receipt?, wake?, resume?, resume_prompt?, persona?}`. Cross-plugin access is refused (`403`). Set `resume: {persona?, prompt?, summary?, post_receipt?, wake?, on_statuses?}` (or supply it on `/resolve`) to atomically guard against double-taps (`409`), post a compact `✓ …` receipt (when configured), pass private continuation instructions (`prompt`) to the agent without printing them in thread Markdown, and auto-resume the target persona identically on **Claude Code, Codex, Antigravity, and OpenCode** whether resolved inline in the thread or from Settings. Page modules use `loam.data.cards` (`list`, `get`, `create`, `update`, `resolve`, `remove`), `loam.ui.renderCard(card, opts)`, and `loam.events.on('card.updated', ...)`.
- Register a `rail.action` to add a workspace action button to the desktop navigation rail (below the section tabs, above Activity and Settings). Provide `{id, title, label?, icon, active?, badge?, onclick}` for a native rail button (or `render({wide, host})` for custom DOM). Use `host.openSheet({kind: '<plugin>:<name>'})` with an `app.overlay` (`slot: 'sheet'`) to open an app-level modal over whatever is on screen without leaving the active chat or list.
- In `contributes['settings.entry']`, add `control: switch` alongside `choices: ["on", "off"]` to draw a native toggle switch in Settings › Plugins instead of a dropdown; changing a plugin's settings emits `plugin.settings.changed` (`{id, values}`). In `contributes['agent.prompt']`, `contributes['vault.folder']`, and `contributes['thread.file']`, add `when: {setting: <key>, in: [<values>]}` to gate each contribution on a plugin setting (changing that setting re-renders persona instructions and reconfigures active thread files).
- To add cards to **Settings › Account**, declare `places: [settings.section]` in `PLUGIN.md` and register `loam.places.settings.section.add({ id, group: 'account', slot, title?, order?, when?, render })` in `page/main.js`. Use `slot: 'after-banner'` (the default) for cards between the signed-in banner and **Signing in**, and `slot: 'after-signing-in'` (with `title` for the group heading) for a group after **Signing in**. `render({ slot, back, sheet, account })` returns DOM nodes (or `null`/`[]` to render nothing); `account` provides `{ name, username, email, domain }`. Whenever an enabled plugin renders nodes in either slot, Loam's own-server **This Loam** card and **Hosted Loam** card step aside automatically while the banner, **Signing in**, and **Get in touch** stay. Refresh plugin data on `settings.opened` when `page === 'account' || (opening && page === 'root')`, and stop any polls on `sheet.changing` or `page.leaving`. See `app/docs/plugins/places.md` ("Account cards").
- In `contributes['web.share_target']`, a server plugin can register to receive files or links shared to Loam from Android's Share sheet (`endpoint`, `accept` list of MIME types/`.ext` and/or `accepts_text: true`, optional `field`, `multiple`, `label`, `description`, `redirect` template such as `/?added={book.id}`, and `error_redirect`, all relative to `/x/<id>`). Loam dynamically merges all enabled plugins into `/manifest.webmanifest`'s single `POST /_share` target; `sw.js` relays matching shares via same-origin `POST /x/<id><endpoint>`, or opens the `/_share` chooser when multiple enabled plugins accept the same type. Turning the plugin off removes its share types; with none enabled, `/manifest.webmanifest` stays unchanged.
- **Cross-plugin services (`contributes['plugin.service']`).** A server plugin can advertise a versioned loopback HTTP interface (`{interface, version, mount}`, rejecting browser requests that carry `X-Forwarded-Prefix`). To discover enabled providers from another plugin (server, agent tool, or scheduled run), send a token-free `GET` to `$LOAM_PLUGIN_SERVICES_URL` (`http://127.0.0.1:8933/v1/plugin-services` on the loopback plugin gateway), optionally with `?interface=<name>`. It returns `{"services": [{plugin, interface, version, mount, url}]}` — the same shape as the broker's `/v1/plugin-services` — and calling `url` transparently wakes an asleep on-demand provider. If `$LOAM_PLUGIN_SERVICES_URL` is unset (an older Loam) or returns no matching provider, degrade cleanly with no errors. Never read `LOAM_BROKER_TOKEN_FILE` to query the broker: Market review refuses any plugin that reads the broker's token.
- Register a `files.viewer` with `slot: 'projection'` to edit a Markdown file through a different text view. Match `{root, path, row}` with `when`. Return `{show(raw), write(raw, edited), offsets(raw)}`. The offset map supplies `toSource(offset, assoc)` and `fromSource(offset)` for annotations. The last matching projection is selected when the file opens and stays with that edit. Preserve hidden bytes, line endings and unedited text. Files continues to own the revision check and conflict handling.
