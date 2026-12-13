# Maintainer landing and releases

How the maintainers' install pushes to `main` and cuts signed releases.
Outside contributors should start with [CONTRIBUTING.md](../CONTRIBUTING.md).

## The maintainers' install pushes to `main`

Loam is built with Loam: the maintainers run it, and its platform engineer
develops it. Each job tests the proposed merge in its own clone. For a
fast-forward, the job branch tip itself is the candidate. The landing
checks both tips under the project lock before advancing `main` and pushing.
If either tip moves during testing, it builds and tests a fresh candidate.
Repeated races move testing under the lock so a busy project can still land.
Commits made in the job during a test stay on its branch for the next landing.
Maintainer job commits and landing merges use the resolved job identity.
See [Git attribution](attribution.md).

Before any push to this repository, the landing's push gate checks every
commit the repository does not have yet. Its author and committer must
match the resolved identity. The gate scans added lines, paths and commit
messages against the install's deny list of private names (ignoring exact
`Signed-off-by:` and `Contributor-agreement: CLA-<version>` trailer lines for
that resolved identity, which is already public in the commit's metadata). The
landing holds a commit that fails (`push_gate` in `lib/loam_worktree.py`).
A branch that changes only the engineer's memory folder still goes through merge
and the push gate, and skips the project's test suite unless a release tag is
requested. A hold that names only the engineer's memory note or a commit's
message is not the work's: the change lands as one commit without them, and the
note is kept beside the job (`land` in the same file).

## Releases

A release is a tag on `main` equal to the version in `manifest.json`, made
by a landing that asks for one (`release-tag` in the job's directory). An
install updates by moving its checkout to the newest release tag on its
`origin` ([docs/update.md](update.md)).

Before requesting the tag, write `docs/releases/<version>.md` and link it
from `CHANGELOG.md`. The Loam landing and `bin/sign-release` check the
commit being tagged for both a nonempty `## For your agent` section and a
nonempty `## In the app` section.

Write `## For your agent` for the agent who knows the person and decides whether
to tell them. For each noticeable change, say in plain words who it matters
to, what they will see or can do, and how to try it. Give the words they can
say to their agent or the place to click. Mark each change **Major** if it
is worth a message for the people it affects, or **Small** if it is worth
a line only when it affects something they use. Group fixes people will
never notice into one short **Behind the scenes** line. A release with
one real change takes a few lines. Put any contributor detail under
`## Developer details`, which the agent can skip. Use generic descriptions
of the people and agents involved.

Write `## In the app` for the owner reading **Settings › What’s new**. Keep it
brief, warm, and free of technical jargon (no "SSE", "seams", or "parity"):

- Under `### Major`, put each headline as `#### <Short title>` followed by **one
  plain sentence** saying what to expect, and optional metadata bullets:
  - `- **Where:**` how to find it in plain words.
  - `- **Image:**` a filename under `docs/releases/images/` (e.g. `1.2.3-thing.png`)
    **only when the change is visible on a screen** — a real, cropped phone-width
    still from synthetic fixture screenshots (no personal names, addresses, or
    clips, and no picture for invisible changes).
  - `- **Show me:**` a deep link when there is one (`settings:<section>`,
    `chat:new`, `files`, `apps`, or `market`).
  - `- **Ask:**` a short prefilled question that opens a new chat with the
    owner's default agent (never sent automatically).
- Under `### Small`, put one concise bullet per item (`- **Title** — One short
  line.`), with no picture or buttons.
- Leave out behind-the-scenes work. Earlier releases show their `### Major`
  items in the same short form; older releases without `## In the app` fall back
  to titles only with their **Full notes** link on GitHub.

For example:

```markdown
# Loam 1.2.3

## For your agent

- **Major · People who use Files to share folders.** Download a whole
  folder as one ZIP. In Files, open the folder's menu and choose Download.

## In the app

### Major

#### Download a whole folder at once
Grab any folder and everything inside it as a single ZIP whenever you want a copy to take with you.
- **Where:** In Files, open any folder’s ⋯ menu and choose Download as zip
- **Image:** 1.2.3-folder-zip.png
- **Show me:** files
- **Ask:** How does downloading a folder as a ZIP work?

### Small

- **Faster search in Files** — File names now match as you type.
```

Once `docs/releases/signers` holds a key, a release must be an SSH-signed
tag, and installs refuse one that does not verify against the keys they
already hold. The landing signs it when the checkout has a signing key, and
otherwise leaves it for `bin/sign-release` on the machine that holds the
key ([docs/signing.md](signing.md)).

After a release tag is pushed to `loamhq/loam`, the release path
(both the landing in `lib/loam_worktree.py` and `bin/sign-release`) runs two
follow-up steps outside the lock:

1. **GitHub Release (`lib/loam_github_release.py`).** Publishes a GitHub
   Release for the pushed tag on `loamhq/loam`, titled `Loam <version>`, with
   the body read verbatim from `docs/releases/<version>.md` at the tag, and
   marked **Latest** (`make_latest="true"`). Tags remain the source of truth
   for `install.sh` and `loam update`; the GitHub Release only updates the
   public page, repository sidebar, and watcher notifications. It authenticates
   under the owner's own GitHub user account — never a bot or app account —
   reusing the routed `loam_github_app` user token (with 401 refresh) and
   falling back to `gh auth token` when run outside a Loam install, and verifies
   both that the tag exists on GitHub and that `GET /user` is a `User` account
   before creating. It is idempotent (skipping cleanly when a Release for that
   tag already exists) and non-fatal: if publishing fails, the pushed release
   tag is left intact, the failure is reported loudly (and through
   `loam_attention` on a landing), and it can be retried with
   `python3 lib/loam_github_release.py <version>`.
2. **Market reviewer pin (`lib/loam_marketplace_pin.py`).** Opens a pull
   request in `loamhq/marketplace` updating the Market reviewer's
   `review/config.json` to that named release commit, waits for `review-tests`
   and `review-proof` to pass, and merges it. If either check fails, the pull
   request stays open, `main` stays on the prior pin, and the failure is
   reported loudly in the release output (and through the install's attention
   seam on a landing). A scheduled fallback workflow
   (`.github/workflows/loam-pin.yml`) catches tags pushed outside that path.

## Contributor agreement records

Agreement to [CLA.md](../CLA.md) is recorded directly inside each contributed
git commit — no third-party hosted CLA service is used — so every record stays
in this repository and travels with the commit even when a bot opens the pull
request or a maintainer rebases the branch onto `main` (always keep both the
author and the commit message's trailers when rebasing).

Each outside commit carries two lines in its final trailer block, checked by
`lib/loam_pr_terms.py` in `.github/workflows/checks.yml`:

- `Signed-off-by: <Name> <<email>>` (DCO 1.1)
- `Contributor-agreement: CLA-1.0 <Name> <<email>>` (email matching `%ae`; for
  contributions sent from a Loam install, `<id>+<login>@users.noreply.github.com`
  ties the record to the contributor's numeric GitHub account ID and login)

To answer who agreed to which version, when, and for which contribution:

```sh
git log --grep='^Contributor-agreement:' \
  --format='%H %cI %an <%ae> | %(trailers:key=Contributor-agreement,valueonly,separator=%x2c%x20) | %s'
```

(`%cI` is the committer timestamp recorded when the contributor committed or
tapped **Send** on an offer card; `git show <commit>:CLA.md` shows the exact
agreement text in force at that commit. If a maintainer later rebases an
accepted commit onto `main`, `%aI` remains the commit's author timestamp and
the original pushed SHA stays referenced in the GitHub pull request.)

Before merging a pull request that lists a human `Co-authored-by:` line, verify
that co-author also added their own `Contributor-agreement:` trailer.

**Maintainer exemptions:** on trusted pull requests (opened by the owner named
in the base commit's `CLA.md`, or pushed from a branch inside the base
repository itself), commits authored by the project owner, the maintainers'
install engineer, or `loam-for-loamhq[bot]` are exempt. On fork pull requests
from outside contributors — including pull requests opened by Loam's bot from
an outside contributor's fork branch — no exemption applies.

**No separate corporate CLA for now:** Loam ships only the individual agreement
(`CLA.md`); this is acceptable while contributors submit their own work or work
their employer has permitted or waived under clause 4, and insufficient only if
a company insists on a corporate-executed agreement before its employees may
contribute (at which point a corporate CLA can be added without re-signing
existing `CLA-1.0` commits because clause 4 already accommodates one).

## Carrying over accepted outside pull requests

Gated repositories (`loam.pushGate = true`) refuse commits whose author or
committer differs from the install's resolved identity. Accepted outside pull
requests are carried over via GitHub's squash-merge without running any
contributed code on the maintainer's box, so this box never pushes a
foreign-authored commit and the push gate keeps zero carve-outs:

- **Off by default:** Outside-PR acceptance is gated by a single root-owned
  switch `[feedback] accept_enabled = true` in `/etc/loam/loam.toml` (default
  off, read directly with zero environment-variable override). `bin/loam-accept-pr`
  re-checks it at start and under the live lock immediately before writing the
  write-ahead hold and calling GitHub's merge API.
- **Zero on-box execution of contributed code:** `bin/loam-accept-pr`
  (`lib/loam_pr_accept.py`) never runs PR tests locally, never rebases or checks
  out a contributor's branch, and never touches the working tree before
  post-merge verification succeeds. All public tests run on GitHub's runners,
  pinned strictly to GitHub Actions workflow `.github/workflows/checks.yml` on a
  `pull_request` run for the exact pinned `--head-sha` (`Commit sign-off & CLA`,
  `App tests (npm test)`, and `Runtime tests (tests/run-all)`).
- **Simple pre-merge refusals, single merge base, & no three-way merges:** Any pull
  request targeting a branch other than `main`, any pull-request project (`--project`),
  or any pull request that touches `.github/`, `.gitattributes`, `.gitignore`, a
  symlink (`120000`), a submodule (`160000`), a non-UTF-8 (`U+FFFD`) filename, a
  file-to-directory or directory-to-file kind swap (`path_kind_change`, refused
  identically by plugin and engine), any per-install harness, locally ignored, or
  colliding disk path in the canonical checkout (existing untracked file, existing
  directory where a file is created, or non-directory parent / symlinked parent), a
  binary (even with `changes == 0`), truncated, >250-commit, or oversized diff, a
  malformed patch, Windows CR/CRLF line endings (`crlf_line_endings`, refusing any
  `\r` with an actionable message to convert files to LF), non-UTF-8 (`U+FFFD`),
  raw NUL, non-printable control characters (`Cc` other than tab/LF, including ESC
  `\x1b`), invisible/format/separator Unicode (`Cf`, `Zl`, `Zp`, `Cs`, `Co`, `Cn`,
  non-ASCII `Zs`, Hangul/Mongolian/Braille fillers, and variation selectors) in PR
  titles, filenames (which also refuse tab and LF), patches, or commit messages
  (refused identically by plugin and engine, checking raw git blobs whenever `^@`
  or `^[` appears in a JSON patch to catch late NUL past Git's 8 KB sniff window
  and GitHub's ESC escape while permitting literal ASCII `^@`/`^[`), a changed or
  skip-CI PR title (`--expected-title`), a non-opener GitHub commit author, or
  missing/mismatched DCO+CLA (skipping merge commits via one shared rule in
  `lib/loam_pr_terms.py`) is refused before merge. Before calling GitHub's merge
  API, `bin/loam-accept-pr` refuses shallow canonical checkouts (`shallow_canonical`),
  refreshes the canonical index stat cache (`git update-index -q --refresh`) before
  checking tracked cleanliness, never silently fast-forwards behind `origin/main`
  (`origin_main_moved` — foreign commits are absorbed and reported only through
  `wt.sync_with_origin`), proves `merge_base` is the unique merge base of `expected_main` and `expected_head_sha`
  (complete PR commit list `<= 250` containing `expected_head_sha`, `merge_base`
  ancestor of `expected_main`, no listed PR commit an ancestor of `expected_main` —
  catching GitHub's stale `/pulls/N/commits` list when `main` already absorbed a PR
  commit — every outside parent an ancestor of `merge_base`, and boundary-parent
  reachability from `expected_head_sha` to `merge_base`, refusing multi-base
  histories as `needs_update`), reads the local `expected_main` tree via inert
  `git ls-tree -r -z`, checks that `main` touched neither any PR path nor any parent
  directory of PR files (and that `head_tree` vs `merge_base` has no changes outside
  the manifest), self-checks its pure-Python tree hash against `expected_main^{tree}`,
  and deterministically computes the exact expected post-squash tree SHA-1 `T`. Any
  three-way merge in the same file, rename over a `main`-edited file, file/directory
  collision, or file resurrecting a renamed/deleted directory is refused pre-merge
  as `state="needs_update"` with nothing merged and no hold.
- **One squash commit on GitHub:** Under the live lock (using
  `lib/loam_worktree.canonical(project)` for the repository root and
  `canonical_ready` for local cleanliness/readiness), after verifying pinned
  `base.ref == "main"`, pinned `head.sha`, bound `--expected-title`, non-empty
  `--diff-sha256`, pinned GitHub Actions checks (exact non-empty `head_sha`, newest
  run by `(id, run_attempt)` on `.github/workflows/checks.yml`, job-name-free
  `checks_failed` message), opener authorship + DCO+CLA against `main:CLA.md`, and
  `loam.pushDeny` (strict hunk-counted LF-only parser honoring `allow` lines once,
  before merge), `bin/loam-accept-pr` calls `PUT /repos/<repo>/pulls/<n>/merge`
  with `merge_method: "squash"`, `sha: head_sha`, bound `commit_title`, and verbatim
  verified DCO+CLA trailers.
- **One idempotent settle function & hold cleared last:** Before calling GitHub's
  merge API, `bin/loam-accept-pr` writes and fsyncs `.git/loam-sync-hold.json` in
  the real gitdir (`wt.sync_hold_path`, never in a working tree;
  `state="merge_in_flight"`, recording `pid` and Linux `/proc/<pid>/stat` start
  ticks, zero contributor text). Direct accept and the 5-minute sweep
  (`loam_results.kick_all()`, which checks `.git/HEAD` and
  `.git/loam-sync-hold.json` via `_sync_hold_path()` before importing
  `loam_offline` or `loam_pr_accept`, importing zero extra modules when clear,
  running `resolve_hold()` whenever online regardless of `kicks_enabled()`, and
  emitting one deduplicated `pr-sync-hold-error:<created_at>` alert per hold if
  `resolve_hold()` ever raises an unexpected exception; `_gh_api` catches `OSError`
  so a missing `gh` binary keeps the hold waiting and triggers overdue alerts rather
  than crashing) both run the same idempotent `_settle_hold_locked()` in
  fixed order: fetch and verify `origin/main` tip (sole parent `expected_main`,
  `tree == T`, resilient to stale `pr.merge_commit_sha`) -> fast-forward with
  `git merge --ff-only --no-overwrite-ignore` -> metadata check (code-only note on
  mismatch, never holds) -> bounded thanks (`15 s` timeout, checks existing PR
  comments via `?since=` pagination across pages since GitHub returns comments
  oldest-first, so thanks is never posted twice, recording `comment_error` if
  uncertain) -> write `--result-file` -> clear `.git/loam-sync-hold.json` last.
  Only a wrong parent or tree on this PR's merge commit (`post_merge_mismatch`) or
  `ff_failed` is terminal; transient fetch failure, git replica lag, unreachable
  GitHub, or stale `merge_commit_sha` keep the hold resolving (`merge_uncertain`)
  and retry cleanly — and once past `AMBIGUOUS_HOLD_BOUND_S = 600` without
  releasing unverified state, mark `overdue: true` and emit one attention alert
  by wait code (`fetch_pending`, `github_unreachable`, or `merge_tip_pending`).
  Notification codes are recorded in `told_codes` only after `loam_attention.tell`
  succeeds (`told`/`repeat`). Any `4xx` merge response confirmed unmerged clears
  the hold immediately: only `mergeable=false`/`dirty` reports `"Loam changed in
  the same place"`, `"Base branch was modified"` retries cleanly inside the lock
  before returning `merge_retryable`, and all other `4xx` refusals return
  `merge_refused_<status>`. Ambiguous `5xx`/timeout/transport answers stay held up
  to 10 minutes (`AMBIGUOUS_HOLD_BOUND_S = 600`) before releasing once
  (`merge_unresolved_released`). As a backstop if GitHub ever completes a merge
  after an ambiguous hold was released, `wt.sync_with_origin` on a maintainer
  checkout emits one `remote_ff_unverified` attention alert naming the
  fast-forwarded SHA range (`local..remote`). `wt.sync_with_origin` uses three
  sanitized refusal messages when a hold stands: a non-overdue resolving hold tells
  landings to wait and not remove the file; an overdue resolving hold tells them to
  check git fetch / GitHub access and run `bin/loam-accept-pr --inspect-hold`
  without removing the file; and a terminal hold points to
  `bin/loam-accept-pr --clear-hold --confirm-origin-main <sha>` (never advising
  manual file deletion). Queued accepts hitting a non-overdue resolving hold return
  `sync_hold_resolving` (advising a short retry, never manual inspection).
  `bin/loam-accept-pr --clear-hold` acquires the live lock, refuses an active
  writer, refuses resolving holds unless `--force-resolving` is explicitly passed,
  and writes `state="failed", code="hold_cleared_manually"` to `result_file` on a
  forced clear.
- **Local-process trust boundary & local-records-first strips:** Any local process
  running as the install user already shares the reading agent's local filesystem
  and loopback access; the security boundary on Accept, Ask-changes, and Decline is
  the owner's live Authelia session plus the root-owned `/etc/loam/loam.toml`
  switch. Reads carry both `head_sha` and the `diff_sha256` printed at the very end
  of the served diff (rendered from the same atomic `compare` JSON as the digest,
  reading `gh` as raw bytes), so tail-truncated diffs cannot count as read and
  serving a new diff never re-binds an existing read. Result reconciliation verifies
  `landed` commits against local git (`verify_landed_commit_local`: `main` ancestry,
  sole parent, and tree SHA — never deleting genuine landed results on a stale
  GitHub read). Plugin strips derive state local-records-first (standing hold, then
  stored verified `landed` job, with GitHub's list only adding unrecorded external
  merges), refresh once when a job turns terminal after the cache was filled,
  inspect `/proc/locks` read-only without acquiring the worker flock, and claim a
  notification only when the hold records a confirmed delivery for that code.
- **Zero impact on ordinary installs:** No grant files, no wall changes, and no
  push-gate carve-outs exist. With `[feedback] accept_enabled` off, ordinary
  installs check only for `.git/loam-sync-hold.json` (stat-only, zero extra
  module imports on the 5-minute sweep) and use the stricter
  `--no-overwrite-ignore` flag on `sync_with_origin`. Contributor commits already
  on `origin/main` are outside `origin/main..main`, so later ordinary landings
  never rewrite them.
