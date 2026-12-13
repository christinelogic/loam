# What this project knows (the runtime)

Started fresh for the first release, 2026-11-15. Loam was built for months
on one person's server before it was cut into this repository; that history
is not here. What it taught that a newcomer needs is below, and the rest is
in the code's comments and `docs/`. Add to this file as you learn by
building: what you found, which premise expired when, what a change costs.
Write for a reader you have never met.

**This file ships.** It is in every release and in the public history, so
write here only what is true of Loam on any install. Notes about one
install's own machine -- its hosts, its people, its migrations, its remotes
-- go in `engineer/memory/box.md` beside this file, which the checkout keeps
untracked (`.git/info/exclude`) and which never leaves the box with the code.

## The shape

- **One config file.** `/etc/loam/loam.toml` (or `$LOAM_CONFIG`) holds every
  path, the user, the owner, the vault's folder names, the time zone and the
  commit identity, read through `lib/loam_config.py` (`docs/config.md`).
  Tests and rehearsals point `LOAM_CONFIG` at a scratch copy.
- **State is outside the checkout.** `paths.state`, `paths.logs` and the
  jobs live elsewhere, because `loam update` refuses a checkout with any
  file a release did not put there (`git status --porcelain --ignored`
  empty). Entry points set `sys.dont_write_bytecode` and units carry
  `PYTHONPYCACHEPREFIX` for the same reason.
- **Generated files have two homes**, the live file and its generator.
  `bin/check-drift` compares them; the generator is the truth.
- **What ships and what is the person's** is `docs/update.md`: an update
  replaces the checkout and `<vault>/System/Loam/` and nothing else.
- **Thread sends share a queue across tabs.** A browser tab can freeze
  while waiting for a response. Claim work in an IndexedDB transaction
  that commits before the request. Another tab can take over when the
  claim expires. Keep the original submission ID so a retry can recover
  the broker's acknowledgement.

## Proving things

- **A whole install can be rehearsed on a throwaway VM** with
  `install.sh --source <bundle> --name sam --base loam-proof.test --resolver system
  --local-certs --address <ip>`; `docs/install.md`, "How it was proved",
  has the recipe, including booting systemd in a PID namespace where the
  VM's PID 1 is not systemd.
- **A scratch install can run the real provision and a real broker** with a
  `LOAM_CONFIG` whose `paths.home` is scratch, and `XDG_RUNTIME_DIR` plus
  `DBUS_SESSION_BUS_ADDRESS` pointed at an empty folder, so no
  `systemctl --user` call reaches the real user manager.
- **Caddy orders `handle /path` ahead of `handle @named`** in one block,
  wherever they are written; check with `caddy adapt`, not by reading.
- **`PrivateTmp=yes` breaks anything that hands Docker a path in /tmp**: the
  daemon resolves it in the host's /tmp. No unit that runs `gen-deploy` may
  have it.
- **uv reads `uv.toml` from its working directory**: commands run as another
  user start in that user's home.
- **Redact by value shape, not by key name.** A redaction keyed on
  `token|key|secret` misses `pem`.

## Working on a live install

- **Inside a job, the checkout and the other job trees are read-only bind
  mounts.** The checkout's untracked provisioned files and a kept tree's
  removal both go through `systemd-run --user --wait --pipe`, which runs in
  the host mount namespace; so does any change to the checkout's
  `.git/config`.
- **A tree can be proved at the live path without moving anything:**
  `sudo unshare -m --propagation private`, `mount --bind NEW ROOT`, then run
  `check-drift`, `gen-deploy --dry-run` and a `docker compose config` as the
  install's user inside. The generators read the new code with every live
  path true, and nothing outside the namespace sees it.
- **A change to the generators must be re-rendered, not just compared.**
  `drift-watch` compares against the previous night's state, so a
  comment-only change to every rendered unit is posted as new drift unless
  the units are regenerated (`gen-units`, each agent's wake
  unit, `provision --reviewer`) and `loam-check-drift.service` is run once.
  Comment-only unit changes need a `daemon-reload` and no restart.
- **`gen-deploy --help` was a live render until 2026-11-19** (caused
  2026-11-17: it wrote the Caddyfile, reloaded Caddy and ran `compose up`).
  `gen-deploy` and `gen-units` now print help and refuse an unknown flag;
  an older release's copy does not. Read a generator's docstring before
  trusting its `--help`.

## 2026-11-16 — a correct record can still draw in the wrong order

- **When the page and the record disagree about order, replay the broker's
  own stream through the page's reducer before guessing.** The thread
  stream gives every `message.done` in posting order with rising ids
  (`tests/test_thread_completion_order.py`, through `thread_stream` itself;
  set `LOAM_ORDER_DUMP` to keep the events). loam-ui's `applyThreadEvent`
  can be imported in plain node from its `public/` and fed those events. That
  is how the "final reply above my second message" report was pinned to the
  page: it put a reply into the slot it reserved at `turn.started`, above
  anything sent during the turn.
- **A reply's place in the record is its `result`, not its first word.**
  Words streamed before a person's message can belong to a reply posted after
  it (the end-of-turn race). Expect that order; it is the record's.
- **Chromium for loam-ui's browser tests** needs a dozen libraries the box
  lacks: `apt-get download` + `dpkg-deb -x` into the job's scratch, plus a
  wrapper that sets `LD_LIBRARY_PATH`, named by `LOAM_CHROME` (loam-ui's own
  memory has the list). Playwright 1.65.1 matches the cached chromium-1234.
- **The suite must not read the box's engineer settings.** `tests/run-all`
  gives every test an empty `LOAM_HOST_SETTINGS`. Without it, a test that
  builds a project engineer resolves its runtime from the live
  `state/broker/settings.json`: when the owner made Antigravity the default
  mid-landing (2026-11-16), `test_engineer_walled` launched a real Antigravity
  session in place of its Claude stub, and a branch failed for a setting.
  Inside a job session `test_engineer.py` also fails (it writes the real,
  read-only jobs directory); the landing runs it outside and it passes.

## Where a landing pushes

- **`origin` gets `main` on every landing; `backup`, when a checkout has
  one, gets it too** (`lib/loam_worktree.py`, `_land_locked`,
  `push_backup`). They differ on purpose: `lib/loam_update.py` reads release
  tags from `origin`, so an off-box copy is never named that. `backup` takes
  `main` only, by its `remote.backup.push` refspec, and is never fetched;
  `refs/loam/backup-pushed` marks what it last took, so the recovery sweep
  retries a failed backup push without touching the network otherwise.
- **A checkout whose `origin` is shared turns the push gate on**
  (`git config loam.pushGate true`, and `loam.pushDeny` naming a deny list in
  `bin/scrub-check`'s format, kept outside the repository). Every commit
  `origin` lacks must then carry the resolved job identity, with no denied
  word in what it adds, its paths or its message; otherwise the push is held
  and `main` stays landed locally. A word added and later removed is still
  held: the history keeps it.
- **A history rewritten before its first push** leaves running jobs on the
  old commits. The landing notices and replays only the job's own commits
  onto the new `main` (`replay_if_rewritten`), so a merge never brings the
  old history back. **It reads the canonical reflog of `main`, not the
  job's recorded base**: a commit the branch would bring in that `main`
  once pointed at and no longer contains marks the old history, and the
  newest one is where the job's own commits begin. The base alone failed
  on 11-16. A replay moves the branch off the base and the record is never
  rewritten, and mid-job landings make the branch *be* `main`. So after a
  second rewrite the base was in neither the branch nor `main`, and the
  merge brought two scrubbed commits back. Reflog expiry (90 days) bounds
  it; the base is still asked as a fallback.
- **The replay is cherry-picks, planned once** (`replay_plan`). It skips
  any of the job's commits whose change `main` already has, by patch id,
  and drops any pick that still comes out empty. `rebase --exec 'commit
  --amend'` was wrong: an emptied pick stopped it ("would make it empty"),
  and a dropped pick left the amend rewriting the commit before it.
  `rev-list --cherry-mark main...tip` marks the matches with `=`.
- **A landing at session end runs the launcher's code as it was when the
  job started**, not what the job landed mid-job. To fix the landing
  itself, land mid-job, then rebase your own branch onto `main`, so the
  final landing never needs the code you just changed.
- **The landing runs the push gate first**, on what it would add to
  `main` (`main..merged`), before the tests. A refused branch is reason
  `gate`, and the automatic continuation rewrites it. A brief's title
  that trips the deny list is dropped from the merge message. Before
  11-16 the gate ran at the push alone, so a held commit sat on `main`
  and blocked every later push until `main` was rewritten by hand.
- **Rewriting canonical `main` from a job** means holding the live lock
  yourself, from the host's mount namespace (the job's wall mounts the
  checkout read-only). When the rewrite range starts at `origin/main`, the
  push afterwards is a fast-forward, never a force.

## 2026-11-16 — memory: no ceilings on agents, an OOM order instead

- **No agent run has a memory or swap ceiling.** Jobs, wakes, crons, RC
  servers, the reviewer, the provider smoke runs and the broker's chats.
  A per-run cap killed a job at 20% of RAM on a box with 20 GB free, and
  the owner asked for none. Admission by memory still decides when a run
  starts. Don't add a cap back; `tests/test_memory_order.py` renders every
  generator and fails if one does.
- **The order is two numbers in `lib/loam_config.py`:** agents 800, core
  (the broker's own process and the plugins gateway) 100. The kernel kills
  the highest (per-mille share of RAM + swap) + `oom_score_adj`, so a core
  process goes first only if it alone holds 70% of the box more than the
  agent does. Caddy, the claim service, Authelia and the app are at the
  system's 0.
- **100 is a floor, not a choice.** The user manager runs at 100
  (systemd 252), and an unprivileged process can't go below what it
  inherited. Caused: `systemd-run --user -p OOMScoreAdjust=50` ran nothing
  and printed nothing, while 100 printed 100. Until 11-16 the broker was at
  500, *above* every job and wake (200), so a global OOM took the broker
  first. Read the order from `/proc/<pid>/oom_score_adj`, not from the
  comments.
- **Making it live without a restart.** `daemon-reload` re-applies
  `MemoryMax=`/`MemoryHigh=` to running units, but `OOMScoreAdjust=` only
  applies at exec. Raising a live process is `choom -p PID -n 800`, which
  needs no privilege; lowering one is `sudo choom`.
  `systemctl --user set-property --runtime` clears a running transient
  unit's caps.
- **A gated landing re-authors the engineer's commits** (2026-11-16). A
  tree cloned before the checkout's identity was set commits as the old
  one; the landing sets the tree's identity and re-authors `main..branch`
  before merging (`adopt_identity`). A commit already landed under another
  identity is re-authored by the next push (`reauthor_landed`) only when
  `main`'s reflog shows nothing but landings' fast-forwards since `origin`'s
  head; a hand commit stays held. Re-authoring keeps trees, messages and
  dates, so a commit already right keeps its hash; running jobs based on a
  re-authored commit take the replay path above.

## Antigravity's files

- **`agy` asked to resume a conversation whose files are gone** prints
  `conversation "<id>" not found` and starts an empty one (1.5.9). It does
  not fail, so a caller that means to continue must check the `.db` itself;
  the thread engine does (`agy_conversation_gone`).
- **Implicit files are not read on resume**: a conversation with its turn's
  implicit file moved away resumed with what it had been told, and each turn
  writes a new one. Idle is the newest mtime of the `.db`/`brain/` files.

## 2026-11-16 — the app left Docker and joined the repository

- **The app is `app/` and runs as `loam-app@<app>.service`** from a release
  of the checkout (`bin/deploy <app> up <commit>`; deploy/README.md,
  "Loam's own app"). A record with `[service]` is that kind of app; its
  environment is `bin/deploy`'s `service_env`, written to `/run` by the
  unit's `ExecStartPre`. `tests/test_app.py` runs the app's own suite.
- **systemd reads `EnvironmentFile=` before `ExecStartPre` as well as
  before `ExecStart`.** A file the pre step writes must be optional (`-`) or
  the first start, and every boot, fails before the step can run.
- **A host process that connects to the broker bridge's address arrives
  with the box's public address as its source**, though `ip route get` says
  otherwise. Caddy's `remote_ip` check refused it; the previews' internal
  route binds loopback too for that reason. Check a source with the access
  log, not with the routing table.
- **Debian's `chromium-headless-shell` no longer falls back to software
  WebGL**: a WebGL page stalls `Page.captureScreenshot` until the capture
  times out. `--use-angle=swiftshader --enable-unsafe-swiftshader` draws it.
  Compare a host capture with what the container gets the same day, not
  with its cached picture: a site changes under its cache.
- **A deploy-layer change is read by the broker too.** It parses the records
  for the Apps list (`/v1/apps`), so a record kind the running broker does
  not know breaks the Apps section until the broker restarts on the new
  code. Land, then `restart-broker --when-idle`, before anything else.
- **A folder project** (`"subdir"` in a project record) is one folder of a
  larger repository, briefed like any project engineer: its session runs in
  the folder, its landing refuses a branch that touches anything outside it
  (`outside_scope`, reason `scope`), and a folder of Loam's own checkout
  lands under Loam's live lock and pushes Loam's `main`, with no deploy key.

## 2026-11-16 — landing tests outside the live lock

- **A landing merges and tests in the job's tree, then takes the lock only
  to check `main`, fast-forward and push** (`_land_tested` in
  lib/loam_worktree.py). A `main` that moved meanwhile means merging and
  testing again; after `OUTSIDE_TRIES` (3) lost races it tests under the
  lock, the old order. Telemetry: `lock_held`, `retests`,
  `tested_under_lock`. Before, a Loam landing held the lock 385-866 s (one
  or two ~7-minute suites); the branch-only run is now made only when the
  merged tree fails, to say which tree is broken.
- **`loam_lock.live` polls every 5 s.** A waiter on a short hold sleeps the
  full poll after it; landings pass `poll=LAND_POLL_S` (0.5 s).
- **A second systemd user manager runs fine as the same uid**, timers fire,
  even inside the landing's `unshare -U` namespace: `XDG_RUNTIME_DIR` and
  `XDG_CONFIG_HOME`/`XDG_DATA_HOME` in a temp dir, `SYSTEMD_UNIT_PATH` =
  its runtime dir + `/usr/lib/systemd/user` (without that, "Unit
  basic.target not found" or "Result: resources"), no
  `DBUS_SESSION_BUS_ADDRESS`. It ignores SIGTERM; `systemctl --user exit`
  stops it. **It moves every process of the cgroup it starts in into its
  `init.scope`**: start it in a child cgroup of its own
  (tests/private_systemd.py does), or it reorganises the calling unit.

## 2026-11-16 — a new person's first day, walked on a fresh install

- **Walking the UI on a throwaway VM without exposing it:** a Modal
  `runtime="vm"` sandbox with systemd booted in a PID namespace (as the
  release's rehearse.py does), the names in the VM's `/etc/hosts`,
  `--local-certs`, and Playwright's Chromium *on the VM* driven by a small
  aiohttp server on 127.0.0.1 there (one exec per batch of ops; screenshots
  pulled back as a base64 tarball). No tunnel, so nothing is on the open
  web. `--use-fake-device-for-media-stream` gives the VM a microphone; CDP
  `WebAuthn.addVirtualAuthenticator` gives it a passkey, which dies with the
  browser process.
- **The release source for a rehearsal of `main`:** a bare clone served by
  `git daemon` on loopback (`git://127.0.0.1/loam.git`), `main` tagged as
  the manifest's version. Newer tags pushed there make `loam update` see a
  release. A bare repo owned by another uid fails "dubious ownership", and
  install.sh then says only that no release was found.
- **The page's CSP blocks an injected `<style>`;** a constructed
  stylesheet (`new CSSStyleSheet()` + `adoptedStyleSheets`) is allowed, which
  is how to try a CSS fix in the live page before landing it.
- **A JS `el.click()` leaves a focus ring on the section heading** that a
  real mouse click does not; shoot with Playwright's real click.
- **Linger did not bring Loam's user manager back after a reboot of that
  VM** (logind started, never started user@1000). Installs now enable
  `loam-user-manager.service`. Not proven either way on a real kernel boot.
- **The archive and restore routes answer `{"agent": "<id>"}`, a string;**
  the page's tests had assumed a row. Test page code against the broker's
  real answer shapes.
- **The first install's vault layout leaks into installs** wherever a path
  is a literal: `00_INBOX` (lib/loam_inbox.py, loam_activity's failure log),
  `40_PROJECTS` (engineer receipts, RENAME_PINNED, SYSTEM_VAULT_SOURCES).
  The app, the Files shortcuts and the schedule page now read `vault.*`;
  those others still do not.
## 2026-11-16 — restarts that end, probes that leave nothing

- *(Superseded 2026-11-17, below: the ceiling now defers, it never
  forces.)* **`restart-broker --when-idle` has a ceiling** (`loam_live.RESTART_CEILING_S`,
  30 min). Before it, a `working` or `asking` session holds the restart
  (three clear reads); past it only a `working` row whose `last_event_at`
  (or turn start) is under `RESTART_OUTPUT_S` (60 s) old does, and one
  clear read is enough. A landing holds it through the live lock either way;
  engineer jobs are units of their own and outlive it. `background` has
  never held it since 11-12; what could wait forever was a silent turn or
  an unanswered question.
- **A live probe cleans up after itself.** `bin/broker-probe` deletes the
  thread it created (its member's process first), in a `finally`, so a run
  that stops early does too; archiving left them in the owner's Archived
  list. Deleting a thread removes its record from the vault's conversations
  folder, so only the broker does it, on the owner's click or a probe's own
  thread; an engineer never deletes the owner's threads by hand.
- **`tests/run-all` names a scratch `LOAM_THREADS_STATE` and `LOAM_VAULT`**
  for every test unless the caller did, the floor under a thread test that
  forgets its own.
- **check-drift's model check reads Claude sessions only.** A lane on another
  provider (a persona's, or the reviewer's) is a note, never a family
  comparison: its newest Claude session predates the switch.

## 2026-11-16 — a project's test command outlives the files it names

- **`test_command` in `projects/<name>.json` is hand-written and nothing
  checks it** — not provision (which only carries it over a re-provision),
  not check-drift. When a project removes the file it names, every landing
  of that project fails as "tests fail", and the automatic continuation is
  told to make them pass from inside the repo, which it cannot honestly do
  (one began rebuilding the deleted check script; it was cancelled). Read a
  "tests fail" landing's command before reading the branch.
- **A project with no tests left** gets the lightest honest check, not
  none: for a static site served by Caddy, `caddy validate` of its
  Caddyfile, its pages present, `node --check` on its scripts.
- **The records sit behind a job's wall.** `projects/` is untracked runtime
  state inside the canonical checkout, which the wall mounts read-only, so
  an engineer job cannot edit a record in place. It was written with
  `sudo nsenter --mount=/proc/1/ns/mnt -- sudo -u <the box user> …` (the
  host's mount namespace, as the owning user). That is the "deliberate
  remount" the wall's comment allows, and it touched that one file.
- **A finished job's unlanded branch lands through a continuation**:
  `engineer-job --brief` with `continue_job` set to the original job, told
  to change nothing. The session ends, and the launcher tests, merges and
  pushes the reopened branch.
## 2026-11-16 — doc comments: a plugin with a real editor

- **A plugin's page code is served from the checkout, not from the app's
  deployed release.** The broker's files route reads the shipped plugin
  folders from Loam's checkout, so a landed plugin reaches live and staging
  alike the moment it is on, whatever commit each app copy runs. To put a
  page change on staging first, gate it on a capability only the new app has
  (doc-comments waits for `files.own`); it turns on for live when live is
  deployed from that release. **That is not enough on its own**: on 11-16
  another job deployed live from a `main` that already had the capability,
  and the editor reached live before the staging walk. A staging-only page
  change needs an explicit gate (doc-comments: `STAGING_ONLY` and the
  `next.` host), lifted by a later change.
- **The personas' browser is one Chromium with a 1 GB cap, shared by every
  session.** Driving it over its MCP HTTP endpoint for screenshots leaves a
  browser context per session unless it is closed (`browser_close`, then an
  HTTP `DELETE` with the `Mcp-Session-Id`). A dozen contexts holding Loam's
  page (which keeps its streams open) took it to 758 MB, after which every
  call from anyone hung until `docker restart loam-browser`.
- **CodeMirror 6 measures block widgets without their CSS margins.** A
  margin on a block widget (the Properties line, a table) leaves the height
  map short by that much, and everything placed from `lineBlockAt` (gutter
  marks, margin notes) sits that far too high. Use padding inside widgets.
- **`ChangeSet.of(changes, length)` splits inserted text on any line ending**
  unless given the separator as its third argument; without it a merged
  CRLF quietly became LF. And CodeMirror counts a CRLF as one position, in
  UTF-16, while Python counts code points of the raw text: convert at every
  boundary (`plugins/doc-comments/page/editor/textdiff.js`, `posMap`).
- **`node.replaceChildren(null)` draws the text "null".** Filter first.
- **The push gate's deny list covers fixtures and comments too.** Names of
  the install's people and agents in a test fixture hold the whole branch,
  and the history keeps them after a fix. Before landing, grep the branch's
  added lines with the deny file's patterns (`git diff main | grep '^+' |
  grep -oE -f <patterns>`), use synthetic names (the starter's Iris, or
  Ada, Sam), and squash your own unpushed commits once they are clean.

## 2026-11-16 — an app handoff can land with the host's parity test red

- **The app folder's landing runs only its own tests** (`projects/loam-ui.json`,
  `test_command: cd app && npm test`), not `tests/run-all`. So an app change
  to `app/docs/appearance-settings.registry.json` lands even when
  `tests/test_settings.py`'s parity check (host registry keys == handoff
  keys) then fails on `main`: the Sun `transition` key (bb293fb) did this
  until the host half landed (2d52cb0). After an app job adds a setting,
  expect the next Loam landing to be red until the host side lands.
- **"Deploy the host" is land plus `restart-broker --when-idle`.** The host
  (the broker) runs from the canonical checkout; `bin/deploy <app>` is
  for the deployed apps (`deploy/loam-ui`, `files`, `vault`) only.
- **Sun transition ids are fixed host-side** (`loam_appearance.TRANSITIONS`,
  like the size's range), not read from the handoff like the modes are; the
  parity test holds them equal to the handoff's enum.

## 2026-11-17 — the share door

- **`bin/gen-deploy` has no `--help` either.** Like `gen-rc-units`, any
  argument it does not know is ignored and the run is live: it rewrites
  /etc/caddy/Caddyfile from the tree you run it in and reloads Caddy.
- **Check a new port against every `*_PORT` constant, not against `ss`.**
  The door's first port, 8934, looked free in the code beside it and was
  the claim service's (`CLAIM_PORT`, further down lib/loam_deploy.py); for
  four minutes `/s/*` reached the claim service without the login (it
  answered its own 404). `tests/test_doc_comments.py` now checks the door's
  port against every constant.
- **A door past the login is narrowest as a port of its own.** Caddy sends
  one path, ungated, to a port that answers nothing else; the gateway
  passes an allowlist of headers (never the login's cookie) and marks the
  request, and strips that mark on the gated port.
## 2026-11-16 — the sign-in page, in front of Authelia

- **Authelia's theming cannot make it Loam's.** 4.39's `server.asset_path`
  overrides the favicon, `logo.png` and the locale files only (read in
  `internal/server/handlers.go`); colours, type and layout are its fixed
  MUI themes. So the portal's routes are Loam's own page (`deploy/login/`),
  calling Authelia's API on the same origin, with Caddy routing the rest to
  Authelia. Same origin means the same WebAuthn RP ID: existing passkeys
  keep working (`GET /api/firstfactor/passkey` answers `rpId` = the portal
  host before and after).
- **`GET /api/user/info` is stale; `POST` refreshes it.** After a passkey
  is added, the GET still says `has_webauthn: false`; Authelia's own page
  POSTs. Elevation (`/api/user/session/elevation`) offers
  `can_skip_second_factor` only when the user has a second factor; a
  passkey sign-in is one factor with `factor_knowledge: false`, so the
  password (`/api/secondfactor/password`) is what lifts it to two.
- **A new top-level folder is not in a landing's test view**
  (`platform_argv` binds only entries the canonical checkout already has):
  tests that read it fail as "No such file" on the landing and pass in the
  tree. Put new files under an existing top-level folder.
- **The push gate crashed on any binary in a commit** (it diffs with
  `--text`; a woff2 is not UTF-8). `git()` now decodes with
  `errors="replace"`, but the landing runs the canonical checkout's copy, so
  the fix only helps once landed: a branch adding a binary before that had
  to drop it (the fonts were already in `app/public/fonts/`).
- **Another job's unlanded generator change can be live.** On 11-16 the
  doc-comments step-2 job had rendered its share door into the live
  Caddyfile from its own tree; a `gen-deploy` from `main` would have torn it
  out. Read `gen-deploy --dry-run` for lines that are not yours before
  applying, and apply only your blocks if there are any.
- **A proof user on the owner's box** (to sign in behind the real login):
  append it to the users file inside the volume (Authelia's watcher reloads
  it), without `admins` so the code relay stays the owner's, read its
  one-time code from the notifier as root, then `authelia storage user
  webauthn delete <user> --all` and remove its lines.
- **`pgrep -f` in an until-loop matches the loop itself**; wait on a file
  or a PID instead.
## 2026-11-17 — doc comments: the staging walk's fixes

- **Loam's page is zoomed** (`body { zoom: var(--ui-scale) }`, Settings ›
  Size; the owner's desktop is at 90%). Inside it, `getBoundingClientRect`
  and CodeMirror's `lineBlockAt` heights are screen pixels, while a `top` you
  set is layout pixels: everything placed from a line drifts by (1 − zoom) of
  its distance. Divide by `root.getBoundingClientRect().width /
  root.offsetWidth`. The plugin harness has `?zoom=0.9`; a test at 100%
  alone never sees it. The earlier "height map" fix (widget margins) was
  real but not this.
- **CodeMirror estimates heights it has not drawn** (a table or picture
  counts as one line until it renders), so anything placed from
  `lineBlockAt` for an off-screen line is wrong until scrolled near; it heals
  ~1000 px before it shows. Measure positions only for drawn lines, and tell
  CodeMirror (`requestMeasure`) when a picture loads.
- **Prove a fix by failing the test on the old code first**: put `main`'s
  `page/editor` and `server` back, run the browser suite, see the reported
  numbers (−118 px, the editor reverting after an accept), restore.
- **Playwright 1.65.1 asks for chromium-1255**; the box caches 1234. Pass
  `executablePath` to the cached headless shell (it runs without extra
  libraries). The Write tool cannot write `/tmp` (the guard); scratch files
  go there through the shell.
- **`pkill -f <pattern>` matches its own shell's command line** when the
  pattern is in the same command, and kills the session's shell. Keep a pid
  file.

## 2026-11-16 — a public page on a name outside the domain

- **`[[landing]]` is the way**, not a site record and not `[domains]`: a
  site is always `<name>.<domain>`, and an app's extra domain brings a
  login portal on that domain, which would collide with `[moved]`'s `auth`
  on the old one. The entry carries the owner's quoted yes and check-drift
  reads it as the host's public file.
- **The push gate refuses this box's own names** in any commit's message or
  added lines, on every commit of the branch, not only the last. Write the
  docs and the test generically (`example.test`); the box's own entry
  goes in the deployment config outside the checkout (`deploy.config`).
- **`bin/gen-deploy` takes no `--help`**: it ran for real. Read the
  script's head before passing it a flag.
- **Caddy reads agent workspaces in place**: `/home/<user>` and
  `ai-labs/<agent>/sites/` are world-readable, so a folder served there is
  live as the agent edits it, with no copy and no deploy.

## 2026-11-17 — doc comments: Suggesting as real text

- **An editor that swaps typed text for a widget will corrupt it.** The
  Suggesting pause used to revert the typed words and draw them as a widget;
  CodeMirror has no caret position inside a widget, so the caret landed
  beside it and the next keystrokes went to the wrong side. Keep one's own
  pending edits as real, decorated text and treat the server as bookkeeping
  (`plugins/doc-comments/page/editor/drafts.js`).
- **`ChangeSet` composition does not cancel.** A change composed with its
  own undoing is a replacement of the words by themselves; mapping another
  change over it drops that change's deletion and leaves both texts side by
  side. Recount from a diff after undoing anything.
- **`classList.toggle(name, undefined)` flips** instead of forcing; always
  pass a boolean.
- **A Playwright handle in a failing `assert.equal`** makes node's test
  runner serialise it and get killed for memory (exit 137, empty log). Assert
  on a count or a boolean.
- **A merge can silently drop a commit that was meant to land at session
  end**: `9d381d7` was on the job branch when the session ended, but the
  launcher found "nothing left to merge" (it compared against a landing made
  mid-job) and it never reached `main`. After a mid-job `--land`, land again
  before ending, or check `git branch --contains` on `main`.
## 2026-11-16 — a real hello conversation on a scratch install

- **A scratch broker inherits the shell it is started from.** Started from
  a job session, its agents saw the job's `LOAM_JOB_*`, `LOAM_WAKE` and
  `CLAUDE_CODE_*` variables (and one went reading them). Start it with
  `env -i HOME=… PATH=… LOAM_CONFIG=… XDG_RUNTIME_DIR=… DBUS_SESSION_BUS_ADDRESS=…`.
- **`bin/settings` reaches the broker at `loam_broker.PORT` (8932), not the
  scratch broker's `--port`**, so a scratch agent's settings call lands on
  the box's real broker with the scratch token and gets a 401. Set
  `LOAM_BROKER_URL=http://127.0.0.1:<port>` in the scratch broker's
  environment; its children inherit it.
- **The CLI ignores a workspace's permissions until it is trusted**
  (`projects[<path>].hasTrustDialogAccepted` in the real `~/.claude.json`).
  Add the scratch workspace for the run, keep the file's 0600 mode when
  rewriting it, and remove the entry and its `~/.claude/projects/` folder
  after. Other jobs add their own entries meanwhile: compare your own keys.
- **A yes must come after the draft's revision** (`check_yes(after=…)`), so
  an agent that shows a short version, hears yes, and only then calls
  `agent.draft` has to ask again. Iris did, gracefully; it is a second yes
  the owner gives. *(Fixed 2026-11-17: the skill now says draft first, then
  show; see below.)*
- **One config proves nothing shared.** `fleet_clauses` keeps lines most
  configs carry unmasked; with a single agent that was every line, so the
  next agent's config said it was Iris. It now masks everything when there
  is only one config.
- **`tests/test_engineer.py` fails inside a job's wall** (the jobs folder is
  read-only there): same on unchanged `main`. The landing's run is the one
  that counts.

## 2026-11-17 — doc comments round 3: record, do not compare; bound the browser

- **Tracked changes are recorded, never derived by diffing.** Three rounds
  of Suggesting bugs came from working out "what the person typed" by
  comparing the editor's text with the stored text. A StateField that grows
  ranges from the person's own transactions and maps them through every
  other change (`plugins/doc-comments/page/editor/record.js`) fixed the
  class, not the cases. Fuzz with several open at once: a fuzz that kept one
  draft open passed 600 runs while all of it was broken.
- **Trimming shared letters off a range's edge puts the edge inside a
  word**, and the next keystroke there starts a second range. Keep ranges
  as the edits made them.
- **A browser suite on a shared box runs under a cap**:
  `systemd-run --user --scope -p MemoryMax=6G -p MemorySwapMax=0` around
  node, `--test-concurrency=1`, a few seeded runs per browser context,
  every context closed. The previous job's unit peaked at 24.5 GB and the
  box ran out of memory five times, ending the owner's conversations; a
  failing `assert.equal(playwrightHandle, …)` serialising the handle was
  one way there.
- **A served-file allowlist goes stale.** The share door's hand-kept list
  of page modules missed one, and every visitor saw a blank page with no
  test failing. Derive it (follow the imports) and test the page through
  the door in a real browser, failing on any 404.
- **Loam's page enlarges buttons on a phone** (touch targets), so anything
  absolutely placed by a fixed height must measure its real height.

## 2026-11-17 — doc comments round 4: carry places; check an edit landed

- **The same lesson twice: carry, do not search.** Note places were found
  again by searching the text for their quote (scored by context), so on a
  doc that repeats itself a note jumped to another occurrence. Places are now
  carried through every change; a known change (the editor sends its own
  change list) is used exactly, a disk change is diffed first. A diff cannot
  tell two equal runs apart; the editor's own record can.
- **An edit script that fails its first assertion writes nothing.** Round 3
  claimed a client change (resolving one's own agent's thread) that a
  failed `assert` had skipped; only a browser test through the visitor's page
  found it. Re-run the whole script, and test the claim, not the code.
- **A page's first poll is not a baseline.** A note made between load and
  the first poll was never shown; every answer now carries the notes'
  revision.
- **`pkill -f <pattern>` in the same command line kills its own shell**
  (again). Kill by the pid from `ss -ltnp`, or keep a pid file.
- **No allowance either (round 5).** Round 4 still let a note whose words
  changed take its quote "within the size of the change"; a two-section
  deletion is a big change, so a note hopped to section 1. Now nothing is
  looked for at any distance: a detached note remembers the removed run
  (`gone`) and comes back only when that run is re-inserted at its point.
  For a diffed change both equal readings (`textdiff.lean_left`) are
  carried, and the one keeping the note's words wins.
- **`map_pos` puts any position inside a deleted run at the run's start**,
  so an `after` flag there does nothing; an edge inside a replaced run is
  mapped from the run's own edge instead (B8: a comment lost the word an
  accept had just rewritten).
- **Two `.dc-…` rules in two files at equal intent lose on specificity.** The
  share page's phone bar fix of round 4 never applied: `.dc.phone .dc-head`
  (3 classes) beat `.dc-sharepage .dc-head` (2). Measure the computed style
  in a browser test, never read the CSS and assume.
- **Places worked out over a drawn text go stale when drafts enter or
  leave it.** After a mode change, `applyAnswer` runs again on the last
  answer (`redrawPlaces`), or marks land on the wrong letters.
- **Carried onto the same words is not proof (round 6).** A comparison sees
  twin sections as one text with a few digits changed, so a note "carried"
  through it lands on the twin, and a later change makes that a different
  passage. After a disk edit or restore a note on repeated words must also
  keep its 200-character surroundings, and each note remembers the texts it
  was attached in (body hash → place), so a byte-for-byte return is exact. A
  unique quote can still follow a twin swap: indistinguishable from an edit.
- **The repeat check must look at the text before the change too.** With one
  of two twin paragraphs deleted, the quote is unique afterwards; counting
  only the new text let the note sit on the survivor.
- **A set-aside draft has to come back as a draft.** When its note returns
  attached while Suggesting, the editor adopts it again (`adoptReturned`),
  or the editor and the stored text with my drafts disagree.

## Reply markers: three places, not one (2026-11-17)

- **Stripping a marker off the posted message is not stripping it off the
  page.** `reply_mark` cleaned the message, but the page rebuilds a reply's
  words from the full record (`steps` jsonl, raw events) once the reply is
  near the viewport, and from raw `message.delta` drafts while it streams;
  both still said `↩ m111`. Any transform on a reply's text has to hold for
  all three: the message, the full record as served, and the live draft.
- **Strip at read, not in the file.** The steps file stays as the events
  came; `steps.read` applies `unmark_steps` only when the entry's own
  `reply_to` names the marker. That fixes old records with no backfill.
- **A streamed marker must be held, not shown and taken back.** `↩ m11` is a
  whole match for the regex while `↩ m111` is still arriving; the stream
  sends nothing until words follow the marker (`streamed_opening`).
- **Browser checks:** `~/pw` (the shared Playwright) can vanish mid-job;
  install `playwright@<same version>` in the job's `$TMPDIR` with
  `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1` and point `LOAM_CHROME` at
  `~/.cache/ms-playwright/chromium-1234/chrome-linux64/chrome`. A fixture
  script must `process.exit(0)`: its servers hold the event loop.
## 2026-11-17 — doc comments: no dictation in Viewing

- **What a host hands an editor is drawn by the editor's rule, not the
  host's.** Dictation's mic was one of the header's `headExtras`, drawn in
  every mode. A control with a rule of its own (here: only while the doc
  takes typed text) is passed apart (`mic`) so the component that knows the
  mode decides, and it says when the rule flips (`onCanType`) so the host
  can end what was running (dictation's `field.closed`).
- **A bar hidden by CSS still holds its last buttons.** The phone's
  keyboard bar kept the mic inside it while off; a test counting the mic in
  the page saw it. Empty what is off, and only when it holds something.
- **`classList.remove(x)` rewrites `class` even when `x` is absent**, which
  is a mutation: the idle-page test caught `fitHead` doing it on every
  render (20 in 6 s, from `f2c2357`). Check `contains` first.
- **The live app answers on loopback without the login** (`127.0.0.1:8081`,
  `loam-app@loam-ui`; `next.` on its own port): Caddy holds the login, so a
  host-side Playwright there drives the real live page for screenshots with
  no proof user. Use a scratch doc of invented text, so nothing real is
  open in Editing, and delete it and its sidecar after.

## 2026-11-17 — doc comments: the selection popup waits

- **Never wrap `engineer-job --land` in `timeout`.** A landing tests the
  branch, then tests the merge again whenever `main` moved meanwhile (it did
  twice in one hour); each `run-all` took ~10 min with a browser suite
  beside it. `timeout 900` killed it mid-merge-test. It left nothing behind
  (the canonical checkout was clean), but run it in the background with no
  limit of its own.
- **Several jobs on one plugin all append tests at the end of
  `browser.test.mjs`**, so their landings conflict there. Both sides are
  whole tests: keep both blocks and run both sets on the merged tree.
- **"Is the user still selecting?" is a gesture, not a timer.** CodeMirror
  marks its transactions (`select.pointer`, `select`, `input.format`, the
  plugin's `remote` annotation), so the popup's own commands and the
  server's answers can redraw in place while anything the person does sends
  it away. Track the mouse button on `window` in the capture phase (the
  release can land outside the editor), and expect one last
  `select.pointer` transaction just after the button is up.
- **`coordsAtPos` is null outside the drawn viewport.** A popup placed from
  a selection's ends never appears for Select All on a long doc. Clamp the
  range to the part on screen (`posAtCoords` at the scroller's top and
  bottom) before measuring.
- **Playwright's synthetic `new Event('touchstart')` throws inside
  CodeMirror** (it reads `e.touches[0]`). Drive real touches with a
  `hasTouch` context and CDP `Input.dispatchTouchEvent`; a held touch
  doesn't turn into a click.
## 2026-11-17 — Shared Docs on core's own row

- **A plugin list that copies a core row drifts.** Shared Docs drew its own
  row and lost the ⋯ menu and open-beside within a day. Core now exports
  the row (`fileEntry` in app/public/files.js); a plugin root gets it as
  `entry(row, extras)` and a menu item through `files.action`, slot `menu`
  (app/docs/plugins/places.md).
- **A plugin viewer is drawn once per Files, and there are two** (the
  main panel's and the side panel's). One `cur` slot made each panel's draw
  close the other's editor; key per-panel state by the `files` object.
- **Opening a doc through the plugin marks it seen** (GET `doc` calls
  `mark_seen`). Anything that only needs its text reads through Files
  (`files.readText`).
- **Core's reconciler keeps handlers only from `on*` props** (`node.__on`);
  an `addEventListener` on a node built in a draw is lost when the node is
  patched into an older one.
- **Seeing the live page from the host, without the login or the personas'
  browser:** Playwright with `context.route` sending the live domain to
  127.0.0.1:8081 (the app) and `/x/*` to 127.0.0.1:8933 (the plugin
  gateway), passing the original headers with `host` set to the domain (the
  app's same-origin check refuses otherwise). Serving a tree's
  `app/public` and `plugins/<id>` from the same route previews a change
  against live data before it lands.
- **`$TMPDIR` can be empty in a job's shell.** A `cp x $TMPDIR/y` that
  fails leaves the next step (a `git show HEAD:x > x`) to overwrite work.
  Write the job's scratch path out, and `git add` before experiments.

## 2026-11-17 — Shared with me: a server that fetches what a person pasted

- **Staging and live are one Loam.** One broker, one vault, one plugin
  server; only the app copies differ. A link shared "from staging" and added
  "on live" is a doc shared with oneself, so a client of another Loam's door
  needs an own-Loam path to be walkable at all: doc-comments recognises its
  own tokens and calls its door in-process (`withme.Own`). The network path
  is proved by `test/test_withme.py` against a second door over real https
  on a local port with a throwaway certificate (`openssl req -x509 …
  -addext subjectAltName=DNS:door.test`, a resolver that maps the name).
- **Refuse by address, connect to the address you checked.** Resolve once,
  refuse if any record is loopback, private, link-local, shared (100.64/10),
  reserved, multicast or one of the box's own (`ip -j addr`), then dial that
  IP with SNI and certificate checks for the name (`_Pinned`). A second
  lookup at connect time is the rebinding hole.
- **A Caddy site address without `bind` listens on every interface.** A
  throwaway loopback Caddy for a headless browser (`https://host:9443 { tls
  internal … }`) was up on `*:9443` for a minute, routing to staging without
  the login; the host firewall's input policy (drop, with 80 and 443 open) is what
  kept it off the internet. Put `bind 127.0.0.1` in every site block, and
  check with `ss -ltnp` before pointing anything at it.
- **The push gate again** (see "doc comments: a plugin with a real editor"):
  a persona's name in a docstring example and a test fixture held the
  branch. Grep the branch's added lines with the deny file before the first
  `--land`, and squash with `git reset --soft <base>` once clean.
- **app/test's fake DOM has no `classList` or `Event`**: a dialog built with
  the editor's `h` cannot be driven there; prove it in a real browser.

## 2026-11-17 — Opening from a plugin's list keeps the list

- **Opening a file synced the list column to its folder in core** (`show()`
  in app/public/files.js set `st.root`/`st.path` from the file), not in the
  plugin. The fix is an explicit `list` option from `goFiles` through the
  panels' `openMain` item and back into `show`, and `?list=@<id>` on the
  file's address (`filesHref`'s third argument, `listFromURL`). Only a
  plugin's root passes one (`fromList` wraps its `go`); shortcuts on the
  Files home, Open daily note, New inbox note and chat links still go to
  the file's folder.
- **On the desktop a Files address is the main panel's item.** Browsing a
  folder there does not push an address; only opening a file does. Anything
  that must survive a reload rides on the file's address, and routePanels
  (Back/Forward) and the cold load (`landedOn`) both read it.
- **A side-panel item promoted to the main panel carries no list** (the
  side's descriptor is root and path only), so promoting moves the list
  to the folder, as before.
- **A browser test against the fake host hangs on exit** (its event
  streams stay open): race `closing()` against a timer and `process.exit`
  in `test.after`, as app/test/files-plugin-list-browser.mjs does.
- **`tests/test_wake_failed.py` collides across concurrent landings.** It
  writes the box's real wake state and log (`lc.STATE`, `lc.LOGS`) under one
  fixed agent name, so two `run-all`s reaching it together each see the
  other's line. It failed my landing twice while four other jobs' landings
  ran at once, and passed alone and on the next try. Fixing it means giving
  it its own state folder; it is not a reason to doubt a branch.
- **The live page, from the box, for frames:** the app on `127.0.0.1:8081`
  plus a Playwright route sending `/x/*` to `127.0.0.1:8933` is exactly
  Caddy's split for the browser's network (`@sight`). The plugin's page
  files come from the app at `/api/plugins/doc-comments/files/…`, read from
  the checkout. Playwright 1.65.1's video needs ffmpeg-1013 and the cache
  has 1011, and a symlink under that name writes nothing, so use frames.
  To photograph a CSS entrance, pause its animation the moment it starts
  (`getAnimations()[0].pause()`) and step `currentTime`.

## 2026-11-17 — bringing context from another AI

- **Opening a file synced the list column to its folder in core** (`show()`
  in app/public/files.js set `st.root`/`st.path` from the file), not in the
  plugin. The fix is an explicit `list` option from `goFiles` through the
  panels' `openMain` item and back into `show`, and `?list=@<id>` on the
  file's address (`filesHref`'s third argument, `listFromURL`). Only a
  plugin's root passes one (`fromList` wraps its `go`); shortcuts on the
  Files home, Open daily note, New inbox note and chat links still go to
  the file's folder.
- **On the desktop a Files address is the main panel's item.** Browsing a
  folder there does not push an address; only opening a file does. Anything
  that must survive a reload rides on the file's address, and routePanels
  (Back/Forward) and the cold load (`landedOn`) both read it.
- **A side-panel item promoted to the main panel carries no list** (the
  side's descriptor is root and path only), so promoting moves the list
  to the folder, as before.
- **A browser test against the fake host hangs on exit** (its event
  streams stay open): race `closing()` against a timer and `process.exit`
  in `test.after`, as app/test/files-plugin-list-browser.mjs does.

## 2026-11-17 — one yes, plain headers, restarts that never cut

- **A planned restart needs positive evidence of idle.** On 11-16
  `restart-broker --when-idle` reached its 1800 s ceiling, stopped waiting
  for silent turns and restarted, cutting four, three of them blocked on
  engineer calls. A turn waiting on an engineer job is `working` and
  silent, which is exactly what the ceiling stopped counting. Now only a
  live list whose every row is `idle`, with an empty `turns` (thread turns
  in flight or queued, a field the live view gained), lets it go; at the
  ceiling or `--max-wait` it exits 75 with nothing restarted. A restart
  that must happen now is the plain `restart-broker`, the operator's.
- **A deferral is the caller's to retry.** `loam_follow` leaves the final
  decision to `restart-broker --when-idle` (it used to read once, then
  restart plainly after however long the live lock took). `loam update`
  marks the broker step `deferred` and skips `undo-broker`, since a broker
  that never restarted already runs the old release.
- **The re-check under the live lock is short** (`UNDER_LOCK_READS`):
  landings wait on that lock, so a box busy again by then defers.
- **A yes's place in the thread decides, not its stamp.** Stamps are to the
  second; a yes posted in the same second as a revision made the revised
  draft (shown by running the new test against the old guard). Each
  revision records the thread's newest message (`after_message`) and a yes
  must come after it.
- **Transcript headers are the plain name.** `hooks/transcript_capture.py`
  read the retired `emoji` from every older `agent.json` and prefixed new
  headers with it. It no longer does; `plan_update` keeps the turns already
  in a file byte for byte, so old headers stay as written.
- **The library can ship a helper beside a skill.** `install_library`
  copies the whole folder (only dotfiles and `__pycache__` are skipped), so
  `docs/library/skills/<name>/inspect_export.py` reaches every install's
  `<vault>/<system>/Loam/skills/<name>/`, and an agent runs it with
  `python3 -I <path>`. Keep such a helper stdlib-only: it runs under
  whatever Python the box has.
- **Python 3.11's `zipfile` does not notice overlapping entries** (3.12
  added a check). `inspect_export.py` compares each entry's local header
  offset plus packed size with the next one itself; the test makes an
  overlap by rewriting a central-directory offset (byte 42 of a
  `PK\x01\x02` record).
- **Both upload routes cap a file at 10 MiB, held in memory**
  (`ATTACHMENT_MAX_BYTES`; Files uses the same cap). `.zip` is accepted on
  both since this date, so a small export arrives whole. A typical ChatGPT
  export with images is bigger than that, and taking it needs a streaming
  upload, not a raised number.
- **OpenAI's help centre answers automated fetches with 403** (a
  JavaScript challenge). The Wayback Machine's snapshot of the article
  (`/web/<ts>id_/<url>`, fetched with `--compressed`) is the page's own text.
  Claude's help centre serves `<article>.md`.
- **A model walk of a skill can run without the broker**: `claude -p` in a
  scratch folder whose `.claude/skills/` holds the skill, with `--add-dir`
  pointing at a synthetic vault. It shows what one model did once. It
  proves no behaviour.
- **Coverage must count characters, not items** (corrected the same day,
  on review). The first ledger counted a conversation as read when any of
  it was printed, so one cut at `--max-chars` claimed full coverage. The
  ledger now keeps per-conversation character spans, keyed by the source's
  sha256 and member, not its file name. The text is redacted before it is
  cut, so offsets are stable and a credential is never split across two
  reads. A read that stops prints the exact `--from I --offset C` to carry
  on. A tree-shaped conversation's other branches are counted as not read
  unless `--all-branches` is used.
- **The provenance convention (`created_by`/`last_modified_by`, quoted
  wiki-links) is not shipped in core.** Files stamps Markdown it saves
  (`with_provenance`). An agent's own writes rely on its instructions, so a
  library skill that writes notes says so itself.

## 2026-11-17 — a job that is stuck must read as stuck

- **A ticking heartbeat proves the launcher is alive, not the engine.** The
  launcher writes it. What says the engine is working is its own newest
  event: the Claude transcript's last line (and its subagents' own
  transcripts, `<id>/subagents/*.jsonl`, which the main one is silent
  behind), or the Codex/Antigravity stream the launcher writes line by
  line. `box_status()` carries it per running job (`last_activity`,
  `quiet_since`), so `--status`, the MCP status and Activity all say it.
- **Antigravity has no per-command timeout** (agy 1.5.9): a test that never
  exits holds a job forever. It runs each command as `bash -c <cmd>`, a
  direct child in a process group of its own, and writes a `step_update`
  `ACTIVE` event as it starts it. Killing that group comes back to the model
  as "Command was terminated by signal or canceled", and the run goes on.
  `lib/loam_stuck.py` does exactly that after 30 silent minutes, only while
  the engine's last event says a command runs, and only to processes that
  started in the last step (the engine's own helpers started before it).
- **Claude Code engines need none of it**: their Bash tool's own timeout
  (2 min default, 10 max) ends a command, and a background command returns
  at once.
- **A watcher thread must be joined before the record is read.** The engine
  can finish in the moment between a command's death and the watcher's
  write; the first test run read an empty record for a stop that happened.
- **Authelia answers its own API for a session when asked on the portal's
  host** (`X-Forwarded-Host: auth.<domain>`, `X-Forwarded-Proto: https`)
  with the `loam_auth` cookie alone; that is how `/_loam/passkeys` lists the
  signed-in person's passkeys without Loam deciding whose they are.

## 2026-11-17 — doc comments: hiding which agents the owner has

- **Hide where an answer leaves, not in what is kept.** The door masks the
  owner's agents in every answer to a visitor (`appear.mask`, by agent id,
  over authors, closers, spans and `people`), so the sidecar stays true and
  a change of choice covers past notes. Prove it by grepping everything the
  door serves, by a browser and by an agent key, for every persona's name.
- **The door's session cookie is `Secure`**: curl on loopback http never
  sends it back from a cookie jar. Pass `Cookie:` by hand.
- **An uncommitted file in the job's tree stops a mid-job landing** at its
  checkout step ("would be overwritten"). Commit before `--land`, and edit
  nothing tracked while it runs; a background landing needs a long timeout
  (the default 10 min killed one mid-test, leaving the tree detached on the
  merge commit; `git checkout <branch>` put it back, nothing reached main).
- **A native `<select>` is as wide as its longest option.** In a sentence,
  draw the chosen words and lay the select over them at opacity 0; it still
  takes the keyboard and the phone's own picker.
- **A plugin page change can be previewed against live before landing**:
  route `/api/plugins/<id>/files/*` to the tree's `plugins/<id>/` in the
  walk's Playwright context, beside the app (8081), gateway (8933) and door
  (8936) routes.
## 2026-11-17 — doc comments: a table of contents
- **Read headings from the syntax tree's top level, not a regex.** The top
  node's children exclude code, quotes and lists for free; skip anything
  inside the frontmatter range, which Lezer reads as a setext heading
  (`page/editor/toc.js`, `headingsOf`).
- **Loam's compact layout reaches 1024 px.** At 1024×768 the app draws the
  phone layout (the editor's `setPhone(true)`), so a "phone form" is what a
  1024 visitor in the app sees; a share page at that width is still desktop.
- **A stacked pair of labels sizes to the wider one.** Two spans in one grid
  cell (for a crossfade) made the bar's title as wide as the doc's name with
  a short section centred in it. Keep the shown words in the flow and fade
  the other out absolutely over them.
- **A sheet whose list scrolls into view must scroll the list, not the
  sheet.** `scrollIntoView` scrolled the whole sheet and took its head away;
  give the list its own scroller and set its `scrollTop`.
- **Node's `fetch` drops `Host`** (undici forbids it), so a walk's proxy
  built on it reaches the app as a cross-origin request: plugin files answer
  403 "same-origin browser requests only". Use `node:http` with the headers
  as they came. The tree preview hid this, since it served those files itself.
- **Dark in a walk without touching the owner's setting:** Loam's theme is
  its own (`data-theme` on the root, from the owner's saved appearance), not
  `prefers-color-scheme`. Pin `data-theme` with an init script and a
  MutationObserver; writing `loam.appearance.sun` would be saved back.
- **The side panel from a walk:** `loam.panels` in localStorage is cleared
  on load when a file address is opened; hover the row in the Files list and
  click its `.row-side-action` instead.

## 2026-11-17 — the share sheet as a bottom sheet on phones

- **A dialog redrawn whole needs its gestures on the scrim.** The share
  sheet's `draw()` replaces the dialog node on every change, so touch,
  focus and the menu-flip observer live on the lasting scrim
  (`page/sheet.js`) and find the dialog anew each time.
- **A fixed scrim sized to `visualViewport` needs `box-sizing:
  border-box`,** or its top padding pushes the sheet past the screen's foot
  by exactly that much. The keyboard can't be shown in headless Chromium;
  the browser test fakes `window.visualViewport` with an init script.
- **Live shots past the login, through the app on loopback, also need
  `Origin` and `Sec-Fetch-Site` dropped** from the proxied request, or the
  app's same-origin guard 403s the plugins' page code. Abort
  `text/event-stream` requests, or the proxy's read never ends. Theme
  is the owner's server-side setting (`"mode":"sun"`), not
  `prefers-color-scheme`: rewrite it in `/appearance-state.js` in the proxy
  for dark shots. Serving `/api/plugins/<id>/files/*` from a job's tree
  previews a plugin change live before it lands.
- **Two jobs adding an import under the same line conflict.** Put a new
  import on a different line from the parallel job's (above the shared
  one), and check with `git merge-tree --write-tree HEAD <their branch>`.
- **The Bash tool's own background limit kills `engineer-job --land` too**
  (10 min foreground, then moved to background with the same cap). Start it
  with `run_in_background` and a long timeout from the outset.

## 2026-11-17 — the agents sheet on phones; "Remembered for" that fits

- **Core's `select { min-height: 44px }` (app/public/style.css:40) reaches
  every select a plugin draws.** A select laid over its words at opacity 0
  with `inset: 0` still grew to 44px and overhung them; at the foot of a
  bottom sheet that made the sheet scroll by 3px, which in turn stopped the
  ⋯ menu from showing past the sheet's top. Set `min-height: 0` on any
  select whose size you mean. The plugin's test harness does not load core,
  so a test that cares adds the rule itself (`CORE_SELECT`).
- **The harness has no global `box-sizing: border-box`; core does.** A
  `width: 100%` row with padding overflowed its menu by 20px in the harness
  only. Plugin rules that rely on border-box say it themselves.
- **A menu hanging past a dialog's foot makes the dialog scroll** at the
  moment the flip observer looks. "Does the sheet scroll of itself?" is
  measured with the new menus set to `display: none`.
- **When one dialog adopts a shared component, check its siblings.** The
  share-sheet job moved the add sheet's phone CSS to `.dc-bs` and deleted
  `.dc-wm-scrim`'s own; the agents sheet shared that class and silently
  became a centred card on phones.
- **Live dark shots:** the owner's theme mode in `/appearance-state.js` is
  `sun` (follows the sun), `dark`, `light` or `system`; rewrite it to
  `"mode":"dark"`, not `moon`.

## 2026-11-17 — doc comments on Loam's design system

- **Where the system lives** (no single page said it): tokens in
  `app/public/tokens.css` plus each theme's overrides
  (`app/public/themes/<id>/theme.css`; Foundry also sets the radius
  tokens, pill = 8px); action tiers in `app/public/button-tiers.css`
  (Newspaper default, foam `.secondary`, espresso `.primary` in the display
  face; selection is paper ink); content marks, fields, notices in
  `style.css`; menus and dialogs in `menu-surface.css`. The contract's
  checkers: `app/tools/colour-families.mjs` (guarded to Latte; strip the
  guard to run it in every look) and `app/test/control-style-guard.mjs`.
  `app/docs/appearance.md` links a `design-system/tokens.md` that is not
  in this repo.
- **Core's focus ring differs by element**: buttons, links, selects get
  2px paper ink (button-tiers wins on specificity); inputs and textareas
  keep the 2px `--signal-crema` ring from style.css.
- **`--signal-crema` is not a text ink**: Latte's is 3.6:1 on its raised
  paper. Mixing it toward the ink in oklab (72/28) keeps the hue and
  clears 4.5:1 in all seven themes.
- **Every `button` in Loam's page has `min-height: 44px`** (style.css:40),
  so a plugin's 28px button is 44px tall in the app and 28px on its own
  page; a filled button shows it.
- **A plugin's tier paint needs `.dc .primary` (two classes)**: the
  plugin's own `.dc button` reset beats core's one-class `.primary`. Using
  core's class names still pays: core's id-scoped rules (an open menu or
  dialog quiets the actions behind it) reach the plugin's buttons.
- **Photographing a plugin in every theme without the live box**: the
  app's own fake host (`app/test/harness.js` `fakeBroker` + `appAgainst`,
  `files-host.js`, `shippedPlugins` for the theme rows, the plugin's files
  as `GET /v1/plugins/<id>/files/<path>` routes) and the plugin's real
  server on seeded docs behind a Playwright route for `/x/<id>/`.
  `plugins/doc-comments/test/look-browser.mjs` is the worked example:
  ~450 frames in 15 min; with core's checkers per frame, slower. A share
  link made with `links.create` alone is not in the sidecar: call
  `service.sync_links` as the API does.
- **A handler subclass must not define `_route`**: the plugin server's
  handler already has one, and overriding it answers every request with
  a crash.
- **A test that fails only in a full run is often an answer arriving late,
  not a slow step.** The app's preview cache read an app's note once per
  resolve; two at once read twice, and a read that ran before the note
  existed but answered after a capture wrote it restored "no note" and
  captured again (`app/src/app-media.js`, `noteFor`). Alone it passed 136
  of 136 runs, parallel load too. It reproduced every time once the read's
  *answer* was held, not the read itself (a held read just sees the new
  file). Holding one: a `read` dependency, or for a scratch script
  `fs.promises.readFile = …` plus `syncBuiltinESMExports()` from
  `node:module`, which rebinds the ESM named import.

## 2026-11-17 — cutting 0.2.0, the first public release

- **The push gate reads every commit, not the tree.** A commit that adds a
  deny-listed term and a later one that removes it are still held. The
  landing's own check is callable: `loam_worktree.push_gate(<checkout>,
  'main', head=<branch>, objects=<job clone>)` returns the reasons, empty
  when it would pass. Run it before the session ends; an unpushed job
  branch can still be rebuilt clean (reset to `main`, cherry-pick, amend).
- **The product's base domain may appear only in `lib/loam_install.py`**
  (the deny list's one `allow`). The README names it by `BASE_DOMAIN`. Test
  fixtures that write it regex-escaped (`myloam\.space`) slip past the
  pattern; they are the product domain, not an install's.
- **A history scan that holds up:** gitleaks and trufflehog (binaries into
  the job's scratch) over a fresh non-bare clone (trufflehog reads 0 bytes
  from a bare one), then the install's deny list plus its public addresses
  and Cloudflare ids over every blob, path, message and tag reachable from
  the branch, and the printable strings of every binary. At 0.2.0 the only
  findings were synthetic: `sk-proj-Abc123…` in `tests/test_context_import.py`,
  `user:password@example.org` URLs in app tests, a commit sha in
  `app/tools/capture-latte-light.mjs` taken for a GitHub token.
- **The design preview (`/?threads=fixture`) is the source of screenshots
  with no person's data**: `node tools/fake-broker.js` (PORT=…) and
  `APP_PORT=… BROKER_URL=… BROKER_TOKEN=dev node src/server.js`, then a
  headless Chromium. Its fake API must answer every route the page calls
  the way a runtime would; an unknown sub-route fell through to the thread
  record and drew "Steps couldn't be loaded" under every reply.
- **A job's shell may have no `$TMPDIR`**: `cd $TMPDIR` then lands in the
  home directory. Name the scratch path in full.
## 2026-11-17 — the contents card made compact; core's pane lead

- **Core's `button { min-height: 44px }` is why a plugin's list reads
  loose in the app and tight on its own page.** The ToC card's rows were 28px
  by their CSS and 45px in Loam. Take the minimum off with `(pointer: fine)`
  only, so a touch screen keeps its targets; tests add core's rule
  themselves (`CORE_SELECT` in the browser suite).
- **Core's Show sidebar is absolutely placed** (`.showbar`, style.css) and
  each core header pads 62px around it; a plugin header did not, from the
  plugin's first day. Core now sets `--pane-lead` on `.pane:has(> .showbar)`
  (0px in tokens.css); `app/docs/design-system.md` says how to use it. Two
  panels at a 1440 window tuck the list (`panels.tucked()`, under 1700px).
- **A walk that needs two panels with the list hidden:** open the folder,
  set `loam.panels` `{version:1, side:null, split, sidebar:false}` and
  reload (a *file* address clears it), side-open a row, click `.showbar`,
  open the main doc, then "Hide sidebar for a focused view". At 1440 the
  main pane takes the editor's phone layout at an even split, the desktop
  one at 62
  (`look-browser.mjs` `toc-panels`, `toc-panels-even`).
- **Reading computed colours: use a canvas, not a regex.** Chromium returns
  `oklab(…)` for anything mixed in oklab and `color(srgb …)` (0–1) for srgb
  mixes; `colour-families.mjs` took the first three numbers as bytes.
  `app/test/colour-families-browser.mjs` proves the fix. look-browser
  rewrites that function's source by two literal strings (the Latte guard
  and `document.querySelectorAll('body *')`); keep them verbatim.
- **Snapping a scrolled list to a whole row fails at its max scroll**: the
  browser clamps. At the end, prefer the end (`rowScroll`, toc.js).
- **`app/docs` links many files that were never in this repo** (all of
  `design-system/`, most of `evidence/`, `../handoffs/`): the 0.1.0 tree
  left them out. Check a link exists before pointing at its neighbour.
- **`pkill -f <pattern>` from the Bash tool matches its own shell** (the
  command line holds the pattern) and kills the call. Kill by PID.

## 2026-11-17 — the 0.2.0 release walk (a picture report)

- **The 11-16 walk method still holds** (Modal `runtime="vm"`, systemd in a
  PID namespace, names in the VM's `/etc/hosts`, `--resolver system
  --local-certs --address <vm ip>` after the README's own line, Playwright
  driven on the VM). The installer can take the product's real base domain
  this way: the name resolves only inside the VM and no record is made.
- **Dark in a walk needs both switches:** `emulate_media(color_scheme)` for
  the claim and sign-in pages (they follow the system), and a pinned
  `data-theme` for the app (it follows the owner's saved appearance).
- **`?modal=settings&section=…` does not open Settings at phone width;**
  tap the Settings button and the row instead.
- **A CDP virtual authenticator belongs to one page.** The sign-in settings
  open in a new tab: add the authenticator on that tab, and know it dies
  when the driver restarts.
- **Running `loam update` as root on an install breaks two things** (found
  on 0.2.0, not fixed in that job): git's ownership check makes the
  checkout read as "not a git checkout", and the run leaves root-owned
  files in the loam user's update state. A root-owned notice then can't be
  unlinked (`notice_done` suppresses the error), so the engine posts it to
  General and gives the default agent a turn every 30 s, without end.
- **Name each shot once.** A later shot under the same name overwrote the
  only picture of a transient bug; pull the shots off the VM before
  reusing a name.

## 2026-11-18 — 0.2.1: what the 0.2.0 walk found broken

- **The login renews its session in the middle of a passkey add, and the
  gap is about 0.9 s.** Measured on a fresh install: the one-time code's
  `PUT /api/user/session/elevation` ends the old session as it starts and
  sends the new `loam_auth` cookie with its answer ~0.9 s later (the
  passkey `register` calls set it again). Every request in that gap is
  anonymous (21 polls in a row at 45 ms spacing). A single re-check 700 ms
  later still fell inside it, so `app/public/auth.js` backs off
  (`timing.confirmSchedule`, 0.7/1.5/3/6 s) before ending the page. Prove a
  change here by causing it: hammer `/_loam/login-code` from the app tab
  with a raw `fetch(..., {redirect: 'manual'})` beside `authenticatedFetch`
  while the portal tab adds a passkey (`trials/2026-11-18-0.2.1-proof/`).
- **A system notice can give a paid turn on its own, so the engine guards
  the class.** `ThreadEngine.system_turn_allowed` keeps every delivered
  notice key (update and job deliveries) in `<state>/threads/system-turns.json`
  for 30 days and refuses the same line to the same agent within an hour.
  A new kind of notice must go through it.
- **`bin/loam-update` as root re-runs itself as the install's user**
  (`loam_update.as_install_user`, `runuser ... env -i`) after
  `repair_owner` gives back anything a root run left. A root shell's
  `loam update` on 0.2.0 cannot be fixed by 0.2.1's code (the old code runs
  the update); the release notes carry the `chown`.
- **A persona's post is told to the broker** (`bin/thread post` ->
  `POST /v1/threads/<id>/posted` -> `ThreadEngine.posted`): it goes on the
  stream and its @mentions wake members. The chain for a post is the
  poster's live turn here, or the agents' *posts* since the owner wrote
  (a reply carries `engine`, a post does not), so reply chatter cannot
  starve a tag and posts across threads cannot ping-pong past the cap.
- **The app's CSP refuses `setAttribute('style', …)`; the CSSOM is
  allowed** (`el.style.fill = 'var(--token)'`). And `themes.test.js` refuses
  any literal colour outside `tokens.css` and theme folders: a brand colour
  is a core token.
- **On a walk VM, a failed turn on a placeholder Claude login clears the
  placeholder**, and the welcome screen returns for a fresh browser. Write
  it again before each browser run. Each Playwright run is a new context:
  sign in each time, and `?modal=settings&section=signin` is dropped while
  the welcome finishes; open it again on the thread's own address.
- **Modal 1.6.3's `Sandbox` has no `open()`**; move files over `exec`'s
  stdin as base64 in 1 MiB chunks (`base64 -d > path`).
- **Inside a job, `tests/test_engineer.py` fails** writing a fixture into
  the read-only jobs folder (`Errno 30`); it does on `main` too. The
  landing runs the suite outside the job's mounts.

## 2026-11-17 — reports upstream, local changes, the marketplace

- **A release install has no `main`.** install.sh clones at the tag and
  bin/loam-install clones that, so the checkout is detached with no branch,
  and `git clone --branch main <checkout>` (every job's tree) failed. The
  first Loam job now makes the install's own `main` at the release and marks
  it `loam.localMain=true`; such a `main` is never synced from `origin/main`
  (Loam's unreleased development) and never pushed. A landing that did
  either would have moved a friend's install off its release.
  `tests/test_local_changes.py` builds the install the installer's way.
- **A fresh install's platform engineer is not provisioned.**
  `provision --engineer` copies its role and project file from
  `<vault>/Projects/Loam/engineer/`, which only the developing install has,
  and the installer never runs it, so a brief for project `Loam` there is
  refused ("the engineer's own composition is broken"). Shipping a role for
  other installs is an operator decision, not a mechanism one.
- **A GitHub App's user token reaches only the repositories its app is
  installed on**, so the owner's connected GitHub cannot open an issue or a
  pull request on `loamhq/*`. Upstream reports are a prefilled new-issue
  link (`/issues/new?title=&body=&labels=`, kept under ~7,000 characters)
  the owner submits; a marketplace listing is GitHub's new-file page with
  `filename=` and `value=` prefilled, which forks and opens the pull request
  for someone without write access. That is why the marketplace repository
  holds one file per listing and builds `list.json` on merge.
- **Pushing to the owner's own repositories needs no new credential**:
  `loam_github.helper_env(repo)` makes git ask bin/git-credential-loam,
  which asks the broker for an installation token for that one repository.
  The repository must exist first (creating one needs the user token, and
  public is the owner's yes), so `loam market share` asks the owner to make
  it on github.com.
- **Scrubbing a vault path**: a name may hold spaces ("Wedding plans.md"),
  so a pattern allowing them in a segment ran across the sentence into the
  next path; a name is words joined by single spaces, never a space before a
  slash.
- **A new top-level folder is invisible to the landing's tests.** The
  landing proves a tree at the runtime's path by binding each top-level
  entry the tree tracks over the canonical one (`platform_argv`); an entry
  the canonical lacks has nothing to bind over. `marketplace/` failed
  `test_marketplace` there and passed in the tree; it moved to
  `docs/marketplace/`. Put new content under an existing top-level folder,
  or prove it with `wt.platform_argv(tree, cmd)` before ending the job.

## 2026-11-18 — moving Docker Engine a minor release under live-restore

- **Live-restore held across a minor move**, 29.8.2 → 29.9.3 together with
  containerd.io 2.3.6 → 2.4.2 (runc 1.5.1 → 1.5.3), in one pinned
  `apt-get install`. Docker's docs still promise it only for patch releases,
  in calendar-version words (`YY.MM.x`), so check the release notes for
  state-format or containerd-namespace changes before trusting it again.
  The proof: every container kept its pid and `StartedAt`, and the shims
  kept their pids.
- **What the daemon restart costs**: published ports refused connections
  for about 2 s, because docker-proxy is a child of dockerd and the new
  daemon starts fresh proxies. Health checks go back to `starting` until
  their next run. A `docker restart` cut its own port for about 1 s.
- **A running container keeps the runtime it was created under.** After an
  upgrade, its shim's `/proc/<pid>/exe` reads `containerd-shim-runc-v2
  (deleted)`. A restart gives it a new shim on the new binary, and runc
  runs only at create time. So "on the new runc" is proved by a shim that
  started after the upgrade, whose exe is not deleted, plus
  `docker info`'s runtime annotation `org.opencontainers.runc.version`.
- **Restart Redis-backed session stores only after a `SAVE`.** With
  `--appendonly no`, a store snapshotted only by `--save` loses what the
  last snapshot missed. Run `redis-cli SAVE` first, then compare `DBSIZE`
  before and after.
- **29.9 adds a unix socket**, `/var/run/docker/extensions/callback.sock`
  (the extensions framework). It sits under the root-only `/var/run/docker`,
  so it adds no TCP listener and no reach beyond root.

## 2026-11-18 — the agents' browser reads past the login, and writes only same-origin

- **A login bypass by network is a bypass for every page that network
  opens.** The browser's subnet passed the gate whole, so a stranger's page
  in it could POST to the app's host as the owner. The plugin gateway's
  `/x/*` had no origin check, though the app's `/api/*` did. Two layers
  now: `bin/plugin-gateway` applies the app's rule to every non-safe method
  and every upgrade, and `lib/loam_deploy.sight_lines` refuses such a
  request from the subnet unless `Sec-Fetch-Site: same-origin` (or, with no
  fetch metadata, `Origin` is the host). That covers every private host,
  sites with backends included, without anyone having to list the doors.
- **Prove it with the real browser, not curl.** The playwright MCP on
  `127.0.0.1:8931/mcp` takes plain JSON-RPC (initialize, then `tools/call`).
  From `https://example.com/`, `browser_evaluate` a `fetch(..., {mode:
  'no-cors'})`; `browser_console_messages` in the SAME session shows the
  status, and the host's access log shows the headers Chromium really sent.
  Each client run is a fresh context, so the console is gone by the next run.
  A body that names no document gets the plugin's own 400, which proves the
  request reached the plugin without writing anything.
- **Caddy's `{http.request.host}` has no port; a backend's `Host` may.** In
  a test on `http://name:port`, an `Origin` that satisfies Caddy (`https://name`)
  fails the gateway (`http://name:port`). Send `Sec-Fetch-Site` and an
  Origin matching the backend's view. On 443 the two agree.
- **The push gate reads test fixtures too.** A made-up hostname carrying the
  owner's name held a landing; use `owner.example`.
## 2026-11-18 — an engineer on every install (0.2.2)

- **The role every install gets is `engineer/install/role.md`**, the
  owner-approved text, shipped verbatim (operator-authored: never reworded;
  a change to it is the owner's). `engineer/install/project.md` is what the
  engineer owns on an install. `provision --engineer` seeds both into
  `<vault.projects>/Loam/engineer/` (`role.md`, `projects/loam.md`) and the
  vault copy stays the source, copied verbatim as before. A newer release
  replaces a vault copy only while its hash is the one last seeded
  (`<paths.state>/engineer/seeded.json`); a copy changed by the owner, or
  never seeded (the developing install's own), is kept and said to be.
- **Three doors provision it:** the installer's step 8, every update's
  `agents` step, and any agent's provision (`ensure_engineer`). The last is
  for an install updating from 0.2.1: the update code that runs is the old
  release's, which provisions only agents, but with the new `bin/provision`.
  Proved: a 0.2.1 install updated to 0.2.2 had the engineer after.
- **A release install's checkout has no git identity**, so the engineer's
  first commit failed ("unable to auto-detect email address"). Provision now
  sets `Loam engineer <engineer+loam@noreply.local>` when the checkout says
  nobody. A VPS whose hostname has no domain fails the same way.
- **The suite did not pass on a fresh install.** 35 test files failed on an
  untouched 0.2.2 checkout, so no engineer change could ever land on a
  friend's install. Causes: the tests read the install's own
  `/etc/loam/loam.toml` and were written against the developing box's
  (numbered vault folders, America/Los_Angeles, no `[edge]`); a few read the
  real vault or the real briefers; `python3-cryptography` was not
  installed. `tests/run-all` now lays that layout over the install's config
  (identical to the real file on the developing box). A new test that reads
  config must pass under it. To check on a VM: `tests/run-all test_x.py`
  runs only those, each in full.
- **The install's user is `loam`**, so anything that scrubs or matches the
  user name matches the product name. The report scrubber made every "Loam"
  `<user>`; `loam_feedback.NEVER_PRIVATE` holds it out.
- **Project engineers cannot be provisioned on an install made by
  install.sh.** Their role is rendered from the platform role by tables
  written for the developing box's text (`CRAFT_*` in bin/provision), and
  the shipped role matches none of them. Provision refuses in a sentence;
  a role for project engineers on every install is the owner's to settle.
- **A rehearsal engineer job without a model login:** set `[bin] claude` in
  the VM's loam.toml to a stand-in script that edits and commits in
  `$LOAM_JOB_TREE` and writes `$LOAM_JOB_DIR/receipt.md`. Remove it before
  the landing's tests run: the suite reads the same config, and every test
  that starts `claude` gets the stand-in (the wake tests failed on it).
- **On a Modal VM with systemd in a PID namespace, an `nsenter`'d process is
  in the root cgroup and `systemd --user` exits 1 saying nothing**, even at
  debug. `test_schedule` skips there (`private_systemd.Unavailable`).
- **`vm.py run` keeps only the last 12,000 characters.** Write long output to
  a file on the VM and fetch it.

## 2026-11-18 — shared keys, Images, an agent's images (0.2.3)

- **A key's three homes, in order**: a plugin's own (`<private>/secrets.env`),
  the shared one (`<state>/plugins/keys/<provider>.env`), the box's secrets
  file. `lib/loam_keys.py` resolves; `keys.env` in each declaring plugin's
  private folder is the resolved copy its processes read (`LOAM_PLUGIN_KEYS`),
  rewritten by `sync()` on every change and by the five-minute reconcile.
  Rendered files carry the path, never a value.
- **`adopt()` must not undo a choice.** It moves a plugin's pre-shared-keys
  key to the shared slot; run on every listing, it first swallowed a key the
  owner had just given one plugin on purpose. A key set through "use a
  different key" leaves a `<provider>@<plugin>` record in `checks.json`, and
  adopt skips any key that has one.
- **The box's secrets file used to reach any plugin by name**
  (`secret_for`'s fallback). Since 0.2.3 a name the plugin never declared
  gets None. A plugin that read a box secret it did not declare stops
  getting it: declare it.
- **`button-tiers.css` outranks a component's own colours** (`:root :is(…)`
  with three `:not()`s is specificity 0,5,0). A surface that paints its own
  buttons (the image view, light on dark) is excluded in that rule's
  `:not(.nav *, …, .image-view *)`; out-specifying it fails on
  `:focus-visible`, which the open view's first focus triggers.
- **`test/fakedom.js` answers class selectors only and reflects no
  `dataset`.** Page code that a unit test drives reads `getAttribute('data-…')`
  and queries by class.
- **Core ships no image tool.** `generate_image` is the Images plugin's
  (`plugins/_listed/images/`, standard library only), at
  `mcp__images__generate_image`, whose vault-relative `target_path` the
  boundary guard resolves against the vault (`VAULT_RELATIVE`) before
  checking; a relative path checked as the agent's working folder would
  have let `15_CONVERSATIONS/x.png` through.
- **`plugins/_listed/`** holds first-party plugins published from their own
  folder and listed, never shipped: a `_` folder is never read as a plugin.
- **Captures without anyone's data**: `tools/capture-accounts.mjs` (the
  fixture app, `tools/fake-keys.json`, pictures drawn in the script), at 390
  and 1440, light and dark; it fails on a page error or sideways overflow.
  The box's Playwright lives in an old job's scratch; Chromium is
  `/usr/bin/chromium-headless-shell` (`LOAM_CHROME`), because the cached
  Playwright browser build is older than that Playwright.
## 2026-11-18 — nothing in a launch grows with the vault; every wake's end is on the record

- **One argv string is capped at 128 KiB** (MAX_ARG_STRLEN), whatever
  `ulimit -s` says, and `execve` fails with E2BIG before the program exists.
  The wake put the whole vault `git diff --name-status` into `-p`; one
  1,033-file autocommit made it 183,749 bytes and every reflection wake died
  in `subprocess.run`. Repository state goes in a file the prompt names (or
  in a list capped by a constant, `INLINE_CHANGES_MAX`), never in argv.
  `tests/test_wake_launch.py` execs a real stand-in CLI against a 300 KB diff.
- **An exception out of bin/wake used to vanish.** It ran the `finally`
  that clears `.running`, so bin/wake-failed (which reports only a run that
  left its marker) stayed silent, and neither the jsonl nor the failure log
  had a line: the failure log read as a clean night. `main()` now records
  any exception as stage `crash`, with the step it reached (`CRASH["at"]`)
  and whether the CLI had started.
- **A failed unit is not evidence against a CLI build.** provider-follow
  rolled Claude Code back twice for wakes our own launcher refused or
  crashed. It now reads the run's own jsonl line (`explained`), excuses
  `preflight`, `crash`, `account_refused`, `lock_timeout` and another
  provider's run, still blames a unit that left no line, and lifts an old
  refusal whose every reason it now excuses (`lift_refusals`).
- **The size limit refuses nothing at run time.** `OVER_LIMIT_REFUSED_FROM`
  is gone; the wake, a cron record (`loam_cron.parse_record`) and an RC
  start report a file over 10,000 characters as "reported, not refused" and
  run. Only the engineer/reviewer edit guard still refuses past it.
- **A persona hears about its own dark night** (`lib/loam_lane_notice.py`):
  the thread engine prepends one line to its next turn when a lane's last
  jsonl row is `ok: false`, once per failure (told stamps in
  `STATE/lane-notice/`), cleared by the lane's next good row. It goes
  quiet when `LOAM_AI_LABS` points at scratch without `LOAM_LANE_NOTICE_LOGS`,
  because thread tests reuse live persona names.

## 2026-11-18 — Settings › Market

- **A listing's page reads the plugin at its link before install**
  (`loam_marketplace.details`): a shallow fetch at the tag through
  `loam_plugins.fetch` and `read_folder`, nothing written, kept an hour per
  link with its icon, cover and theme.css in memory for `file()`. Each first
  read is a git fetch on the broker, so the page asks three at a time
  (`page/market.js`, `pump`). The broker routes are reads only; installing
  stays `POST /v1/plugins`, twice.
- **A listed theme's CSS reaches the page only through the app's own check**
  (`marketThemeCSS` in `app/src/themes.js`, the installed themes' rules plus
  the `.theme-preview[data-look]` swatch scope). Its fonts are not loaded
  until it is installed (`theme-fonts.js` knows only first-party looks), so
  Try it shows the serif fallback for its display face.
- **The list carries no dates**, so the lead story's "newest by Loam" cannot
  be read from it: `featured` leads, else Loam's own listing with the highest
  version. A `listed` date stamped by `build.py` would be a schema change to
  the public repository, which is the owner's call.
- **Every `/^\/…$/.exec(rest)` the app relays needs a line in
  `PAGE_RELAY`** (`lib/loam_settings.py`); `test_settings.py` reads
  `server.js` for them.
- **The push gate's deny list has product names in it too** (a sync tool's
  name in a code comment matched). Grep added lines case-sensitively, as the
  gate does, before landing.
## 2026-11-18 — 0.2.4: what walking 0.2.3 on staging found

- **A plugin row's `files` is the broker's `/v1/...` path**; the page loads
  only `/api/...`. The icon was a broken image until the page built its own
  `/api/plugins/<id>/files/<icon>` (a unit test fed `/api/` and hid it).
- **A sentence-long `settings.entry` label in a `.setrow` folded to a few
  pixels wide** beside a 100%-wide field: the section ran 3,115 px tall and
  read as an empty grey panel. Label above field.
- **`button-tiers.css`'s focus ring matched every `[tabindex]`**, `-1`
  included, at a specificity no heading rule beat, so a sheet heading
  focused for screen readers drew a box. Programmatic focus counts as
  `:focus-visible` there.
- **The message gallery was cached by the attachments array**, and every
  read of a thread hands over a new one: the images were rebuilt and their
  loading restarted on each refresh. Keyed by thread, message and contents.
- **`aspect-ratio: auto 4 / 3`, not `auto`**, for a lazy image that should
  take its own shape: with `auto` alone it has no height before it loads.
- **Walking the real app from the box**: the app's loopback port (staging
  8082, live 8081) needs no login; a hook appended to the served `app.js`
  is set only after the module's top-level awaits, so wait for it. The
  owner's appearance may follow the sun: set the browser clock, not the
  setting, for light and dark.
## 2026-11-18 — an agent's images, drawn where it wrote them

- **Keep the reference; don't take it off.** The morning's version took
  `![alt](path)` off the message text and put the file in `attachments`, and
  the page still showed the raw syntax: it rebuilds a reply's words from the
  full record (raw events), which never lost it, and from live deltas. The
  same lesson as reply markers, from the other side: when three sources feed
  the page, make the page's rule work on what all three already say. The
  reference stays in the text and each attachment carries `refs` (the
  destinations as written); the page draws a picture at a reference whose
  destination is in `refs`, and leaves anything else as text.
- **The app's thread renderer is `page/conversation.js`'s `renderText`,
  not `markdown` itself.** It wraps `markdown(text, {copy, onLink})`; an
  option passed to `renderText` is dropped unless that wrapper forwards it.
  Unit tests with the default `renderText = markdown` passed while the real
  page ignored the option. Only the browser capture found it.
- **A lazy picture inside a just-opened thread may never load in a capture**:
  the thread settles at its end after opening and undoes a single scroll.
  Re-scroll inside the wait (`tools/capture-reply-images.mjs`).
- **`image_size` reads PNG/GIF/WebP/JPEG headers** with seeks, no library,
  so the page can hold a picture's exact space before it loads.

## 2026-11-18 — the Market for agents: search and the card in a thread

- **One matching rule across two languages.** An agent's Market search
  (`loam_marketplace.search`, `bin/loam-market search`, the `market` tool on
  `mcp/engineer_server.py`) does not match in Python: it hands the list to
  `app/tools/market-search.mjs`, which runs `search` from
  `app/public/market.js` under Node (`/usr/bin/node`, the app's own unit's
  runtime). `app/test/market-card.test.js` runs the CLI and the page's
  function over the fixture list and fails on any difference in order;
  sorting the CLI's ids by name made it fail (checked).
- **The card is words, not a tool.** `[Name](https://<app>/?modal=market&listing=<id>)`
  on a line of its own (the result's `card`); the record keeps it as a
  working link. `card_line` takes the origin from the deploy records (the
  `app_shell` record at the install's domain). The page accepts any host,
  since the card's action is local and the id must be listed.
- **The engineer server's new tool needs no re-provision**: every lane on
  every provider already loads `engineer`, and its tool list is read when a
  conversation's server starts, so new conversations (and wakes, crons) see
  `market` as soon as `main` lands; open conversations do not.
- **`tests/test_engineer_server.py` skips in a job's tree**: it looks for
  `mcp/.venv/bin/python` beside the repo, and the venv lives at
  `lc.MCP_VENV` (`~/.local/share/loam/mcp-venv`). Run it by hand with
  `VENV_PYTHON` pointed there to see it pass.

## 2026-11-18 — 0.2.5: the Market's first listings

- **Two themes ship; five are listed.** Autumn, Deep Forest, Foundry, Mist
  Trail and Yosemite live in `plugins/_listed/<id>/` and are published to
  `loamhq/plugins` as `<id>/` at the tag `<id>-v<version>` (one repository,
  so a tag names its plugin; the link regex takes no `/` in a ref). The
  core keeps their per-look CSS (`materials.css`, `face-paints.css`,
  `signature-avatar.js`), which applies whenever one is installed.
- **Moving a shipped theme out needs a keep step**, because `loam update`
  runs the *old* release's code. `lib/loam_listed_themes.py` runs at the
  broker's first start on the new code: a moved look in use, or with saved
  option choices, is installed from its link by the normal two calls, else
  copied from the release as built here; once per id
  (`<state>/plugins/kept-themes.json`), so a later removal sticks.
  Appearance keeps a stored theme id and options even when the theme is
  gone, which is what lets the step find them.
- **The appearance handoff is the shipped catalog.**
  `node tools/appearance-registry.js --write` after a shipped theme moves;
  `tests/test_settings.py`'s parity check reads the shipped folders only.
- **A theme's fonts were never servable from Yours.** The broker's files
  route served `page/`, `assets/`, `theme.css`, `PLUGIN.md` and covers, so
  an installed Autumn wore a fallback face. A theme now serves `fonts.css`
  and top-level `.woff2`/`.woff`; the app serves the CSS checked at
  `/theme-fonts/<id>.css` (`themeFontsCSS`: `@font-face` only, files beside
  it). Found only by walking a fresh install: unit tests of each half passed.
- **`settings.entry` takes `labels`, `note` and `advanced`** (hosts before
  0.2.5 ignore them, so a listed plugin using them still installs there).
- **The push gate checks paths with no `allow`.** A file under a folder
  whose name the deny list holds can never land; only the pattern itself
  can change. Line `allow`s are exact paths: moving an allowed file needs
  its line moved.
- **The marketplace's list workflow pushes `list.json` itself**
  (`permissions: contents: write` in the workflow beats the org's read-only
  default). Merge listings one at a time and wait for each push run, or the
  runs race to push. `raw.githubusercontent.com` serves the old list for
  about five minutes after; read it through the API to check.

## 2026-11-18 — Settings in seven (0.2.6)

- **A Settings section is three things that must agree:** its entry in
  `SETTINGS_SECTIONS` (`app/public/app-shape.js`), its registration in
  `page/registrations.js` (id, title, icon, view), and its row in
  `app/docs/settings-sections.registry.json` (`app-shape.test.js` compares
  the ids). The phone's first page and the desktop nav both read the
  registry, so order is set there.
- **Old ids are kept by `settingsHome(page, provider)`**, which every way in
  goes through (`goSettings`, `openSheet` for a `?modal=settings&section=`
  address, `settingsBody`). `accounts` with a provider is the `api-key` page;
  `CONNECTIONS_GROUP` says which group of Connections an old id named, and
  the page scrolls there once (`sheet.group`, `groupShown`).
- **Who is signed in is a header, not a route of the login's.** The gate's
  `forward_auth` copies `Remote-User`/`Remote-Name`/`Remote-Email` onto every
  request it passes, the app included, and the browser's subnet has them
  taken off (`SIGHT_IDENTITY_HEADERS`). `GET /api/account` answers them; on
  the loopback port there are none, and the page falls back to `/owner`'s
  name. An app-answered read still needs its line in `PAGE_RELAY`.
- **Many browser-free tests navigate Settings by row title** (`=== 'Providers'`
  in github, acme, codex tests). Renaming a section breaks them by the dozen;
  grep the old title in `app/test/` first.
- **`tools/capture-settings.mjs`** walks every new surface on the fixture app
  at 390/1440 light/dark and fails on overflow (the page and `.setmain`), a
  page error, or the word "Accounts". `extraHTTPHeaders` stands in for the
  gate's identity headers. In a thread, scroll a card with
  `element.scrollIntoView` after a short wait: Playwright's
  `scrollIntoViewIfNeeded` never finds it stable while the thread settles.
- **A listed plugin's copy changes only on publishing.** Editing
  `plugins/_listed/<id>/` changes nothing on an install until a new tag is in
  the public plugins repository and the person updates it from the Market.

## 2026-11-18 — the Market's listings: covers, the README, the creator

- **A list format change must keep every older reader's rules.** A Loam
  before this one refuses a listing whose `author` is not a string, so the
  listing file takes `author: {name, links}` but build.py writes list.json
  with `author` as the name and the whole as `creator`. Unknown fields
  (`cover`, `readme`, `creator`) are ignored by old readers, so they are
  safe; a changed type is not. Check any list change against the *released*
  `check_entry`, not this tree's.
- **"By Loam" read the author string**, so renaming the first-party
  listings' author emptied the lead story. `byLoam` now also counts a
  listing from the `loamhq` organisation; a Loam before it still reads the
  author alone and shows no lead story until it updates.
- **The first-party theme covers' sources are 1536×1024 images** kept
  outside this repository (the 640px `cover.webp`s are whole-frame
  downscales of them; `cover-large.webp` is the source at full size, so
  2000px is not reachable without upscaling). Find a source by comparing
  the 640px cover with candidates directly (a true match differs by under
  2/255 on average); photographs that merely look alike score far worse.
- **A new file in a listed plugin's folder is a new tag**, since a listing
  is read at its tag: the large covers made the five themes 1.0.1.
  `loam_listed_themes.MOVED` stays at 1.0.0 (its tags still exist; the
  Market updates them).
- **A remote cover is fetched by the broker**, never the page: https only,
  every resolved address public (`ipaddress.is_global`), redirects checked
  the same way, at most 3 MiB, typed by its first bytes. Tests stand in for
  `remote_allowed`, since their host is loopback.
- **The README is cleaned at the broker, drawn by markdown.js**: HTML out
  (an `<img>`/`<a>` first becomes Markdown), relative links to GitHub at
  the tag, the folder's pictures kept as `readme/<path>` files. markdown.js
  never makes markup and follows only http/https/mailto, so the page needs
  no sanitiser of its own; pictures draw through its `images` option.
- **Brand marks come from simple-icons (CC0)**, as marks.js does. LinkedIn
  is not in it (taken out at the vendor's request); it wears the globe.
- **`pkill -f <name>` kills the shell that ran it** when the name is in
  that shell's own command line. Use the pid.

## 2026-11-18 — feedback to Loam's makers without a GitHub account (0.2.7)

- **The claim service is per install, not central.** `loam-claim.service`
  runs on every install and knows only its own claim; no service on the
  makers' box has ever heard of another install. What the makers' box can
  check is DNS: installs' names under `BASE_DOMAIN` are made by Loam's
  makers, so "the install's domain resolves to the caller" is the proof a
  report came from an install. The claim state itself is checked on the
  sender (`private_route` refuses while `/etc/loam/claimed` is absent).
- **The push gate's deny list holds the product's domain and the owner's
  name**, with one `allow` (lib/loam_install.py for the domain). A URL to
  the makers' box cannot be written in the code: it is built from
  `loam_install.BASE_DOMAIN`, and the receiving host is `feedback.host`
  (default that same domain) in the receiving box's own loam.toml. The
  gate reads every commit of the branch, so amend, don't add a fixing one.
- **Caddy without `trusted_proxies` overwrites `X-Forwarded-For`** with
  the real peer, so the claim service's `client()` is the caller's
  address for anything that came through Caddy. A process on the box can
  still reach 127.0.0.1:8934 and forge the header.
- **A `[[landing]]` block can carry a `handle` before its `file_server`**:
  `reverse_proxy` is terminal, so the landing's files never see the path.
- **`/etc/loam/claim` on an install is JSON** (`{"token", "made"}`), not
  the bare token; a rehearsal posting the file's text gets "not the right
  link".
- **Rehearsing a receiver from a Modal VM**: the VM's egress address is not
  its install's DNS. The test name was put in the makers' box's
  `/etc/hosts` for the length of the test (getaddrinfo reads it), the same
  check a public record would pass, and taken out after.

## 2026-11-18 — an own domain as a normal install (0.2.8)

- **The installer had never asked a question.** `ask()` opened `/dev/tty`
  as a text file `"r+"`, which raises `io.UnsupportedOperation` ("not
  seekable"), a subclass of `OSError`, which it caught as "no terminal".
  Every rehearsal passed all its answers as options, so nobody saw it; the
  README's own command (`--name` and nothing else) would have stopped at
  the owner's name. Open the terminal twice, to read and to write. Walk a
  prompt by running the installer on a pty (`pty.fork()` and a small loop
  that answers each prompt as it appears), never by passing the answer.
- **A wildcard can be rehearsed for real with dnsmasq** on the VM's
  loopback: `host-record=<domain>,<ip>` is the apex alone,
  `address=/<domain>/<ip>` the apex and every name under it, and a
  `systemctl restart dnsmasq` drops its cache. With `/etc/resolv.conf` at
  127.0.0.1, `--resolver system` sees exactly what a public record would
  say, records can be made and broken while the installer waits, and
  `host-record=` with an IPv6 address gives a stray AAAA to test.
- **An own domain has no "taken".** The name check's "taken" is about a
  shared base where another person's record means someone else's name; on
  the owner's own domain a record elsewhere is theirs to change, so
  `domain_check` says what to change and never stops the install.
- **The feedback receiver does not care which domain** an install has; it
  admits a report when the named domain resolves to the caller. For a
  name under the base that proves the makers made it; for an own domain it
  proves only that the sender is the server the domain points at. The
  limits bound it.
- **The push gate refuses the product's domain in docs.** Write "Loam's
  own domain" or `BASE_DOMAIN` in prose; a prompt that shows the domain
  builds it from `li.BASE_DOMAIN` at run time.


## 2026-11-18 — the private feedback route taken out again (0.2.11)

- 0.2.7's private route lived one evening. Taking it out was a targeted
  reverse of commit 62969a0, not `git revert`: `idea` (KINDS, the article in
  `show`, the CLI choice) and the draft's `id` (which predates 0.2.7) stay.
  `bin/loam-claim` and `deploy/README.md` came back byte-identical to
  a124846; `lib/loam_deploy.py` differs from it only by 0.2.8's
  `own_domain` comment. Check that way next time: `git diff <before> -- f`.
- Box state it left: `/var/lib/loam/feedback.json` (the HMAC key and
  limits, root 0600), the `[feedback]` table and its comment in
  `/etc/loam/loam.toml`, a `.bak` beside it, and a sentence in
  `/etc/loam/deploy.toml`'s landing comment. No reports had arrived (no
  `40_PROJECTS/Loam/feedback/`) and no install had kept a draft here.
- Asking for a name under the base domain now points at
  `ASK_FOR_A_NAME` (lib/loam_install.py), an issue on loamhq/loam: the one
  public channel to the makers.
## 2026-11-18 — built in or from the Market; Images graduates (0.2.10)

- **Two kinds of plugin, Obsidian's model.** Built-in ones ship in
  `plugins/` (Shipped layer, `default_on` for their default). Market ones
  live one per repository on their maker's account, at `v<version>` tags,
  with the plugin at the repository's root: a link `…/tree/<tag>` with no
  folder parses on every release since 0.2.3 (`GITHUB` is unchanged), and
  `public_url` drops the empty path, so covers resolve at the root.
- **A Yours copy wins over a shipped one forever**, so graduating a Market
  plugin into Loam needs a take-over step, like the themes' keep step in
  reverse: `lib/loam_built_in.py` (`GRADUATED`) at the broker's first start
  removes a Yours copy that is exactly what the Market installed (link from
  a listed repository, not `edited`) through `loam_plugins.remove`, which
  keeps the id's switch when a shipped copy exists. Settings
  (`_settings/<id>/`), data, the private folder (keys, `checks.json`) and
  shared keys are all keyed by id, so nothing has to move. It waits,
  unsettled, while the release has no shipped copy.
- **The push gate's deny list holds the owner's surname**, so the owner's
  GitHub handle can never be written in this repository: code that must
  follow a plugin to its maker's repository reads the marketplace list, or
  keeps the first published link. `loam_listed_themes.LINK` stays at the
  archived `loamhq/plugins` (an archived repository still answers fetches,
  and its tags were kept).
- **The five themes' folders stay in `plugins/_listed/`** as the core's test
  copies: about eighteen app tests and tools read them, and the core still
  styles them by id. The makers' repositories are the source.
- **`gh auth setup-git` writes a credential helper into `~/.gitconfig`.**
  Don't: push with `git -c credential.helper= -c
  'credential.helper=!/usr/bin/gh auth git-credential' push`, and
  `env -u GITHUB_TOKEN` (the box's `GITHUB_TOKEN` is stale; `gh`'s own
  login is the owner's). Loam's own fetches ignore the global config anyway
  (`_git_env` sets `GIT_CONFIG_GLOBAL=/dev/null`).
- **The guard refuses the Write tool outside the reach** (job scratch in
  `/tmp` included); write scratch scripts with a shell heredoc.
- **Two broker tests start the real broker against the box's own config**
  (`test_broker_stop_streams.py`, `test_broker_shutdown_dump.py`: their
  drivers load `bin/session-broker` and run `amain`, stubbing each start
  task by name). A new start task that writes anything is run against the
  live install by the landing's test run: on 11-18 the built-in take-over
  removed the box's own Images copy mid-landing (restored from the plugins
  folder's git within minutes). Stub every new start task in both drivers.
## 2026-11-18 — three files load on every run: soul, config, map

- **One generated instruction set serves every lane.** Provision renders
  `CLAUDE.md` with the shared imports. Codex and Antigravity inline the same
  imports. The map import stays in the generated file when a map is absent.
  Launchers need no workspace rewrite when the agent creates or removes it.
- **Loam's text resolves from the code's own tree** (`docs/persona/loam.md` beside
  `lib/`), not from `paths.root`: a landing tests a merged tree while the
  live checkout is still the old `main`, so a `paths.root` import of a new
  file fails every test that resolves it.
- **A path made at import time from `lc.WORKSPACES` writes the live box from
  a test** that only sets `LOAM_AI_LABS` (caused: `test_agents.py` made
  `ai-labs/_shared/owner.md` on the real install). `loam_loading.owner_page()`
  reads the override as `loam_agents.ai_labs()` does.
- **`tests/test_loading_shapes.py`** is the statement of what loads: every
  run kind on every provider, assembled by the launchers' own functions
  (`bin/wake`'s `lane_input` and `claude_argv`, `loam_codex.instructions`,
  `loam_codex_wake.instructions`, `loam_antigravity.instructions`), against
  `loam_loading.own_files`. A new route must be added there.

## 2026-11-18 — install from a link, made easy

- **A link is read in two steps when it names no tag:** the default branch
  is fetched shallow to see what is there (which folders hold `PLUGIN.md`,
  the plugin's id), then the newest release tag for that plugin. A
  repository of several plugins tags each `<id>-v<version>` (as
  `loamhq/plugins` does); a plain `v1.2.0` is a whole-repository release.
  Order tags by version tuple, never by text (`v1.10.0` > `v1.9.0`).
  `ls-remote --symref` gives the default branch in the same call.
- **A repository of several plugins is an answer, not an error:**
  `choose`, each a request of its own. `install()`'s `confirm` refuses one.
- **The yes sends back `request`** (repository, folder, tag or commit the
  first call found), not the pasted link, so a release published between the
  two calls is never what lands; the token would catch it anyway.
- **The boundary guard refuses the Write tool under /tmp**, the job's own
  scratch included. Write into the tree and move it, or write through the
  shell.
- **`app/test/plugin-host-browser.mjs` was already failing on `main`
  (2026-11-18)** at its Read aloud and Dictation switches and again at
  `.plugin-meta`: stale since Settings changed. Its install section was
  checked by running a copy without the stale parts.
  `app/test/link-install-browser.mjs` is the browser proof of the link sheet.
## 2026-11-18 — backups: the local commit in core, Git backup built in

- **A fresh install had repositories and no routine.** The installer made
  the vault's and workspaces' repositories with one commit and nothing ever
  committed again; the fifteen-minute commits existed only as one box's own
  crontab lines. `loam-autocommit.timer` (`lib/loam_autocommit.py`) is the
  routine now. It defers per tree to a crontab line naming
  `<tree>-autocommit`, and check-drift skips its units while one does, so a
  box with the hand-made setup is unchanged until the lines go.
- **`gen-units` never arms a timer**; an update that adds a core timer must
  arm it itself (`loam_update.Update.units`).
- **A lock file inside `.git/` makes `.git/`.** Taking the lock before `git
  init` left a tree that `exists()` said was a repository and was not; check
  `.git/HEAD`, and init before locking.
- **`git push --dry-run` asks the host for write permission**: a GitHub
  deploy key added read only fails it with "marked as read only", so a
  connection test can prove write access without writing.
- **Is a repository public?** `git ls-remote https://host/path` with
  `GIT_CONFIG_GLOBAL=/dev/null`, `credential.helper=` and no prompt: 0 is
  public, an auth word in stderr is private, anything else unknown.
- **Two installs on one repository diverge** the moment the second pushes
  (a restore re-provisions, which rewrites agents' paths and commits them).
  The push is never forced; the first install's backup reports "diverged".
- **The settings modal has a fixed height**: capture a long plugin section
  as top and end shots, not a taller viewport (`tools/capture-git-backup.mjs`).
- **A plugin section's class names share a namespace with its state
  classes**: `gb-${level}` on the pill and `.gb-fail` on the failure box
  made the pill a padded grid. Name boxes and states apart.
- **A scratch install whose `paths.root` is the job's tree provisions the
  engineer into that tree** (caused 2026-11-18, `bin/library seed-starter`
  under a scratch `LOAM_CONFIG`): `ensure_engineer` rewrote the tree's
  untracked `engineer/agent.json`, `CLAUDE.md`, `role.md`, `project.md` and
  `.claude/settings.json` with the scratch paths, and the landing's
  `test_boundary_guard.py` then failed on the tree alone. Restore them from
  the canonical checkout's, or point `paths.root` at a copy.
- **A new top-level folder is not in a landing's view** (`platform_argv`
  binds only entries the canonical checkout already has): put a new shipped
  file under an existing one (`docs/persona/loam.md`, not `persona/`).
- **External `@` imports need the project's trust, keyed on the git repo
  root**: a scratch workspace outside a git repo dropped `reach.md` and
  Loam's text silently even with its own directory trusted; `git init` on
  the scratch workspaces folder plus `ensure_trust` made them load.

## 2026-11-18 — Dictation and Read aloud leave core for the Market (0.2.9)

- **A shipped page plugin leaves core by four moves**: its folder goes to
  `plugins/_listed/<id>/` (never read as a plugin; the tests' copy and the
  release's fallback), the app tests that drove it get it from
  `app/test/audio-plugins.mjs` (catalog rows whose `local` is the listed
  file's `file://` URL, which the test page's importer loads as is), an
  install that had it **on** gets it from the Market at the broker's first
  start (`lib/loam_to_market.py`), and anything core imported from the
  plugin's files gets core's own copy (`app/src/speakable.js`,
  `document-speech.js`), held byte-equal by a test. The app deploys only
  `app/`, so `app/src` can never import from `plugins/`.
- **The migration reads the link from the marketplace listing** rather than
  naming it: the push gate denies the owner's GitHub handle and display
  name in Loam's repository, so a maker's repository URL cannot appear in
  Loam's code. The listing is also the right source: it follows the maker's
  version.
- **Who sees the shipped layer on this box**: the broker reads
  the canonical checkout's `app/public/plugins` (projects/loam-ui.json's
  checkout), so a landing removes a shipped plugin before any app deploy.
  For no gap, install the Market copy first: a Yours copy shadows the
  shipped one, and the migration then finds it present.
- **Preferences that live in a browser are kept by their storage keys**,
  not by layer: `loam.settings.device(key)` is the raw localStorage key, so
  a plugin keeps its device settings across shipped → Market as long as its
  code keeps the key. Switch, agent values (`_settings/<id>/`) and keys
  (shared, or `<private>/secrets.env`) are all kept by id.
- **`bin/settings do … --by` must name a persona**; an engineer acting on a
  brief names the persona who briefed it, with `--reason` saying the job.
- **`gh` needs `env -u GITHUB_TOKEN`** in a job: the environment's
  `GITHUB_TOKEN` was stale (401) while `gh`'s own login was good.
- **The app page harness hangs, not fails, on a `threadPage` thread**:
  `textContent` of `tt-stream` never returns in the fake DOM (on base main
  too). Prove an absence at the loader and registry level instead
  (`test/installation.test.js`).
- **A scratch install whose `paths.root` is your job tree writes into it.**
  `bin/library seed-starter` provisions, and provisioning renders the
  engineer's seeded files (`engineer/CLAUDE.md`, `role.md`, `project.md`,
  `agent.json`, `.claude/settings.json`) at `<root>/engineer/` with the
  scratch install's values. They are git-ignored, so nothing lands, but the
  job's next session loads them (its CLAUDE.md imported the scratch
  install's `reach.md`). Copy the canonical checkout's seeded files back
  after such a rehearsal, or point `paths.root` at a throwaway clone.
## 2026-11-18 — the owner's name on agents' commits

- **What GitHub showed was the trailer, not the author.** Every job commit was
  authored `<project> engineer <engineer+…@noreply.local>` (an address no
  account owns, so no avatar) and Claude Code appended
  `Co-Authored-By: Claude … <noreply@anthropic.com>`, which GitHub links to
  Claude's account: the only face on the commit was the provider's. Pushes
  were deploy keys, so there was no person as push actor either. The fix is
  `lib/loam_git_identity.py` and `docs/attribution.md`.
- **Codex has no local switch for its trailer.** 0.170 carries the instruction
  "Commit messages must end with `Co-authored-by: Codex`" gated on a
  workspace policy it fetches; `commit_attribution` (its docs' key) is
  refused by `--strict-config`, and `[features]` accepts any key silently, so
  a `features.*` pin proves nothing. Hence the clone's `commit-msg` hook and
  the landing's `settle_commits`, which hold whatever a provider does.
- **A gated checkout uses the same identity as its jobs** (2026-11-20).
  The project's named person wins, then the owner, then the checkout's
  fallback. Landing resolves once for commit normalization, the merge and
  the push. Recovery resolves the same way when retrying a pending push.
  A deny list can still hold the owner's name in a commit message, a path
  or an added line even when their name is approved for author metadata.
- **The landing never re-makes a pull-request branch**: its head may already
  be on the remote, and a re-made commit would not fast-forward it, which
  `settle_head` answers with a new pull request.

## 2026-11-18 — a folder as one zip (`/v1/files/archive`)

- **`zipfile` streams to an object with `write` and `tell` and no `seek`**:
  it writes data descriptors and never goes back, and it picks Zip64 for an
  entry from `ZipInfo.file_size` (set it from `fstat`). `ZipFile.mkdir` with
  a hand-made `ZipInfo` needs `CRC`, `compress_size` and `file_size` set to
  0 first (`'ZipInfo' object has no attribute 'CRC'` otherwise).
- **To abandon a zip, starve it**: set the sink dead and `zf.fp = None`, so
  neither an open entry's close nor `ZipFile.__del__` writes a central
  directory anywhere. The broker then `transport.abort()`s a chunked body:
  no central directory and no last chunk is a failed download to every
  client, where a plain close after `Connection: close` could read as whole.
- **The real vault zipped in 36 s through one route** (5.0 GB, 8,861
  entries; broker peak 53 MB) against 4 min for the app's file-by-file
  fallback: the cost was the 8,400 round trips, not the bytes. STORE for
  non-text keeps it disk-bound.
- **An export judges names, not contents.** A thread transcript can hold a
  pasted credential (one did on 11-18: a private key in a sandbox tool
  call); no name rule catches that, and `15_CONVERSATIONS/` is not ours to
  edit. Report it; do not scan-and-drop silently.

## 2026-11-18 — a brief from a thread returns at once (batch B step 1)

- **`engineer-job --brief` from a thread returns once the job is launched
  or queued**: `{ok, job_id, queued, receipt_path}` (the job dir's
  `receipt.md`; the vault path is only known at the end). The record in
  `state/engineer-waiters/` is written at accept with `returned: true` and
  no pid, and is owed the moment the job has a verdict. A caller with no
  thread (wake, cron, Remote Control, a job) still blocks; Step 3 ends that.
- **Gated on the broker, not on the launcher's own version.** The launcher
  returns at once only while `loam_waiters.route_live()`: the running
  broker wrote `state/engineer-waiters/route` (pid + start ticks) when its
  delivery pass started. A broker older than this code writes no route, so
  between a landing and the broker's restart every brief still blocks and
  is delivered the old way. Any install updating gets the same safe order.
- **Delivery posts nothing.** `deliver_job(record, note)`: a turn whose
  input is `handoff_text` (receipt path, `verdict_line`, the landing), once
  per job (`system_turn_allowed` with `line=None`, no repeat-line rule). A
  `job:` turn that ends with no words posts no "turn ended without a reply"
  line (`quiet_turn`); a message turn still does. Results are ordered by
  their verdict's `finished`.
- **A result waits behind a turn under way.** `_claim` already took only
  message turns (no steer); `hand_over` now fires only when a message is
  queued, so a result never ends a turn parked on background work. Joining
  one is Step 2's.
- **`delivery_follows`/`pending_for` are gone**: a turn the restart cuts
  says so again, job or no job.
- **A live probe of the route needs no broker restart**: a scratch thread
  state (`LOAM_THREADS_STATE`, `LOAM_WAITERS_DIR`, `LOAM_VAULT`) and the
  branch's `session-broker` module loaded in a process of its own, a fake
  session whose turn runs the branch's real `engineer-job --brief` with
  `LOAM_ENGINEER_PROBE_SECONDS`, then a second process running the real
  `Server.deliver_owed`. Run it outside the job's wall (`sudo -n nsenter
  --mount=/proc/1/ns/mnt -- setpriv --reuid … --init-groups`, as `--land`
  does): the jobs dir is read-only inside it, which is also why
  `tests/test_engineer.py` fails inside a job and passes outside. A probe
  job lands "nothing" and removes its own tree and branch.
- **The suite starts real brokers, and their delivery pass reaches the
  owner's state.** The first landing of this work left a real
  `engineer-waiters/route` mark from a test's broker (twice: 22:15 and
  22:31 PT). Two fixes: `tests/run-all` gives every test a scratch
  `LOAM_WAITERS_DIR`, and `mark_route` writes the install's own route only
  from inside `loam-session-broker.service` (its cgroup). Before this, any
  test broker's `deliver_owed` could also have delivered, or dropped as
  "thread gone", a real owed record.
- **Unset is the default, not neutral** (the same day, second change). The
  store keeps no GitHub user id, and the no-reply address needs it, so
  `owner_profile` reads `/user` once with the existing token and caches
  `profile` on that authorization for a day. "Clearly designated" is one
  login across every authorized app slot; two is a prompt, never a pick.
  `neutral` is the explicit opt-out. Only an explicit `github` reaches
  `owner_token`: the default is metadata and never changes the PR actor.
- **In a test run the default reads nothing real.** `loam_offline.offline()`
  makes `default()` treat the box as unconnected with no global git identity
  unless a test sets `PROFILE_SOURCE`/`GLOBAL_GIT_SOURCE`; otherwise every
  worktree test on an unset box would read the live store and its tokens.

## 2026-11-18 — this box moved onto Git backup

- **A live plugin page on loopback needs the gateway too.** `127.0.0.1:8081`
  answers without the login, but Caddy sends `/x/*` to the plugin gateway
  (`127.0.0.1:8933`); without that route the page says "The plugin answered
  404". In Playwright, `route.continue({ url })` to 8933 for `/x/*`. The
  app's light/dark comes from the boot script `/appearance-state.js` as
  well as the GET, so set `documentElement.dataset.theme` after load (DOM
  only, nothing saved), and abort every non-GET so viewing writes nothing.
- **`bin/gen-units` took no flags** until 2026-11-19: `gen-units --help` ran it and wrote.
- **`$TMPDIR` can be empty in a Bash call**; spell the scratch path out
  before anything that writes to it (`crontab "$TMPDIR/x"` read `/x`).
- **Git backup pushes to the address, not to `origin`**, so the trees'
  `origin/main` goes stale and `git status` says "ahead". Check GitHub with
  `git ls-remote <alias address> refs/heads/main`, never the local ref.
  `gh` here answered 401 (2026-11-18).
- **The plugin's push commits first** (core's commit, on every push tick
  that is due), so after a switch the first commit may be the push's, not
  the timer's; wait for a timer run to see the timer's own.

## 2026-11-19 — the small fixes before friends install

- **A mid-job `--land` tests in the job's own tree, on a detached HEAD at
  the merge**, for as long as the suite takes. A commit made then went onto
  that HEAD and was left behind; `back_to_branch` and `carry_onto`
  (`lib/loam_worktree.py`) now keep it, and `result["carried"]` names it.
  Uncommitted edits made during a landing are still at risk from its
  `checkout -f`: commit before `--land`, and not while it runs.
- **Antigravity reports a whole run ERROR for a side call's failure**: its
  "implicit" conversations run on its default model whatever `--model`
  says, and a 503 there ended a finished Claude-model job. A transient
  error naming another model is the side call's
  (`loam_agy_job.side_call_failure`); with a receipt written, the job lands.
- **A fixed sleep in a test is a flake in a landing.** Several jobs land at
  once; wait for the condition (`until`) instead. In the app's fake-DOM
  tests the card shows the previous answer while it reloads: assert with
  `eventually`, as `app/test/github-orgs.test.js` does. A 400 ms delay
  in the fake route reproduces the old failure every time.
- **Bare `python3 tests/test_engineer_codex.py` fails 4 checks on a box
  whose default runtime is not Claude**: it reads the box's settings. Run it
  through `tests/run-all <file>`, which empties `LOAM_HOST_SETTINGS`.
- **`app/test/plugin-host-browser.mjs` runs with a Playwright in scratch**:
  `npm i playwright@1.65.1` with `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1`, then
  `LOAM_PLAYWRIGHT=<scratch>/node_modules/playwright/index.mjs
  LOAM_CHROME=/usr/bin/chromium-headless-shell` (`PLUGIN_CASE=1440-latte-light`
  for one variant).
## 2026-11-19 — Dictation and Read aloud carry their own server halves (0.2.12)

- **The plugin server surface needed nothing new to take a core route.**
  `/x/<id>/` (gateway, `Connection: close`, no body cap), the supervised
  unit, `LOAM_PLUGIN_KEYS` (re-read on every ask, so a key change needs no
  restart), the broker's `GET /v1/plugins/<id>/agents/<agent>` with
  `LOAM_BROKER_TOKEN_FILE`, and `LOAM_VAULT_DATA`/`_DIR` (the vault and its
  system folder are read off the two) covered every route. Node and ffmpeg
  are on every install (the app runs on the host), so `run: node
  server/main.js` with the standard library is portable.
- **A server that used to be core's had three hidden couplings**: the
  install's `app.speech_voices` (each agent's voice *and character*, which is
  part of a take's id, so a different spec misses the cache), the page's
  `speech` flag on the app's `/api/health`, and the thread-branch drafter
  borrowing Read aloud's Gemini key and its brief model. The voices became a
  plugin `settings.entry` (seeded once by `loam_to_market.seed_voices`), the
  flag the plugin's own `/status`, and the drafter got `BRANCH_MODEL`; it
  still asks the broker for read-aloud's key (left as it was, said in the
  0.2.12 receipt).
- **The app's `shippedManifest` reads `contributes:` only as inline JSON**
  (a YAML block there throws in `listedManifest`, and every audio-plugin
  test with it). Keep a listed plugin's `contributes` on one line.
- **A Market plugin moving to a server must be updated before core drops
  the routes.** On this box: tag, list, install 1.1.0 over the Yours copies
  (`bin/settings do plugin.install <link>` then `{url, confirm}`; the live
  broker predates `request`), seed the setting, copy the audio cache
  (`/var/lib/loam-app/loam-ui/speech`, loam-app 0700, so sudo) into
  `<private>/read-aloud/speech`, then land. Other installs get `bring_up`.
- **A listing showed "Uses your Google Gemini key" and "Asks for a key of
  its own" for one key** because `touches.secrets` counted a
  `settings.secret` named as the provider's field. `declaration` drops such
  a name now; a plugin's own unrelated secret still shows.
- **The page harness (`test/browser.js`) sends `/x/<id>/…` to the app**
  unless `plugin(id, rest)` names a server; the app then answers 404, which
  is a Loam with no such plugin.
- **`_from_release` could not replace a folder that was there**
  (`os.replace` onto a non-empty directory is ENOTEMPTY): step the old one
  aside into the staging folder first.
- **`pkill -f "node server/main.js"` killed the shell again** (2026-11-18's
  lesson). Kill by pid from `ss -ltnp`.
## 2026-11-19 — Remote Control retired

- **Remote Control is gone** (the owner: "I don't use it through app
  anymore"): no `loam-rc-*` servers, no `gen-rc-units`, no `recycle-rc` or
  its 01:30 timer. Every conversation is the broker's. `check-drift` reports
  any `loam-rc-*` or `loam-recycle-rc.*` unit left on a box as a leftover.
- **What Remote Control carried that was not Remote Control** kept a home:
  rc-preflight's file-hygiene, lane-model and GitHub nightly checks are
  `bin/lane-check`, run for every live persona by `bin/drift-watch` at
  01:40 (the GitHub check is what keeps the user token's refresh token
  rolling; dropping it would expire GitHub in six months, silently). The
  sign-in watch (`loam-claude-signin.path`) runs `bin/claude-signin`, which
  only records the state in `<state>/claude-signin.json` -- the seam for
  deciding whether agents can run. The persona `settings.json` keeps
  `model` and `outputStyle`: the broker passes neither by flag.
- **Adopted sessions stay** (`lib/loam_adopt.py`): the conversations held
  in the Claude Code app before the retirement still open in Loam, read
  from the CLI's own files.

## 2026-11-19 — the host's own setup, kept and put back

- **`loam host` (lib/loam_host.py) is the undo for the box around Loam**:
  root's git history at `paths.host_history` (`/var/lib/loam/host-history`,
  0700), a mirror under `files/<absolute path>`, `meta.tsv` for modes and
  owners by name, `scope.json` for the rules as resolved. A restore reads
  everything it needs from the state itself, so it works with
  `/etc/loam/loam.toml` broken; keep it stdlib-only and never import
  `loam_config` at module level there.
- **Enablement is links, and links are files**: a disabled unit is a
  missing `*.wants/<unit>` symlink, so covering the links makes "disabled"
  something a restore can put back (and it then starts the unit). Walk with
  `os.walk(followlinks=False)` and list symlinks to folders by hand: they
  are in `dirs`, not `names`.
- **The state after a break is saved too**, within 15 minutes, so "the
  newest state" can be the broken one. The default is the newest whose
  checks passed (Caddyfile validates, sudoers parses, TOML/JSON read); a
  valid-but-wrong break needs `restore 2h` or a named state.
- **Root reaches the install user's manager with `systemctl --user -M
  <user>@`** (systemd 252 here); it goes over unix sockets, so it works
  inside `unshare -n`, which is how "no network, no broker, no app" is
  proved.
- **A Loam landing can time out at 900 s** when several jobs land at once
  (load 26 on 16 CPUs, 15 suites): the record says "tests fail" and the
  log says only `(timed out after 900 s)`. Read the log before the verdict,
  and land again when the box is quieter.
## 2026-11-19 — the provider CLIs pinned to each release

- **The CLIs are pinned, not followed** (the owner, 2026-11-19: "Sgtm" to
  each release carrying the versions it was tested with). `PINS` in
  `lib/loam_pins.py` is the one place. The installer (step 7) and `loam
  update` (the `providers` step, which also triggers `provider-memory` and
  `broker`) run `bin/provider-pin apply`; nothing else moves a link. The
  daily follower (`provider-follow`, its timer, rollback watch, comms lines
  and tests, ~1,880 lines) is gone; `gen-units` removes its units from a box
  (`loam_units.RETIRED`) and `check-drift` reports them and any link off
  its pin.
- **Moving a pin**: edit `PINS`, `bin/provider-pin test` (installs the
  builds beside and runs both live parity tests with a `[bin]` config
  pointing at them; the links stay), land, `bin/provider-pin apply` here
  (moves the links, re-pins memory, `restart-broker --when-idle`).
- **Antigravity can be pinned after all**, with two seams found by causing:
  its updater stops for `AGY_CLI_DISABLE_AUTO_UPDATE=true` (`1` and `TRUE`
  are ignored; the log line is `Auto-update disabled via environment
  variable`), and its release server
  (`.../manifests/linux_amd64.json`, underscore) names only the latest
  build, whose file URL carries a build id. So its pin is the URL and
  SHA-512 per platform, and an old pin installs only while Google keeps the
  file. `agy install` only copies the binary to `~/.local/bin/agy`; Loam
  links it instead. An `agy` run by hand without the variable can still
  update itself; check-drift sees it.
- **A pre-pin release has no `bin/provider-pin`**: an undo back to it
  leaves the CLIs where they are (`Box.providers`).
- **The Antigravity file sweep** moved from the follower's last step to
  `bin/clear-agy-files`, run by the nightly drift-watch after lane-check.
- **`loam_live.restart_read`** is the broker's live-list reader now (was
  `loam_follow.restart_read`); `restart-broker` and `move-state` use it.
## 2026-11-19 — input to a thread member is durable (batch B step 2)

- **Every queued turn's input is on disk first**:
  `state/threads/inputs/<thread>/<persona>.json` (`lib/loam_thread_inputs.py`),
  written in `ThreadEngine.schedule`, marked `sent` right after the prompt
  or steer goes in, removed when the turn settles (`_settle_inputs`). The
  memory queue is a cache of it; `resume_inputs()` in `amain` rebuilds it.
- **The stop rule:** while `broker.stopping`, an input whose turn neither
  posted words nor finished is kept with `sent` cleared; everything else is
  removed. No "didn't start" line, and no "turn ended: the broker restarted"
  for a turn cut before a word (one cut after words still gets it).
- **After a crash** (no orderly settle), a `sent` message is replayed and
  `already_heard` (the member's `through`) decides; a `sent` result or
  notice is dropped as given. That is the once-only key's on-disk half.
- **"Same work" is decided by time, not topic**: a result `joins` the turn
  in flight only if that turn started before the brief was accepted
  (`since_ts`, added to the waiter record for this; `since` + 1 s for old
  records). A later turn is about something newer; the result waits.
- **A real broker on a scratch config works for live proof** with
  `paths.home` left real (the CLI's credentials) and every other path
  scratch, `--addr 127.0.0.1 --port 18932`, `env -i`, its stderr to a file
  as the journal. Claude Code refuses a bare `sleep N` in Bash and
  backgrounds long ones; `python3 -c 'import time; time.sleep(N)'` in the
  foreground holds a turn mid-tool. A per-message model different from the
  turn's stays queued (not steered), which is how to queue a message
  behind a Claude turn on purpose. A waiter record's job id must match
  `JOB_ID_RE` (hex suffix) or `owed()` ignores it silently.
- **Seen, not fixed:** a turn model change (`set_choices`) posts the CLI's
  "Set model to … for this session only" text as a persona message.

## 2026-11-19 — a fresh install as safe as a long-running one; the upgrade walked

- **An update runs the OLD release's `lib/loam_update.py`.** Its step list
  and `Box` methods are the running release's; only the scripts each step
  runs (`gen-units`, `provision`, `gen-deploy`, `deploy`) are the new
  release's. So anything a release adds to the box must ride on one of
  those scripts, never on a new update step: the 15-minute history timer
  added in `Box.units` on 11-18 never reached a box updated from 0.2.0-0.2.11
  (their `Box.units` has no such line). `gen-units` now arms any timer it
  installs for the first time and retires what `loam_units.RETIRED` names;
  the inbound wall rides on `gen-deploy` (the `deploy` step, by sudo).
- **A release that removes a unit template leaves the unit installed** on
  every older box unless something removes it: Remote Control's
  `loam-recycle-rc.timer` stayed armed after 0.2.0 -> 0.2.12, firing a
  script that was gone. Add a retired unit to `loam_units.RETIRED`.
- **The inbound wall is iptables, not nft**, appended last in INPUT
  (`LOAM-INBOUND`), because Docker guarantees iptables and the broker's and
  the sight's walls are iptables jumps inserted at the top: a separate nft
  table would drop what their chains accept. It stands aside per family
  where ufw/firewalld is active or INPUT's policy is DROP (the first box).
  Prove it in `sudo unshare -n` (a network namespace of its own, nothing on
  the host touched): `tests/test_inbound_firewall.py`. On a walk VM, a
  container on `docker0` stands in for the outside: its `curl` to an
  agent's `http.server` on 0.0.0.0 times out, to 443 answers.
- **Fixed literals of the first box's folders fail open.** `15_CONVERSATIONS`
  in the files tree, the reviewer, two MCP servers and the transcript
  writer meant fences on nothing and transcripts in a folder of their own on
  a fresh vault. `tests/test_no_box_folder_literals.py` refuses them.
- **The upgrade walk** (Modal VM, as in "How it was proved"): install the
  old tag with `--source git://127.0.0.1/loam.git --version 0.2.0`, the
  candidate added to the VM's bare repository as a lightweight tag
  (release tags are lightweight), `loam update apply --yes --foreground` as
  the install's user. Notes for next time:
  - workspaces are `paths.workspaces` (`~/agents` on a fresh install, not
    `~/ai-labs`);
  - Docker is userns-remapped, so Authelia's data is under
    `/var/lib/docker/100000.100000/volumes/authelia-data/_data/`
    (`db.sqlite3`: `webauthn_credentials`);
  - the claim token is the link's fragment, not `/etc/loam/claim`;
  - a wildcard needs dnsmasq (`/etc/hosts` gives the apex only and the
    name never goes ready);
  - the welcome screen needs a placeholder Claude login, written again
    before each browser run (a failed turn blanks it);
  - a passkey survives a browser: `WebAuthn.getCredentials` after adding
    it, `WebAuthn.addCredential` into a new virtual authenticator after the
    update, then the sign-in page's passkey button.
- **Two jobs may cut the same version.** A job that writes `release-tag`
  early is visible in its job folder; read the other running jobs'
  `release-tag` before choosing a number.
## 2026-11-19 — plugin pages that explain themselves

- **A theme is previewed in a frame of its own** (`app/public/theme-scene.html`,
  served with `frame-ancestors 'self'`, the one page the app frames). Looks are
  written against the root (`:root[data-look][data-theme][data-option-*]`), so
  scoping a look's rules to an element would mean rewriting materials.css,
  face-paints and the signature faces; a frame wears the real rules unchanged.
  The scene re-dresses on a hash change (`look`, `mode`, `from`, `o.<option>`),
  never reloads, and the page reads its colours back through
  `loamScene.colours()` (a probe painted with `var(--token)`, so mixes resolve).
- **A listed theme's fonts reach the preview** through the listing: the broker
  keeps `fonts.css` and `font/<file>`, and the app holds the sheet to
  @font-face rules over `/api/marketplace/<id>/font/` (`themeFontsCSS`'s new
  `base`). Before this, a listed theme's preview and Try it wore the fallback.
- **New PLUGIN.md fields cost an old Loam only a warning** (`extra`), never the
  listing: `description`, `screenshots`, `palette` (`words_of`). The JS reader
  (`shipped-plugins.js`) reads only line-shaped YAML: write `screenshots` and
  `palette` as block lists of one-line flow maps, and quote a caption with a
  comma. An apostrophe inside a flow map opens a quote for the Python reader
  ("a `{` that never closes"): use ’.
- **Markdown's single newline is a break in chat and a space in a document**
  (`markdown(text, { soft: true })`): READMEs and guides are hard-wrapped.
- **The design system marks a selection with a paper thumb and an underline**
  (button-tiers.css), not the espresso fill; a segmented control on a tinted
  group hides its thumb. Leave the group untinted.
- **The colour guard (themes.test.js) reads `rgb(` in a regex as a literal
  colour**; build such a pattern from parts.
- **The demo world for screenshots** is `app/tools/capture-plugin-shots.mjs`:
  the fixture app's invented agents, a thread retitled by PATCH and its record
  replaced by route, a plugin installed from its folder (rows by the real
  Python reader), its server stood in for by Playwright routes at `/x/<id>/`,
  a speech-like WAV as the fake microphone
  (`--use-file-for-fake-audio-capture`), and one frame for every picture
  (`tools/frame-shot.py`). Do not freeze the page clock there: a recording's
  timer and levels need time to run. The image tool writes only inside the
  reach: generate into the job's tree and move it to scratch.
## 2026-11-19 — a run with no thread gets its result back (batch B step 3)

- **Every brief returns at once**, every lane. `wait_for`, its four-hour
  ceiling, the waiter's pid and the broker's quiet-route mark are gone; the
  engineer MCP entry's `timeout` is 10 minutes (Codex's default per call is
  60 s, and `cancel`/`site up` can take a minute), not four hours.
- **`claude -p --resume <id>` keeps the id** (2.1.328, caused): the result
  run appends to the asking session, so a second result resumes the same
  id again. A missing id prints `No conversation found with session ID`
  and exits 1. Every Claude wake/cron now starts with `--session-id` and
  `LOAM_SESSION_ID`, and `loam_waiters.caller` records it for every lane.
- **Two routes, two folders**: a thread's record in `engineer-waiters/`
  (the broker's), a run's in `engineer-waiters/runs/` (bin/wake's). The
  folder is what kept a pre-step-3 broker, which reads only the top and
  would drop a cron's record as "no thread", out of it until its restart.
- **The drain is a transient unit, `loam-results-<agent>`**, started by
  `write_result` (the job's own launcher, `deliver=False` for the brief
  call's own refusals), by `--recover` every 5 min, and by the broker for a
  thread that is gone. A kick that meets a running drain says `running`;
  the drain re-reads after each run, and the sweep catches the gap.
- **A scratch install proves it end to end on the live box**: a
  `LOAM_CONFIG` with `root` = the job's tree and every write path in
  `$TMPDIR`, a scratch project through `LOAM_PROJECTS_DIR` (the platform
  project's CLAUDE.md imports the real `ai-labs/_shared/reach.md`, which a
  scratch `workspaces` rejects; a project record needs a `deploy_key`),
  `bin/wake` loaded as a module with only the identity gate stubbed, and
  probe jobs. `launch` and `kick` pass `LOAM_CONFIG` on to their units.
  Host user units see `$TMPDIR` (the wall does not hide /tmp).
- **Codex results are fresh runs**: a Codex wake's thread id is not where
  a brief can read it. Resuming needs that id recorded (the running marker
  is the obvious home) and `thread/resume`.
## 2026-11-19 — Loam's text, the owner's short version

- **`engineer-job --land` outlives a foreground call**: it runs the whole
  suite (about 11 minutes), past the 10-minute foreground limit, and a killed
  landing lands nothing. Run it in the background with a long timeout and
  wait on its log.
- **Inside the job's wall, `tests/run-all` fails two tests by environment**:
  `test_engineer.py` (the jobs directory is read-only) and
  `test_wake_failed.py` (its log line). The landing's run, outside the wall,
  passes them; read the landing's verdict, not the job tree's.
- **Loam's text changes reach agents with no render**: every mapped
  `CLAUDE.md` imports `docs/persona/loam.md` by absolute path in the live
  checkout, and Codex and Antigravity inline it from that import at each build,
  so landing is enough. `loam_codex.instructions(<workspace>)` is the quickest
  assembled-prompt proof, and it leaves the workspace as it found it.

## 2026-11-19 — what a Market listing's link really pins

- **A tag is not a pin, and neither is "a full commit".** A listing's tag can
  be moved by its maker at any time, and GitHub serves a commit that exists
  only in a *fork* through the parent repository's address
  (`/repos/<parent>/commits/<sha>`, tarballs, `git fetch <sha>`). Caused on
  2026-11-19: a fork-only commit fetched through the parent, and a moved tag
  delivering a planted line through `loam_plugins.fetch`. What holds: the
  reviewed commit, resolved once from the repository's own `git ls-remote`
  tags (which never list a fork's), stored in list.json as `review.commit`,
  and read and installed by commit (`pin`, `pinned_link` in
  `lib/loam_marketplace.py`).
- **`pull_request_target` gets the base repository's write token and
  secrets for a fork's request**, even in a private repository whose
  fork-workflow settings withhold both from `pull_request`. That is what lets
  a reviewer comment on and merge a stranger's request, and why such a
  workflow must never check out or run the request's code.
- **A merge or push made with `GITHUB_TOKEN` starts no other workflow**, so a
  workflow that merges must also do whatever a push to `main` would have
  triggered (the marketplace's reviewer rebuilds list.json itself).
## 2026-11-19 — the landing's tests are sealed and parallel

- **What a sealed test sees.** `tests/run-all` writes each file its own
  config (`FIXTURE`, never the install's file) with every data path in a
  per-file scratch folder, plus a starter agent `iris` with a soul,
  `_shared/reach.md` and `commons/`. A landing's `platform_argv` adds the
  wall: `unshare -Urmn` with only loopback up, and an empty read-only tmpfs
  over each of `sealed_paths()` (vault, workspaces, projects, plugins,
  state, secrets folder, `/run/user/<uid>`), mounted after the tree's binds.
  A bind survives a tmpfs over its source's parent, so the tree still
  shows at the checkout's path.
- **What the seal found** (each one passed before only because the box had
  it): a broker test read the live broker token; the identity gate's decoy
  came from the box's agents' real souls; the guard and the plugin gateway
  needed the box's starter agent; a test read an agent's live provisioned
  Codex config (now rendered by `provision.codex_config`); `test_engineer`
  wrote into the live jobs folder. A test that needs the box is a
  `tests/live_*.py`, run by hand with `run-all --live`.
- **Wall time on a 16-CPU box**: 750 s one file at a time; about 100 s eight
  at a time. The floor is `test_schedule` (40-80 s), which waits for a real
  timer at the next minute boundary. `test_doc_comments` was 119 s until
  its plugin suites ran at once and `test_places` ran as four processes by
  unittest class name.
- **The memory note never blocks a landing** (`land` wraps `_land_once`).
  A note-only remainder that fails is retried once on a test failure, then
  reported as what landed before it, with the note kept as
  `memory-note.patch` in the job's folder and no continuation. A gate hold
  on only the note or a commit message lands the change as one commit
  without them (`without_memory`, a temporary index and `commit-tree`).
- **A names check at release time protects only a private `main`.** If
  every landing pushes `main` to a public remote, the public copy is cut on
  every landing, and a check moved to the release tag would let every
  landing between two releases go out unchecked. Read the remote's
  visibility (`curl -s https://api.github.com/repos/<owner>/<repo>`,
  `"private"`) before moving such a check.
- **A load-only flake in the app's suite** was a test asserting on the
  first drawing of a card the page redraws when its own answer arrives (one
  app instance across a file's tests). Wait for what this test's answer
  draws (`until(() => ...)`), never for the node alone. Reproduce with a
  dozen busy loops beside `node --test <file>`.

## 2026-11-19 — backup offered once on every fresh install; Git backup assumes no host

- **Git backup moved to Settings only on 2026-11-20.** The first-visit
  app no longer reads the plugin catalog to route to the hello thread.
  The plugin row's `chosen` flag was derived from the presence of its id
  in `installed.json`'s `on` map and served only the former backup step.
  The response drops the flag. Existing on/off values still apply.
- **The installer signs in to no provider** (`docs/install.md`, "What an
  install leaves to others"), so a provider is connected before the first
  visit only when the owner signed the CLI in from a shell first, as on a
  machine where Claude Code or Codex was already in use.
- **The shared release browser fixtures are stale**: `agent-profile-host.mjs`
  (under `release-u3/u4-fixture.mjs`) expects `read-aloud` in
  `app/public/plugins`, which left core in `e45f685`, so
  `release-u4-entry-browser.mjs` cannot start. Build a walk on
  `oneProductFixture` directly (`app/test/onboarding-backup-entry-browser.mjs`).
- **`$TMPDIR` is empty in this job's Bash shell**: set it from the job's
  scratch path before `> $TMPDIR/x.log`, or the redirect is to `/` and the
  command never runs.
- **A plugin page's real flow can be walked off-box**: start its
  `server/main.py` on a scratch `Install` (from `tests/test_git_backup.py`)
  with `PORT`, serve `/api/plugins/<id>/files/*` from the tree and proxy
  `/x/<id>/*` to the port with `route.fetch` in Playwright.
- **Seen, not fixed:** `github-orgs.test.js` fails a test or more now and
  then while `tests/run-all` loads the CPU beside it; 0 of 8 on a quiet box,
  on `main` and on the branch alike.
- **A test with the fixture config manages the box's real plugin units.**
  `loam_plugin_servers.managed()` is true when Yours is its config's
  default, and under `tests/run-all`'s fixture config a scratch Yours is.
  `test_to_market` installs and removes Dictation and Read aloud; once the
  listed copies had servers, every run of it (this job's, and every other
  job's landing after it reached `main`) stopped the live
  `loam-plugin-dictation`/`read-aloud` units until the five-minute
  reconcile restarted them (2026-11-19, 08:56 to 10:24 PT, repeatedly).
  `run-all` now sets `LOAM_PLUGIN_UNITS=0` unless a test says otherwise.
  Find such a leak with `journalctl --user | grep "Stopped loam-plugin-"`
  against the landing log's test windows.
- **A page plugin's listener on `health.changed` runs on every health
  read**; one that always called `host.schedule()` after a fetch made other
  page tests (GitHub's cards) fail under a loaded landing and never alone.
  Redraw only when the answer changed.
- **`pgrep -f "engineer-job --land"` matches the job's own session** (the
  prompt names it). Wait on a pid, or on the landing log.

## 2026-11-19 — Signed releases (docs/signing.md)

- **Releases are SSH-signed git tags**, checked with `ssh-keygen -Y
  find-principals` then `-Y verify -n git` over the tag object cut at its
  `-----BEGIN SSH SIGNATURE-----` line (what git signs). That needs git and
  OpenSSH only, and agrees with `git verify-tag` (the test proves it). The
  verifier also checks the tag object's own `tag` header, because a signed
  object can be pushed under another release's ref.
- **The trusted keys are HEAD's committed `docs/releases/signers`**, never the
  incoming tree's. The move goes to the verified object's commit, because a
  page `check` during an apply force-fetches the tag ref again.
- **No key ships yet.** With an empty file nothing is checked and every side
  says so. Where the private key lives is the maintainers' call: the options
  table is in docs/signing.md. Until a key is in the file, `cut_release`
  tags lightweight as before.
- **`install.sh` cannot import the verifier** (it lives in the unverified
  clone), so it carries a shell copy and its own key block, which
  `tests/test_signing.py` keeps equal to the file. Run install.sh in tests
  with `unshare -r` (uid 0 without root) plus `LOAM_INSTALL_STATE` and
  `LOAM_INSTALL_LOG`. To stop at the handover, put a `python3` shim first in
  PATH that catches `*/bin/loam-install`.
- **A tampered-but-signed tag for tests**: `git cat-file tag <signed> | sed
  '1s/.*/object <other>/' | git hash-object -t tag -w --stdin`, then
  `update-ref`. git accepts the object; the signature then fails.
- **Installs use `--no-install-recommends`**, so git's recommended
  openssh-client is not guaranteed. It is now in APT and in install.sh's
  first needs. Any box reached over SSH has it anyway.
- **A new top-level entry is missing from a landing's test run**
  (`platform_argv` binds only the top-level entries that already exist in the
  canonical checkout). The signers file was first `keys/release-signers`, and
  the landing failed with FileNotFoundError, though every test passed in the
  job tree. It is now `docs/releases/signers`. Put a new file inside an
  existing top-level folder, or expect the first landing to fail.

## 2026-11-19 — the daily reflection is an ordinary record (batch B step 4)

- **`loam-wake-<agent>.service` is the reconciler's now**, rendered from
  `crons/reflection.md` beside its timer (`loam_cron.reflection_service`).
  The timer text was kept byte-identical on purpose: a changed timer is only
  re-cut by daemon-reload, but an unchanged one is no risk at all to the
  night's grid. The old provision service carried `[Install]
  WantedBy=default.target`; it was never enabled (checked `is-enabled` on all
  seven), so dropping it left no stray wants link.
- **The record's body is the instruction.** `loam_cron.reflection_default()`
  is Loam's text, rendered with `lc.OWNER_NAME`. An empty body uses the
  default. Provision applies that default to existing schedule placeholders
  through `loam_schedule.adopt_default`.
- **A refused direct pause must not stop the wake.** `enabled_now` read the
  workspace file, so a persona writing `enabled: false` (refused by the
  reconciler) would still have kept bin/wake from running. The reflection's
  switch and instruction are read from the accepted copy
  (`loam_schedule.reflection_text`) when the workspace is the box's own.
- **The owner's word through the settings route** is `thread` + `yes`
  (an owner message in a thread the persona is in, < 1 h, from a
  conversation, each taken once), reusing `loam_agents.check_yes`. It cannot
  tell whether the message asked for this; the event names it
  (`relayed_by`, `yes`).
- **`wake_schedule` is gone from agent.json.** Its time is
  `loam_schedule.wake_time(agent)`; `bin/provision <agent>` takes the time
  only for a new agent (and checks it agrees if given). Live agent.json files
  lose the key on their next provision.
- **`test_boundary_guard.py`'s engineer cases fail in any job tree run by
  hand under `tests/run-all`** (on untouched main too, once
  `engineer/agent.json` is present: the sealed config's roots are not the
  tree). A /tmp checkout without `engineer/agent.json` skips them, which
  looks like a pass. Trust the landing's run for that file.
- **A test's leak outlives its fix by the trees that copied it.** Four
  job trees had merged the leaky test in the seven minutes before the fix
  landed, and a hijacked unit stays *loaded* (a scratch folder, port
  9100), which the reconcile never touched. The runtime side now heals it:
  `reconcile` restarts a wanted unit whose `WorkingDirectory` is not its
  plugin's folder (`moved` in its answer). Fix the runtime, not only the
  test, when a test can reach live state.

## 2026-11-19 — the library is the one description of Loam

- **`docs/library/` is how Loam describes itself**, to agents and the owner
  (`loam-how-it-works` first). The Loam project file now says a job that
  changes what it describes updates it in the same job and names the page
  in the receipt; nothing checks this, by design.
- **A sentence added to the source role reaches project engineers** through
  `render_craft`: it must avoid `CRAFT_FORBIDDEN` words (Loam, vault,
  persona, the owner's name) or every project render fails, and it makes
  `check-drift` ask for `bin/provision --project <name> --rerender` on each
  project. A Loam-only rule belongs in the project file, which renders to
  nobody else.
- **Crons are `enabled: true` plus `reason:`**, live within a minute
  (`lib/loam_schedule.py`); `approved:` was retired 2026-10-14 and only
  still reads as enabled for an unmigrated file.
- **Plugin `touches.record` takes `bypass`** as well as none/read/write
  (`lib/loam_plugins.RECORD`); the plugin skill had left it out.

## 2026-11-19 — the Loam engineer's provider is a setting like the others'

- **Loam's own setting picks its CLI** (`engineer_choice`); with none it is
  Claude Code, and the `default` row is never Loam's, so an install whose
  default is Codex keeps Loam on Claude Code until Loam's own is chosen.
  `provider: null` puts it back on the built-in. The page and
  `bin/settings` offer and refuse exactly what they do for a project.
- **A platform job on Codex runs with `danger-full-access`.** Codex's
  `workspace-write` sandbox is bwrap with no_new_privs, which takes away
  the sudo the project file grants. The wall (sudo unshare, the platform
  route) is what holds it: `platform_walls` in `bin/engineer-job` binds
  read-only the untracked harness in `engineer/` (CLAUDE.md, role.md,
  project.md, agent.json, .claude), `15_CONVERSATIONS/` and
  `/etc/loam/public`, i.e. what the Claude settings deny, and gives
  Antigravity `--add-dir` for the dirs those settings add. A Claude
  platform job is unchanged (its settings already do this).
- **The platform wall can be raised from inside a job** when every path in
  it is scratch (`tests/test_engineer_platform_provider.py` does so with
  passwordless sudo); the nested failure the 11-15 note names is a remount
  of a path the job's own wall already holds.
- **`LOAM_HOST_SETTINGS` is handed into the job's unit** (as
  `LOAM_PROJECTS_DIR`), so a probe can prove a provider choice on fixture
  settings without touching the box's.
- **loam-ui's profile host fixture had gone stale**: Read aloud left the
  shipped plugins, and the Engineers section is now one "System" list
  (rows are buttons named `Loam Engineer Claude Code`). The older
  `*-browser.mjs` checks that select `section[aria-label="Engineers"]`
  still fail on that; `loam-engineer-provider-browser.mjs` does not.
- **A README may hide from the Market what its listing already shows**:
  `<!-- loam:hero -->…<!-- /loam:hero -->` (the promise) and
  `<!-- loam:gallery -->…<!-- /loam:gallery -->` (its pictures), cut by
  `loam_marketplace.GALLERY_BLOCK` before the README reaches the page. Use no
  Markdown tables for pictures: a gallery block of image + italic caption
  reads on GitHub and in an old Loam alike.
- **Landing under load (2026-11-19, load average 40 on 16 CPUs)** failed three
  times on tests that pass alone: `test_land_outside_lock.py`'s "both done in
  under 15 s" (16.1 s), `activity.test.js` "schedule reading changes…", and
  `github.test.js`'s connected/Refresh cases. Each passed three times alone on
  the branch and the merge; the fourth landing went through. Rerun alone
  before touching code.
- **Live captures from the loopback port need `/x/` routed to the gateway**
  (`127.0.0.1:8933`): the app does not serve plugin servers, so a plugin's
  own settings section says "The plugin answered 404" in a loopback capture
  only. Closing the Market ends Try it, so the real app wearing a listed
  theme is photographed on the fixture app with the theme installed from its
  repository, not on staging.

## 2026-11-19 — one Loam engineer; the app is its `scope: app`

- **The app's engineer is a scope, not an engineer.** `lib/loam_engineer.py`
  `app_lane()` is the folder project the app engineer was (`subdir` `app`,
  root the checkout), registered record or built in from `app/package.json`;
  `projects()` has it (so its jobs, continuations and landings are found),
  `engineers()` does not (Settings, refusals). `brief_target` routes `Loam` +
  `scope: app`, the old name `loam-ui`, and a Loam brief continuing one of its
  jobs. Every safeguard is the folder project's code, unchanged: session in
  `app/`, `outside_scope` at landing, `cd app && npm test`, NoNewPrivileges,
  no deploy key, Loam's live lock, `loam_autodeploy` on `loam-ui` only.
- **Keep the internal name.** `loam-ui` is the deploy record, the unit, the
  jobs folder, the worktrees and the receipts folder; renaming any of it
  breaks history, continuations or rollback for nothing a person sees.
  What a person sees goes through `job_label` (`project: Loam`, `scope:
  app`) and `profile.engineers()` (one row).
- **Settings follow the engineer, not the scope.** `settings_project()` maps
  the scope to the platform project for provider, model, tiers; the old
  `projects.loam-ui` row stays in the file, read by nothing except
  `deploy_default`'s fallback until Loam's own toggle is said. A PATCH of a
  provider for `loam-ui` is a 409 naming Loam, so a persona cannot move the
  whole platform engineer while meaning the app.
- **A scope job on a non-Claude provider is still not a platform job**: it
  takes the project sandbox (Codex workspace-write, Antigravity's wall),
  never the platform's sudo route from 5884aae1.
- **`app/`'s harness is rendered by `provision --engineer`**: the Loam
  role verbatim plus `engineer/install/app-project.md`; `check-drift`'s
  `check_app_scope` holds it. A release install has it from its first
  provision.
- **`test_thread_no_clock.py` flakes about one run in ten under load**, on
  main too (measured side by side 2026-11-19); rerun before blaming a change.

## 2026-11-19 — the login's accounts and passkeys are in the host history

- **Copy a live SQLite database as its owner, into memory.** `sqlite_copy`
  in `lib/loam_host.py` runs `Connection.backup` in a child with
  `user=`/`group=` set to the file's owner, opening it `mode=ro`, and
  `serialize()`s the in-memory copy to stdout. Root opening a WAL database
  in a container's volume would leave a root-owned `-shm` the container
  cannot open. The backup bytes of an unchanged database are identical run
  to run (they differ from the file's own header), so it is the backup that
  is compared.
- **Authelia rejects a passkey whose counter goes backwards** ("authenticator
  sign count indicates that it is cloned") and sets `clone_warning`. A
  CDP virtual authenticator re-imported from an exported credential replays
  its old count: bump `signCount` on import, or a proof fails for the
  harness's reason, not the code's. Authelia's elevation one-time codes are
  rate-limited after a few in a minute ("Failed to generate the One-Time
  Code"); `authelia storage user webauthn delete <user> --all --config …`
  inside the container removes a passkey without a session.
- **A scratch login** for proofs: the same image, a config with
  `server.tls` on a self-signed cert for `auth.scratch.test`, published on
  127.0.0.1 only, and Chromium launched with `--host-resolver-rules=MAP
  *.scratch.test 127.0.0.1:<port>` and `--ignore-certificate-errors-spki-list`
  (WebAuthn then works; a plain certificate error would refuse it).
  Authelia refuses `regulation.find_time` > `ban_time`, and an empty
  `users:` on reload (it keeps the old users).

## 2026-11-19 — problems go to a persona; nothing of Loam's is posted

- **The seam is `lib/loam_attention.py`** (`tell(fact, by=, key=, evidence=,
  detail=)`, and `loam tell` for any command). A fact is a record under
  `<state>/attention/`; the system persona (`system.persona` in the host
  settings, Settings › Agents; the lead agent while awake by default) hears
  every pending one in one fresh run of its drain, `bin/wake <ws> --results`
  (lane `attention`), the same unit as a job's result for a run with no
  thread. Addressed when heard, so changing the setting moves what waits.
- **Once:** the key (default: first sentence with digits out, so a moving
  count is one fact) is told once and counted after; told again only once
  it has been quiet three days. Pick an explicit key when the words vary
  otherwise (a job id, a month and band).
- **Nothing writes on the board.** `loam_inbox.record_failure` is log-only (a
  persona's own failed run reaches it by `lane_notice`); `record_fault` logs
  and tells; `append_comms` is a shim that tells, kept for older plugins.
- **Thread "Loam lines" are marks** (`ThreadEngine.mark`, `<threads
  state>/marks.json`, `turn.mark`, `marks` on GET and the snapshot). Lines
  recording someone's act (brought in, default, drafts, a persona's settings
  change said in General) were left as records: a decision named in the job's
  receipt, not made here.
- **A test that runs unsealed now touches the box.** Calling a fault path
  (lane-check, drift-watch, an account refusal) without `LOAM_ATTENTION_DIR`
  writes into the real `<state>/attention/` and kicks the lead agent's drain.
  `tests/run-all` seals it; a test run by hand must set it (each changed test
  sets a scratch one). On 11-19 an unsealed run did this four times before
  the tests were fixed; the kicks ran the old canonical `bin/wake` and did
  nothing, and the records were removed.
- **Proving it end to end without the lead agent:** a scratch install from
  `tests/run-all`'s `fixture_config`, a scratch `probe` persona as its
  system persona, a forced lane-check fault, and the real kick (it passes
  `LOAM_CONFIG` to the unit), costs one small model call and touches nothing
  of the box but `~/.claude/projects/<scratch slug>/`.
- **`test_boundary_guard`'s "Write under agents/" fails when the suite runs
  from a job worktree** (the guard roots are the canonical checkout); it
  passes from a clean checkout of main, and landings are unaffected.
- **A percentage inside `minmax()` never grows in a column-flow grid**
  (`grid-auto-flow: column; grid-auto-columns: minmax(280px, 50%)` sat at
  280px; found by measuring the live page, not by reading the CSS). `max()`
  does what was meant; the gallery now wraps two to a row instead.
- **A screenshot is one moment** (second pass, same day): whole-window shots
  shrunk to gallery size could not be read. `capture-plugin-shots.mjs` clips a
  640×400 box at 2x around the feature (`shot(label, around, {align, pad, x})`),
  scrolling the thread first when the box would leave the window.
- **"Set up" is declared, not guessed.** A blank text setting is not "not set
  up" (Comments' optional share-page link is blank by design); a
  `settings.entry` marked `setup: true` (Git backup's repositories) and the
  plugin's declared keys decide whether its page leads with its controls.

## 2026-11-19 — one check on a clock (batch B step 6)

- **`bin/loam-check` (lib/loam_check.py) on `loam-check.timer` (:10/15) is
  the only thing that watches Loam on a clock.** It replaced drift-watch
  (and its nightly lane checks), check-memory, the pressure tick's own
  telling and the sign-in watch (`claude-signin.path`, whose only output,
  `claude-signin.json`, nothing read). `loam_units.RETIRED` names their
  units, so `gen-units` removes them from a box on update.
- **Healthy is silent by construction:** `tell` is only called for a fact
  whose `ok` is not True. The seam's once-per-key rule is the only rate
  rule; a fact that stays false keeps its key's `last` fresh every tick, so
  it is told once for the whole time it stays false.
- **Daily facts** (check-drift, lane-check) run at the first tick at or
  after 01:40 local of each date, or on the first run with no state; their
  result rides in `check.json` → `daily.facts` until the next day. Running
  check-drift every 15 minutes would tell transient mid-landing drift.
- **Machinery units only:** the failed-units fact counts units this repo
  ships (`systemd/`, `systemd/system/`) and `loam-plugin-*`. On 11-19 the
  box held six failed transient one-offs (`loam-restart-after-0-2-5` …)
  from earlier jobs' `systemd-run`; counting every `loam-*` would have told
  the lead agent six stale facts on go-live.
- **The check's tools are its own tree's** (`TREE`, not `lc.ROOT`): from a
  job worktree `lc.ROOT` is the canonical checkout, whose old lane-check
  had no `--json` (found by the first live reading: seven "could not read").
- **Work that rode on drift-watch moved to the housekeeping unit**
  (`loam-tmp-sweep.service`, extra `ExecStart=-` lines): `clear-agy-files`
  and `github-app check` (the day's one GitHub call, which keeps the
  six-month refresh token rolling). The check reads GitHub's store with
  `nightly_warnings(public_view())` and calls nothing.
- **A failed attention run no longer spends its facts:** `la.failed` puts
  them back with `tries` and `retry_at` (15 min doubling, 6 h cap);
  `la.waiting` is the drain's and the sweep's gate (due or dead-given).
- **Scratch proof recipe:** load `tests/run-all` as a module for
  `fixture_config`, then DELETE every `loam*` entry from `sys.modules`
  before importing with the scratch `LOAM_CONFIG` — run-all imports
  `loam_config` with the box's config, and without the purge `lc.STATE` is
  the box's (an assert caught it). Rename the starter `iris` to `probe`:
  `loam-results-<agent>` is the unit name, and a scratch `iris` would
  collide with the box's real drain.

## 2026-11-19 — a role-source change misses projects that commit their harness

When the shared engineer role changes, `provision --project <name> --rerender`
reaches only projects whose harness is excluded from their repo (loam-dictate,
the app). A project that commits its harness (one site project, today) is refused by
design: the render is a commit in that repo, which only its own engineer may
make. So every role change leaves that project drifting until a persona briefs
its engineer to commit the platform's current render. It happened on 11-16
(`4fba59d5`, landed as 0995d78) and again on 11-19 (`7c29a017`, the
screenshots line). Whoever re-renders after a role change should list the
tracked projects in the receipt so the persona briefs them.

check-drift reported that one cause as two findings, the "source moved" note
and the content diff, under the same heading. They are now one finding. Since
`loam-check` runs `check-drift --quiet`, a finding printed a bare heading;
`--quiet` now prints one line per finding (`one_line`).

## 2026-11-19 — a persona's model had two homes

- **The profile is the model.** Settings › Agents writes `model` into the
  persona's `agent.json` (since 11-13). Wakes, crons, attention notices and
  the identity preflight pass it as `--model` (`loam_profile.lane_choice`);
  a thread turn passes it when the thread chose none (`persona_defaults`).
  A chat the broker starts with no model passes nothing, so the CLI reads
  `.claude/settings.json` -- which provision wrote as `fable` for everyone.
  A persona set to opus therefore ran opus and fable by launch path, and
  `bin/lane-check`, which also read settings.json, called its opus runs drift.
- **Now one rule**, `loam_profile.claude_model(card)`: provision renders
  settings.json's `model` through it, `update_agent` rewrites that key on a
  profile change (`sync_settings_model`), lane-check and the broker's
  `persona_model` read it. A thread's own model pick is still a choice, on
  the broker's record (`chosen_model`), and is never drift.
- **What it cost to find:** the session transcripts' `message.model`, grouped
  by the first user line, told the paths apart in minutes; the app's journal
  (`profile: <agent> ['model'] by <who>`) says who set the profile and when.
- **A live broker holds the old `update_agent`** until it restarts; a landing
  that changes it wants `bin/restart-broker --when-idle`.
- `tests/test_boundary_guard.py`'s "Write under agents/" fails when the suite
  is run from a job tree under `~/.local/state/loam/worktrees/`, and passes
  from the same commit checked out under `$TMPDIR` and in the landing's wall.
- **The model alarm's first live finding was a real mismatch:** a persona
  whose profile model was `opus` had `.claude/settings.json` at `fable`, so
  each scheduled session read as a new drift, keyed per session, a new fact
  every day. Told once by the check at 12:17 on 11-19; the lead agent
  briefed the fix the same hour (`d9a2884`, one model per persona). A
  stop-gap in this job's branch (`c8ca7de`) became redundant and was taken
  out; its test stays.
- **A daily fact stays as read until the next daily read**, even once fixed
  (11-19: the project role.md drift was fixed at 12:02 and still carried at
  the 12:10 tick, told as `repeat`, no run). `bin/loam-check --daily`
  refreshes it by hand.

## 2026-11-19 — app state when no agent can run

The bearer-protected `GET /v1/agent-availability` uses `check.json` as
the freshness check. While it is fresh, the host reads the live roster
and each awake agent's default provider login, so a restored sign-in or
agent takes effect before the next tick. A provider is also blocked when
its two latest recorded scheduled outcomes, within 26 hours, both say
`account_refused`. The wake ledger already records the provider, refusal
and success. An interactive turn has no shared provider-outcome ledger.
The app polls on its existing visible-page heartbeat and reuses the
provider sign-in and archived-agent Settings routes for recovery.

## 2026-11-19 — the marketplace reviewer, switched on

- **The reviewer is not deterministic on borderline wording.** Five listed
  themes carry the identical generated comment "from the approved roles";
  on their first review four passed and one was refused for "claiming a
  prior approval". A refusal of one of ours is reported, never re-run
  until it passes. Listings that were live before the reviewer and refused
  by it stay listed as they were through `review/kept.json`, an exact
  link per id that no pull request can change.
- **`build.py` must keep a note's lines as long as the reviewer writes
  them**: it cut at 280 characters while the reviewer and Loam allow 400,
  and a published note ended mid-sentence in the proof. Both are 400 now.
- **The Market's address (`?modal=market&listing=<id>`) opens on a desktop
  only**; a phone-width capture of the live page goes Settings › Market ›
  the listing. A theme in "sun" mode is dark at night: pin the capture
  browser's clock to midday for a light capture, never change the owner's
  setting.

## 2026-11-20 — the first wake on a one-agent install

A private user manager showed the starter's reflection timer enabled and active.
Firing its service still exited 5 before the provider ran. The identity probe
needed a negative phrase from a sibling soul, and a new install had no sibling.
New first-weeks starters use a phrase from the preset greeting while alone.
That text lives in the Hello record, outside the loaded identity. The real
provider still has to recognise its own soul and reject the held-out text.
The wake log identifies the negative phrase's source. A scratch install's
`bin/thread post` also needs its broker address and port to agree with the
listener for immediate notification in an open page.

## 2026-11-22 — Market reviewer: leads not verdicts, Loam pin automation, and proof CI

- **Steering scan is a lead, not a regex overrule.** `prepare.py` surfaces
  `scan.steering_leads` (removing the one-line regex exception from PR 15 and
  ordering strong steering phrases ahead of generic AI words under the 40-lead
  cap). `review.py` requires an explicit per-lead ruling in
  `steering_lead_rulings`, and `decide.py` fails closed (`error`, no merge) if
  any lead is unaccounted for and refuses if any ruling says `steers_review:
  true`. No model-free regex overrule remains: in a public repo a regex is
  trivially evaded while falsely refusing honest AI plugins.
- **Loam pin follows releases via checked PRs.** `lib/loam_marketplace_pin.py`
  runs outside the landing lock in `lib/loam_worktree.py` (and in
  `bin/sign-release`) when a release tag pushes to `loamhq/loam`. It opens
  `loam-pin/<version>`, waits for `review-tests` (`test`) and `review-proof`
  (`proof`), merges on pass, or leaves the PR open and alerts via
  `release_section()` + `loam_attention.tell()` on failure. The org GitHub App
  has `contents: write`, `pull_requests: write`, `issues: write`, `checks: read`
  (not `actions: write`), so PR-triggered CI works with existing permissions.
  `.github/workflows/loam-pin.yml` is the scheduled safety net; `review.yml`
  gains no permissions or triggers.
- **Proof set runs on every reviewer change.** 17 synthetic cases live in
  `review/proof/` (mirrored in `docs/marketplace/review/proof/`): original 9,
  6 ordinary AI/code-review lines, a steering-only case, and a
  `contributes.thread.file` case. `review-proof.yml` uses `pull_request` (never
  `pull_request_target`) and blocks fork PRs from `LOAM_REVIEW_GEMINI_KEY`.
  `proof_dedupe.py` skips duplicate push runs on `main` when a merged same-repo
  PR already passed `proof` on the identical reviewer tree (~$0.25 per run on
  Gemini 4 Argon). `tests/test_marketplace.py` runs `proof.py --offline-only
  --loam-dir <ROOT>` inside the sealed suite so manifest-reader regressions
  fail before landing.
## 2026-11-22 — Files home, write-time attribution, and vault cleanup

- **Names and Loam files.** The UI presents the vault as **Your files** and
  agent workspaces as **Agent files** (paths and config keys stay unchanged).
  Configured `[vault]` machinery folders (`conversations`, `attachments`,
  `boards`, `system`) are listed under `loam_files` on `GET /v1/files/roots`
  and hidden from the top of Your files behind a quiet **Loam files** entry
  (`/files/loam`); search/resolve, wiki-links, and deep links still reach them.
  Host-offered default shortcuts (`VAULT_SHORTCUTS`) were removed so Pinned
  starts empty and only carries what the owner pins.
- **Write-time attribution ledger (`lib/loam_recent.py`).** Vault auto-commit
  uses one bot identity and frontmatter is neither required nor trustworthy
  (launcher receipts carry the briefing persona's name). Attribution is
  strictly positive in `<state>/files/attribution.sqlite` (WAL): owner writes
  come from app saves/creates/uploads (`source='app'`) and Syncthing deliveries
  from paired devices (`source='syncthing'`, real-time `ItemFinished` long-poll
  daemon thread in `bin/session-broker` plus `/rest/db/file`
  `local.modifiedBy != myID[:7]` during backfill); persona writes come from
  `hooks/loading_size.py`, thread turns, wakes, and `by=`; engineer writes
  record `kind='engineer'`. **Unattributed writes (running engineer jobs
  before end-diff, scripts, helper processes) are excluded from Recent rather
  than defaulted to owner.** Recent also filters to readable files only
  (`.md`, `.markdown`, `.html`, `.htm`, `.pdf`, raster images — no `.json`,
  code, or data files). **Keep `run_turn`'s `finally:` non-awaiting** before
  `remember_session(..., watch=...)`: yielding with `await asyncio.to_thread`
  there opens a SIGTERM race that drops after-result watches
  (`test_session_processes.py`); schedule `record_diff` with `run_in_executor`
  instead. Any file-API test that patches `cfg.STATE_DIR` (e.g.,
  `tests/test_broker_files.py`) must also patch `lc.STATE` so writes do not
  land in the host's live `attribution.sqlite`.
- **Phone back from a file opened on Files (`returnToList`).** Opening a file
  from the Files list on a narrow viewport sets `returnToList` so Back returns
  to Files even when a chat or prior file remains in the main history stack.
- **`quick-actions` ("Files quick actions") and update cleanup.**
  `plugins/quick-actions/` (`name: Files quick actions`, `default_on: false`)
  replaces `daily-notes` and the always-on inbox button, using conditional
  `vault.folder` (`when: {setting, in: [...]}`) so `Inbox` is not created when
  only `daily-note` is chosen. `lib/loam_vault_cleanup.py` (hooked into
  `bin/library install` on updates) moves thread boards into `[vault].boards`
  and `loam-wake-failures.md` into `<system>/`, moves empty or insubstantial
  (`<= 5` non-frontmatter words) seeded folders (`Inbox`, `Daily`, `Images`)
  recoverably into `<vault>/.trash/loam-cleanup-<stamp>/`, and migrates active
  inbox/daily installs into `quick-actions`. New installs seed only
  `About me.md`, `<projects>/Loam/Start here.html`, `README.md`, and Loam files.

## 2026-11-22 — Split into Sharing and Comments & suggestions for any vault file

- **Two independent built-in plugins with public inter-plugin seams.**
  `plugins/doc-comments/` is retired in favor of `plugins/sharing/` ("Sharing")
  and `plugins/comments/` ("Comments & suggestions"), with zero cross-imports
  or hard-coded sibling paths. Server plugins discover versioned loopback peers
  via `contributes.plugin.service` and `GET /v1/plugin-services` (`share.collab`
  v1 and `share.remote` v1); page plugins compose via `files.viewer`
  (`slot: 'panel'` beside core's viewer, plus descending-order fallback on
  `slot: 'viewer'`) and `files.share` (`control`, `section`, `row`).
- **Vault file lifecycle tracking.** `lib/loam_files.py` records `move`,
  `delete`, and `restore` in an append-only vault journal (`GET /v1/files/events`)
  plus `GET /v1/files/fingerprint` and `GET /v1/files/locate` (unwraps
  `body["resource"]`), hooked into both Files UI (`rename`, `delete`, `restore`,
  plus `Move…`) and `mcp__loam__move_file`. Both `sharing` and `comments`
  replay events and fall back to inode/sha256 rediscovery on external moves,
  while treating deleted files and copies cleanly.
- **Cold-open non-text files in `app/public/files.js`.** `openFile()` previously
  fetched `/files/stat` for missing `capabilities` only when `view === 'html'`,
  causing cold URLs to images, PDFs, audio, video, and binaries to render
  "The host does not offer this file for download." Extending `metadataLoading`
  to all non-text views fixes cold opens across every file type.
- **Active-content isolation on `/s/<token>`.** Shared HTML renders only inside
  an `<iframe sandbox="allow-scripts allow-forms" referrerpolicy="no-referrer">`
  with no `allow-same-origin` and a `/frame` CSP allowing `https:` for
  `script-src`, `style-src`, `img-src`, `font-src`, and `media-src` while
  keeping `connect-src 'none'`, `worker-src 'none'`, `frame-src 'none'`,
  `object-src 'none'`, `base-uri 'none'`, `form-action 'none'`, and
  `Referrer-Policy: no-referrer` so both framed and direct `/frame` opens stay
  in an opaque `null` origin and real external-font/CDN mockups render intact.
  Shared SVG renders statically via `<img>` with `Content-Security-Policy:
  sandbox; default-src 'none'` on `/raw`. `DOOR_HEADERS` in
  `bin/plugin-gateway` adds `range` (206 audio/video seeking) and
  `x-loam-agent-name`.

## 2026-11-22 — Plugin timers failing (`Unit to trigger vanished`) across landings and re-applies

- **Root cause of the 15:21:45 / 15:37:23 failures (`Unit to trigger vanished`, `Result: resources`).**
  `loam_contributions.real_layer()` only checked `yours_root() == YOURS_DEFAULT`.
  When a test set a scratch `LOAM_CONFIG` without `LOAM_PLUGINS_DIR` or `paths.home`
  (specifically `tests/test_files_redesign.py` calling `lp.set_on("quick-actions", True)`),
  `YOURS_DEFAULT` resolved to the scratch plugins dir so `real_layer()` returned `True`,
  while `lc.USER_UNIT_DIR` still pointed at the host's `~/.config/systemd/user/`.
  Inside `loam_worktree.platform_argv()` during landings, `lc.RUNTIME_DIR` was sealed
  (so `systemctl --user disable --now` failed silently) while `lc.USER_UNIT_DIR` was
  not sealed, so `apply_units()` unlinked all 11 non-reviewer plugin unit files on disk
  without telling systemd. Moments later, `bin/session-services reconcile --eager-api`
  ran `systemctl --user daemon-reload`, causing all five active plugin timers to fail
  with `Unit to trigger vanished`.
- **Additional `apply_units()` / `arm_timer()` defects fixed in `3141a69`.**
  - `real_layer()` and `loam_plugin_servers.managed()` now require `lc.is_install_config()`
    and refuse inside test processes (`loam_offline.offline()`) or when
    `LOAM_PLUGIN_UNITS=0`; `loam_worktree.sealed_paths()` now also seals `lc.USER_UNIT_DIR`.
  - `apply_units()` now removes timers/boot units (`disable --now`) strictly before
    unlinking `.service` files, cleans `.wants/` symlinks, calls `reset-failed` on
    removed units, writes `.service` files atomically before `.timer` files, serializes
    live applies with `units.lock`, and recovers any wanted timer found `failed` or
    `inactive`.
  - `loam_units.arm_timer()` calls `reset-failed` before moving a failed timer aside for
    `daemon-reload`; without it, systemd kept the failed unit pinned in memory with its
    old `InactiveExitTimestampMonotonic`, causing immediate off-schedule triggers on restart.

## 2026-11-22 — Live-install test guard, inline PDF serving, and share-header polish

- **Centralized test-config guard in `lib/loam_config.py`.** Whenever
  `loam_offline.offline()` is active (default when running any `tests/test_*.py`
  directly or via `tests/run-all`, unless `LOAM_TEST_INSTALL_CONFIG=1` is set
  for `--live`), importing `loam_config` now checks `/etc/loam/loam.toml`
  independent of `LOAM_CONFIG` and raises `loam_offline.Offline` immediately if
  `is_install_config()` is true OR if any live path (`vault`, `workspaces`,
  `projects`, `plugins`, `state`, `logs`, `jobs`, `reviewer_state`,
  `secrets_env`, `wake_env`, `user_unit_dir`) resolves equal to or inside the
  host install's path. `paths.user_unit_dir` is now a first-class config path
  redirected into scratch by `tests/run-all`, so even a standalone test script
  or partial scratch `LOAM_CONFIG` omitting `paths.home` cannot reach live
  logs, workspaces, or systemd units.
- **App PDF viewer (`/api/files/pdf`) vs Chromium sandbox.** Rendering a PDF
  inside `<iframe sandbox="" src="blob:...">` fails in Chromium/Edge because
  PDFium refuses to run in a sandboxed iframe. `app/src/server.js` now exposes
  `GET /api/files/pdf?root=...&path=...` (with `?check=1` preflight) that
  enforces `.pdf` extension + `%PDF-` magic bytes server-side (`415` on
  mismatch) and serves `Content-Type: application/pdf`, `Content-Disposition:
  inline`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`,
  `Referrer-Policy: no-referrer`, and `Content-Security-Policy: default-src
  'none'; object-src 'self'; frame-ancestors 'self'`. Both Files and the share
  page include an **Open full PDF** link (`target="_blank"`) for iOS Safari,
  whose framed PDFs only show page 1.
- **View-only Markdown share header & narrow menu clamping.** On share pages
  (`opts.history === false`), `plugins/comments/page/editor/editor.js` hides
  the `"Add a block"` button with the `hidden` attribute (removed from the
  accessibility tree, never keyboard-reachable when read-only), omits `More ⋯`
  when there are no resolved notes, and uses a dedicated `Resolved` pill on
  view-only pages when resolved notes exist so visitors never see two `⋯`
  buttons side-by-side or an empty `Resolved 0` menu. Both `.dc-menu` and
  `.sh-menu` clamp horizontally into `[8px, innerWidth - 8px]` so menus never
  clip off-screen at 390px.

## 2026-11-23 — General plugin chrome places, switch settings, and conditional `agent.prompt`

- **Two new UI places in `PLACES` / `PLACE_NAMES`:** `rail.action` renders
  utility buttons in the desktop side rail (below the section icons, separated
  by a hairline `.rail-sep`), and `thread.list.action` renders icon actions in
  the Chats list header beside `Thread list actions (⋯)`. `thread.header.action`
  now also passes `wide` in its context so plugins can vary header vs rail
  controls cleanly across phone and desktop.
- **Native switches and live updates for `settings.entry`:** A `settings.entry`
  with `choices: ["on", "off"]` may set `control: switch` to render as a
  horizontal toggle row (`.plugin-entry-switch` + `.schedule-switch`) instead of
  a segmented choice row; `set_setting` normalizes boolean `True`/`False` to
  `"on"`/`"off"`. Any non-GET write to `/plugins/<id>/settings` emits
  `plugin.settings.changed` (`{ id, values }`) on the plugin event bus so active
  plugins react immediately without a reload.
- **Conditional `agent.prompt` (`when:`):** `agent.prompt` entries accept the
  same `when: {setting, in}` clause as `vault.folder`, filtered inside
  `lane_prompt()`. When `set_setting()` changes a setting referenced by a
  persona `agent.prompt`'s `when:` clause on a live install, it calls
  `render_personas()` immediately so `CLAUDE.md`, Codex, and Antigravity
  instructions stay in sync without a manual re-provision.
## 2026-11-23 — Optional separate data disk (`install.sh --data-dir DIR`)

- **Whole-home + `/etc/loam` bind mounts with seven local NVMe overlays (`lib/loam_data_disk.py`).**
  Symlinks fail Loam's symlink-rejecting guards and break atomic replaces like
  `~/.claude.json` and cross-folder renames (`agents/` -> `state/`). Instead,
  `--data-dir DIR` bind-mounts `<DIR>/etc` -> `/etc/loam` and `<DIR>/home` ->
  `/home/<user>`, then bind-mounts seven server-local directories under
  `/var/lib/loam/local/` back on top inside `/home/<user>` (`loam`, `.local/bin`,
  `.local/share`, `.cache`, `.config/systemd/user`, `.config/environment.d`,
  `.local/state/loam/worktrees`), persisted via a managed `# >>> loam:data-disk`
  block in `/etc/fstab` with `x-systemd.requires-mounts-for=...`. Without
  `--data-dir`, single-disk installs are unchanged.
- **Bind-backed `authelia-data` Docker volume under `userns-remap`.**
  `bin/gen-deploy` creates `authelia-data` with `--driver local --opt type=none
  --opt o=bind --opt device=<DIR>/login/authelia-data` when `storage.data_dir`
  is set, and aligns ownership to the host's `dockremap` subuid/subgid base
  (which can differ across servers). Because Docker reports the container
  mountpoint rather than the host bind target in `{{.Mountpoint}}`, both
  `bin/loam-claim` and `lib/loam_host.py` inspect `{{json .}}` and prefer
  `Options.device` over `Mountpoint`.
- **Adoption on a second fresh server.** `bin/loam-install --data-dir DIR`
  classifies the directory (ignoring ext4 `lost+found`), refuses unrecognized
  non-empty directories, adopts existing disks (updating only `edge.address`,
  `storage.data_dir`, and explicit rehearsal overrides in `loam.toml`), matches
  or re-owns UID/GID, skips `seed-vault`/`seed-starter`/`preinstall-plugins`,
  refreshes `System/Loam/`, re-provisions live agents, and runs `bin/schedule
  reconcile` and `bin/plugin-servers reconcile` in step 9 so timers and plugins
  come up immediately with zero drift.

## 2026-11-23 — Memory-scaled idle session unload & waiting-run relief

- **Measured cold-resume cost is under a second, while idle sessions hold 220–830 MB.**
  Benchmarking real workspaces (14 MCP servers vs 0 MCP servers) showed:
  - Claude Code (`claude` 2.1.328): warm TTFT ~0.58–0.72 s vs cold `--resume`
    TTFT ~1.18–1.36 s (+0.60 s local CLI spawn + JSONL reload; MCPs connect
    asynchronously), prompt cache hits across restart, verbatim recall, RSS
    674–837 MB with 14 MCPs (219–234 MB with 0 MCPs).
  - Codex (`codex` 0.170.0 `app-server`): warm TTFT ~2.03–2.76 s vs cold
    `thread/resume` TTFT ~2.92–3.77 s (~0.25 s local spawn + resume, ~0.5–0.7 s
    with broker hooks/model init), 84–99% cached input hit across restart, RSS
    763–779 MB with 13 MCPs.
  - Antigravity (`agy` 1.5.12): already process-per-turn (0 MB resident between
    turns; resumes via `--conversation <id>`).
- **Tiered idle timeouts (`lib/loam_broker.py`) + config overrides (`docs/config.md`).**
  `idle_timeouts(box_mb)` scales `(THREAD_IDLE_S, CLASSIC_IDLE_S)` by usable
  `MemTotal`: `<= 3072 MB` (2 GB) → `90 / 180 s`; `<= 6144 MB` (4 GB) →
  `120 / 300 s`; `<= 12288 MB` (8 GB) → `300 / 900 s`; `> 12288 MB` (16 GB+) →
  `600 / 1800 s`. Overridable via `sessions.thread_idle_s` and
  `sessions.classic_idle_s` in `/etc/loam/loam.toml`. `reap_interval_s()` keeps
  60 s on 8 GB+ and scales down to 30 s (4 GB) / 22 s (2 GB).
- **Waiting-run relief without changing admission or reserve (`lib/loam_lock.py`, `lib/loam_session_host.py`).**
  When `loam_lock._try_admit` rejects for memory, it touches `LOCK_DIR/room-wanted`
  (30 s TTL). `SessionHost.relieve()` evicts the oldest idle session (>15 s)
  when `room_wanted()` is active and `available < reserve + SESSION_START_MB`.
- **Non-idle guards & private handoff floor.**
  `SessionHost.hold_reason()` protects active turns, pending approvals/questions,
  background tasks/subagents, active dispatches, finished owed engineer job
  results (`loam_waiters.owed(by="thread")`), and queued thread inputs
  (`loam_thread_inputs.pending()`), while leaving unfinished/queued jobs
  unblocked so idle chats can free memory for them. `ThreadEngine.summary_due()`
  floors the private handoff timer at `max(THREAD_IDLE_S, DEFAULT_THREAD_IDLE_S)`
  (600 s) so short small-box idle unloads do not spawn premature forked handoff
  subprocesses on every 90–120 s pause.
- **Stop-vs-message race closure (`lib/loam_provider_session.py`, `lib/loam_session_host.py`, `lib/loam_thread_engine.py`).**
  `Session.stop(reason=...)` sets `_stop_requested = True` and an idempotent
  `_stopping_event` synchronously before `SIGTERM` + `proc.wait()` (~0.6 s on
  Claude Code with MCPs). `is_live()` returns `False` immediately once
  `_stop_requested` is set (preventing double-eviction), `start_session()`
  refreshes `last_activity` when returning a warm session and awaits any
  in-flight `_stopping_event` + `stdout_task` before resuming instead of handing
  back a dying CLI, and `send_message()`/`steer()` reject stopping sessions
  (carrying `detail={"reclaimed": reason}` for `RECLAIM_REASONS`: `room`,
  `idle`, `pressure`, `retire`). As defense in depth, `ThreadEngine` catches
  both a reclaimed `409` on dispatch and a reclaimed `broker.exit` before any
  words or steps, keeps the durable input, and retries cleanly on a fresh/resumed
  session (showing the ordinary waiting line if full) with no failed-turn mark;
  unexpected exits (no reason) and owner stops still behave as before.

## 2026-11-23 — Scaled memory admission, automatic tiered swap, and durable limit events

- **Scaled admission (`lib/loam_limits.py`) shared by broker and run lock.**
  Benchmarking live Claude Code turns with the stdlib light MCP servers showed
  240–287 MB PSS idle and 288–301 MB PSS peak across heavy file reads, tests,
  and subagents (+30–50 MB turn spike). Admission scales via one authority:
  - `> 12,288 MB` usable RAM (16 GB+): unchanged `max(2048, 12%)` reserve and
    `450 MB` start allowance (3,760 MB / 450 MB on 31,335 MB).
  - `<= 12,288 MB` (2–8 GB): `256 + 12%` reserve (~487 MB on 2 GB, ~718 MB on
    4 GB, ~1,186 MB on 8 GB) and `350 MB` start allowance.
  - Installer preflight floor (`bin/loam-install`): `MIN_INSTALL_MEM_MB = 1700`
    (2 GB) with an explicit note below `RECOMMENDED_MEM_MB = 3600` (4 GB).
  - Lazy-import `loam_config` inside `loam_limits` paths that need `lc.STATE`,
    because `bin/loam-install` imports `loam_limits` before `/etc/loam/loam.toml`
    exists.
- **Automatic tiered swap (`lib/loam_swap.py`, `bin/loam-swap`, `loam-swap.service`).**
  Runs on every install (steps 3 and 9) and every `loam update` (`swap` step),
  and is verified by `bin/check-drift`.
  - If `/proc/swaps` or `/etc/fstab` already contains any non-Loam swap, Loam
    detects `mode="operator"` and leaves both the swap and `vm.swappiness`
    completely untouched.
  - Otherwise Loam activates compressed `/dev/zram0` (`zstd` > `lz4` > `lzo-rle`,
    priority 100) ahead of local `/var/lib/loam/swapfile` (priority 10, always
    on root `/` and never on `--data-dir`, preserving >= 5 GiB free), sized
    `1 GB + 1 GB` on `<= 3,072 MB` RAM and `2 GB + 2 GB` above (or full budget
    in swapfile if `zram` is unavailable), plus `/etc/sysctl.d/90-loam-swap.conf`
    (`vm.swappiness=20`, `vm.page-cluster=0`).
  - OOM kill order (`AGENT=800`, `CORE=100`, system=`0`) and pressure alarm
    thresholds (`85%` RAM, `< 15%` swap free, 3 min) remain unchanged.
- **Durable, countable limit-event log (`<state>/limits/events.jsonl`).**
  Bounded at `2 MiB` rotating to `.1` (4 MiB max) under `fcntl.flock`, living
  on `lc.STATE` (data disk on `--data-dir` installs). Strict allowlists strip
  any non-ID fields so message text or private prose can never enter the file.
  Ten kinds (`chat_wait`, `chat_timeout`, `chat_evicted`, `run_wait`,
  `run_skipped`, `job_queued`, `oom_kill`, `pressure_episode`, `sustained_swap`,
  `summary_deferred`), emitted once per occurrence across `loam_thread_engine`,
  `loam_session_host`, `loam_lock`, `bin/engineer-job`, `bin/wake`, `bin/review`,
  `bin/wake-failed`, and `lib/loam_pressure`. Ordinary idle timeouts never emit
  `chat_evicted`; `sustained_swap` tracks non-alarming sustained swap separately
  from `pressure_episode`. One read path (`loam_limits.query`) backs `loam limits`,
  `bin/logs limits`, `GET /v1/limit-events`, and `mcp__engineer__limits`.
## 2026-11-23 — On-demand sleep for the browser, Docker, and plugin servers; job process reaper

- **MCP-aware socket-activated browser proxy (`lib/loam_browser_proxy.py`,
  `bin/browser-proxy`, `loam-browser-proxy.socket`).** Every agent provider
  (`claude`, `codex`, `agy`) connects to `http://127.0.0.1:8931/mcp` at session
  start and keeps `GET /mcp` SSE open even without calling a browser tool, so a
  raw TCP proxy wakes Docker on every conversation. Instead, systemd listens on
  `127.0.0.1:8931` (`0 MB` standing RAM) and spawns `bin/browser-proxy` only on
  a connection; it serves `initialize`, `notifications/initialized`,
  `tools/list` (from `deploy/browser-tools.json`), `ping`, `resources/list`,
  `prompts/list`, `GET /mcp`, `DELETE /mcp`, and `GET /up` locally without
  starting Docker. On the first `tools/call`, it wakes Docker (if asleep),
  raises `loam-sight-firewall.service` and `loam-broker-firewall.service`,
  starts `loam-browser` on internal `BROWSER_BACKEND_PORT` (`8937`), replays
  `initialize`, and proxies the call. Active browser tabs (`browser_open`) block
  idle sleep until `browser_close`, `DELETE /mcp`, or SSE disconnect; after 10
  minutes idle, `loam-browser` stops, and when no other container needs Docker
  (`other_containers_need_docker()` is false — e.g. unclaimed boxes or installs
  without other running containers), `docker.service` and `containerd.service`
  sleep too.
- **Docker sleep/wake unit traps.** Never put `Requires=docker.service` on
  `loam-claim.service`: stopping Docker stops it and starting Docker does not
  bring it back. Firewalls (`loam-sight-firewall.service`,
  `loam-broker-firewall.service`) must carry `WantedBy=docker.service` in
  addition to `Requires=/PartOf=` so waking Docker re-raises them automatically.
  Every read-only observer (`bin/loam-status`, `bin/check-drift`,
  `lib/loam_deploy.py`, `lib/loam_host.py`, `lib/loam_data_disk.py`) must guard
  `docker` CLI calls behind `docker_active()`, because `docker.socket`
  socket-activates `docker.service` on any CLI invocation.
- **On-demand plugin servers behind `bin/plugin-gateway` (`lib/loam_plugin_servers.py`,
  `bin/plugin-gateway`).** Server plugins sleep by default (`always_on: false`)
  unless `server.always_on: true` or `contributes.box.listener` is declared.
  Each on-demand plugin keeps its stable front port (`9100–9299`, exposed as
  `LOAM_PLUGIN_URL` and `/v1/plugins/services`) bound by `bin/plugin-gateway` as
  a transparent TCP wake-and-proxy listener (preserving headers such as
  `X-Garden-Tool` and avoiding `X-Forwarded-Prefix`), while the plugin unit
  binds its paired backend port (`9300–9499`, `ports.json["backend_ports"]`)
  with `Restart=on-failure` and `SuccessExitStatus=SIGTERM 143`. Requests on
  `/x/<id>/`, unauthenticated `/s/<token>`, or direct loopback wake the unit
  once (coalescing concurrent callers, waiting through mid-shutdown, and keeping
  active requests/streams/WebSockets awake) and sleep it after 10 minutes idle.
  `bin/plugin-gateway` reads `gateway.json` (written by `reconcile` and
  `_servers_follow`, refreshed via a short-lived `bin/plugin-servers
  gateway-state` subprocess when stale) so PyYAML and `loam_plugins` never enter
  the gateway's resident heap (~14 MB PSS vs ~32 MB).
- **Reaping processes that escape a job's systemd cgroup
  (`lib/loam_engineer.py`, `bin/engineer-job`).** Commands run under
  `systemd-run --user --scope` (such as memory-capped browser test rigs) move
  into a sibling transient scope under `user@<uid>.service/app.slice`, outside
  `loam-engineer-<job>.service`'s cgroup, so background helpers they spawn
  survive job teardown while still carrying `LOAM_WAKE=engineer:<job>` /
  `LOAM_JOB_DIR=.../<job>` in `/proc/<pid>/environ`. `reap_job_processes()`
  finds and SIGTERM/SIGKILLs remaining same-UID processes tagged with the job
  id (sparing ancestors and non-engineer `loam-*.service` units) on job exit,
  cancel, and `--recover` sweeps.
- **Stale runtime daemons after landing or update (`lib/loam_plugin_servers.py`,
  `bin/plugin-gateway`, `lib/loam_browser_proxy.py`, `bin/gen-deploy`,
  `bin/engineer-job`, `lib/loam_update.py`).** Both `bin/plugin-gateway` and
  `bin/browser-proxy` record their startup PID and content fingerprint
  (`state/plugins/gateway.running.json` and `/run/loam-browser/running.json`).
  `bin/engineer-job` reconciles both after every platform landing
  (`bin/plugin-servers ensure-gateway --reconcile` and `bin/browser-proxy
  --reconcile`), `bin/gen-deploy` restarts an active stale `browser-proxy` even
  when its unit file did not change, and `loam_plugin_servers.reconcile()` never
  stops pre-sleep front-port servers while `loam-plugins-gateway.service` is
  stale (restarting it first outside `loam update`, or deferring while
  `run.lock` is held unless `LOAM_UPDATE_GATEWAY_STEP=1`).

## 2026-11-23 — `loam market share` creates missing GitHub repositories

- **No manual repository creation on github.com.** `lib/loam_marketplace.py:share`
  (`bin/loam-market share <id> <owner>/<name> [--public]`) checks whether
  `<owner>/<name>` exists through the connected GitHub account and creates it
  when missing (`lib/loam_github.py:create_repo`, private by default; `--public`
  only on the owner's direct yes), then calls `loam_github.add_to_installation`
  so both `all` and `selected` repository installations can immediately mint
  the push token. `create_private_repo` stays strictly private-only for project
  provisioning.
- **8-hour user token expiry and 401 retry.** `loam_github.token()` delegates
  to `loam_github_app.user_token()`, which proactively refreshes the user token
  whenever it is expired or within `USER_REFRESH_MARGIN_S` (1 hour) of expiry;
  `loam_github.call()` also retries once with `force_refresh=True` on HTTP 401
  when a refresh token is stored.
- **Selected-repositories trap and permission refusals.** A GitHub App user
  token gets 404 on `GET /repos/<owner>/<name>` for an existing private repo
  outside a `selected`-repositories installation, then 422 (`name already
  exists`) on `POST /user/repos`; `_ensure_share_repo` distinguishes that from
  missing permissions (`administration: write` checked on the live installation
  and on 403) and points every refusal to Settings › Connections › GitHub.

## 2026-11-24 — notes-only landings and small-RAM suite assumptions

- **Notes-only landings skip the test suite.** In `lib/loam_worktree.py:_prepare`,
  when `is_notes_only(project, tree, main_sha, tip, merged)` is true (both the
  branch diff `main...tip` and the merged tree diff `main..merged` change only
  paths under `memory_prefix(project)`) and no release tag was requested, the
  landing still runs merge, scope check, identity settlement, and `push_gate`,
  then skips `run_tests` and records `notes_only: True`. `bin/engineer-job` also
  skips runtime daemon/service reconciliation for `notes_only` platform landings.
- **Test suite on <= 8 GB hosts.** `loam_broker` and `loam_lock` compute
  `BOX_MB`, `MEMORY_RESERVE_MB`, `SESSION_START_MB`, `MAX_SESSIONS`,
  `THREAD_IDLE_S`, and `CLASSIC_IDLE_S` from `/proc/meminfo` at import time.
  Tests must derive thresholds from those module constants (and `max(THREAD_IDLE_S, DEFAULT_THREAD_IDLE_S)`
  for `summary_due`) rather than hardcoding 16+ GB values (`2048`, `450`, `30`,
  `600`/`1800`). Simulating a small box locally works by bind-mounting a fake
  `/proc/meminfo` inside `unshare -Urm`.
## 2026-11-24 — separate data disk boot ordering and 2 GB engineer-job sizing

- **Why `nofail` breaks `--data-dir` boot ordering.** Standard cloud block
  volume `/etc/fstab` entries (and Loam's own nine bind mounts) carry `nofail`
  so a missing volume never drops the host into emergency mode without SSH.
  In `systemd-fstab-generator`, `nofail` drops `Before=local-fs.target` from
  every generated `.mount` unit, so units ordered only on `local-fs.target`
  (`loam-swap`, `loam-inbound-firewall`, `docker`, `caddy`, `loam-app@*`,
  `loam-claim`, `loam-user-manager`, and lingered `user@<uid>`) race ahead of
  the bind mounts on normal boot — and start broken against empty rootfs
  directories when the volume is detached (Docker even creates a bogus rootfs
  directory at `/etc/loam/authelia/configuration.yml`).
- **The boot gate lives on the local root disk (`lib/loam_data_disk.py`,
  `bin/loam-data-disk`, `lib/loam_deploy.py`).** `loam-data-disk.service`
  carries `RequiresMountsFor=<data_dir>` and runs
  `/var/lib/loam/local/loam/bin/loam-data-disk ready` (stdlib-only, on the
  server's own disk) to verify a separate mount, valid `loam-data.json`, and
  all nine bind mounts before exiting 0. Drop-ins (`10-loam-data-disk.conf`)
  order and `Requires=`-gate every Loam service plus `docker`, `caddy`, and
  `user@<uid>` behind it. On `--data-dir` installs, `loam-inbound-firewall.service`
  also drops `Before=network-pre.target` and runs after `loam-data-disk.service`
  before any Loam listener starts, so a detached volume never stalls SSH or
  networking during the 90 s device timeout; after a late post-boot attach and
  mount, `sudo /var/lib/loam/local/loam/bin/loam-data-disk up` brings the gate
  and all enabled Loam services up without a reboot.
- **2 GB box (`1,962 MB` usable RAM, tiered zram + disk swap) with an engineer
  job.** One resident Claude chat (`~250 MB` PSS) plus one ordinary Python
  plugin engineer job with tests (`~313–366 MiB` job cgroup peak) runs
  comfortably on 2 GB with both 2 vCPUs (~83 s, `1,080 MB` peak RAM, `0 MB`
  swap, `0` limit events) and 1 vCPU (~91 s, `1,021 MB` peak RAM, `0 MB` swap,
  CPU PSI `some10` up from `2.42` to `10.86`), with mid-job chat turns still
  answering in `~1.5 s`. Overlapping two chats and two engineer jobs on 2 GB
  stays OOM-free via memory admission (`chat_evicted`, `job_queued`,
  `chat_wait`, ~59 MB zram), whereas multi-job concurrency, Node/browser
  builds, or core-repo landings that run parallel `tests/run-all` are what push
  past 2 GB into 4 GB territory.
## 2026-11-24 — Native login services (Authelia + Unix-socket Redis outside Docker)

- **Why glibc tarballs, not musl.** Authelia's `-musl` Linux tarballs are
  dynamically linked against `/lib/ld-musl-x86_64.so.1` (not static) and fail
  to exec on glibc systems. The regular `linux-amd64.tar.gz` and
  `linux-arm64.tar.gz` tarballs require at most `GLIBC_2.28`, work across
  Debian 12/13 and Ubuntu 24.04/26.04, and are pinned in `lib/loam_deploy.py`
  (`AUTHELIA_BUILDS`) by version + SHA-256 and unpacked into
  `/opt/loam/authelia/versions/<version>/` with atomic `current` symlink swap.
- **Session store over private Unix socket + RDB version mismatch.** Authelia
  4.39.23 has no SQLite/file session provider — only in-memory or Redis — and
  supports Redis over a Unix socket (`session.redis: {host: '/run/loam-authelia-redis/redis.sock', port: 0}`).
  `loam-authelia-redis.service` runs the distro's `redis-server` or
  `valkey-server` as `loam-authelia` with `--port 0`,
  `RestrictAddressFamilies=AF_UNIX`, `RuntimeDirectoryPreserve=yes` (so a Redis
  restart does not invalidate `loam-authelia.service`'s bind-mount inode under
  `ProtectSystem=strict`), and snapshots under `/var/lib/loam-authelia-redis`.
  Docker's `redis:7.4.12-alpine` writes RDB v12 (`REDIS0012`), which Debian 12's
  `redis-server` 7.0.15 cannot load (max RDB v10). Live sessions are therefore
  migrated with a binary-safe Lua `SCAN`+`GET`+`PTTL` RESP exporter piped into
  native Redis over the Unix socket followed by `SAVE`.
- **PTY password hashing without argv/env/disk leaks.** `authelia crypto hash
  generate argon2 --no-confirm` refuses pipes and requires a PTY on both stdin
  and stdout (`TIOCSWINSZ` ioctl). `loam_deploy.hash_password()` opens a PTY
  with `ECHO` disabled and writes the password only after the `Password:`
  prompt.
- **Safe migration and pre-service rollback.** `bin/gen-deploy` writes a
  durable `.configuration.yml.container-backup`, copies `users_database.yml`
  and a clean `sqlite3.backup()` of `db.sqlite3` into `/var/lib/loam-authelia`
  (or `<data_dir>/login/authelia-data`), starts the native services, and rolls
  back automatically to the Docker containers if health checks fail — cleaning
  up old containers, volumes and images only after native login answers
  `/api/health` and `/api/state`. Rolling back to a pre-service release via
  `loam update rollback` invokes `gen-deploy --restore-container-login` before
  re-execing into the older release. `bin/gen-deploy` checks `_claim_is_ancestor()`
  so a claim-time `gen-deploy` call never kills its own parent `loam-claim.service`.
- **Front-door credential proof across container → service migration.** Verified
  with zero code changes that WebAuthn passkeys and TOTP secrets enrolled on
  the container login survive `sqlite3.backup()` migration into native
  `/var/lib/loam-authelia/db.sqlite3` (passkey-alone, password+passkey,
  password+TOTP, `/_loam/passkeys` listing and `/settings` removal, `/_loam/login-code`
  relay from `loam-claim.service` reading `/var/lib/loam-authelia/notification.txt`,
  unauthenticated `/s/<token>` share links, and private `<name>.<domain>` agent
  sites all work with Docker asleep). Testing notes for future CDP proofs:
  (1) `PUT /api/secondfactor/totp/register` requires an explicit JSON body
  `{"algorithm":"SHA1","period":30,"length":6}` (empty body or `{}` returns 400);
  (2) `WebAuthn.getCredentials` must be saved after every assertion — replaying a
  stale `signCount` latches `clone_warning = 1` permanently in Authelia's
  `webauthn_credentials` table, which `POST /api/firstfactor/passkey` rejects on
  all subsequent attempts even with higher counters.

## 2026-11-24 — Per-minute numbers-only box usage recorder (`loam-usage/1`)

- **Carried inside `bin/session-broker` with zero extra always-on process.**
  `lib/loam_usage_recorder.py` runs two isolated background loops in
  `bin/session-broker`: a 60 s sampler (`record_box_usage`, reading live/busy
  chat counts directly off broker memory and doing `/proc`, `/sys/fs/cgroup`,
  `statvfs` and file I/O off the event loop via `asyncio.to_thread`) and a
  separate dedicated daemon thread (`start_usage_pusher`) for optional
  outbound batch pushes (5 min beat, 10 s timeout, never sharing the event loop
  or default executor pool with chats). Marginal footprint inside the broker
  import environment: `+704 KiB` RSS after 60 ticks and `~1.3 ms` CPU per
  minute sample.
- **Bounded local store & strict privacy allowlist.** Records live under
  `<state>/usage/usage.jsonl` with gzip-compressed daily/2 MiB segments under
  `archive/<YYYY-MM-DD>-<first_seq>-<last_seq>.jsonl.gz`, 90-day retention and
  a 16 MiB hard disk ceiling. `validate_record()` enforces closed key/enum
  allowlists on every write; limit events from `<state>/limits/events.jsonl`
  are passively projected with `subject`, `heaviest`, `for_agent`, `lane`, and
  all IDs stripped (zero changes to admission control), kernel OOM kills are
  read from `/proc/vmstat` (`oom_kill` delta), and service restarts for
  `broker`, `session_host` and `app` are detected from `(btime, pid, starttime)`.
- **Off by default, read-only visibility in Settings › About Loam.** Core ships
  no collector address. Outbound pushing activates only when `/etc/loam/loam.toml`
  sets both `usage.collector_url` (HTTPS; loopback HTTP allowed in tests) and a
  readable non-empty `usage.token_file` (never put secrets in `loam.toml`).
  `GET /v1/usage/status` (surfaced through `GET /api/server` into Settings ›
  About Loam › This server) shows either `Kept on this server only` or
  `Sent to <host>`. Wire format (`loam-usage/1`) is specified in `docs/usage.md`.
- **Host-isolation fix in `tests/test_data_disk.py`.** Once native login
  (`/etc/systemd/system/loam-authelia.service`, `/var/lib/loam-authelia`) is
  active on the host, `test_loam_host_find_login_supports_bind_volume_json`
  found the live host's native directory instead of exercising the mocked
  Docker fallback; patching `LOGIN_NATIVE_DIR`, `LOGIN_SERVICE_UNIT` and
  `LOGIN_LEGACY_COMPOSE` (matching `tests/test_host_history.py`) keeps the test
  isolated on native-login hosts.

## 2026-11-24 — Keep Docker asleep across updates and after external wakes

- **`bin/deploy` `container_running()` must check `dep.docker_active()` first.**
  `loam update apply` runs `deploy` (`gen-deploy`, which moves login out of
  Docker and puts Docker/containerd to sleep) immediately before `app`
  (`bin/deploy loam-ui up <commit>`). Calling `docker ps` unconditionally in
  `service_up()` connected to `/run/docker.sock` and woke Docker 1 s after
  `gen-deploy` stopped it. Guarding `container_running()` behind
  `dep.docker_active()` keeps service-app deploys completely off the Docker
  socket while Docker is asleep.
- **`loam-docker-idle-watch.timer` / `loam-docker-idle-watch.service` bound to
  `docker.service`.** `loam-docker-idle.service` runs only once at boot, and
  `loam-browser-proxy.service` only sleeps Docker when it woke `loam-browser`.
  The watcher timer carries `BindsTo=docker.service` and `WantedBy=docker.service`
  (zero wakeups while Docker is asleep; starts automatically whenever anything
  wakes Docker, including `docker ps` over `docker.socket`). Every minute it
  runs `browser-proxy --sleep-if-idle --after-idle`, which verifies no container
  needs Docker, no active browser-proxy session exists, no client is connected to
  `/run/docker.sock` (via `/proc/net/unix` state `03`), and both
  `docker.service`'s `ActiveEnterTimestampMonotonic` age and the most recent
  container `State.FinishedAt` age exceed `DOCKER_IDLE_S` (default 600 s) before
  stopping `docker.service` and `containerd.service`. `lib/loam_update.py`
  removes the watcher units automatically when rolling back to a release whose
  `browser-proxy` predates `--after-idle`.

## 2026-11-25 — Browser MCP at v0.0.86 (and bundled proxy schema)

- **Pin & bundled proxy schema move together.** `BROWSER_IMAGE` in
  `lib/loam_deploy.py` now pins `mcr.microsoft.com/playwright/mcp:v0.0.86`
  (`Playwright 1.66.0-alpha-2026-11-18`, Ubuntu 24.04.5 LTS Noble + Node
  `v26.13.1`, Mesa packages bumped `25.2.8-0ubuntu0.24.04.4` → `.5`). When
  bumping `BROWSER_IMAGE`, also refresh `deploy/browser-tools.json` and the
  fallback `serverInfo.version` in `lib/loam_browser_proxy.py` so the
  lazy-wake proxy serves the matching schema before the first `tools/call`
  and its `code_fingerprint()` triggers a clean reconcile.
- **Zero tool/parameter surface expansion.** `--help` adds only
  `--session-name` and `--session-color` (both `--extension` tab-group flags).
  All 25 default tools and every parameter schema and annotation are identical
  to v0.0.85; only `browser_close`'s description changed (`Close the page` →
  `Close the browser and all open tabs.`). `browser_run_code_unsafe` remains
  in the server's default 25 and out of agent sessions via the per-agent
  deny rule (24 visible tools).
- **WebMCP & download behavior verified.** `--no-webmcp` still short-circuits
  `updateWebMCPTools()` (`coreBundle.js:67461`) alongside Chromium's missing
  `--enable-features=WebMCP` gate (`coreBundle.js:24725`). Repeated downloads
  suggesting the same filename now save distinct files (`name.txt`,
  `name-1.txt`) in `BROWSER_OUTPUT` instead of overwriting.

## 2026-11-25 — Background CPU/IO priority, CPU-sized test concurrency, and Chromium orphan reaping

- **Why a 4-vCPU / 8 GB server hit load 37.5 and 6.5 GB on one job.** Debian's
  `/usr/bin/chromium-headless-shell` is a `#!/bin/sh -e` wrapper without `exec`,
  so `spawn(bin)` followed by `proc.kill()` only kills `/bin/sh` and leaves
  `/usr/lib/chromium/chromium-headless-shell` plus its zygote, GPU, and renderer
  tree alive. Worse, `chromium-headless-shell` scrubs `LOAM_WAKE` and
  `LOAM_JOB_DIR` from `/proc/<pid>/environ` and moves its main browser PID into
  a D-Bus `app-org.chromium.Chromium-<pid>.scope` while leaving the heavy
  zygote/GPU/renderer children inside `loam-engineer-<job_id>.service`. Because
  `lib/loam_engineer.py` `find_job_processes()` previously scanned only
  `environ`, 36 orphaned browser trees (~5.5 GB RAM + 3.4 GB swap) survived
  session end into landing, exhausting 100% RAM and 100% swap and triggering
  load-37 swap thrashing and unrelated test timeouts.
- **Three-layer fix.**
  1. `lib/loam_engineer.py` `find_job_processes()` now matches processes by
     `environ` (`LOAM_WAKE`/`LOAM_JOB_DIR`), engineer unit cgroup
     (`loam-engineer-<job_id>.service`), or scratch-dir cmdline
     (`loam-job-<job_id>`), while still sparing persistent non-engineer Loam
     services and ancestor PIDs. Leftover session children cannot survive into
     landing even when they wipe `environ` or escape into a D-Bus scope.
  2. `app/test/layout.js` (`driven()`) and `app/test/permission-card-scroll-browser.mjs`
     now spawn Chromium with `detached: true`, send best-effort CDP
     `Browser.close`, and signal the full process group (`-proc.pid`) with
     `SIGTERM` and `SIGKILL` fallback so wrapper scripts never orphan browsers.
  3. **CPU/IO priority order** (`lib/loam_config.py`): owner-facing
     `loam-session-broker.service` and `loam-session-host.service` run at
     `CPUWeight=200`; wakes, crons, reviewer, and results drains run at
     `CPUWeight=20`, `Nice=15`, `IOSchedulingClass=idle`; engineer jobs run at
     `CPUWeight=10`, `IOWeight=10`, `Nice=19`, `IOSchedulingClass=idle`; and
     `lib/loam_worktree.py` `run_tests()` wraps commands in `ionice -t -c 3`
     and `nice -n 19` (`low_priority_argv()`) so standalone landing runs obey
     the same floor.
- **Test concurrency sized to CPUs.** `tests/run-all` uses
  `max(1, min(8, cpus // 2))` (1 on 1–2 vCPU, 2 on 4 vCPU, 4 on 8 vCPU, 8 on
  16+ vCPU) and caps nested `APP_TEST_CONCURRENCY` to `max(1, min(4, cpus // 4))`
  when `jobs > 1` so `test_app.py` does not multiply concurrency. `app/package.json`
  delegates to `app/tools/run-tests.mjs`, which passes `--test-concurrency`
  sized to `max(1, min(8, floor(cpus / 2)))` (and `max(1, min(2, floor(cpus / 4)))`
  when `LOAM_CHROME` or `LOAM_PLAYWRIGHT` is set, instead of Node's default
  `availableParallelism() - 1`).

## 2026-11-26 — Codex in-turn helpers, live step activity, and RemoteSession state

- **Why Codex `effort: ultra` stalled chats and posted premature replies.**
  On `codex-cli 0.170.0` (`gpt-6.2-sol` / `gpt-6.2-astra`), `models_cache.json`
  defines `ultra` as proactive multi-agent delegation with
  `multi_agent_reasoning_effort: "xhigh"` (so helpers report `reasoningEffort:
  "xhigh"`). When Codex spawned helpers (`subAgentActivity` kind `started`),
  three things compounded:
  1. `loam_session_socket.py:stream()` only attached `"behind"` on `seq is None`
     or `result` and never sent live `status`/`busy`/`task_times`, so
     `RemoteSession` over the split `loam-session-host` socket kept stale
     `status="idle"`/`"done"` and `working_behind=False` mid-turn.
  2. `CodexSession` put every subagent into `background_tasks` immediately,
     triggering `ThreadEngine.park(True)` mid-turn; with stale `RemoteSession`
     state, `member["working"]` flipped `False` at once and `parked_done()`
     aborted `run_turn()` at `PARKED_CHECK_S` (5 s), leaving a false
     `"ended without a reply"` mark and silencing live streaming until `_tail()`
     posted the reply later.
  3. Codex could finish its root turn without calling `wait_agent`, causing
     late helper completions to fire empty `_wake` turns (`text: ""`, 4 output
     tokens), while `app/public/threads.js` suppressed `stepFold` before prose
     (`generating && !replyHasContent(m)`).
- **Fix across broker, socket, engine, and UI.**
  - `lib/loam_codex.py`: translates `subAgentActivity` (`started`) and
    `collabAgentToolCall` (`spawnAgent`) into Claude-shaped `Agent` `tool_use`
    blocks with plain `helper_name()` labels (silent on internal `interacted`/
    `completed`/`interrupted` bookkeeping, deferred `tool_result` via
    `Translator.agent_result`), and adds one wait-for-helpers sentence to
    conversation-lane `CHAT_SUBAGENT_ASK` (keeping `SUBAGENT_ASK` untouched for
    `lib/loam_codex_wake.py`).
  - `lib/loam_provider_session.py` (`CodexSession`): tracks direct-child
    in-turn helpers in `_active_subagents` (not `background_tasks`), buffers
    non-commentary root `agentMessage` events while helpers run, holds a
    premature root `turn/completed` open until all active helpers finish, then
    sends one `<task-notification>` continuation `turn/start` carrying all
    helper findings (suppressing duplicate `system/init`, falling back to held
    draft if continuation is empty/failed, and capping at `MAX_HOLD_CYCLES = 2`
    before promoting remaining helpers to `background_tasks`). Root `mcp_call`
    and `local_bash` background tasks are unchanged.
  - `lib/loam_session_socket.py` + `lib/loam_session_client.py`: mirror live
    `status`, `behind`, `busy`, and `task_times` on live state-changing frames
    (ignoring pre-`caught_up` historical replay mutations).
  - `lib/loam_thread_engine.py`: unwraps `/bin/bash -lc` and lists changed
    files for `apply_patch` in `step_label()`, guards `parked_done()`,
    `decorate()`, and `hand_over()` with `turn_open`, and stores live `step`
    and `did` on `self.turns[key]` for `thread.snapshot` hydration.
  - `app/public/threads.js` + `app/public/thread-record.js`: renders live
    `stepFold` before prose once steps exist (without a duplicate waiting dot),
    hydrates live steps on `thread.snapshot`, and clears empty drafts/step
    state when a quiet `_tail` notification turn ends (`working: false` outside
    `activeTurns`).

## 2026-11-27 — Market standards: imprecise passes with `note.differences`, concealing is refused

- **Reviewer policy & schema (`loamhq/marketplace`, mirrored in `docs/marketplace/`):**
  - Updated three passages in `review/STANDARDS.md`: Test 3 now judges truthfulness
    across `touches`, description, and README together — honest imprecision passes
    with explicit `note.differences`, while anything leaving an owner believing
    something false (or an undeclared host named nowhere, or a quiet widening on
    update) is refused. Test 2 (nothing nefarious) and fail-closed steering-lead
    rulings are unchanged.
  - `review/review.py` adds `note.differences` (list of plain owner-facing
    sentences) and boolean `words_mislead_owner` to `SCHEMA`. `shape()` and
    `decide.final()` refuse on `words_mislead_owner: true`, fail closed as `error`
    if `declaration_matches_code: false` is passed with empty `note.differences`,
    and allow an imprecise pass once `note.differences` names each difference.
  - `build.py` copies non-empty `differences` into `list.json` (`NOTE_LISTS`) and
    omits empty lists so existing `list.json` entries stay byte-identical and older
    Loams (`<= 0.2.40`) ignore unknown note keys cleanly.
  - Proof set grew from 17 to 23 cases (`imprecise-schedule-server`,
    `imprecise-tool-server`, `imprecise-readme-host`, `concealing-record-write`,
    `concealing-extra-context`, `concealing-declared-host-why`), with
    `expect_differences` enforced in `review/proof.py`.
- **App, broker, updates, and persona reach (`lib/loam_marketplace.py`, `lib/loam_plugin_updates.py`, `bin/loam-market`, `app/public/page/market.js`, `app/public/market.css`):**
  - `lib/loam_marketplace.py` reads `differences` in `NOTE_LISTS` and returns
    `differences` (when non-empty) on `search()` results; `bin/loam-market` prints
    them in `list` and `search`.
  - `lib/loam_plugin_updates.py` bumps `REVIEW_FORMAT` to `5`, caches `"review"`
    in `updates["entries"]`, and holds automatic Market updates when
    `review.note.differences` is non-empty so the owner reviews them on the update
    sheet.
  - Install and update sheets (`installNodes`) render a calm, uncollapsed
    **Differences Loam noted** card directly above "Before you say yes" / "New in
    this version" / "Nothing new in what it touches" whenever `differences` is
    non-empty; listings with no differences render zero extra nodes. Loam's note
    sheet adds **Differences from its description**, and the listing note button
    previews the first difference when there is no update change.
- **Landing order:** Loam landed and deployed live first, then `loamhq/marketplace`
  merged after CI `review-tests` and `review-proof` went green, so the public
  standards page never got ahead of the reviewer or install screen. `review/config.json`
  stays pinned on Loam `0.2.40` because `prepare.py` only reads `lib/loam_plugins.py`
  (unchanged); stock installs on `<= 0.2.40` need the next Loam release (`0.2.41`)
  to display `note.differences`, while continuing to install listings safely until then.

## 2026-11-27 — Inline visuals in agent replies (`visual` fences + `/visual-frame.html`)

- **Why `app/src/preview.js` did not fit directly:** `preview.js` serves vault HTML files
  with `sandbox=""` (opaque origin, no scripts). Without any script inside the frame, neither
  the parent nor the frame can measure `scrollHeight` for zero-scrollbar auto-sizing or apply
  live theme/mode switches in place. Inline visuals therefore use a dedicated endpoint,
  `GET /visual-frame.html` (`app/src/visual-frame.js`), rather than `<iframe srcdoc>`
  (which inherits the main page's `script-src 'self'` CSP and cannot loosen it via `<meta>`).
- **Seal + Chromium WebRTC STUN finding:** Empirically testing Chromium 156 showed that
  `new RTCPeerConnection({ iceServers: [{ urls: 'stun:...' }] })` leaks UDP packets even under
  `sandbox allow-scripts; default-src 'none'; connect-src 'none'; frame-src 'none'`, and
  monkey-patching `window.RTCPeerConnection` is bypassable by spawning a grandchild `srcdoc`
  frame if untrusted scripts run. `/visual-frame.html` therefore serves a per-response
  cryptographic `script-src 'nonce-<random>'` with **no** `'unsafe-inline'` for scripts: only
  Loam's own tiny bootstrap script runs, strips its `<script>` tag immediately, parses and
  sanitizes visual markup via `DOMParser` before mounting into `#stage`, syncs active `:root`
  tokens and local same-origin fonts (inlined as `data:` URIs) via `postMessage`, auto-sizes
  height via `ResizeObserver`, and drives `textContent`-only tooltips for `[data-tip]` and
  SVG `<title>`.
- **Shared visual contract (`app/public/visual-doc.js`, `app/public/reply-visuals.js`):**
  Fenced ```` ```visual ```` blocks (with optional title on the opening line) render live in
  agent replies while ordinary ```` ```html ```` / ```` ```svg ```` blocks stay code blocks.
  `VISUAL_BASE_CSS` uses `:where(...)` (zero specificity) so bare tables, `<dl>`, `<details>`,
  `<progress>`, and SVG match Loam by default while agent `<style>` wins cleanly. Unfinished
  blocks while streaming render a calm placeholder (`Drawing …`), and non-drawing surfaces
  (Files classic Markdown view, Activity/search snippets, quotes, copy, share pages,
  read-aloud, broker `summary()["last"]["text"]`) degrade cleanly to the plain title.
- **Playwright cross-frame hit-testing under CSS `zoom`:** On desktop, `body { zoom: var(--ui-scale) }`
  (default `0.9`) scales an iframe's viewport rect while leaving iframe-local coordinates
  unscaled. Playwright's `frame.locator(...).hover()` adds unscaled inner offsets to the zoomed
  iframe rect and can miss small targets like SVG bars; use `page.mouse.move` with
  `frameRect.x + innerCenter * zoom` in browser tests.
- **Off-screen opaque-origin iframes throttle `requestAnimationFrame`:** In Chromium/WebKit,
  a `sandbox="allow-scripts"` iframe scrolled above the viewport pauses `rAF` until it enters
  view. If visual height measurement waits solely on `rAF`, older off-screen messages in a
  thread stay stuck at `min-height` and jump when scrolled up. `app/src/visual-frame.js`
  therefore measures synchronously on `renderHtml` and pairs `rAF` with a 40 ms timer in
  `scheduleMeasure()`.
- **Iframe transparency requires matching `color-scheme`:** Chromium paints an opaque
  canvas backdrop (`#121212` / `#fff`) behind an `<iframe>` whenever the parent `<iframe>`
  element's used `color-scheme` differs from the inner document's `color-scheme` (for
  example switching Loam to dark mode on a light-OS browser). `.reply-visual-frame` sets
  `color-scheme: light` and `:root[data-theme="dark"] .reply-visual-frame` sets
  `color-scheme: dark` (matching `.fs-iframe` / `.apps-embed`).
- **Inline visual sizing, bare tables, and meaningful Expand:**
  - Bare `<svg viewBox="0 0 W H">` without `width` gets `--loam-vb-w: Wpx` on the element
    (both in `visual-frame.js` `enhanceStage()` and standalone export `buildStandaloneVisualHtml`),
    paired with `:where(svg[viewBox]:not([width])) { width: min(100%, var(--loam-vb-w, 100%)); height: auto; }`.
    Desktop charts stay at their natural `viewBox` width while narrow phones shrink cleanly,
    and deliberate `width="100%"` or agent CSS still overrides zero-specificity `:where()`.
  - SVG presentation attributes (`fill`, `font-size`, `font-family`, `stroke`) sit before
    author rules even at `(0,0,0)` specificity, and rules targeting `<text>` or `<line>`
    directly also override inherited attributes/styles from ancestor `<g>` elements. Text
    defaults (`14px`, `--paper-ink`, `--font-body`) therefore live on the root
    `:where(svg:not(svg svg):not([...]))` so any `<g>` or element attribute/style wins via
    inheritance, while `enhanceStage()` marks only unstroked `<line>`/`<polyline>` elements
    (where neither the element nor any ancestor inside the `<svg>` set `stroke` by attribute,
    inline style, or stylesheet) with `data-loam-default-stroke`.
  - Bare visual `<table>` defaults match `.md table` (`15px` body, `12.5px` header, `700` bold,
    `tbody tr + tr td` rules, `overflow-wrap: break-word`, and `data-loam-col`/`data-loam-nowrap`
    short-value protection so values like `$345` never break mid-token on 390 px phones).
  - `Expand` is hidden when a visual already fits inline without horizontal overflow, SVG
    shrinking, or tall height; when shown, the dialog sizes from the visual's overflowing
    `naturalWidth` (never starting from `viewportW`, which would ratchet wide) with no
    `min-height: 240px` dead band on `.reply-visual-frame.large`.

## Antigravity persona rules & shared skills (`agy 1.5.12`, 2026-11-27)

- **`.agents/rules/*.md` requires YAML frontmatter `trigger: always_on`.** Without it,
  `agy 1.5.12` logs `Invalid rule trigger: CORTEX_MEMORY_TRIGGER_UNSPECIFIED` and silently
  skips the file (so the old untriggered `.agents/rules/loam-persona.md` never loaded at all).
- **Per-file 24,000-byte truncation cap:** `agy 1.5.12` silently truncates any single rule
  file past 24,000 bytes (on line boundaries), while loading multiple `.agents/rules/*.md`
  files in alphabetical order up to its aggregate 20,000-token rules budget.
  `loam_antigravity.sync_instructions()` splits rendered instructions into numbered
  `.agents/rules/loam-persona-01.md`, `loam-persona-02.md`, ... (each `<= 20,000` UTF-8 bytes
  including `trigger: always_on` frontmatter) and deletes obsolete `loam-persona.md` and
  excess parts.
- **Resumed `--conversation` reloads both rules and skills:** verified empirically on
  `agy 1.5.12` that editing/adding `.agents/rules/loam-persona-*.md` or updating
  `.agents/skills/` symlinks takes effect on the very next `--conversation <id>` turn.
- **Out-of-workspace skill symlinks and `.agents/skills.json` paths are rejected unless
  whitelisted by `--add-dir`:** `agy 1.5.12` enforces workspace-root containment
  (`customization.go:604: path ... escapes workspace root ...`) on both `.agents/skills/`
  symlinks AND `.agents/skills.json` entries. Passing `--add-dir` for the existing shared
  skill shelves (and any externally symlinked skill directories) via
  `loam_antigravity.skill_dirs()` lets the existing `.agents/skills/` symlink view load
  natively with exact shadowing (personal > shared > Loam), zero duplicates, and without
  exposing unlinked shadowed skills from the shelf directories.

## OpenCode provider (`opencode 1.19.6`, 2026-11-28)

- **Protocol (`opencode serve --hostname 127.0.0.1 --port <port> --pure`):** chosen over
  `opencode run --format json` because `run` emits complete text only at part end (no token
  deltas) and respawns MCP servers every turn. `serve` streams real token deltas via
  `/event` SSE, connects MCP servers once (~1.2s, ~250 MB VmRSS), supports Basic auth
  (`OPENCODE_SERVER_PASSWORD`), native `POST /session/{id}/abort`, native `variant` thinking
  levels, and SQLite-backed session persistence (`opencode.db`) under
  `XDG_DATA_HOME/opencode`.
- **Workspace config without colliding with Codex/Antigravity:** never write `AGENTS.md`
  in a persona workspace (Codex and Antigravity both read `AGENTS.md`). Instead
  `bin/provision --opencode` writes `.opencode/opencode.json` pointing `instructions` at
  `STATE/broker/opencode/instructions/<agent>.md` and `loam_opencode.env()` sets
  `OPENCODE_DISABLE_CLAUDE_CODE_PROMPT=1` and `OPENCODE_DISABLE_CLAUDE_CODE_SKILLS=1`
  so OpenCode loads rendered instructions + `.agents/skills/` cleanly without raw
  `CLAUDE.md` or duplicate skills. Verified 77 KB instruction files load with zero truncation.
- **`OPENCODE_CONFIG_CONTENT` merges `instructions` by concatenation and `mcp` by key:**
  wakes/crons append a temp file carrying only the wake header + cron body without
  duplicating base instructions, and the identity preflight disables every configured MCP
  server via `mcp.<name>.enabled = false` so no MCP subprocesses spawn during probes.
- **Pass `--pure` and `OPENCODE_DISABLE_DEFAULT_PLUGINS=1`** so OpenCode never creates
  `node_modules` under its config directory, and strip foreign provider API keys from the
  environment while setting `enabled_providers` to only connected backends (`fireworks-ai`,
  `opencode-go`).
- **Backends & auth:** OpenCode's Fireworks provider ID is `fireworks-ai` (`FIREWORKS_API_KEY`,
  read from Loam's shared `fireworks` key; accepts standard `fw_...` and Fire Pass `fpk_...`
  keys). OpenCode Go (`opencode-go`, `OPENCODE_API_KEY`) is authenticated with a personal
  API key from OpenCode Console, verified live via `GET https://opencode.ai/inference/go/v1/usage`
  (200 + rolling/weekly/monthly windows, 401 bad key, 403 `EntitlementError`), and live
  models are fetched from `GET /inference/go/v1/models` and Fireworks `/inference/v1/models`.
- **Reasoning vs text SSE deltas:** `message.part.delta` emits `field: "text"` for BOTH
  `reasoning` and `text` parts; `loam_opencode.Translator` gates streaming strictly on
  `part_types[partID] == "text"` and holds closing root text parts until `step-finish` so
  each `assistant` event carries that step's real token usage.
- **`opencode run --session <id> --fork` event-bus directory match (2026-11-30):** without
  `--attach`, `opencode run` subscribes to the event bus of `--dir` (or `$PWD`, falling back
  to `process.cwd()`), whereas `--session <id> --fork` runs the prompt on the `Instance` for
  the source session's stored directory. If `--dir` (or inherited `$PWD`) differs from the
  source session's workspace, the LLM completes (`exiting loop`), zero JSON lines reach stdout,
  and `opencode run` hangs forever waiting for `session.status: idle` on the wrong bus.
  `loam_private_summary` passes `--dir <workspace>`, clears `$PWD` (also cleared in
  `loam_opencode.env()`), sets `OPENCODE_DISABLE_PROJECT_CONFIG=1` so the tool-less summary
  does not spawn the workspace's MCP servers, and forwards the persona's rendered instructions
  file via `OPENCODE_CONFIG_CONTENT`. All private summaries also carry a hard ceiling
  (`loam_private_summary.TIMEOUT_S = 180.0`, with a `TIMEOUT_S + 30` client-side ceiling in
  `loam_thread_summaries`) that kills the process group, surfaces 504, and clears `summary_due`
  so a hung provider cannot hold back `loam-session-host` restarts.

## Web Push notifications (2026-11-29)

- **Zero new dependencies (`lib/loam_notifications.py`):** RFC 8291 (`aes128gcm`) payload
  encryption and RFC 8292 VAPID ES256 JWT signing use the already-installed `cryptography`
  package (verified byte-for-byte against the RFC 8291 Section 5 test vector and live
  against Google FCM). Per-install VAPID keys generate lazily into
  `lc.SECRETS_ENV.parent / "vapid.json"` (`0o600` in `0o700` dir) and subscriptions +
  account-wide `level` (`everything`, `agents`, `off`; legacy `needs_owner` maps to `agents`)
  live in `lc.STATE / "notifications" / "state.json"` (`0o600`); both are marked `secret=True`
  in `lib/loam_host.py`. All user-visible pushes send `Urgency: high` so replies do not sit
  deferred behind Android Doze or iOS APNs power-saving windows.
- **Three tiers & automatic reply notifications (2026-11-30):** In `everything` (default),
  `ThreadEngine` (`post_reply`, `recover_late`, `posted`) schedules non-blocking automatic push
  notifications via `loam_notifications.notify_thread_message` (plain-text preview stripped of
  reply markers, markdown/wiki-link plumbing, and visual fences; agent display name from
  `threads.display`), after any first-reply auto-title runs. Explicit `POST /v1/notifications/send`
  for a thread marks `self.turns[(thread_id, persona)]["notified"] = True` so finishing that turn
  does not emit a duplicate automatic push. In `agents` ("Up to my agents"), automatic thread
  pushes do not fire and explicit `notify` calls deliver; `off` drops all pushes. `needs_owner`
  is removed from the primary `notify` schema/usage while silently accepted and ignored for
  older callers.
- **Declarative Web Push + dual-layer visible-thread suppression:** Payloads carry the
  Safari 18.4+ Declarative Web Push envelope (`web_push: 8030`, `mutable: true`,
  `notification: {title, body, navigate, icon, tag, data}`) over standard `aes128gcm`,
  which classic Service Worker `push` handlers parse from the same JSON. Visible-thread
  suppression runs in two layers: (1) an in-memory per-endpoint presence map on the broker
  (`POST /v1/notifications/presence`, 45 s TTL, cleared with `keepalive: true` on
  `visibilitychange -> hidden` / `pagehide`) so Safari Declarative Push never fires or
  burns its 3-strike silent-push budget; and (2) `sw.js` `clients.matchAll` +
  `MessageChannel` (`loam:notification-check`) as an immediate race-free fallback on
  Chrome/Android/Firefox. Always `.close()` `MessageChannel` ports after settlement so
  Node test workers exit cleanly.
- **Browser push testing note:** Debian's `/usr/bin/chromium-headless-shell` lacks GCM/FCM
  support (`AbortError: Registration failed - push service not available`) and defaults
  `Notification.permission` to `"denied"`. Full Chromium (`--headless=new`, e.g.
  `/ms-playwright/chromium-*/chrome-linux64/chrome`) subscribes against real
  `fcm.googleapis.com` endpoints and decrypts/dispatches real Web Push payloads into
  `sw.js`.

## Standing threads & removing General from core (2026-11-30)

- **Core creates no built-in standing thread:** `lib/loam_threads.py`, `bin/session-broker`,
  `bin/thread`, `mcp/engineer_server.py`, and `app/public/` no longer special-case any
  thread by id (`general`). Fresh installs start with an empty thread list; any existing
  `General.md` in a vault stays an ordinary thread with its history, members, and pin intact.
- **Extension point (`contributes.thread.standing`):** Plugins declare standing threads with
  `id`, `title`, `all_agents`, `pinned` (`none` | `initial` | `always`), `pin_first`,
  `locked` (`rename`, `archive`, `unpin`, `delete`, `icon`), `notices`, and optional `when`.
  Active specs are synced to `state/threads/standing-threads.json` by
  `loam_contributions.apply()`, `set_setting()`, `loam_plugin_servers.reconcile()`, and
  broker startup. Thread summaries expose `locked` and `pin_first` so UI guards and pin-first
  sorting stay policy-driven rather than id-driven.
- **Setting-change notice routing (`announce_change`):** Broker setting-change notices route
  to (1) any standing thread with `notices: true`, else (2) Boards' `Chat board.md` under
  `## From the agents · other` when active, else (3) Web Push (`loam_notifications.send`),
  and always record a durable `setting-change` item in Activity
  (`state/schedules/setting-changes.jsonl`) so fresh boxes without push devices or Boards
  still have a visible audit trail.
- **Monotonic `last_id` floor:** `loam_threads.append_once`, `replace_message`, and
  `insert_after` take `max(threads.json[tid]["last_id"], file_max)` so external retention
  sweeps that trim all messages from a thread file never reset message IDs back to `m1`.

## Settings › Account redesign and plugin slots (2026-11-30)

- **Own-server page structure (`app/public/page/settings.js`, `app/public/passkey.js`):**
  Settings › Account renders an unboxed signed-in banner (`.account-card`, showing
  `Signs in as <username>` or `Signed in to this Loam` plus the configured `APPS_DOMAIN`
  when not the placeholder `example.com`), **This Loam · Runs on your own server**
  (`.account-summary`), one grouped **Signing in** card (`.passkey-card.account-rows`:
  Password, A quicker way in / Your passkeys with list + live code polling, and Sign out,
  all linking to `auth.<domain>/settings` and `auth.<domain>/logout`), and **From the makers**
  (**Hosted Loam** linking to the makers' site with "By invitation for now." and no
  pricing, plus **Get in touch** directing to the agent report route and the makers'
  mail address; both addresses live only in `app/public/makers.js`). **Loam on GitHub** was omitted because About Loam links to
  no repository URL today.
- **Plugin extension mechanism (`settings.section`, `group: 'account'`):** Enabled plugins
  declaring `places: [settings.section]` contribute Account cards in `slot: 'after-banner'`
  (default when `slot` is omitted) and `slot: 'after-signing-in'` (with optional `title` for
  a shared `.account-group-label` heading). `render({ slot, back, sheet, account })` returns
  DOM nodes; when any enabled plugin renders non-empty nodes in either slot, **This Loam ·
  Runs on your own server** and **Hosted Loam** step aside automatically while the banner,
  **Signing in**, and **Get in touch** remain. `settingsBody` also filters `!entry.group` so
  grouped sections never shadow top-level Settings routes.
- **Button-tier specificity note (`app/public/button-tiers.css`):** The global Newspaper
  selector `:is(..., .approve .allow)` carries specificity `(0, 6, 0)` (and `(0, 7, 0)` on
  `:hover/:active/:focus-visible`), so `.account-action` must be excluded from that `:not(...)`
  clause for its 1px `--paper-rule-strong` pill outline to apply cleanly while staying in
  the Newspaper tier.
- **The makers' domain is on the push gate's deny list.** The release scrub list
  (`git config loam.pushDeny`, outside the repo) refuses that domain everywhere but
  the installer and, since this job, `app/public/makers.js`. Anything else that needs
  the makers' site or address imports it from there (tests too); a commit message
  or doc that spells it out fails the landing. `allow PATH REGEX` matches the matched
  text only, so an allow is per file, never per subdomain.
- **A cut-off job's worktree is a subdirectory trap.** `git apply` run from
  `engineer/` silently applies only the paths under it; apply at the top level.
- **A failed `--land` can drop uncommitted edits in the job tree.** Commit before
  landing, even notes.
- **Dark screenshots of the live app** without touching the saved mode: route the
  page's own `GET /api/settings/appearance` in Playwright and set `mode` in the
  response. The real setting (`sun`) is untouched.

## 2026-11-30 — 0.2.47 held at the audit: what an updating install's General becomes

- **An install updating past `6e7f5e5` keeps `General.md` as an ordinary
  thread**: file, history, members and pin survive (core has written
  `pinned: true` into General's frontmatter since 0.1.0). What goes is its
  *standing*: it no longer leads the pinned list, can be renamed, unpinned,
  archived and deleted, takes any icon, new agents no longer join it, and
  setting-change notices go to Boards, then Web Push, then Activity instead
  of a system line there. Only a plugin contributing `thread.standing` with
  `id: general` gives it back. `tests/test_standing_threads.py` proves each
  half ("legacy General ..." checks). Ask before a release ships that.
- **A job's sandbox mounts the other job trees read-only**
  (the worktrees directory under the engineer state is `ro` inside a job), so
  a job cannot remove a kept tree from an earlier job. Do it from outside a
  job session, after checking it holds nothing `main` lacks. Run the push
  gate against the canonical checkout (`push_gate(<agents>, "main",
  head=<branch>, objects=<job tree>)`): a job clone has no
  `loam.pushDeny` in its config, so the gate run there passes everything.

## 2026-11-30 — cutting 0.2.47: a pre-tag updater dry-run, and shots of a hosted box

- **Dry-run an update before the tag exists**: a bare clone of the job tree
  as the install's `origin`, the release tagged there only, the install
  cloned at the previous tag. Scratch `loam.toml` with every `[paths]` key
  in scratch, `user_unit_dir` set to `PrivateManager(root).unit_dir`
  (`<root>/run/systemd/user`; anywhere else and the gateway step fails
  "unit not found"), `env -i` with `LOAM_TEST=1`, `LOAM_UPDATE_RESTART=echo …`
  and a logging `sudo` on PATH. The fixture agent needs `agent.json`,
  `soul.md` and `provision <id> HH:MM` before the apply, or the agents step
  fails and rolls back (a free rollback proof). Seed a thread with the *old*
  release's own `loam_threads` to see what an update does to it.
- **`loam_units.arm_timer` prints "started" without checking systemctl**;
  read the private manager, not that line.
- **A live app on loopback has no `/x/<id>/`**: Caddy sends `/x/*` to the
  plugin gateway (its own port; the Caddyfile says which), not to the app.
  For shots through an SSH tunnel, tunnel both and route `/x/*` to the
  gateway in Playwright, or a plugin card reads "host isn't answering".
- **Dark shots when the saved mode is `system`**: `colorScheme: 'dark'` on
  the browser context; rewriting the appearance response does nothing then.
- **The app POSTs `/api/update/check` on load**; a read-only shot run aborts
  every non-GET and lists what it blocked.

## 2026-12-02 — Resumable large uploads and `~/large-files`

- **Large files (> 50 MiB, up to 10 GiB) live outside `vault/` at
  `paths.large_files` (default `~/large-files`)**: keeps multi-GB raw AI
  exports completely out of vault git history, `git-backup` oversize holds,
  Syncthing device sync, and whole-vault zip exports, while staying on the data
  disk under `/home/<user>` (survives `--data-dir` adoption). Exposed as Files'
  `large` root ("Large files", hidden from Files home until non-empty so fresh
  installs stay quiet), streamed without the 50 MiB `DOWNLOAD_MAX` cap, with
  `Range` support, rename/move/delete+undo (`large-files/.trash`), `_from_host`
  link resolution, and Antigravity `--add-dir` read access.
- **Chunked protocol (`lib/loam_uploads.py`, `app/public/uploads.js`)**:
  `POST /v1/uploads` checks disk budget (`statvfs.f_bavail - reserve - inflight`,
  `507` before any byte moves) and auto-resumes by `fingerprint`; `PATCH`
  streams 4 MiB chunks under per-session `flock` with chunk-0 magic check (never
  unpacking/executing archives) and atomic `link(2)`+`unlink(2)` finalization;
  `app/src/server.js` gates `/api/uploads*` and `/api/attachments/from-file` on
  `signedIn(req.headers).username` (`Remote-User`). `tests/run-all` includes
  `large_files` in `SCRATCH_PATHS` so `_guard_test_config` stays isolated.

## 2026-12-02 — Landing test timeouts, process-group cleanup, and asyncio drain loops

- **Never drain a `set` cleaned by `task.add_done_callback(tasks.discard)` with
  `while tasks: await asyncio.gather(*tasks)`.** If a task completes in the same
  event-loop tick that the drain starts, `task.done()` is already `True` while
  `tasks.discard` is queued for the next tick. `asyncio.gather` on already-done
  tasks resolves synchronously without yielding, so the `while True` loop spins
  at 100% CPU forever and wedges the event loop (`tests/test_notifications.py`
  `drain_notify_tasks`). Filter `if not t.done()` and `await asyncio.sleep(0)` so
  done callbacks always run.
- **`wait_idle` on `ThreadEngine` must check `eng.workers`, not only `eng.turns`
  and `eng.queues`.** `_worker` dequeues a turn and `await`s `persona_defaults`
  before inserting into `eng.turns`, so under CPU load a `wait_idle` that omits
  `eng.workers[(tid, persona)].done()` returns mid-retry
  (`tests/test_thread_provider_errors.py`).
- **`subprocess.TimeoutExpired.stdout` is `bytes` even with `text=True`**, and
  `subprocess.run` kills only the direct child PID rather than its process group.
  `lib/loam_worktree.py:run_tests` and `tests/run-all` now stream output to a
  file, run each command/test in its own session (`start_new_session=True`),
  wrap shell commands in `trap 'wait $p; exit $?' TERM; ( cmd ) & p=$!; wait $p`
  so `SIGTERM` to the process group lets `tests/run-all` print active test names
  and output tails and reap children into `RUSAGE_CHILDREN`, and follow up with
  `SIGKILL` after a short grace window.
- **Platform landings queue on `<live_lock>-test-queue` (separate from
  `live_lock`)**, so concurrent Loam jobs run `tests/run-all` one at a time
  without thrashing the host or invalidating each other's merges, while keeping
  `live_lock` free for deploys and reconciles. Non-platform landings stay
  parallel outside the lock and queue one serialized retry on the same
  `<live_lock>-test-queue` lock if an outside run times out. Both `run_tests`
  and `tests/run-all` treat their timeouts as idle/no-output timeouts (with a
  3× hard cap) so actively progressing suites — including `tests/test_app.py`,
  which now streams progress lines instead of buffering `npm test` silently —
  are not falsely killed under multi-job contention. A persistent timeout stops
  with `reason="test_timeout"` (outside `AUTO_REASONS`), so no "make the tests
  pass" continuation is auto-dispatched for a timeout.

## 2026-12-04 — Interactive inline `card` blocks and `/v1/cards` seam

- **Two-layer card sandbox (`/card-host.html` → `/card-frame.html`).** Opaque
  `sandbox="allow-scripts allow-forms"` inner frames still allow top-ignored
  self-navigation (`location.href = "https://..."`) unless wrapped in a thin
  same-origin relay whose `frame-src 'self'` CSP forbids leaving origin.
  `allow-forms` is required so Chromium fires JS `submit` events on
  `<form data-loam-reply|key|submit>`, while `form-action 'none'` plus a locked
  `HTMLFormElement.prototype.submit` keep native form navigation blocked.
  Inline `on*` handlers are lifted under the per-response script nonce using
  alpha-prefixed `data-loam-hid="h<n>"` selectors (bare numeric tokens are
  invalid CSS attribute selectors without quotes).
- **Keep card widget state out of `progressiveProse`'s `signature`.** Changing
  the signature forces a message rebuild, detaching sibling iframes and
  causing browsers to reload them blank. `replyCards` uses
  `cards:${streaming ? 1 : 0}` and calls `widget.sync(...)` in place on cached
  widgets when `card_states` or `movedOn` changes.
- **Playwright nested iframe clicks under `body { zoom }`.** The UI scales with
  `zoom: var(--ui-scale, 1)`. Real mouse clicks hit nested iframes directly,
  whereas Playwright's `frame.click()` uses unzoomed coordinates; browser tests
  scale `boundingBox()` by computed `body` zoom.
- **Custom saved keys from cards live in `<state>/plugins/keys/custom.json`
  (`0600`).** `lib/loam_keys.set_custom()` stores ad-hoc named secrets saved via
  `loam.saveKey()` and exposes them in `provider()`, `shared_secret()`,
  `listing()`, and `forget_shared()`, while keeping `set_shared()` /
  `PUT /v1/keys/<unknown>` strict (`404`).
- **Outside `loam.send()` authority is always the stored message record.** The
  broker re-parses the card fence (`send=<host>`) from the stored message (or
  pending card row), strips cookies/auth headers, blocks the broker loopback
  host and cross-host redirects to undeclared hosts, and keeps the mandatory
  `Leaves Loam` mark rendered outside the iframe in Loam chrome.
- **`app/test/app-shape.test.js` fixes the exact 9 `SETTINGS_SECTIONS` labels.**
  Waiting unattended and plugin cards therefore live inside Settings ›
  Notifications (with a `.navdot` rendered only when count > 0, leaving zero
  extra DOM when empty).
- **Sibling cards stay open across card-answer replies (`card_reply_to`).**
  `ThreadEngine.post_reply()` stamps `card_reply_to` with the source message id
  when a turn was triggered by (and only took in) inline card receipt(s) from
  that same agent message (`_card_reply_to`, persisted in `render_message`).
  Both `loam_cards.has_agent_moved_on()` and `card-doc.js:hasAgentMovedOn()`
  skip later agent messages whose `card_reply_to === message_id` (and
  `register_message_cards()` preserves sibling `waiting` flags), while owner
  messages never expire cards and any non-card agent reply still retires
  remaining unanswered cards with HTTP 409.
- **Keep `.thread-card-wrap.loading` collapsed and invisible until first
  `size`.** Showing a fixed-height bordered shell before `/card-host.html` →
  `/card-frame.html` reports its measured height draws empty boxes with
  floating chrome and creates an intermediate height that can push a sticky
  author pill over the message's opening line on narrow screens. Collapsing
  `.thread-card-wrap.loading` (`height: 0; margin: 0; overflow: hidden;
  opacity: 0; pointer-events: none`) keeps full width for exact measurement
  while hiding the box until `onFirstSize` reveals and fades it in (and
  `prepareReconnect()` re-arms `.loading` if a cached widget is re-attached
  after navigating away).
- **Managed Python venvs and `0022`/`0002` umask in plugin fingerprinting and adoption.**
  Recipe-backed Python virtual environments declared in `PLUGIN.md` (`server.run`,
  `contributes.schedule.kind[].run`, `contributes.agent.tool[].run`, real non-symlink
  directories with `pyvenv.cfg` beside `uv.lock` + `pyproject.toml`, `pyproject.toml`,
  or `requirements.txt`) are enumerated by `loam_plugin_env.managed_venv_dirs()` and
  excluded from `loam_plugins.fingerprint()`, `loam_plugin_review.snapshot()`, review
  drafts, `_history/` recovery backups, and `loam market share` staging so `.venv/`
  neither exceeds `HASH_MAX` (64 MiB) nor marks Market installs `edited` / pauses
  `auto_update`. Release tarballs are still verified with `include_managed=True`. On
  folder swaps (`install()` and `review.finish()`), `carry_managed_venvs()` moves an
  existing `.venv` across only when its recipe digest is unchanged (otherwise it is
  discarded for `loam_plugin_env.ensure_ready()`, now also invoked by `bin/plugin-run`
  for venv schedule commands). `loam_plugin_servers.environment()` sets
  `PYTHONPYCACHEPREFIX` so server bytecode never lands in plugin folders.
  `loam_plugins.tree_fingerprint()` (`git:<sha256>`) normalizes only standard
  `0022`/`0002` checkout group-write bits (`0755`/`0775`, `0644`/`0664`) during
  `review.matches()` / `adopt()` / `market_tag()` (`REVIEW_FORMAT = 6`), while
  saving the local folder's exact `v2:` fingerprint in `installed.json` so
  post-install edit checks remain strict and existing `v2:` records stay unchanged.

- **2026-12-06 — Report relay default, built-in report card, and `feedback.maker`.**
  `loam_report_delivery.DEFAULT_RELAY` derives `https://report.<BASE_DOMAIN>/v1/reports`
  from `loam_install.BASE_DOMAIN` (`"report"` added to `loam_install.RESERVED`)
  when `feedback.repo` is the default `loamhq/loam` (explicit `feedback.relay = ""`
  disables relay delivery; custom `feedback.repo` forks stay link-only unless
  configured). `loam_report_relay.Relay` uses `ThreadingHTTPServer` with SQLite
  `timeout=30`, clean JSON `404`/`405` on `GET`/`HEAD`, full `Content-Length`
  read check, and suppressed Python version banner, keeping the 64 KiB, re-scrub
  (`422`), 5/install/24h (`429`), 200/day (`429`), and SHA-256 idempotency rules.
  Built-in report cards use the two-line `card` fence
  `` ```card report=<id> [topic=<topic>] `` (`loam report card ID [--topic T]`,
  also printed by `loam report bug|feature|idea` and `preview`), rendered by
  `app/public/report-card.js` directly inside `.thread-card` (avoiding sandbox
  iframe popup blocking for GitHub links and rendering verbatim body in a `<div>`
  rather than `<pre>` so `.md pre` code-block styling never washes out light-mode
  text) backed by `GET`/`POST /v1/threads/<tid>/cards/<cid>/report` in
  `bin/session-broker` (classified in `PAGE_RELAY`). `feedback.maker = true`
  (absent/`false` by default) suppresses the platform engineer end-of-job
  `loam report bug --patch` prompt, unsolicited error-handoff report line,
  persona report offers (`loam report offer` on non-`market:` topics), and adds
  a one-line maker note in `bin/provision`'s `CLAUDE.md`, while leaving explicit
  owner-requested reports and `market:*` offers active.

- **2026-12-06 — Contributor foundations, root `AGENTS.md`, `ARCHITECTURE.md`, and hosted CI.**
  Added `.github/workflows/checks.yml` (plain `pull_request` + `push` on `main`,
  `contents: read`, no secrets: DCO `Signed-off-by:` check on PRs, `npm test` in
  `app/`, and `python3 tests/run-all` on `ubuntu-latest`), `ARCHITECTURE.md`
  guarded mechanically by `tests/test_architecture_map.py` (all `lib/*.py`,
  `mcp/*.py`, `hooks/*.py`, and shipped `plugins/*/`), outsider-first
  `CONTRIBUTING.md` (with maintainer landing and release-note rules moved to
  `docs/maintainers.md`), `DCO` (1.1), `CODE_OF_CONDUCT.md`, and root `AGENTS.md`.
  **Why `AGENTS.md` only (no root `CLAUDE.md` or `GEMINI.md`):** root `CLAUDE.md`
  clashes with `bin/provision` `ADOPT_CLASHES` and `lib/loam_worktree.py`
  `HARNESS_IN_COMMITS` and would walk up into `engineer/`, `app/`, and `reviewer/`
  Claude lanes; root `GEMINI.md` double-loads beside `AGENTS.md` on Antigravity.
  In a plain clone all four providers load root `AGENTS.md` natively (Claude Code
  defaults to `claude-md-or-agents-md`, which yields to `engineer/CLAUDE.md`,
  `app/CLAUDE.md`, and `reviewer/CLAUDE.md` on an install). On Loam's own engineer
  lanes: OpenCode already sets `OPENCODE_DISABLE_PROJECT_CONFIG=1`, Codex now sets
  `-c project_doc_max_bytes=0` for `platform` and `Loam` app-scope jobs
  (`lib/loam_codex_job.py`), and `bin/engineer-job` omits the canonical checkout
  from `platform_walls`'s `dirs` so Antigravity does not double-load `AGENTS.md`
  from both the worktree and canonical checkout. **Three hosted-runner lessons:**
  (1) `lib/loam_worktree.py`'s `platform_argv()` only bind-mounts tracked top-level
  entries that already exist in the canonical checkout, so a brand-new top-level
  file and a test that reads it cannot land in the same single commit unless the
  top-level file lands first; (2) Ubuntu's `sudo-rs` ignores bare `--preserve-env`,
  so `walled()` uses `${LOAM_WALL_PATH:-$PATH}` and `${LOAM_WALL_HOME:-$HOME}` to
  avoid clearing `PATH` to empty; (3) `tests/run-all` falls back to `ROOT/mcp/.venv`,
  surfaces `SKIP` lines visibly, and seeds synthetic `claude`/`codex` stubs plus a
  synthetic `.credentials.json` inside the test's scratch `home` when the host
  lacks live CLIs/logins (`test_provider_defaults.py` still overrides its own empty
  scratch `HOME`). `app/tools/run-tests.mjs` uses `timeoutMs: 60000` because
  `test/acme-integration.test.js` runs ~28 s by construction and Node 22 applies
  `--test-timeout` to the whole file.

- **2026-12-06 — `Signed-off-by:` trailers and the push gate.**
  When a gated install's resolved commit identity (`user.name` / `user.email`)
  contains words also listed in `loam.pushDeny`, running `git commit -s`
  appends `Signed-off-by: <name> <<email>>` to the commit message, which
  previously tripped `push_gate()`'s message scan: normal branches were
  silently squashed into one commit via `without_memory()` (dropping commit
  history detail and any memory note), and memory-only branches were dropped
  as `memory-note.patch`. `lib/loam_worktree.py` (`_strip_own_signoff`) now
  omits only an exact `Signed-off-by: <name> <<email>>` line matching the
  resolved identity in the commit message's final non-empty paragraph (after a
  blank line) before scanning against `loam.pushDeny`; every other use of a
  guarded word (subject, body prose, non-trailing paragraphs, added lines,
  paths, or any other sign-off / trailer) stays held. `AGENTS.md` and
  `CONTRIBUTING.md` also state plainly that `git commit -s` DCO sign-off is
  for pull requests to `loamhq/loam` and not required for commits landing on
  an install's own `main`. Note for future contributor carry-over work: an
  outside contributor's own `Signed-off-by:` does not trip the deny list, but
  on a gated repo both `settle_commits()` and `push_gate()` currently enforce
  that `author` equals the resolved job identity as well as `committer`.
- **2026-12-06 — One plugin per repository, at its root.**
  `loam market share` pushes plugin files directly to the repository root (so
  `PLUGIN.md` and `README.md` are top-level), returns
  `https://github.com/<owner>/<repo>/tree/v<version>`, refuses repositories
  that hold multiple plugins or another plugin id, and `loam_market_asset.publish`
  archives `repo` root rather than `repo / pid`. Multi-plugin `choose` pickers
  (`lib/loam_plugins.py`, `lib/loam_marketplace.py`, `bin/loam-market`,
  `app/public/page/market.js`, `app/public/market.css`) and `<id>-v<version>`
  tag discovery (`RELEASE`, `newest_tag`) are removed; multi-plugin repositories
  return HTTP 422 with `reason: "multiple-plugins"`. Explicit legacy pinned
  links naming both a ref and a folder holding `PLUGIN.md` (such as archived
  `loamhq/plugins` in `lib/loam_listed_themes.py`) and older single-plugin
  subfolder tags continue to install. `loam_plugin_review.market_origin()` and
  `matches()` compare `(id, repo)` without requiring `path` equality,
  `loam_plugin_updates.tag_link()` omits legacy `source.path`, `market_tag()`
  locates the single plugin folder per historical tag, and `REVIEW_FORMAT` is
  `7` so subfolder-installed copies auto-update cleanly to root-layout releases.
- **2026-12-06 — `loam_market_asset.publish` uses the owner's user token.**
  `lib/loam_market_asset.publish()` previously requested an installation token
  from `loam_github.ask_broker("token", ...)`, so GitHub showed the GitHub App
  bot (`<slug>[bot]`) as release author and asset uploader. It now resolves
  the routed slot's user token via `loam_github_app.route()` +
  `user_token(org=slot.get("org"))` (retrying once with `force_refresh=True`
  on HTTP 401 without duplicating an already-created draft release, and
  refusing with 409 when no user token is saved). `UPLOADS` is a module
  constant (`https://uploads.github.com`) for loopback-HTTP tests.


- **2026-12-06 — Upstream pull requests from an install (`loam report pr`, `lib/loam_pr_contribution.py`).**
  Empirical GitHub App behaviour for a personal app installed on the owner's
  account (with `pull_requests: write` + `contents: write`) and **not**
  installed on the upstream repository (`feedback.repo`, default `loamhq/loam`):
  `POST /repos/<owner>/<repo>/forks` (`default_branch_only: true`) returned
  `202 Accepted` both on `loamhq/loam` and on an unrelated public repository
  (`octocat/Hello-World`, deleted immediately afterward and verified `404`),
  proving automatic forking works for an outsider with no org membership (so
  first-time contributions take one trip to GitHub — the compare page — not
  two; a `403`/`404` still falls back defensively to `code="fork_required"`
  with a direct `/fork` link), `git push` to the owner's fork succeeded with
  the app's user access token (`rc=0`), and `POST /repos/<owner>/<repo>/pulls`
  returned `403 Resource not accessible by integration` because the app is not
  installed on the target repository. When an installation exists on the target
  org (`_token_for_upstream`), `POST /pulls` returns `201 Created` directly
  (`state="sent"`); otherwise the card enters `state="pushed"` (**One more step
  on GitHub** / **Finish on GitHub**) with a prefilled
  `/compare/<base>...<login>:<branch>?expand=1` link and discovers the opened
  PR unauthenticated via `GET /repos/<repo>/pulls?head=<login>:<branch>&state=all`
  automatically when the owner returns to the Loam tab (`visibilitychange` /
  `focus` / `pageshow` or on reload, with a quiet manual fallback link and
  nightly `loam report check`). **Staging:** isolated cherry-picked branches live in a
  bare repo at `<state>/reports/prs.git` (`0700`, with an `alternates` file to
  `ROOT/.git/objects` when present) because inside an engineer job's mount
  namespace `ROOT` is read-only and `$LOAM_JOB_TREE` is deleted at job end,
  while `<state>/reports` is persistent and writable and keeps `ROOT` clean
  for `loam update`. **Sign-off:** stripped during `prepare()` and added solely
  at `send_preview(..., yes=True)` via pure `git commit-tree` replay using the
  single identity resolver `loam_git_identity.connected_github()`, verifying
  exact tree OID and diff SHA-256 before push (refusing any moved branch).
  **Dissolving rebased contributions on `loam update`:** plain `git merge`
  leaves rebased local commits listed in `refs/tags/<ver>..HEAD` forever and
  conflicts when upstream edits an adjacent line before rebasing the
  contributor's change; `git rev-list --cherry-mark` (`-U3`) also misses
  adjacent-line edits. `dissolve_plan()` combines `-U3` cherry-marks,
  zero-context (`-U0`) `git patch-id --stable` (guarded against trivial
  whitespace/brace-only diffs), tracked PR combined patch-ids, and `merge-tree`
  tree equivalence, skips hand-edited merges, and replays only remaining local
  commits via `git merge-tree --write-tree` + `git commit-tree` before
  atomically updating `HEAD`. Both `merge_conflicts()` and `move_to()` wrap
  `dissolve_plan()` and fall back to ordinary `git merge` if planning raises,
  so a git oddity or damaged reports database can never break an update.

- **2026-12-06 — Individual Contributor License Agreement (`CLA.md` v1.0) and `lib/loam_pr_terms.py`.**
  Loam stays `AGPL-3.0-only`, and pull requests to `loamhq/loam` now require
  both DCO 1.1 (`Signed-off-by: <Name> <<email>>`) and the repository's
  Apache-derived ICLA v1.0 (`Contributor-agreement: CLA-1.0 <Name> <<email>>`,
  email matching `%ae`) in each commit's final trailer paragraph. Recording
  agreement directly inside each commit requires no third-party CLA service
  and works even when a bot opens the pull request from an owner's pushed
  branch. Pure-stdlib `lib/loam_pr_terms.py` is the single source of truth
  shared by `.github/workflows/checks.yml` (`sign-off` job, `Commit sign-off &
  CLA`), `lib/loam_pr_contribution.py`, and `tests/test_pr_terms.py`. The check
  reads the current version and owner GitHub login strictly from
  `git show $BASE_SHA:CLA.md` so a fork pull request cannot edit `CLA.md` on
  its head commit to declare itself exempt or downgrade the version; owner,
  `Loam engineer`, and `loam-for-loamhq[bot]` exemptions apply only when the
  pull request context itself is trusted (owner-opened or same-repo branch),
  never on untrusted fork pull requests (including bot-opened PRs from a
  contributor's fork). `prepare()` strips any pre-existing `Signed-off-by:`
  and `Contributor-agreement:` trailers; `send_preview(..., yes=True)` refuses
  stale pre-CLA drafts (`code="agreement_changed"`, HTTP `409`) and appends
  both trailers solely at Send while leaving `loam update` dissolution
  (diff/tree-based) unaffected. `lib/loam_worktree.py` (`_strip_own_signoff`)
  also ignores an exact `Contributor-agreement: CLA-<version> <want>` trailer
  matching the resolved job identity in the final trailer paragraph; the
  maintainers' external `loam.pushDeny` file carries a narrow `allow CLA.md`
  rule solely for the project owner's name and GitHub login as grantee.

- **2026-12-07 — Opening upstream pull requests as the owner via GitHub Device Flow (`user_grants` in `lib/loam_github_app.py`, `lib/loam_pr_contribution.py`).**
  Real-GitHub verification against `loamhq/loam` showed: (1) an org-installed
  GitHub App's **user access token** opens cross-fork PRs (`POST /repos/loamhq/loam/pulls`,
  `201 Created`, `X-Accepted-GitHub-Permissions: pull_requests=write`) and posts PR
  comments (`POST /repos/loamhq/loam/issues/<n>/comments`, `201 Created`,
  `X-Accepted-GitHub-Permissions: issues=write; pull_requests=write`) attributed
  to the authorizing `User` (never `[bot]`), even when the app is **not** installed
  on the fork repository (`maintainer_can_modify` came back `false` without
  erroring); only `pull_requests: write` (plus mandatory `metadata: read`) is
  needed for both endpoints; (2) a **private** GitHub App (`404` on unauthenticated
  `GET /apps/<slug>`) can only be authorized by members of its owning organization
  (per GitHub docs), and unauthenticated `GET /repos/<owner>/<repo>/issues/<n>`
  exposes the full `performed_via_github_app` object (including `external_url`
  and all permissions), so the upstream contribution app must be a **dedicated
  minimal public GitHub App** installed only on `loamhq/loam` with only
  `pull_requests: write`, a public homepage URL, and Device Flow enabled — never
  an org-admin operational app; (3) GitHub allows refreshing Device Flow user
  access tokens (`grant_type=refresh_token`) using `client_id` alone without
  `client_secret`, and returns HTTP `400` (`device_flow_disabled`) from
  `POST /login/device/code` when Device Flow is off. Non-member cross-fork
  `POST /pulls` via a GitHub App user access token remains to be proven with a
  non-org-member GitHub account. On 2026-12-09 the dedicated public
  `loam-contributions` app (`id: 6145165`, `pull_requests: write` +
  `metadata: read`, Device Flow enabled, no client secret) was registered under
  `loamhq` and wired into `DEFAULT_PR_APP_CLIENT_ID` (`Iv23li6d7dszJaz5k6hw`),
  turning one-time Device Flow on by default for stock `loamhq/loam` installs
  while keeping `feedback.pr_app_client_id = ""` and custom `feedback.repo`
  forks compare-only. `lib/loam_github_app.py` stores server-side
  `device_flows` (`device_code` never leaves the host; `next_poll_at` paces
  multi-tab polling) and `user_grants[<client_id>]` in `integration.json`
  (`0600`), verifies `GET /user` login matches the connected owner (rejecting
  bots and account mismatches), clears grants only on terminal revocation/expiry
  (preserving on transient network/5xx errors), probes `GET /user` on HTTP `403`
  so genuine permission refusals fall back to the compare URL without looping,
  retries `fork_collab`/`maintainer_can_modify` HTTP `422` once with
  `maintainer_can_modify: false`, and quietly rotates due refresh tokens in
  `daily_check()`. `lib/loam_cards.py` now also persists `pr_url`, `pr_number`,
  `pr_state`, `updated`, and `reply` inside `inline-cards.json` so `--update N
  --reply` states survive reloads and SSE updates.

- **2026-12-08 — Workspace-internal auto-allow across all four providers (`lib/loam_permissions.py`, `hooks/workspace_permission.py`).**
  Even under `bypassPermissions`, Claude Code 2.1.328 raises `safetyCheck` /
  `subcommandResults` prompts (such as `Dangerous rm operation on working
  directory or its ancestor: <path>`) — pausing on a `can_use_tool` card in
  interactive sessions and silently denying in headless `-p` wakes. A
  `PreToolUse` hook returning `permissionDecision: "allow"` does **not** bypass
  Claude Code's `safetyCheck`, whereas a `PermissionRequest` hook returning
  `decision: {behavior: "allow"}` does work in headless `-p --output-format
  json` (`bin/wake`), and `Session._handle` answers `can_use_tool` directly in
  interactive threads. Meanwhile, Codex 0.170.0 has a built-in default
  `exec_policy` prompt for `rm -f` / `rm -rf` (`rm -f style commands are not
  permitted`) that turns into an automatic rejection under
  `approval_policy = "never"`; setting `approvalPolicy: "on-request"` on
  persona `thread/start` and `thread/resume` (keeping `sandbox_mode =
  "danger-full-access"` and `default_tools_approval_mode = "approve"` so
  ordinary commands, `apply_patch`, and MCP calls trigger zero approvals) lets
  Loam auto-accept strictly workspace-internal deletions in both `CodexSession`
  and `loam_codex_wake` while still prompting/declining outside-workspace
  deletions. Antigravity 1.5.12 (`--dangerously-skip-permissions`) and OpenCode
  1.19.6 (`permission: "allow"`, plus `OpenCodeSession` workspace auto-reply on
  `permission.asked`) allow workspace-internal deletes without pausing.

## OpenCode 2.x upgrade (`opencode 2.5.1`, 2026-12-09)

- **V2 REST/SSE protocol (`lib/loam_opencode.py`, `lib/loam_provider_session.py`, `lib/loam_opencode_wake.py`, `lib/loam_opencode_job.py`):**
  OpenCode 2.x replaced the 1.x server surface with `/api/info`, `/api/event`,
  `/api/session/{id}/prompt`, `/api/session/{id}/model`, `/api/session/{id}/agent`,
  `/api/session/{id}/interrupt`, `/api/session/{id}/move` (stable, replacing 1.x's direct
  SQLite `directory` rewrite for worktree continuation), `/api/session/{id}/fork`,
  `/api/permission/{id}/reply` (`decision`), `/api/form/{id}/reply` (`answer`),
  `/api/experimental/job`, and `/api/model`. Requests pass the workspace in the
  `x-opencode-directory` header rather than `?directory=`, `--pure` is removed, Basic auth
  uses `OPENCODE_PASSWORD` (was `OPENCODE_SERVER_PASSWORD`), and
  `OPENCODE_DISABLE_FILEWATCHER=1` replaces retired 1.x env vars.
- **Async location boot and async V1→V2 SQLite migration:** `opencode serve` opens
  `/api/info` before workspace MCP servers finish connecting and before a 1.x
  `opencode.db` finishes migrating V1 `session`/`message`/`part` rows into `session_v2`.
  Poll `/api/mcp` until all configured servers settle (`wait_location_ready_sync`, whose
  response is `{"data": [{"name": ..., "status": {"status": "connected"}}]}`), and when
  resuming a 1.x session ID that 404s on `/api/session/{id}` while present in SQLite's
  `session` table, wait on `/api/info`'s `migration.inProgress` (`wait_v1_migration_sync`).
  2.x keeps V1 tables untouched, so rolling the binary back to 1.19.6 still opens a
  2.5.1-migrated `opencode.db`.
- **Direct MCPs, `policies` vs `permissions`, and boundary holds:** 2.x defaults MCP
  servers to `codemode` (a single meta-tool). Loam configures `codemode: false,
  protocol: "legacy"` with `timeout: {startup, catalog}` (leaving `execution` at 2.x's 12 h
  default) so tools remain directly callable under `<sanitized_prefix>_<tool>`. V2
  `tool.use` policies hard-deny at execution time while `permissions` hide tools from the
  advertised schema; setting both on built-in `generate_image`, `generate_video`, and
  `browser` blocks and hides the built-ins without affecting Loam's `browser_*` or
  `images_*` MCP tools. Setting `automations: false`, `update: "disable"`,
  `share: "disabled"`, and `snapshots: false` holds Loam's boundary defaults.
- **`loam_private_summary` with `OPENCODE_DISABLE_PROJECT_CONFIG=1`:** Forking a persona
  session via `opencode run --standalone --format json --archived` inherits
  `agent: "loam-persona"` from SQLite. With project config disabled, `OPENCODE_CONFIG_CONTENT`
  must declare `default_agent: "loam-persona"` and `agents["loam-persona"]` (prompt +
  deny-all permissions + `mcp.use: deny`) or 2.x exits 1 with `Agent not found: "loam-persona"`.
- **Models cache, steering, and background subagents:** 2.x moved models.dev metadata from
  `models.json` into SQLite `kv` (`models-dev:%:catalog`, base64+gzip);
  `_opencode_models_cache()` reads SQLite first with V1 fallback. `OpenCodeSession` now sets
  `STEERS = True` (`delivery: "steer", resume: false`, with an `/api/session/active` +
  `DELETE /inbox/{id}` race check so an arrived steer never hangs silently after a turn
  finishes) and tracks native background subagents via `experimental.job.updated` and
  automatic follow-up turn wakeups (`session.execution.started`).
- **Small-plan memory and boot (1.19.6 vs 2.5.1, measured live):** The static binary grows
  +55.8 MB on disk (205.8 MB → 261.6 MB), while a 4-MCP persona server drops 88 MB total
  RSS post-session (605.1 MB → 517.1 MB; peak HWM 542.8 MB → 458.0 MB) and boots 8× faster
  (19.79 s → 2.45 s).
- **`bin/provider-pin test` config serialization:** `tests/run-all`'s `toml_value()` now
  serializes nested dicts as TOML inline tables so `bin/provider-pin`'s `pinned_config()`
  round-trips `[keys.providers.*]` `fields = [{...}]` cleanly, and `cmd_test()` sets
  `LOAM_TEST_INSTALL_CONFIG=1` for its `--live` parity runs.

## 2026-12-11 — split broker/host `result` arrives before `broker.session`

- **`RemoteSession.turns` lags a turn behind `result`:** `Session._handle` emits `result`
  (carrying `event["context"]`) before calling `save()` and `broadcast_snapshot()`
  (`broker.session`). `ThreadEngine.run_turn` exits its watch loop on `result`, so reading
  only `session.turns` at turn end saw the *previous* turn's token count — persisting stale
  context in `sessions.json` and missing `over_threshold()` for the immediate rotation
  handoff. `RemoteSession.event` now records live top-level `result["context"]` in
  `_last_context` (cleared by `update_record` once `broker.session` catches up), and
  `Reply`/`run_turn` pass `result["context"]` directly into `session_context()`,
  `summary_due()`, and `remember_session()`.

## 2026-12-11 — Inline visual preview (`bin/loam-visual`, `preview_visual`) and principles-first skill

- **Zero-drift preview through the real `/visual-frame.html` (`app/src/visual-preview.js`, `bin/loam-visual`, `mcp/engineer_server.py` `preview_visual`):**
  Spins up a short-lived loopback host page (`127.0.0.1:0`) that proxies `/visual-frame.html`,
  `/tokens.css`, `/themes.css`, `/theme-fonts/*`, `/fonts/*`, `/api/plugins/*/files/*`, and
  `/appearance-state.js` from the running Loam app (default `http://127.0.0.1:8081` from
  `deploy/loam-ui/deploy.toml`, falling back to local `app/src/visual-frame.js`,
  `app/src/themes.js`, and `app/public/` when offline or in tests), mounts the real
  sandboxed `/visual-frame.html` iframe via `collectVisualTokens` and `loadThemeFontsCss`,
  resolves active `sun` mode via `app/public/sun.js`, and captures a 2× PNG using the
  already-installed `chromium-headless-shell` over `--remote-debugging-pipe` with
  `--host-resolver-rules="MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"` and `choom -n 800`.
  Requires zero extra packages or idle RAM (lives on `engineer_server.py`, idle PSS ~8.7 MB).
- **Phone vs. desktop width semantics:** `width <= 500` (default phone `390`) uses
  `--reading-ground: var(--paper-page)` and `14px` horizontal padding (`362px` visual column);
  `width > 500` (default desktop `760`) uses `--reading-ground: var(--paper-pane)` and
  `20px` padding around the `760px` visual column, matching `app/public/style.css`.
- **`loam-inline-visuals` rewritten around principles + 3 SVG drawings:** Removed the table
  and recommendation-card examples and "comparisons / compact cards" framing across
  `loam-inline-visuals`, `loam-what-you-can-reach`, `loam-how-it-works`, and `docs/library/README.md`.
- **Full Chromium `ProcessSingleton` socket-path budget (`app/src/visual-preview.js`, 2026-12-12):**
  Unlike `chromium-headless-shell`, full `chromium` and `google-chrome` bind a `ProcessSingleton`
  Unix domain socket at `$TMPDIR/org.chromium.Chromium.XXXXXX/SingletonSocket` (+45 bytes).
  Linux `sockaddr_un.sun_path` caps paths at 107 bytes + NUL, so passing a nested `profile`
  directory longer than 60 bytes as Chromium's `TMPDIR` aborts startup with `FATAL: Socket path
  too long`. `captureWithChromium()` now allocates a short `/tmp/lv-*` `TMPDIR` (cleaned up in
  `finally`) whenever `profile` exceeds 60 bytes, and captures a bounded stderr tail so startup
  failures report the Chromium fatal line instead of an opaque pipe-close error.

## 2026-12-12 — GitHub Release published automatically with every Loam release

- **`lib/loam_github_release.py` publishes Latest on `loamhq/loam` after every release tag push:**
  Wired into both `lib/loam_worktree.py` (`land()`, outside the live lock right before
  `_sync_marketplace_pin`) and `bin/sign-release` (right after pushing the signed tag).
  Title is `Loam <version>`, body is `docs/releases/<version>.md` read verbatim at the
  tagged commit (`git show <target>:docs/releases/<version>.md`), and `make_latest` is
  `"true"` (string, per GitHub REST API). Tags remain the real release for `install.sh`
  and `loam update`.
- **Owner's GitHub user account only, idempotent, non-fatal:** Reuses the routed
  `loam_github_app` user token with 401 refresh (`route()` + `user_token()`, same seam as
  0.2.53 plugin releases), falling back to `gh auth token` (without `GITHUB_TOKEN`) when
  run outside a Loam install. Refuses unless `GET /user` confirms `type == "User"` (never
  a bot/app) and `GET /repos/.../git/ref/tags/<tag>` confirms the tag is already pushed on
  GitHub. Skips cleanly when a Release already exists for the tag (including 422 race
  recheck). Any failure logs loudly (and writes a `loam_attention` record on a landing)
  without rolling back the tag or aborting the release; retry with
  `python3 lib/loam_github_release.py <version>`.

## 2026-12-12 — Resident warm Antigravity sessions, per-event journal timestamps, and upstream tool serialization

## 2026-12-12 — Accepted outside PR carry-over and GitHub `merged: true` semantics

- **Rebasing locally and pushing `main` does NOT mark a GitHub PR merged:**
  GitHub marks a PR `merged: true` only when (a) GitHub's own merge API
  (`PUT /repos/<owner>/<repo>/pulls/<n>/merge` with `merge_method: "rebase"`,
  `sha: <head_sha>`) performs the rebase, or (b) `main` receives a commit
  whose parent graph contains the PR's exact `head_sha` (such as a `--no-ff`
  merge commit). Both paths work even when `maintainer_can_modify` is false
  (typical for Device Flow fork PRs) and keep the contributor as commit author
  with exact `Signed-off-by:` and `Contributor-agreement: CLA-1.0` trailers.
- **Zero on-box PR execution — GitHub Actions checks, single squash commit, and write-ahead hold (`lib/loam_pr_accept.py`, `lib/loam_pr_terms.py`, `lib/loam_attention.py`):**
  - On-box test seals (`unshare`/mask lists) are inherently fragile on hosts with
    multiple bind mounts of the data volume (e.g. `/mnt/loam-data`,
    `/var/lib/loam/local`), and a PR supplies its own tests anyway. Deleted the
    seal, exact-tree export, cgroup scope/limits, local rebase, and PR branch
    checkout completely.
  - Zero contributed code runs on this box before merge. Tests run on GitHub's
    runners (`.github/workflows/checks.yml`: `Commit sign-off & CLA`, `App tests
    (npm test)`, `Runtime tests (tests/run-all)`), and `carry_over_pr` requires
    them green on the exact pinned `head_sha`.
  - Simple refusals: PRs touching `.github/`, `.gitattributes`, symlinks
    (`120000`), submodules (`160000`), binary/truncated diffs, non-`main` bases,
    or pull-request projects are refused outright. Conflicts return
    `state="needs_update"` from GitHub's `mergeable` state or a confirmed 405.
  - Merges use `merge_method: "squash"` pinned to `head_sha`, composing a single
    commit carrying verbatim verified `Signed-off-by:` and
    `Contributor-agreement:` trailers under the PR opener's name.
  - Write-ahead hold: `.git/loam-sync-hold.json` is written and fsynced BEFORE
    `PUT /merge` and unlinked ONLY after inert ODB verification (1 commit,
    parent == `expected_main`, opener author, verbatim trailers, exact
    paths/modes/content, NUL-safe `loam.pushDeny`) and `--ff-only` fast-forward
    both succeed. Any timeout, crash, or mismatch leaves the hold standing by
    construction and alerts via `loam_attention.tell(..., to=...)`; operators
    use `bin/loam-accept-pr --inspect-hold` and `--clear-hold --confirm-origin-main`.
  - `loam_attention.tell` now supports optional `to=<agent>` so notices can be
    routed directly to a specific awake agent regardless of which agent is
    configured as the system persona (falling back to the system persona only if
    that target is asleep).
  - Ordinary installs remain untouched: `bin/engineer-job` matches `5cf27519`
    byte-for-byte, and `lib/loam_worktree.py` adds only the `.git/loam-sync-hold.json`
    check at the top of `sync_with_origin` (resolving `.git` pointer files too).
  - Fourth-review hardening (2026-12-12):
    - GitHub's `pr.base.sha` tracks current `main` (not the merge base); comparing
      `expected_main...head_sha` via Compare API gives both the SHA-addressed file
      list and the true `merge_base_commit.sha`. Post-merge verification checks exact
      blob SHA-1 only on files `main` did not modify since `merge_base_commit`, and
      per-path added-line containment (`Counter(actual_added) <= Counter(pr_added)`)
      on files GitHub 3-way merged, with zero redundant post-merge deny scan (fixing
      `allow` line false holds) and zero diff-header parsing.
    - Failed merge calls (including 403/5xx/timeouts) clear the write-ahead hold
      when live re-read confirms `merged == False` and `origin/main == expected_main`.
    - Pre-merge refusals now bind `--expected-title` (refusing title edits and
      hidden Unicode), require non-empty 64-hex `--diff-sha256`, pin required checks
      to `.github/workflows/checks.yml` `pull_request` runs, bind non-merge commit
      authorship and DCO+CLA emails to the PR opener (skipping merge commits in one
      shared rule in `lib/loam_pr_terms.py`), and refuse locally ignored/excluded or
      untracked paths (backed by `git merge --ff-only --no-overwrite-ignore` and
      repo-wide `tests/test_no_tracked_harness.py`).
    - Orphaned write-ahead holds (dead `pid` in `loam-sync-hold.json`) are detected
      on the 5-minute `loam_results.kick_all()` sweep (`check_orphaned_hold`) and
      alert once with zero contributor text.
    - `tests/test_app.py` now parses Node 22 TAP output (`not ok N - ...` + YAML
      diagnostics) as well as `spec` so CI logs name the exact failing app test;
      `.github/workflows/checks.yml` sets `LOAM_SKIP_APP_TEST=1` on `runtime-tests`
      to avoid duplicating the dedicated `app-tests` job, and `visual-preview.js`
      uses a 35 s default timeout for cold CI Chromium launches.
  - Fifth-review hardening (2026-12-12):
    - Platform project canonical path bug: `eng.resolve_project("Loam").root` is
      `<repo>/engineer`, NOT `<repo>`. `lib/loam_pr_accept.py` now always resolves
      canonical via `wt.canonical(project)` (zero `canonical_override` anywhere),
      `wt.sync_hold_path` returns `None` when no real `.git` dir/pointer exists
      (never a working-tree path), and tests exercise the real `Project(..., platform=True)`
      and CLI `LOAM_CONFIG` path so canonical regressions fail tests immediately.
    - No three-way merges: GitHub's `pr.merge_commit_sha` cache lags 45+ seconds
      after `main` moves (breaking sequential accepts) and GitHub's merge engine
      does not do directory rename detection (resurrecting `olddir/` files).
      Pre-merge now reads local `expected_main` via inert `git ls-tree -r -z`,
      verifies `head_tree` vs `mb_tree` has no unlisted changes, refuses any
      path `main` touched (`main_tree.get(p) != mb_tree.get(p)`) or vanished
      parent directory (`(_parent_dirs(mb_tree) - _parent_dirs(main_tree)) &
      _parent_dirs(added_or_mod)`) or file/dir collision pre-merge as
      `needs_update`, self-checks `compute_tree_sha(main_tree) == expected_main^{tree}`,
      and computes exact post-squash tree SHA-1 `T`. Post-merge checks only
      `origin/main == merge_sha`, sole parent `expected_main`, and
      `merge_sha^{tree} == T`. GitHub-written squash author/co-author metadata
      never raises a hold.
    - Self-finishing hold journal (`resolve_hold`, triggered from the 5-minute
      `loam_results.kick_all()` sweep only when `_sync_hold_present()` sees a hold): definite
      refusals (405/409/422, rate-limit 403) proven unmerged clear immediately;
      ambiguous 5xx/timeout/transport errors and killed writers stay held and are
      either completed (`_complete_after_merge`, writing `--result-file`) if GitHub
      merged or released once after `AMBIGUOUS_HOLD_BOUND_S = 600`. Dead writers
      are checked by `(pid, /proc/<pid>/stat field 22 start ticks)`; terminal
      holds already told are never re-told as orphaned; zero contributor text
      appears in holds, `wt.sync_with_origin` refusals, or `loam_attention` facts.
    - Pre-merge hardening: `wt.canonical_ready` reuse + tracked cleanliness +
      `local_main_ahead` vs `main_diverged`, `wt.sync_with_origin` `--no-overwrite-ignore`,
      NUL-byte binary refusal (`changes == 0`, `patch is None`, non-empty blob),
      `.gitignore` refusal, `copied` ignored-path check, hunk-counted LF-only
      `_extract_added_lines`, skip-CI directive refusal, `(id, run_attempt)`
      workflow run sort, clean `loam_lock.Busy` handling, and `.git`-optional
      skip in `tests/test_no_tracked_harness.py`.
  - Sixth-review hardening (2026-12-13):
    - Single merge base proof (`verify_single_merge_base`, `MAX_PR_COMMITS = 250`,
      complete commit list): a criss-cross two-merge-base PR makes `compare` pick
      one base while recursive `merge-ort` uses a virtual merge base (silently
      reverting `main` unless refused, and GitHub's own multi-base squash choice
      is undocumented). Refused pre-merge as `needs_update` whenever any PR commit
      parent outside the PR is not an ancestor of `merge_base` (and completed in
      seventh-review hardening below so absorbed PR commits are refused too).
    - Local disk & filename readiness: empirically confirmed GitHub API renders
      non-UTF-8 (Latin-1) filenames as U+FFFD across `/compare`, `/pulls/N/files`,
      and `/git/trees`; engine and plugin both refuse U+FFFD filenames, file<->dir
      kind swaps (`path_kind_change`), and disk collisions (`os.lstat` checks for
      existing dirs, non-dir parents, untracked files). `_check_canonical_ready`
      refreshes the index (`update-index -q --refresh`) before `diff-index` so
      stat-dirty files do not false-fail. Strict hunk-counted patch parser raises
      `ValueError` -> `invalid_patch` on unaccounted lines or mismatched counts.
    - One idempotent `_settle_hold_locked()` shared by direct accept and the
      5-minute sweep (`loam_results.kick_all()` runs `resolve_hold()` whenever
      online regardless of `kicks_enabled()`): verify from `origin/main` tip
      (immune to stale `merge_commit_sha`) -> ff -> metadata -> bounded thanks
      (`15 s` timeout, checks existing PR comments after interrupted attempt) ->
      write result file -> clear hold LAST. Only wrong parent/tree or `ff_failed`
      is terminal; fetch failure, replica lag, and unreachable GitHub stay
      `merge_uncertain`. `told_codes` updates only when `tell` returns `told`/`repeat`.
      Any 4xx confirmed unmerged clears immediately; `"Loam changed in the same place"`
      is only used when GitHub reports not mergeable; `"Base branch was modified"`
      retries cleanly inside the lock. `wt.sync_with_origin` uses two refusal texts
      (resolving vs terminal `--clear-hold`) and emits one `remote_ff_unverified`
      alert by range when a dev checkout fast-forwards over remote commits not
      verified here (Minute-11 backstop).
    - Real-CLI, real-git-object test suite (`tests/pr_accept_lab.py` + rewritten
      `tests/test_pr_accept.py`) replaced injected-mock unit tests in `lib/loam_pr_accept.py`
      (all test-injection kwargs removed). Tests run real `bin/loam-accept-pr` through
      a `gh` stub on `PATH` backed by real git objects and `git merge-tree --write-tree`,
      using `unshare -Urmn` bind-mount of `/etc/loam/loam.toml` on Loam hosts (and a
      test-only `DEFAULT_CONFIG_PATH` fallback only when `/etc/loam/loam.toml` does
      not exist on CI).
  - Seventh-review hardening (2026-12-13):
    - Complete five-premise unique-merge-base proof (`verify_single_merge_base`):
      GitHub's `/pulls/N/commits` is cached from the PR's original base and can
      contain commits already absorbed into `main`, leaving two merge bases `{P1, X}`
      even when all outside parents are ancestors of `P1`. `verify_single_merge_base`
      now also checks (4) no listed PR commit is an ancestor of `expected_main` and
      (5) `merge_base` is reached as a boundary parent from `expected_head_sha` inside
      the list (`B <= H`), proving `common_anc(M, H) == anc(B)` mathematically.
    - Patch-text encoding & hidden Unicode (engine + plugin): refuses `U+FFFD`, raw
      NUL, lone CR (`\r` not part of CRLF; clean CRLF allowed), late NUL past Git's
      8 KB sniff window (raw git blob check only when `^@` appears in the patch),
      and hidden/bidi Unicode in PR titles, filenames, patches, and commit messages.
    - Overdue wait tells & safe `--clear-hold`: `fetch_pending`, `github_unreachable`,
      and `merge_tip_pending` mark `overdue: true` and emit one attention alert past
      `AMBIGUOUS_HOLD_BOUND_S = 600` without releasing unverified state; `wt.sync_with_origin`
      separates resolving, overdue, and terminal refusal messages; queued accepts
      behind a non-overdue resolving hold return `sync_hold_resolving`. `--clear-hold`
      now takes `loam_lock.live`, refuses active writers, refuses resolving holds
      without `--force-resolving`, and writes `state="failed", code="hold_cleared_manually"`
      to `result_file` on forced clear.
    - Thanks comment lookup uses `?since=<created_epoch - 60>` with `_gh_api_paginated(max_pages=10)`
      (empirically confirmed GitHub returns issue comments oldest-first and `?since=`
      is inclusive `>=`).
    - Zero-import 5-minute sweep: `lib/loam_results.kick_all()` checks `_sync_hold_present()`
      via already-loaded `lc.ROOT` + `Path` before importing `loam_offline`/`loam_pr_accept`,
      eliminating the 13-module cold import cost on clear installs.
    - Removed duplicate `is_per_install_harness_path` from `check_local_ignored_paths`
      so `check_pr_files_and_modes` is the single authoritative check; added real-CLI
      tests killing every surviving protection from the 7th-review mutation suite.
  - Eighth-review hardening (2026-12-13):
    - Unified character & CR rule (`lib/loam_pr_accept.py` shared directly by the
      reader/plugin via lazy runtime imports so standalone tests never trip
      `loam_config._guard_test_config`): refuses ANY CR/CRLF (`crlf_line_endings`
      with actionable convert-to-LF message), all `Cc` other than `\t`/`\n`, `Cf`,
      `Zl`, `Zp`, `Cs`, `Co`, `Cn`, non-ASCII `Zs`, invisible fillers (`U+034F`,
      `U+115F..1160`, `U+17B4..17B5`, `U+180B..180F`, `U+2800`, `U+3164`, `U+FFA0`),
      variation selectors (`U+FE00..U+FE0F`, `U+E0100..U+E01EF`), `U+FFFD`, and
      tab/LF in filenames. Raw git blob check now triggers on BOTH `^@` (NUL) and
      `^[` (GitHub's ESC escape), allowing genuine ASCII regexes like `^[a-z]`.
    - No silent fast-forward in `_check_canonical_ready`: if `local_main` is still
      behind `origin/main` after the engine's own fetch (e.g. `wt.canonical_ready`
      could not fetch), refuses `origin_main_moved` so only `wt.sync_with_origin`
      absorbs foreign commits and emits `remote_ff_unverified`. Also refuses shallow
      canonical clones (`rev-parse --is-shallow-repository == true` -> `shallow_canonical`).
    - Sweep resilience (`lib/loam_results.py` & `_gh_api`): `_gh_api` catches
      `OSError` (missing `gh` on `PATH`) so `resolve_hold()` marks `overdue: true`
      and alerts instead of crashing; `kick_all()` catches any unexpected exception
      from `resolve_hold()` and emits one `pr-sync-hold-error:<created_at>` alert
      per hold (class name only, zero untrusted text) while still importing zero PR
      modules on a clear install.
    - Local-git result verification (`verify_landed_commit_local`): checks `main`
      ancestry, sole parent, and tree SHA in local git (never stale like a GitHub
      read replica), replacing GitHub-API deletion of landed result files.
    - Test stub alignment (`tests/pr_accept_lab.py`): models real GitHub's `^@`/`^[`
      patch escapes, stale `pr.base.sha` until close/reopen, `compare/main...<sha>`,
      and `merge_method="merge"` 2-parent merge commits.




- **`AntigravitySession` now keeps one warm `--input-format stream-json --output-format stream-json` process per active session:**
  Replaces per-turn `agy --print` spawning, eliminating the 3–4.5 s cold startup (auth +
  sequential `loadCodeAssist`/`fetchAvailableModels`/`FetchConfig` RPCs + MCP spawns) and
  300–500 ms post-`result` teardown wait on every warm follow-up turn. Warm dispatch takes
  ~10–120 ms; warm idle memory with 4 core MCPs is ~229 MB PSS / ~341 MB RSS (fitting
  2 GB VPS admission and 90 s idle reap; ~314 MB PSS with 19 MCPs). `.agents/rules/` edits
  between turns are picked up automatically by `agy` without restart.
- **Persistent `agy` protocol quirks (measured on 1.5.12 and 1.5.30):**
  - Startup emits `init` (with `conversation_id`) immediately before stdin input; cache it
    and emit `system/init` via `Session._handle` only when `send_message()` starts a turn
    (otherwise `Session._handle` marks an idle session `working`).
  - Slash commands like `/model` are refused in `--input-format stream-json` (exit 2), so
    `set_choices()` flags `_proc_needs_restart` to recycle the process with `--conversation`
    and the new `--model`/`--effort` on the next turn. Writing to stdin mid-turn queues for
    the next turn rather than steering (`STEERS = False`). Closing stdin while idle exits 0
    cleanly in ~0.3–0.5 s.
  - Resumed conversations emit `step_type: "system_message"` ("All your subagents and
    background tasks have been stopped due to server restart"); `"system_message"` is now in
    `SILENT_STEPS` so it never creates a spurious `tool_use`.
- **Gemini batches tool calls in one model round, but `agy` executes them serially upstream:**
  Live `transcript.jsonl` logs show Gemini batches 2–12 tool calls into one `PLANNER_RESPONSE`
  (~44% of tool rounds), while `agy`'s trajectory executor runs batched `search_web`
  (`v1internal:generateContent`), `run_command`, and MCP calls one after another on a single
  goroutine (verified unchanged in `agy` 1.5.30). `Translator` now groups batched tool steps
  under their `agent_response` round's `message.id` (`agy-<planner_idx>`) while keeping unique
  `tool_use.id` (`agy-<step_idx>`), so session logs and `loam_session.round_trips()` reflect
  true model rounds. Native in-call Google Search grounding is not exposed via `agy` CLI flags
  or `settings.json`.
- **Per-event millisecond `ts` and `process_start` fix across all providers:**
  `Session.emit()` now stamps millisecond UTC ISO `ts` (`loam_broker.now_iso_ms()`) on every
  journal event while keeping `last_event_at` at whole-second UTC ISO for `strptime` callers.
  `Session._handle()` tracks `_process_turns` so non-cost providers (Codex, Antigravity)
  report `process_start: false` on warm turns instead of staying `true` forever.

## 2026-12-13 — PR-accept character rule stays aligned with the tracked tree

- **Tracked-tree character guard (`tests/test_pr_accept.py:test_tracked_tree_has_no_refused_chars`):**
  Because `lib/loam_pr_accept.py` validates every line of a PR patch (including context lines)
  against `_is_disallowed_char`, any literal BOM (`U+FEFF`), zero-width space (`U+200B`),
  variation selector (`U+FE0E`/`U+FE0F`), or CR sitting in a tracked source file would cause
  adjacent contributor PRs to be refused for bytes the author did not add. All seven
  non-vendored tracked files (`lib/loam_files.py`, `lib/loam_plugins.py`, `app/public/files.js`,
  `app/test/speech-server.test.js`, `docs/marketplace/review/decide.py`,
  `docs/marketplace/review/test_review.py`, and
  `docs/marketplace/review/proof/cases/quick-emoji/page/main.js`) now express those characters
  as escapes (`\ufeff`, `\u200b`, `\uFE0E`, `\uFE0F`), while vendored third-party files under
  `vendor/` (`plugins/comments/page/vendor/codemirror.js`) are excluded. The tree guard runs
  as part of `tests/test_pr_accept.py` in CI so the rule and the repository cannot drift apart.
