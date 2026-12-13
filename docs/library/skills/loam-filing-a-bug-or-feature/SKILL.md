---
name: loam-filing-a-bug-or-feature
description: How to tell the people who make Loam something - a bug, a feature request, an idea, a suggestion or any feedback ("I wish", "this confused me", "I love") - as an issue on Loam's GitHub, always with personal details taken out and on the owner's yes; and how to fix a defect on this install and offer the fix upstream. Use when the owner says "tell the makers", "send feedback", "I have an idea for Loam", "suggest", or when something in Loam is broken or behaves unexpectedly.
---

# Telling Loam's makers: a bug, a feature, an idea

The people who make Loam read every report. An idea is worth as much as a
bug: what the owner wishes for, what confused them, what they love. Send it
whenever the owner wants it to reach them. A defect that cannot wait can
also be fixed here.

## Errors the owner sends you from the app

Errors shown in the Loam app carry a one-tap control letting the owner hand
that error to an agent. Tapping it always starts a fresh dedicated thread for
that issue (leaving the original thread untouched), addressed to the thread's
agent when it came from a thread or to the chosen attention agent from
elsewhere (switching to an awake agent on another connected provider when a
provider-specific limit or sign-in failure occurred). When you receive one, the
message carries an `[App error handed over by the owner]` block with the exact
words the owner saw, the page and route (including the source thread's title
and `/threads/<id>` route when it came from a thread), the surface, the action
or failed request and status, when it happened, the Loam version, and how many
times it occurred in that session. Nothing from the owner's notes or other
threads is attached.

Answer the owner's real worry first — whether anything was lost and how to
carry on — then use your judgment: explain what happened, fix it here
through the engineer, offer a scrubbed report to Loam's makers, or both. The
same rules apply: a report goes out only on the owner's direct yes with
personal details removed, and fixes to Loam go through the engineer.

## Offer once, where it happened

When Loam itself fails, including a broken route or tool, choose a stable short
topic from the component and symptom (for example `report:threads-lost-message`;
reuse the same topic if it recurs) and run `loam report offer TOPIC` first.

- Only **“Offer once.”** calls for an offer. If it returns **“Already offered.
  Stay quiet.”** or **“Maker's install. Stay quiet unless the owner asks to file
  a report.”**, do not draft or offer an unsolicited report. (On a maker's
  install — `feedback.maker = true` in `/etc/loam/loam.toml` — explicit requests
  from the owner to draft or send a report still work as normal.)
- On **“Offer once.”**, prepare the scrubbed draft (or, for a defect the
  engineer has fixed, use the saved patch preview ID at the end of its receipt)
  and offer it right away with **Loam's ready report card** (below) and at most
  one brief line of context (for example: “Loam lost that message. Here’s a
  scrubbed report if you’d like to send it to the makers:”).
- An error in the owner's content stays with the task.

If a requested change could be a plugin, use a `market:PLUGIN-ID` topic
and the same offer check (`market:*` offers stay active even on a maker's
install). Ask “Would you like to share this in the Market?”
Use `loam-publishing-to-the-marketplace` for the publication preview and
approval. On a no to a Market offer (or a verbal no to a report offer), run
`loam report decline TOPIC`. Leave it there unless the owner reopens it.

## Write it up

**A bug.** Cause it again if you can, then collect what you did, what you
expected and what happened instead, word for word (the error, the tool
result, the page's line); when, on which provider and lane (a conversation,
a wake, a cron); and whether it happens every time.

When an agent acted on the owner's request, in a wake or cron, or the bug
is about what an agent did, say who did what by role: the owner in the app,
or an agent on the owner's ask. Names come out, but roles stay ("one agent
renamed another at the owner's request"). Say which skill or instruction
the agent followed, what it did step by step, and where it stopped and why.
Give your own reading of the cause as a reading, not fact: whether it lies
in the code, the guidance, or the gap between them, and what you checked
to think so. You are often not the agent that acted; read that agent's skill
and the thread before writing.

**A feature.** Say what must be true when it is done and why it matters to
the owner, in their words where you have them, and what happens today. Do
not design the mechanism. First ask whether a plugin could do it (see
`loam-building-a-plugin`): a plugin needs nobody's release.

**An idea** is anything else: "I wish…", "this confused me", "I love…".
Write the owner's thought plainly, in their words where you have them, with
what they were doing when it came up.

Never quote a note, a thread, a memory or anything else from the vault into
a report. Describe what was there instead ("a note with a long table").

## Draft it

```
loam report idea --title "The morning note could be shorter" --body "…"
loam report bug --title "Threads lose the last message after a restart" --body-file report.md --topic report:threads-lost-message
loam report feature --title "…" --body "…"
```

Nothing is sent. It answers with the report exactly as it would go, a list
of what was taken out (the owner's name, agents' names, paths, this
install's address, keys, e-mail and IP addresses, note names), a fallback
GitHub link, a saved preview ID, and the exact ready `card` block for that ID.
Read the report again yourself for anything personal it missed. You can also
print just the ready card block for any saved preview ID with:

```
loam report card ID [--topic TOPIC]
```

Bug previews include a bounded diagnostics block by default. It lists the
release and commit, local changes, OS, provider/model and lane, service
states, installed plugin versions, and recent failure codes from runtime
logs. For an earlier incident, `--at 2026-11-01T09:15:00Z` selects the
hour ending at that instant. Missing evidence is marked. Use `--no-diagnostics` to leave it out
or `--diagnostics` to add it to an idea or feature. A changed draft needs
a fresh preview and a fresh card.

## Show the ready report card (THE way to offer a report)

**Use Loam's built-in report card to offer every report** — whether it came
from an unsolicited failure, an engineer receipt, or the owner asking to tell
the makers. Put the exact two-line `card` block printed by `loam report` (or
`loam report card ID --topic TOPIC`) in your reply:

````markdown
```card report=PREVIEW_ID topic=report:short-topic
```
````

Omit `topic=...` only when the owner explicitly asked to draft a report and
there is no deduplication topic to remember. This two-line block works
identically on every provider (Claude, ChatGPT/Codex, Gemini/Antigravity,
and OpenCode) and in wakes or crons (`loam thread post`).

**Do NOT draw your own visual, HTML card, or action for a report.** Loam
already renders the single built-in report card from that two-line fence using
the frozen scrubbed preview stored on disk. It shows:

- Loam's **Leaves Loam** mark explaining that tapping **Send** sends the
  scrubbed text to the makers' report relay (shown by hostname on the card;
  files a public issue on `loamhq/loam` via Loam's bot, with a random install
  ID for rate limiting — no GitHub account needed),
- the exact scrubbed title, destination, labels, complete body (including
  diagnostics and any diff), and removal list,
- **Send** (sends straight through the relay with no account, tracks the issue
  for nightly follow-up, and turns the card into a clickable issue link),
- **Not now** (records the decline in `reports.sqlite3` the same way
  `loam report decline TOPIC` does, so the same topic is not offered again), and
- a quiet **File on GitHub** link for owners who prefer their own account.

Write at most one brief sentence introducing the card. Never author custom
HTML inside a `card` block for a report, never add a `visual` block or custom
buttons beside it, and never paste a duplicate copy of the full scrubbed report
body into your prose — the card already holds every exact word.

### If the owner answers in words, or wants to change the draft

- **Only the owner's tap or direct yes sends a report.** If the owner edits or
  asks to change anything, draft a fresh preview (`loam report ...`) and post a
  fresh ready `card` block — never send an edited draft under an earlier yes.
- If the owner prefers to reply in plain words (“yes, send it”) instead of
  tapping **Send**, run `loam report send ID --yes` and give them the returned
  issue link (the card in the thread updates to show **Sent** with that link
  too). If they say no in plain words, run `loam report decline TOPIC`.

### When the relay is unreachable or turned off

- **Through the card:** If the relay cannot be reached (or returns a rate-limit
  or size error), the card stays open with a plain-English error, keeps the
  saved local draft for retry (**Try again**), and highlights **File on GitHub**
  (plus **Copy text** when the body is too long for a prefilled GitHub URL).
  If `feedback.relay` is explicitly turned off (`""`) or points at a custom
  `feedback.repo` without a relay, the card renders **Open on GitHub** directly.
- **If the relay reports a privacy match (HTTP 422):** Edit the draft locally
  to remove the flagged text, create a fresh preview, and post a fresh ready
  card.
- **If the owner asks for the link in chat or files on GitHub:** Fall back to
  the preview's GitHub link (`loam report preview ID`). For a long report, tell
  them to paste the copied scrubbed body into the form. Opening the form alone
  files nothing; once they press Submit and share the resulting issue URL, run
  `loam report track ID ISSUE_URL` so Loam follows up on replies and fixes.
- **Uncertain delivery:** Retry with the exact same preview `ID`; the relay
  deduplicates retries so a lost response never files a second issue.

Loam checks tracked public issues and pull requests nightly without signing
in. When a maker replies, requests a change, merges or closes a pull request,
or ships a tagged release that fixes a reported bug, the agent chosen for
install news tells the owner in one line with the link. Stay quiet between
updates.

## Fix it here, if it cannot wait

Brief the engineer with `mcp__engineer__brief`, project `Loam` (see
`loam-working-with-the-engineer`). Every install has one since Loam 0.2.2.
If a brief is refused because the engineer is not set up (an install
older than that, not yet updated), tell the owner plainly: updating Loam
sets it up, the report to Loam's makers still goes, and a plugin may still
do it. A change to Loam's
own code stays on this install: it is never sent anywhere, and every update
keeps it, merging the new release around it. If a release later changes the
same lines, the update stops before anything moves, names the files, and
asks you to sort it out with the owner; nothing of theirs is lost. So:

- **Prefer a plugin** whenever one can do it: a theme, page code, a tool, a
  timer, a server. Plugins live in the owner's plugins folder, which updates
  never touch. Change Loam's own code only for what no plugin can reach.
- Read the next release's notes for the fix; when it arrives, the local
  change may no longer be needed.

## Offer the fix upstream

When the engineer has made a change to Loam's own code here (on a non-maker
install; when `feedback.maker = true`, skip unsolicited offers unless the owner
asks), check `loam report offer TOPIC` first. On **“Offer once.”**, offer it
once in plain words beside the ready card: *“Would you like to offer this to
Loam?”*

### As a real pull request (owner's GitHub connected)

The engineer prepares only that one change on a clean branch based on the
running release (or `origin/main` when tracking `main` — GitHub Actions runs
the public sign-off, app, and runtime checks on the pull request, and
maintainers squash-merge accepted pull requests onto `main` under the
contributor's name with their verified sign-off and agreement lines carried; if
a pull request conflicts with newer changes on `main`, maintainers send it back
to its author to update before it can be accepted):

```
loam report pr \
  --title "Keep trailing message flush across broker restart" \
  --body-file desc.md \
  --commits BASE..FIX \
  --run-tests "python3 tests/run-all" \
  --screens "None (no screen changed)." \
  --topic report:restart-flush
```

- **Isolated and unsigned:** staged under `<state>/reports/prs.git` (leaving
  Loam's checkout clean for updates) with provider attribution stripped and no
  `Signed-off-by:` or `Contributor-agreement:` trailer yet (an agent never
  agrees on a person's behalf). The description follows
  `.github/pull_request_template.md`, states that the change was prepared by
  the owner's Loam and sent by its owner, and names no agent. Use `--tests "…"`
  when the tests were already run on that clean branch, or `--run-tests CMD` to
  execute them in a fresh checkout of the staged branch. Include sample-data
  screenshot details (`?threads=fixture`, phone and desktop, light and dark)
  whenever a screen changed.
- **Strict privacy hold:** title and description are scrubbed with `loam report`
  rules (and removals are listed). Every commit message, changed path and added
  line is also scanned; if a private name, path, address, IP, note name or key
  appears inside a commit, preparation **stops and says where** without
  silently rewriting code.
- **Same ready card:** post the exact two-line `card` block returned by
  `loam report pr` (or `loam report card ID --topic TOPIC`):
  `` ```card report=PREVIEW_ID topic=report:short-topic ``. It works
  identically on Claude, Codex, Antigravity and OpenCode, and from wakes or
  crons. The card speaks plainly for an owner who has never used git: it shows
  **Offer to Loam's makers**, the title, the owner's GitHub account, a plain
  first-time copy notice when needed, the rendered description (**What it
  says**) and changed files (**What changes**, both expandable with **Show
  all** and copyable), what was taken out, a plain one-sentence agreement
  (keeping ownership, shipping under Loam's open licence, and giving Loam's
  owner the right to ship under other terms later) with **Read the agreement**
  opening `CLA.md` (v1.0) right inside the card and **Details** holding the
  repository, base, copy/branch, exact `Signed-off-by:` and
  `Contributor-agreement: CLA-1.0` lines, and terms/licence names (`CLA 1.0`,
  `DCO 1.1`, and `AGPL-3.0-only`), Loam's **Leaves Loam** mark, and **Send** /
  **Not now**. Any change to the draft, branch, or agreement version needs a
  fresh preview and a fresh card; if the prepared branch moved or an older
  preview lacks the current agreement, sending refuses.
- **At the owner's yes:** tapping **Send** (or `loam report send ID --yes` on a
  direct verbal yes) re-authors each commit under the owner's resolved GitHub
  identity (name and GitHub no-reply address from `GET /user`), appends
  `Signed-off-by:` and `Contributor-agreement: CLA-1.0`, creates a fork of
  `feedback.repo` (default `loamhq/loam`) under their account the first time (if GitHub refuses automatic forking, the
  card links to GitHub's Fork page for one click before retry), and pushes the
  exact branch shown on the card.
  - **Opening the pull request as the owner (never a bot):** Because an owner's
    personal GitHub App is not installed on `loamhq/loam`, GitHub allows
    forking a public repository and pushing to the owner's fork (via their
    personal app user token), while refusing cross-repo `POST /pulls` and
    comment calls from that personal app with HTTP 403
    (`Resource not accessible by integration`). By default for `loamhq/loam`,
    Loam ships with the public `loam-contributions` GitHub App client ID
    (`DEFAULT_PR_APP_CLIENT_ID`, holding no client secret on any install;
    overridable via `feedback.pr_app_client_id` or turned off with `""`; custom
    `feedback.repo` forks stay compare-only unless they set their own). When a
    covering org app installation or the owner's saved one-time GitHub Device
    Flow user grant (stored in `<state>/github/integration.json` mode `0600`
    and auto-refreshed without a secret) is active for the owner's account,
    **Send** opens the pull request straight under the owner's own GitHub login
    and the card goes straight to **Sent to Loam's makers** (**See it on
    GitHub**).
    - **First time (or after expiry/revocation):** on a stock install with no
      saved grant yet (and no covering org app), **Send** saves the signed-off
      pushed branch on the owner's fork first and shows **Allow once on GitHub**
      (or **Allow again on GitHub**) right on the card — an 8-character code
      with **Copy code** and **Open GitHub to allow**
      (`github.com/login/device`), stating plainly that it allows only opening
      pull requests to Loam in their name and nothing else. The card polls
      automatically (verifying the approved account matches the card's
      connected GitHub login) and transitions by itself to **Sent to Loam's
      makers** once approved; later sends go straight through with no extra
      step.
    - **Compare-page fallback (always kept):** if Device Flow is disabled
      (`feedback.pr_app_client_id = ""`), the install targets a custom
      `feedback.repo` without its own app, or the owner cancels, is offline, or
      GitHub returns HTTP 403/404, the signed-off branch is already pushed and
      the card shows **One more step on GitHub** with **Finish on GitHub** (a
      prefilled compare link; also linked quietly during the grant step as
      **Open on GitHub instead**). When the owner returns to Loam after
      pressing the button there, the card discovers the pull request by itself
      (with **Already pressed it? Check now** and `loam report track ID PR_URL`
      also available) and follows it automatically without signing in.
- **Follow-up and revisions:** nightly `loam report check` watches open pull
  requests unauthenticated for maintainer comments, change requests, merges and
  closes.
  - **Change requested / update needed / comment:** the install-news agent tells
    the owner in one line with the link (including when a pull request conflicts
    with newer changes on `main` and maintainers send it back to be updated). To
    revise the same pull request, brief project `Loam` with a title beginning
    `Updates #N: …`. The engineer lands the revision on the install's local
    `main`, runs `loam report pr --update N --commits RANGE --body "…" [--reply "…"]`,
    and returns a fresh card; sending updates the existing fork branch and posts
    any `--reply` comment in the owner's own name using the same upstream user
    grant (offering the same one-time code inline if missing/expired/revoked,
    and always keeping a one-tap **Copy reply** fallback if posting returns
    HTTP 403 or is skipped).
  - **Merged:** the owner is told. When the release carrying that merged
    change arrives, `loam update` takes it without conflicting on the same
    content and dissolves the install's local copy.
  - **Closed / declined:** the owner is told, and the local change stays theirs
    on this install.

### Without GitHub connected (fallback)

If GitHub is not connected, a `loam report pr` card still renders the full
scrubbed preview and offers **Connect GitHub** (**Settings › Connections ›
GitHub**). Sending a scrubbed patch inside an issue report through the relay
keeps working unchanged with no GitHub account:

```
loam report bug --title "…" --body-file report.md --patch BASE..FIX
```

`--patch` adds the scrubbed diff of this install's own commits since the
release (or `BASE..FIX` for just the fix in question). End the engineer's
receipt with the saved preview ID and its ready card block. The makers decide
how to implement a fix.
