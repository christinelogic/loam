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
committer differs from the install's resolved identity. To carry over an
accepted outside pull request while keeping the contributor as commit author
and ensuring GitHub marks the pull request as **merged** (so the contributor's
Loam notifies them and dissolves their local commits on update):

- **Off by default:** Outside-PR acceptance is gated by a single root-owned
  switch `[feedback] accept_enabled = true` in `/etc/loam/loam.toml` (default
  off, with no environment-variable bypass). Both `bin/loam-accept-pr` and any
  maintainer triage UI enforce it before reading or touching PR code.
- **Exact head binding & pre-checks:** `bin/loam-accept-pr`
  (`lib/loam_pr_accept.py`) requires `--head-sha <40-char-sha>` naming the exact
  commit that was reviewed. Before executing any contributed code, it requires
  local `main` to equal `origin/main` (refusing if local `main` is ahead or
  diverged), verifies the PR is open, non-draft, targets `main`, and still sits
  at `--head-sha`, checks GitHub's `"Commit sign-off & CLA"` run on that head,
  and independently verifies every commit against `main:CLA.md` with
  `lib/loam_pr_terms.check_commits`.
- **Short-lived, single-use, content-bound grants:** Once verified, it mints a
  short-lived grant (30 min clean / 2 h handoff) under
  `<state>/accepted-contributions/<grant_id>.json` (`0600`), masked with an
  empty read-only `tmpfs` inside every walled job (`lib/loam_worktree.py`).
  Every commit entry stores exact `sha`, author, `patch_id`, `diff_sha256`, and
  `body_sha256`. `push_gate` and `settle_commits` accept a foreign-authored
  commit only when an explicit grant is passed (never by scanning disk grants)
  and the commit matches an unconsumed grant entry 1-to-1 by exact original SHA
  or exact patch + verbatim message + author + DCO/CLA, always with
  `loam.pushDeny` fully enforced. Grants are permanently retired via
  `.consumed.jsonl` on completion so expired or replayed grants are refused.
  Without an explicit grant, `reauthor_landed`, `push_gate`, `settle_commits`,
  `push_origin`, and `land` behave identically to ordinary landings.
- **Allowlist test seal:** Whenever `wt.land` runs with an accepted-PR grant
  (clean rebase or conflict handoff), tests run inside `untrusted_test_argv` —
  a clean `git archive` export (zero host `.git/hooks` or `.git/config`) inside
  `unshare -Urmnpf --mount-proc` + `setpriv --no-new-privs` + `env -i`, with
  `$HOME` and `/tmp` replaced by disposable RAM `tmpfs`, `MCP_VENV` and `uv`
  bind-mounted read-only, `/etc/loam` and `/run/user/<uid>` masked empty
  read-only, and loopback-only networking. Ordinary landings keep
  `platform_argv` unchanged.
- **Clean rebase & tree verification:** Clean rebases land via GitHub's
  `PUT /repos/<repo>/pulls/<n>/merge` (`merge_method: "rebase"`, pinned to
  `head_sha`), fetch `origin/main`, verify `origin/main^{tree}` equals the
  tested tree *before* moving local `main`, and only then fast-forward local
  `main`. A tree mismatch or post-merge fetch/sync failure leaves local `main`
  untouched and reports `tree_mismatch` / `merged_sync_failed` loudly.
- **Sealed, non-steering conflict handoff:** Conflicts hand off to a threadless
  engineer job with `handoff_seal=True` (`--no-new-privs`, PID namespace,
  credentials/vault/plugins/canonical-`.git` masked, dotfiles/venv/clone
  `.git/config` & `.git/hooks` read-only, zero plugin MCP servers), read-only
  `brief.md` omitting contributor PR title and raw test output, pre-fetched
  `refs/loam/accepted-pr-<n>` pinned to `head_sha`, and a job-bound grant with
  `require_head_ancestor=True`. Completion waits for systemd unit exit and
  independently verifies canonical `main`, `origin/main`, and GitHub PR
  `merged` state rather than trusting writable `result.json`.
- Non-maintainer installs never invoke `bin/loam-accept-pr` and see zero
  change to ordinary landings or updates.
