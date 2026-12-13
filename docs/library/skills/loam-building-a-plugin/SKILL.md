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

**Customising someone else’s plugin starts with a copy.** Find its folder in Settings › Plugins: copy a shipped plugin to `<owner plugins>/<id>/`, or a Market/link install to `<owner plugins>/_copies/<id>/` (same folder name and id to take over; a new folder under `<owner plugins>/` with a new id to run side by side). Run `loam plugin track COPY_ID ORIGINAL_ID` immediately (or `--link URL` for an older copy whose original moved) and keep `forked_from: original-id@version` when sharing.

**When a newer version is available**, Loam notifies the owner’s attention agent. Run `loam plugin prepare COPY_ID` to get snapshots and an editable draft `folder` (use `git diff --no-index` for detail). Separate changes are already merged; resolve overlapping markers and binary/delete choices while preserving the copy’s id, theme selectors, and settings. Try the draft, run `loam plugin preview COPY_ID` to validate and inspect any added access, and bring the user-visible changes and choices to the owner in one chat. On yes, finish the draft, preview again, run `loam plugin apply COPY_ID CONFIRM` (which saves a recovery folder), and verify in Settings. On no, run `loam plugin skip COPY_ID VERSION`. Either choice keeps tracking future releases.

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

`kind: theme` needs `theme.css`; an `app` is a server plugin that also has a row in Apps (read `loam-designing-an-app` before designing or building one). A server plugin sleeps until the first request arrives on `/x/<id>/`, `/s/<token>`, or loopback `$LOAM_PLUGIN_URL`, and sleeps again after ten quiet minutes with no active request, stream, or WebSocket. Bind `PORT` / `LOAM_PLUGIN_PORT` and persist durable state to `$LOAM_PLUGIN_DATA` or `$LOAM_PLUGIN_PRIVATE`. Use `contributes.schedule.kind` for periodic work; declare `server: { always_on: true }` only for genuinely continuous processes (`contributes.box.listener` stays on by default). Servers default to `MemoryMax=512M` (no swap); declare `server: { memory_max: 2G }` (`64M`–`8G`, passed as `$LOAM_PLUGIN_MEMORY_MAX`) only when needed. For a Python `.venv` (`server: { run: .venv/bin/python server/main.py }`), keep `pyproject.toml` + `uv.lock` (or `requirements.txt`) in the plugin and keep `.venv/` out of git: Loam rebuilds missing or Python-mismatched `.venv`s on reconcile/wake/schedule, carries healthy `.venv`s across unchanged updates, and reports broken ones in `loam status`. Declare paid API providers in `keys:` (`- provider: openai`, with `why`) so Loam reads them from Settings › Connections › API keys into `$LOAM_PLUGIN_KEYS`. Full manifest reference: `docs/plugins.md`; examples: `docs/examples/plugins/echo/` and `plugins/images/`.

## An app's page

An `app` serves its own HTML, CSS, and JS at `/x/<id>/` on Loam's own origin behind Loam's login (`/x/<id>` redirects to `/x/<id>/`; the server receives paths with `/x/<id>` stripped and `X-Forwarded-Prefix: /x/<id>`).

Include Loam's stable theme and host bridge in `<head>`:

```html
<link rel="stylesheet" href="/loam-app.css" />
<script src="/loam-app.js"></script>
```

- **`/loam-app.css`** loads Loam's core fonts, core tokens, every installed theme, matched `color-scheme`, `--reading-ground` (`--paper-pane` in a desktop pane; `--paper-page` on phone or standalone), `--loam-safe-top/right/bottom/left`, and a zero-specificity `:where(body)` baseline (`background`, `color`, `font-family`). No components or layout rules.
- **`/loam-app.js`** sets `data-look`, `data-theme="light"|"dark"`, `data-option-*`, `data-loam-framed`, `data-loam-frame="pane"|"phone"|"standalone"`, and the active theme's display fonts before first paint; syncs live theme, mode, option, Market "Try it", and Sun changes while open (framed or standalone); updates `<meta name="theme-color">`; and defines `window.loam`.
- **Stable tokens (`var(...)`, always defined light and dark — no fallback colours needed):** surfaces `--reading-ground`, `--paper-page`, `--paper-pane`, `--paper-raised`, `--paper-card`, `--paper-hover`, `--paper-hover-alpha`, `--paper-pressed`, `--paper-highlight`, `--paper-page-glass`, `--paper-pane-glass`; paper inks & rules `--paper-ink`, `--paper-ink-2`, `--paper-ink-3`, `--paper-rule`, `--paper-rule-strong`; latte controls (pair only with latte inks) `--latte-foam`, `--latte-track`, `--latte-hover`, `--latte-coffee`, `--latte-coffee-2`, `--latte-espresso`, `--latte-espresso-ink`, `--latte-espresso-hover`, `--latte-espresso-pressed`; accent/status/code `--signal-crema`, `--success`, `--warning`, `--danger`, `--destructive-button`, `--destructive-button-ink`, `--surface-code`, `--text-code`, `--text-code-muted`; hues (each also has `-tint`) `--persona-slate`, `olive`, `rust`, `plum`, `teal`, `rose`, `gold`, `blue`, `taupe`, `sage`, `mauve`; type & geometry `--font-body`, `--font-display`, `--font-mono`, `--type-caption`..`--type-title`, `--space-xs`..`--space-3xl`, `--radius-sm`, `--radius-md`, `--radius-lg`, `--radius-xl`, `--radius-pill`, `--motion-fast`, `--motion-normal`, `--ease-standard`, `--shadow-float`, `--shadow-popover`, `--scrim`, `--shadow-ink`.
- **Host verbs (`window.loam`):**
  - `loam.open(target, event?)` — opens a Loam destination in-shell when framed (side panel on wide desktop, main panel with Back on phone/narrow; pass `where: 'main' | 'side' | 'tab'` or the click `event` to override) and navigates directly when standalone. Targets: `{ file, root?, heading? }` (`root` defaults to `'vault'`, also `'spaces'` or `'@<plugin>'`; files or folders), `{ thread, message? }`, `{ app, path? }`, `{ settings, provider? }`.
  - `loam.href(target)` — returns the canonical same-origin URL for any `loam.open` target (safe for `<a href>` right-click/middle-click; clicks on Loam links inside Apps are intercepted and routed through `loam.open` automatically).
  - `loam.draft({ agent?, text })` — opens an unsent chat draft (up to 4,000 chars, optional agent id), both framed and standalone.
  - `loam.framed`, `loam.theme` (`{ look, mode, options, framed, frame }`), and `loam.onTheme(fn)` (returns unsubscribe).
- **Frame, zoom, and safe areas:** inside Apps the page loads in a same-origin `<iframe class="apps-embed">` at `/apps?url=%2Fx%2F<id>%2F` under Loam's 64 px Back/title/`⋯` toolbar (full-screen on phone; main or side pane on desktop) with `sandbox="allow-scripts allow-same-origin allow-forms allow-popups allow-popups-to-escape-sandbox allow-downloads"`. Direct visits at `/x/<id>/` have no toolbar (`loam.framed === false`). Set `frame-ancestors 'self'` in any CSP (`'self'` covers `/loam-app.css`, `/loam-app.js`, and theme fonts). Loam's parent `body { zoom: var(--ui-scale) }` already scales the iframe — do not apply `--ui-scale` again. Use `--loam-safe-top/right/bottom/left` with `viewport-fit=cover`: `--loam-safe-top` is `0px` inside Apps and `env(safe-area-inset-top)` standalone, while bottom/left/right carry the host's insets into the iframe.
- **Testing:** inspect the app inside the real Apps screen (`/apps?url=%2Fx%2F<id>%2F`) and directly (`/x/<id>/`) at phone (`390×844`) and desktop (`1440×900`) widths, light and dark, and switch themes in Settings › Appearance while open.

**Keep `agent.tool` servers light.** Each open chat spawns its own copy of every enabled `agent.tool` stdio MCP server. Use plain `python3` with stdlib JSON-RPC 2.0 (~5–10 MB PSS at rest, as in `plugins/images/tools/images_mcp.py` or `plugins/sharing/tools/sharing_mcp.py`); never import the `mcp`/`pydantic` SDK (~45 MB per chat). Defer heavy imports inside handlers and run slow calls in a worker thread.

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

**Telling an agent:** call `loam tell "fact" --by <id> --evidence "<where>"` or `loam_attention.tell(...)` in Python to notify the attention agent chosen in Settings › Agents (state the fact once; the agent decides whether to alert the owner; see `docs/plugins.md`).

**Where it goes.** Personal plugins live in `paths.plugins` (`bin/loam-config show`), a git repo auto-committed every 15 minutes and untouched by updates; a same-id plugin there overrides a shipped one. Enable or restart it in Settings › Plugins or via `mcp__engineer__settings` (`set plugin.on true`, `do plugin.restart`). An agent can turn on and restart a locally built plugin from any run (conversation, wake, cron, or engineer-receipt resume) on every provider; Activity records the agent's name and the owner can turn it off in one tap in Settings › Plugins. Turning a plugin off, toggling or restarting a shipped or Market/link-installed plugin, installing from a link, and removing a plugin stay conversation-only. A broken manifest lists its errors line by line without affecting anything else.

**A theme** is the fastest plugin to build: copy a shipped one from `app/public/themes/` (`plain` or `latte`, or a Market theme with custom fonts) into `paths.plugins/<id>/`, update `id`/`name` in `PLUGIN.md`, rename `:root[data-look="…"]` in `theme.css`, and edit only known token values (unknown tokens are dropped). Optional `update_icon` in `PLUGIN.md` (`{still, loop?, arrival?, arrival_ms?, when?}`, relative `.webp`/`.png`/`.avif`/`.jpg` paths; `still` required for reduced motion; unmatched `when: {option-id: choice-id}` falls back to Loam's sprout) customises the post-update icon. Check phone and desktop, light and dark, in Settings › Appearance.

**Sharing** by link (one plugin per repo, at root) or in the Market: `loam-publishing-to-the-marketplace`. If no plugin can reach what's needed, see `loam-filing-a-bug-or-feature`.

**Newer page/server hooks** (`docs/plugins.md`): `thread.list.line` (compact banner above Chats agents; host reserves last measured height across loads, so restore cached display state on activation and refresh in background), `apps.icon` (custom Apps icon), `loam.commands.run('chat.draft', { agent?, text })` (unsent draft up to 4,000 chars), and `touches.facts` + `LOAM_PLUGIN_FACTS` (activity groups, including `public-work.publications` with `api.github.com` + `raw.githubusercontent.com` in `touches.network` for nightly Market download totals `{id, name, url, downloads}`).

## Thread controls, navigation actions, settings switches, and Markdown editing

These API 0 slots are new and may change.

- `thread.header.action` with `slot: 'control'` draws a thread header button (`placement: 'menu'` in a side panel; call `closeMenu()`; receives `{thread, wide}`; can open a `panel.item` or `selectView(name)` with optional `dirty(context)`). Omitting `slot` keeps it below the header.
- `thread.list.action` draws a Chats list top-bar button (hidden in Archived): `render({wide, archived, state})` returns a button node or `null`.
- `thread.menu.item` adds items to thread row menus (`source: 'row'`), open thread `⋯` (`'header'`), and Thread details › Manage (`'details'`). `render({thread, source, panel, wide, archived, anchor, group, close, openSurface, patch})` returns `{id?, label, icon?, sub?, right?, className?, disabled?, danger?, chevron?, run}` descriptors (or nodes); `openSurface({key?, title, heading?, width?, anchor?, initialFocus?, centered?, anchored?, fallbackPlacement?, render})` opens/chains a native sheet/popover (`back()`, `close()`).
- `thread.list.group` groups active (non-archived, unsearched) threads under an expandable inline row: `render({threads, wide, archived, query, state})` returns `[{id, title, threadIds, pinned?, pinFirst?, sortAt?, expanded?, pinChildren?, preserveOrder?, face?, titleView?, subtitle?, time?, unread?, className?, ariaDescription?, toggle?, menu?, menuTitle?, renderRow?}]`. Core ignores unknown/archived/claimed IDs, omits empty groups, flattens on search/Archived, and restores flat rows on failure/disable. `pinChildren: false` moves pinning to the group; `menu({group, threads, anchor, wide, close, openSurface})` supplies group menu items.
- **Synced small state (no server):** `loam.data.state.get(pluginId)` / `put(pluginId, value, {base_revision?})` (`GET`/`PUT /api/plugins/<id>/data`, `_data/<id>/state.json`, max 64 KiB JSON object, `409` returns `{value, revision}`). Keep per-device UI state in `loam.settings`.
- **MCP thread context:** during thread turns on Claude Code, Codex, Antigravity, and OpenCode, `contributes['agent.tool']` stdio servers receive `LOAM_THREAD_ID`, `LOAM_AGENT`, and `LOAM_SESSION_ID` (absent on unattended wakes/crons).
- **Pending approval cards & auto-resume (`$LOAM_PLUGIN_CARDS_URL`):** token-free, plugin-scoped loopback URL (`http://127.0.0.1:8933/v1/plugin-cards/<id>`, `403` cross-plugin): `POST` `{html, title?, kicker?, thread_id?, message_id?, persona?, external_id?, dedupe_key?, send?, send_labels?, callback_url?, settings_path?, ttl_seconds?, notify?, resume?}` (deduped by `(plugin, external_id)` or `dedupe_key`), `GET` list, `GET`/`PATCH`/`DELETE /<card_id>`, `POST /<card_id>/resolve` `{status?, summary?, kind?, post_receipt?, wake?, resume?, resume_prompt?, persona?}`. `resume: {persona?, prompt?, summary?, post_receipt?, wake?, on_statuses?}` guards double-taps (`409`), posts optional `✓` receipt, passes private `prompt`, and auto-resumes across all four providers. Page modules use `loam.data.cards` (`list`, `get`, `create`, `update`, `resolve`, `remove`), `loam.ui.renderCard(card, opts)`, and `loam.events.on('card.updated', ...)`.
- `rail.action` adds a desktop rail button (below section tabs, above Activity/Settings) via `{id, title, label?, icon, active?, badge?, onclick}` or `render({wide, host})`; pair with `host.openSheet({kind: '<plugin>:<name>'})` + `app.overlay` (`slot: 'sheet'`).
- In `contributes['settings.entry']`, `control: switch` with `choices: ["on", "off"]` draws a toggle switch and emits `plugin.settings.changed` (`{id, values}`). Gate `agent.prompt`, `vault.folder`, and `thread.file` with `when: {setting: <key>, in: [<values>]}`.
- **Settings › Account cards:** declare `places: [settings.section]` and register `loam.places.settings.section.add({ id, group: 'account', slot: 'after-banner'|'after-signing-in', title?, order?, when?, render })`. `render({ slot, back, sheet, account })` (`account: {name, username, email, domain}`) steps aside Loam's default This/Hosted Loam cards while keeping banner, Signing in, and Get in touch. Refresh on `settings.opened` (`page === 'account' || (opening && page === 'root')`); stop polls on `sheet.changing`/`page.leaving` (`app/docs/plugins/places.md`).
- `contributes['web.share_target']` registers Android Share sheet receivers (`endpoint`, `accept`, `accepts_text?`, `field?`, `multiple?`, `label?`, `description?`, `redirect?`, `error_redirect?`, all relative to `/x/<id>`). Merged dynamically into `/manifest.webmanifest`'s `POST /_share`; `sw.js` relays to `/x/<id><endpoint>` or opens `/_share` chooser when multiple plugins match.
- **Cross-plugin services (`contributes['plugin.service']`):** advertise `{interface, version, mount}` (reject requests carrying `X-Forwarded-Prefix`). Discover via token-free `GET $LOAM_PLUGIN_SERVICES_URL[?interface=<name>]` (`http://127.0.0.1:8933/v1/plugin-services`) → `{"services": [{plugin, interface, version, mount, url}]}`; calling `url` wakes asleep providers. Degrade cleanly if unset/absent; never read `LOAM_BROKER_TOKEN_FILE`.
- `files.viewer` with `slot: 'projection'` edits Markdown through a custom view: match `{root, path, row}` with `when`, return `{show(raw), write(raw, edited), offsets(raw)}` (`toSource(offset, assoc)`, `fromSource(offset)`). Last matching projection wins; preserve hidden bytes, line endings, and unedited text while Files owns revisions/conflicts.
