# Loam architecture

A map of the repository for people and coding agents who are new to Loam.
This describes the shape of the system; deeper lessons and edge cases live in
[engineer/memory/MEMORY.md](engineer/memory/MEMORY.md) and
[app/memory/MEMORY.md](app/memory/MEMORY.md).

## How the pieces fit together

Loam runs on a Linux host owned by one person. Four layers sit in series:

```
Browser (ES modules, app/public/)
   │  HTTPS + SSE (/api/...)
   ▼
Edge (Caddy + Authelia, deploy/) ──▶ Web app (Node HTTP relay, app/src/)
   │                                       │  HTTP + SSE (/v1/...)
   │                                       ▼
   │                                 Session broker (bin/session-broker)
   │                                       │  Unix socket
   │                                       ▼
   │                                 Session host (bin/session-host)
   │                                       │  subprocess / protocol
   │                                       ▼
   └──▶ Plugin gateway (/x/<id>/)    Provider CLIs (Claude Code, Codex,
                                     Antigravity, OpenCode) + MCP servers
```

Two separation rules shape the whole codebase:

- **The web app holds no credentials and runs no agents.** `app/` is a
  zero-dependency Node HTTP server serving static ES modules (`app/public/`)
  and relaying authenticated browser requests to the host's session broker.
- **Data stays as plain files.** Threads, notes, agent souls, schedules and
  memories are Markdown or JSON files in the vault and agent workspaces.
  Host runtime state (locks, journals, jobs, caches) lives outside the vault
  and checkout.

## Subsystems

### 1. Configuration, install, updates and host
Entry points: `install.sh`, `bin/loam`, `bin/loam-install`, `bin/loam-config`,
`bin/loam-update`, `bin/loam-status`, `bin/loam-check`, `bin/loam-claim`,
`bin/loam-await-dns`, `bin/loam-host`, `bin/loam-data-disk`, `bin/loam-swap`,
`bin/loam-limits`, `bin/loam-usage`, `bin/gen-units`, `bin/check-drift`,
`bin/provision`, `bin/library`, `bin/move-state`, `bin/pressure`,
`bin/autocommit`, `bin/vault-autocommit`, `bin/ai-labs-autocommit`,
`bin/plugins-autocommit`, `systemd/`, `docs/library/`.

- `lib/loam_config.py` — reads `/etc/loam/loam.toml` (or `LOAM_CONFIG`) and
  resolves all host paths and defaults.
- `lib/loam_install.py`, `lib/loam_claim_start.py`, `lib/loam_starter.py`,
  `lib/loam_starter_update.py`, `lib/loam_skills.py`, `lib/loam_map_migration.py`,
  `lib/loam_vault_cleanup.py` — initial installation, first-owner claim
  boundary, starter agent and vault seeding, shared skills library.
- `lib/loam_update.py`, `lib/loam_signing.py`, `lib/loam_release_notes.py`,
  `lib/loam_pins.py` — signed release verification, updating an install around
  local changes, release-note parsing (`## For your agent` and `## In the app`),
  and provider CLI version pins.
- `lib/loam_host.py`, `lib/loam_data_disk.py`, `lib/loam_swap.py`,
  `lib/loam_storage.py`, `lib/loam_pressure.py`, `lib/loam_limits.py`,
  `lib/loam_check.py`, `lib/loam_units.py`, `lib/loam_autocommit.py`,
  `lib/loam_attention.py`, `lib/loam_usage_recorder.py`, `lib/loam_offline.py`
  — host history, optional data disk, swap, disk/RAM pressure sampling, memory
  admission sizing, quarter-hour health checks, systemd unit rendering,
  autocommit, system attention queue, usage recording and the test offline guard.

### 2. Session broker, session host and threads
Entry points: `bin/session-broker`, `bin/session-host`, `bin/session-services`,
`bin/restart-broker`, `bin/broker-probe`, `bin/thread`, `bin/notify`,
`bin/import-classic-chats`, `bin/backfill-thread-steps`, `bin/backfill_surface.py`,
`broker/`.

The broker is split into two user services so API restarts never kill live
provider processes: `loam-session-broker.service` serves HTTP and owns thread
queues; `loam-session-host.service` owns resident provider processes and
journals over a private Unix socket.

- `lib/loam_broker.py`, `lib/loam_session_host.py`, `lib/loam_session_client.py`,
  `lib/loam_session_socket.py`, `lib/loam_session_records.py`,
  `lib/loam_session_fence.py`, `lib/loam_session_services.py`,
  `lib/loam_session_source.py`, `lib/loam_shutdown.py`, `lib/loam_session.py`,
  `lib/loam_live.py`, `lib/loam_adopt.py` — host/API split, Unix-socket client,
  admission fence, session records, live session view and Claude adoption.
- `lib/loam_threads.py`, `lib/loam_thread_engine.py`, `lib/loam_thread_inputs.py`,
  `lib/loam_thread_steps.py`, `lib/loam_thread_summaries.py`,
  `lib/loam_thread_files.py`, `lib/loam_private_summary.py`,
  `lib/loam_classic_import.py`, `lib/loam_cards.py`, `lib/loam_uploads.py`,
  `lib/loam_transcript.py`, `lib/loam_questions.py`, `lib/loam_account.py`,
  `lib/loam_notifications.py` — Markdown thread records, per-member turn queues,
  persisted inputs, reply step logs, private handoff summaries, interactive
  thread cards, chunked uploads, transcript rendering, provider question/approval
  normalization, account-level error classification and Web Push notifications.

### 3. Providers (Claude Code, Codex, Antigravity, OpenCode)
Entry points: `bin/provider-memory`, `bin/provider-pin`, `bin/clear-agy-files`.

Interactive sessions for every provider are translated into one common event
stream inside `lib/loam_provider_session.py` (`Session` for Claude Code,
`CodexSession`, `AntigravitySession`, `OpenCodeSession`).

- `lib/loam_provider_session.py`, `lib/loam_provider_defaults.py`,
  `lib/loam_provider_memory.py`, `lib/loam_provider_usage.py`,
  `lib/loam_permissions.py`, `lib/loam_usage.py`, `lib/loam_clock.py` —
  interactive session adapters and event journals, provider readiness/routing,
  native memory suppression, usage/quota refresh, permission modes and
  install-local clock envelopes.
- `lib/loam_codex.py`, `lib/loam_codex_wake.py`, `lib/loam_codex_job.py` —
  Codex app-server protocol, wake/cron runner and engineer job runner.
- `lib/loam_antigravity.py`, `lib/loam_antigravity_wake.py`,
  `lib/loam_agy_job.py`, `lib/loam_agy_files.py` — Antigravity CLI turn runner,
  wake/cron runner, engineer job runner and conversation retention.
- `lib/loam_opencode.py`, `lib/loam_opencode_wake.py`, `lib/loam_opencode_job.py`
  — OpenCode server integration, wake/cron runner and engineer/reviewer runner.

### 4. Agents, profiles, memory, settings and vault files
Entry points: `bin/settings`, `bin/loam-tell`, `bin/sweep-commons`,
`bin/sweep-inbox`, `bin/sweep-pycache`, `bin/sweep-tmp`, `bin/mcp-python`,
`mcp/`, `hooks/`.

- `lib/loam_agents.py`, `lib/loam_profile.py`, `lib/loam_rename.py`,
  `lib/loam_identity.py`, `lib/loam_loading.py`, `lib/loam_memory.py` —
  agent creation/archiving, profiles, renaming across workspaces/units/records,
  identity preflight, shared instruction loading and auto-loaded file limits.
- `lib/loam_files.py`, `lib/loam_file_revision.py`, `lib/loam_recent.py`,
  `lib/loam_settings.py`, `lib/loam_appearance.py`, `lib/loam_composer.py`,
  `lib/loam_keys.py`, `lib/loam_lock.py`, `lib/loam_inbox.py` —
  vault/workspace file API, optimistic text revisions, recent writes, host
  settings registry, appearance/theme state, composer preference, shared API
  keys, workspace locks and failure log.
- MCP servers (`mcp/`): `mcp/read_epub_server.py` (vault and EPUB tools),
  `mcp/engineer_server.py` (engineer briefing, settings, threads, sites,
  notifications, Market), `mcp/composition_server.py` (PDF and media tools),
  `mcp/history_server.py` (transcript search), `mcp/files_server.py` (scoped
  file tools for the nightly reviewer).
- Hooks (`hooks/`): `hooks/boundary_guard.py` (write wall for engineer and
  reviewer lanes), `hooks/loading_size.py` and `hooks/antigravity_loading_size.py`
  (post-write warnings on auto-loaded files and filenames),
  `hooks/transcript_capture.py` (Claude Code session transcript writer),
  `hooks/workspace_permission.py` (unattended Claude Code workspace-internal
  PermissionRequest auto-allow hook), `hooks/antigravity_images.py`
  (Antigravity image hook).

### 5. Schedules, wakes, activity and the nightly reviewer
Entry points: `bin/wake`, `bin/wake-failed`, `bin/schedule`, `bin/review`,
`bin/lane-check`, `bin/memsample`, `bin/usage-by-lane`, `bin/cache-report`,
`bin/logs`.

- `lib/loam_schedule.py`, `lib/loam_cron.py`, `lib/loam_due.py`,
  `lib/loam_activity.py`, `lib/loam_activity_facts.py`,
  `lib/loam_lane_notice.py`, `lib/loam_stuck.py` — schedule validation and
  systemd timer reconciliation, `crons/<name>.md` parsing, due-time checks,
  Activity feed rows, read-only plugin projections, failed-run notices and
  quiet-command watching.

### 6. The engineer, isolated worktrees and GitHub
Entry points: `bin/engineer-job`, `bin/engineer-bash`, `bin/engineer-zsh`,
`bin/engineer-path/`, `bin/git-credential-loam`, `bin/github-app`,
`bin/scrub-check`, `bin/sign-release`, `engineer/`, `engineer-template/`.

Each engineer job runs in an isolated git clone inside a mount-namespace wall
with its own scratch directory, writes a receipt, and lands committed work via
merge + tests + push gate (or via pull request for adopted upstream repos).

- `lib/loam_engineer.py`, `lib/loam_worktree.py`, `lib/loam_waiters.py`,
  `lib/loam_results.py`, `lib/loam_testcmd.py` — project registry and provider
  choices, isolated clones/walls/landing/push gate, job waiters, threadless
  result delivery and test-command preflight.
- `lib/loam_commit_identity.py`, `lib/loam_git_identity.py`, `lib/loam_github.py`,
  `lib/loam_github_app.py`, `lib/loam_github_release.py`, `lib/loam_ci.py`,
  `lib/loam_pr_target.py`, `lib/loam_public_work.py` — commit attribution,
  GitHub repos/deploy keys, GitHub App auth, Loam GitHub Release publishing,
  PR CI checks, updating an existing PR and public-work checks.

### 7. Plugins and the Market
Entry points: `bin/loam-plugin`, `bin/loam-market`, `bin/plugin-gateway`,
`bin/plugin-servers`, `bin/plugin-run`, `bin/plugin-facts`,
`bin/check-plugin-updates`, `bin/preinstall-plugins`, `plugins/`,
`docs/plugins.md`, `docs/marketplace/`.

Plugins live in two layers: **Shipped** (`plugins/` in this repo) and **Yours**
(the install's plugins folder, untouched by Loam updates). Server plugins run
as separate supervised user units beside Loam, reached through the plugin
gateway at `/x/<id>/`. Shared and Market plugins follow a strict **one plugin
per repository** rule (one-to-one), with `PLUGIN.md` and `README.md` at the
repository root and plain `v<version>` tags; multi-plugin repositories are not
supported and are refused on install and share.

- `lib/loam_plugins.py`, `lib/loam_contributions.py`, `lib/loam_plugin_servers.py`,
  `lib/loam_plugin_env.py`, `lib/loam_plugin_updates.py`,
  `lib/loam_plugin_review.py`, `lib/loam_mcp.py` — manifest parsing and enabled
  list, host-side `contributes` registry, plugin unit supervision and runtime
  environment repair, update discovery/review and stdlib stdio MCP helper.
- `lib/loam_marketplace.py`, `lib/loam_marketplace_pin.py`,
  `lib/loam_market_asset.py`, `lib/loam_preinstall.py`, `lib/loam_built_in.py`,
  `lib/loam_to_market.py`, `lib/loam_listed_themes.py` — Market catalog and
  install-by-link, Market reviewer Loam pin, reviewed asset transport, starter
  plugin preinstall and migrations between built-in and Market plugins.
- Built-in plugins (`plugins/`): `plugins/comments`, `plugins/git-backup`,
  `plugins/images`, `plugins/quick-actions`, `plugins/reviewer`,
  `plugins/sharing` (plus `plugins/_listed` for Market-migrated pointers).

### 8. Web app, edge and hosting
Entry points: `app/` (`app/src/server.js`, `app/public/`), `deploy/`,
`bin/deploy`, `bin/gen-deploy`, `bin/site`, `bin/browser-proxy`.

`app/` uses Node's standard library on the server (`app/src/`) and framework-free
ES modules in the browser (`app/public/`), with `app/public/ui.js` (`h()` +
`morph()`) for DOM diffing and `app/public/markdown.js` for DOM-only Markdown
rendering (never `innerHTML` for agent replies).

- `lib/loam_apps.py`, `lib/loam_deploy.py`, `lib/loam_autodeploy.py`,
  `lib/loam_browser_proxy.py` — Apps list, Caddy/Authelia/unit deployment
  rendering, post-land app deployment and lazy-wake proxy for the agents'
  browser.

### 9. Feedback and reports
Entry points: `bin/loam-report`, `bin/loam-accept-pr`, `bin/report-relay`.

- `lib/loam_feedback.py`, `lib/loam_pr_contribution.py`, `lib/loam_pr_terms.py`,
  `lib/loam_pr_accept.py`, `lib/loam_report_delivery.py`,
  `lib/loam_report_diagnostics.py`, `lib/loam_report_relay.py` — privacy
  scrubbing, clean-branch upstream pull request preparation/sign-off/
  contributor-agreement trailers/fork-push/dissolution, shared DCO + CLA
  pull-request verification, maintainer accepted-contribution carry-over and
  narrow push-gate carve-out, bounded diagnostics, saved previews, one-tap
  report and pull-request cards, nightly follow-up and relay delivery.

## How one message travels

Tracing a message sent from a thread in the browser:

1. **Composer (`app/public/compose.js`, `app/public/threads.js`)** — submitting
   the composer sends `POST /api/threads/<id>/messages` (and uploads any
   attachments through `app/public/uploads.js` -> `/api/uploads`).
2. **Web app relay (`app/src/server.js`, `app/src/broker.js`)** — attaches the
   broker bearer token and forwards `POST /v1/threads/<id>/messages` to the
   session broker on the host.
3. **Broker HTTP & thread record (`bin/session-broker`, `lib/loam_threads.py`,
   `lib/loam_thread_inputs.py`)** — appends the owner's message to the thread's
   Markdown record, persists per-member queued inputs, emits the new message on
   the thread's SSE stream, and enqueues each addressed member on the thread
   engine.
4. **Thread engine (`lib/loam_thread_engine.py`)** — runs one queue per
   `(thread, agent)`, checks admission/seat locks (`lib/loam_session_fence.py`,
   `lib/loam_lock.py`), and talks to the session host over the private Unix
   socket (`lib/loam_session_client.py`, `lib/loam_session_socket.py`).
5. **Session host & provider adapter (`bin/session-host`,
   `lib/loam_session_host.py`, `lib/loam_provider_session.py`)** — starts or
   reuses the resident provider session (`Session`, `CodexSession`,
   `AntigravitySession` or `OpenCodeSession`) in the agent's workspace, sends
   the turn, and translates provider-specific output, tool steps, approval
   prompts (`lib/loam_questions.py`) and account errors (`lib/loam_account.py`)
   into a numbered event journal.
6. **Back to the page** — `lib/loam_thread_engine.py` reads journal events,
   records reply steps (`lib/loam_thread_steps.py`), appends the finished reply
   to the Markdown thread record (`lib/loam_threads.py`), and broadcasts SSE
   events on `/v1/threads/<id>/events` and `/v1/threads/events`. `app/src/server.js`
   relays those SSE bytes unchanged to `/api/threads/<id>/events`, where
   `app/public/threads.js` reduces them into state and `app/public/ui.js`
   morphs the DOM (rendering Markdown through `app/public/markdown.js` and
   plugin places through `app/public/plugin-registry.js`).

## Where to make common changes

| If you want to change... | Start here |
|---|---|
| **A screen or UI behavior** | `app/public/` (`threads.js`, `compose.js`, `files.js`, `activity.js`, `apps.js`, `settings.js`, `ui.js`, `markdown.js`, `tokens.css`); preview locally with `npm start` in `app/` and open `http://localhost:8080/?threads=fixture`. |
| **A broker route** | `bin/session-broker` (handler under `/v1/...`), its supporting `lib/loam_*.py` module, `app/src/server.js` (matching `/api/...` relay), and `broker/README.md`. |
| **A provider integration** | `lib/loam_provider_session.py` (interactive session translation), `lib/loam_provider_defaults.py`, `lib/loam_provider_usage.py`, and the provider's own `lib/loam_<provider>*.py` modules (session, wake, job) plus `bin/provision`. |
| **A plugin seam (page place)** | Register the place name in `app/public/plugin-registry.js` (`PLACE_NAMES`), `app/public/loam.d.ts` (`PlaceName` and types) and `lib/loam_plugins.py` (`PLACES`); query and render it in the owning `app/public/*.js` view (for thread-list places, `app/public/threads.js`); document it in `app/docs/plugins/places.md`; test it in `app/test/`. |
| **A plugin seam (host contribution)** | Add the `contributes` place in `lib/loam_contributions.py` (`PLACES`) and `lib/loam_plugins.py` (`PLACES`), wire it into the consumer (`bin/provision`, `bin/session-broker`, `bin/engineer-job`, etc.), and document it in `docs/plugins.md`. |
| **A setting** | `lib/loam_settings.py` (registry, validation and agent CLI `bin/settings`), its broker route in `bin/session-broker`, relay in `app/src/server.js`, and UI in `app/public/settings.js` (or `app/public/appearance.js`). |
| **A schedule or timer** | `lib/loam_schedule.py`, `lib/loam_cron.py`, `bin/schedule`, `bin/wake`, and `tests/test_schedule.py`. |
| **A library skill (how agents use Loam)** | `docs/library/skills/<skill>/SKILL.md` (installed into every install's `System/Loam/` by `bin/library install` and by updates). |
| **A first-party plugin** | `plugins/<id>/` (`PLUGIN.md`, `page/`, optional `server/` or `theme.css`), built on the same public plugin surface any third-party plugin uses. |

## Contracts not to break without saying so

Call out any change to these contracts in your pull request, together with what
happens to existing installs on the previous version:

- **Plugin manifests, `contributes` places and `app/public/loam.d.ts`.**
  `lib/loam_plugins.py` (`PLACES`), `lib/loam_contributions.py` (`PLACES`),
  `app/public/plugin-registry.js` (`PLACE_NAMES`), `app/public/loam.d.ts`,
  `app/docs/plugins/places.md` and `docs/plugins.md` define the public surface
  used by first-party and Market plugins. Keep changes additive or provide a
  clean fallback.
- **Broker `/v1` routes.** `bin/session-broker` serves `/v1/threads`,
  `/v1/sessions`, `/v1/agents`, `/v1/providers`, `/v1/files`, `/v1/uploads`,
  `/v1/attachments`, `/v1/schedules`, `/v1/settings`, `/v1/keys`, `/v1/plugins`,
  `/v1/plugin-services`, `/v1/plugin-updates`, `/v1/marketplace`, `/v1/apps`,
  `/v1/engineers`, `/v1/system`, `/v1/owner`, `/v1/notifications`, `/v1/cards`,
  `/v1/integrations/github`, `/v1/limits`, `/v1/limit-events`, `/v1/usage`,
  `/v1/agent-availability` and `/v1/update`. The web app (`app/src/server.js`),
  MCP servers and plugins depend on their request and response shapes.
- **Files Loam writes into the vault and workspaces.** Thread Markdown records
  and frontmatter (`lib/loam_threads.py`), `agent.json`, `soul.md`, `map.md`,
  `crons/<name>.md`, `_shared/reach.md`, `_data/<plugin>/state.json` and
  `System/Loam/` are user-owned, open-format files (`docs/config.md`). Existing
  installs carry files written by older releases; readers must stay compatible
  or migrate cleanly.
- **The update path and an install's own `main`.** Every install keeps its own
  local `main` branch and updates by merging a signed release tag around local
  changes (`lib/loam_update.py`, `lib/loam_signing.py`, `docs/update.md`).
  Avoid gratuitous file moves or tree-wide renames that create merge conflicts
  on installs with local customizations, and keep rendered engineer/reviewer
  harnesses untracked and excluded from clean-tree checks.
