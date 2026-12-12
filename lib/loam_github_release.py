"""Publish a GitHub Release on loamhq/loam whenever a Loam release tag is pushed.

Tags remain the source of truth for ``install.sh`` and ``loam update``. The
GitHub Release supplies the public release page, the repository sidebar's
Latest box, and watcher notifications:

- Title: ``Loam <version>``
- Body: ``docs/releases/<version>.md`` as committed at the tag
- Marked Latest (``make_latest="true"``), never draft or prerelease
- Published under the owner's own GitHub user account (reusing the routed
  ``loam_github_app`` user token with 401 refresh, or falling back to
  ``gh auth token`` on a maintainer's machine), never a bot or app account
- Verified against the pushed remote tag before creating, idempotent if a
  Release already exists for the tag, and non-fatal on failure (loud output
  without rolling back the release)

CLI (to retry or dry-run a release's GitHub Release by hand):
    python3 lib/loam_github_release.py [--repo loamhq/loam] [--dry-run] VERSION [COMMIT]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

import loam_offline
import loam_release_notes

API = "https://api.github.com"
API_VERSION = "2022-11-28"
DEFAULT_REPO = "loamhq/loam"
SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


class ReleasePublishError(Exception):
    """Raised internally when a GitHub API step fails; caught by publish_release."""


def read_notes_at_tag(repo: Path, tag: str, sha: str | None = None) -> tuple[str | None, str | None]:
    """Read ``docs/releases/<tag>.md`` verbatim as committed at ``tag`` (or ``sha``).

    Returns ``(body, None)`` on success or ``(None, error_detail)`` on failure.
    """
    tag_ref = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "-q", "--verify", f"refs/tags/{tag}^{{commit}}"],
        capture_output=True, text=True, check=False, timeout=30,
    )
    tag_sha = tag_ref.stdout.strip() if tag_ref.returncode == 0 else None
    if sha:
        sha = sha.strip()
        if tag_sha and tag_sha != sha:
            return None, f"local tag {tag} points to {tag_sha[:12]}, not {sha[:12]}"
        target = sha
    elif tag_sha:
        target = tag_sha
    else:
        return None, f"tag {tag} was not found in {repo}"

    rel_path = f"{loam_release_notes.DIRECTORY}/{tag}.md"
    done = subprocess.run(
        ["git", "-C", str(repo), "show", f"{target}:{rel_path}"],
        capture_output=True, check=False, timeout=30,
    )
    if done.returncode != 0:
        err = done.stderr.decode("utf-8", errors="replace").strip()
        return None, f"could not read {rel_path} at tag {tag}: {err or 'file missing'}"
    try:
        body = done.stdout.decode("utf-8")
    except UnicodeDecodeError as exc:
        return None, f"{rel_path} at tag {tag} is not valid UTF-8: {exc}"
    if not body.strip():
        return None, f"{rel_path} at tag {tag} is empty"
    return body, None


def _app_user_token(repository: str, *, force_refresh: bool = False) -> tuple[str | None, bool]:
    """Resolve the owner's user token via ``loam_github_app`` (same seam as 0.2.53
    plugin releases). Never requests an installation token."""
    try:
        import loam_github_app as github  # noqa: PLC0415
        data = github.load()
        slot, _inst = github.route(data, repository)
        org = slot.get("org")
        has_refresh = bool((slot.get("user") or {}).get("refresh_token"))
        tok = github.user_token(force_refresh=force_refresh, org=org)
        if tok:
            return tok, has_refresh
    except Exception:
        pass
    return None, False


def _gh_cli_token() -> str | None:
    """Resolve a user token from ``gh auth token`` without ``GITHUB_TOKEN``."""
    env = {k: v for k, v in os.environ.items() if k != "GITHUB_TOKEN"}
    try:
        done = subprocess.run(
            ["gh", "auth", "token"],
            capture_output=True, text=True, env=env, timeout=15, check=False,
        )
        if done.returncode == 0 and done.stdout.strip():
            return done.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def resolve_auth(repository: str = DEFAULT_REPO, *,
                 force_refresh: bool = False) -> tuple[str | None, bool, str]:
    """Resolve an owner GitHub user token without printing it.

    Prefers the routed ``loam_github_app`` user token (auto-refreshing), and
    falls back to ``gh auth token`` (e.g. when ``bin/sign-release`` runs on a
    maintainer's own machine outside a Loam install).
    """
    tok, has_refresh = _app_user_token(repository, force_refresh=force_refresh)
    if tok:
        return tok, has_refresh, "github_app_user"
    if not force_refresh:
        gh_tok = _gh_cli_token()
        if gh_tok:
            return gh_tok, False, "gh_cli"
    return None, False, "none"


def make_api(token: str, *, refresh=None):
    """Build a minimal GitHub REST helper returning ``(status, json_body)``.

    If ``refresh`` is supplied and returns a new token, retries once on HTTP 401.
    """
    state = {"token": token, "refreshed": False}

    def call(method: str, path: str, body: dict | None = None,
             ok: tuple[int, ...] = (200, 201, 204)) -> tuple[int, dict | list]:
        url = path if path.startswith(("https://", "http://")) else f"{API}{path}"
        loam_offline.guard_url(url, f"GitHub {method} {path.split('?')[0]}")
        data = json.dumps(body).encode("utf-8") if body is not None else None
        while True:
            headers = {
                "Authorization": f"Bearer {state['token']}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": API_VERSION,
                "User-Agent": "loam-github-release",
            }
            if data is not None:
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(url, data=data, method=method, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
                    raw = resp.read()
                    parsed = json.loads(raw) if raw else {}
                    if resp.status not in ok:
                        raise ReleasePublishError(f"GitHub {method} {path} answered {resp.status}")
                    return resp.status, parsed
            except urllib.error.HTTPError as exc:
                raw = exc.read().decode("utf-8", errors="replace")
                if exc.code == 401 and 401 not in ok and refresh is not None and not state["refreshed"]:
                    state["refreshed"] = True
                    new_tok = refresh()
                    if new_tok:
                        state["token"] = new_tok
                        continue
                if exc.code in ok:
                    try:
                        return exc.code, json.loads(raw) if raw else {}
                    except ValueError:
                        return exc.code, {}
                try:
                    msg = json.loads(raw).get("message") or raw[:200]
                except ValueError:
                    msg = raw[:200]
                raise ReleasePublishError(f"GitHub {method} {path} failed ({exc.code}): {msg}") from None
            except (OSError, TimeoutError) as exc:
                raise ReleasePublishError(f"GitHub {method} {path} error: {exc}") from None

    return call


def _verify_user_identity(api) -> str:
    """Confirm the active token belongs to a human GitHub user, never a bot/app."""
    _, user = api("GET", "/user")
    if not isinstance(user, dict):
        raise ReleasePublishError(
            "refusing to publish GitHub Release: could not verify authenticated GitHub user"
        )
    login = str(user.get("login") or "").strip()
    kind = str(user.get("type") or "").strip()
    if not login or kind != "User" or login.lower().endswith("[bot]"):
        raise ReleasePublishError(
            f"refusing to publish GitHub Release under non-user account "
            f"{login or '?'} (type={kind or '?'}); owner's GitHub user account is required"
        )
    return login


def publish_release(
    repo: Path,
    tag: str,
    sha: str | None = None,
    *,
    repository: str = DEFAULT_REPO,
    token: str | None = None,
    dry_run: bool = False,
    say=None,
    api=None,
) -> dict:
    """Publish a Latest GitHub Release for an already-pushed Loam tag.

    Never raises; returns ``{"state": "published"|"exists"|"dry_run"|"failed", ...}``.
    """
    tag = (tag or "").strip()
    title = f"Loam {tag}" if tag else "Loam"
    if not SEMVER.match(tag):
        return {
            "state": "failed",
            "tag": tag,
            "repository": repository,
            "title": title,
            "detail": f"{tag!r} is not a release version (x.y.z)",
        }

    body, notes_err = read_notes_at_tag(Path(repo), tag, sha)
    if notes_err or body is None:
        return {
            "state": "failed",
            "tag": tag,
            "repository": repository,
            "title": title,
            "detail": notes_err or f"missing release notes for {tag}",
        }

    if api is None:
        if token:
            tok, refresh = token, None
        else:
            tok, can_refresh, _source = resolve_auth(repository)
            if not tok:
                return {
                    "state": "failed",
                    "tag": tag,
                    "repository": repository,
                    "title": title,
                    "detail": (
                        f"no GitHub user token available to publish Release on {repository} "
                        f"(connect GitHub in Settings or run `gh auth login`)"
                    ),
                }
            refresh = (lambda: _app_user_token(repository, force_refresh=True)[0]) if can_refresh else None
        api = make_api(tok, refresh=refresh)

    quoted_tag = quote(tag, safe="")
    try:
        # 1. Idempotency: skip cleanly if a Release already exists for this tag.
        st, existing = api("GET", f"/repos/{repository}/releases/tags/{quoted_tag}", ok=(200, 404))
        if st == 200 and isinstance(existing, dict):
            url = existing.get("html_url") or f"https://github.com/{repository}/releases/tag/{tag}"
            if say:
                say(f"GitHub Release for {tag} already exists: {url}")
            return {
                "state": "exists",
                "tag": tag,
                "repository": repository,
                "title": existing.get("name") or title,
                "url": url,
                "detail": f"already exists ({url})",
            }

        # 2. Verify the pushed tag exists on GitHub (--verify-tag equivalent) so
        #    GitHub never fabricates an unsigned lightweight tag.
        st_ref, _ = api("GET", f"/repos/{repository}/git/ref/tags/{quoted_tag}", ok=(200, 404))
        if st_ref == 404:
            return {
                "state": "failed",
                "tag": tag,
                "repository": repository,
                "title": title,
                "detail": (
                    f"tag {tag} was not found on {repository}; refusing to create a "
                    f"GitHub Release without a pushed tag"
                ),
            }

        # 3. Owner's name rule: require a real GitHub user account, never a bot/app.
        author = _verify_user_identity(api)

        if dry_run:
            return {
                "state": "dry_run",
                "tag": tag,
                "repository": repository,
                "title": title,
                "author": author,
                "body": body,
                "detail": f"would publish Release {title!r} on {repository} as {author} (Latest)",
            }

        # 4. Create the Release, marked Latest, with the exact notes at the tag.
        payload = {
            "tag_name": tag,
            "name": title,
            "body": body,
            "draft": False,
            "prerelease": False,
            "make_latest": "true",
        }
        st_post, created = api("POST", f"/repos/{repository}/releases", payload, ok=(201, 422))
        if st_post == 422:
            # Handle a concurrent create gracefully so retries/races stay idempotent.
            st_recheck, existing2 = api(
                "GET", f"/repos/{repository}/releases/tags/{quoted_tag}", ok=(200, 404)
            )
            if st_recheck == 200 and isinstance(existing2, dict):
                url = existing2.get("html_url") or f"https://github.com/{repository}/releases/tag/{tag}"
                return {
                    "state": "exists",
                    "tag": tag,
                    "repository": repository,
                    "title": existing2.get("name") or title,
                    "url": url,
                    "detail": f"already exists ({url})",
                }
            msg = created.get("message") if isinstance(created, dict) else str(created)
            raise ReleasePublishError(f"GitHub POST /repos/{repository}/releases failed (422): {msg}")

        url = (created.get("html_url") if isinstance(created, dict) else None) or (
            f"https://github.com/{repository}/releases/tag/{tag}"
        )
        published_author = (
            ((created.get("author") or {}).get("login") if isinstance(created, dict) else None)
            or author
        )
        if say:
            say(f"GitHub Release {title} published as {published_author}: {url}")
        return {
            "state": "published",
            "tag": tag,
            "repository": repository,
            "title": title,
            "url": url,
            "author": published_author,
            "detail": f"published {url} as {published_author} (Latest)",
        }
    except ReleasePublishError as exc:
        return {
            "state": "failed",
            "tag": tag,
            "repository": repository,
            "title": title,
            "detail": str(exc),
        }


def notify_failure(rel: dict, *, kick: bool = True) -> None:
    """Alert the system persona via loam_attention when publishing a GitHub Release fails."""
    if loam_offline.offline() or rel.get("state") != "failed":
        return
    try:
        import loam_attention  # noqa: PLC0415
        tag = rel.get("tag") or "?"
        loam_attention.tell(
            f"Publishing the GitHub Release for Loam {tag} failed; the release tag itself was pushed.",
            by="loam-release",
            key=f"github-release-{tag}",
            evidence="",
            detail=rel.get("detail") or "",
            kick=kick,
        )
    except Exception:
        pass


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="loam_github_release.py", description=__doc__.splitlines()[0])
    ap.add_argument("version")
    ap.add_argument("commit", nargs="?")
    ap.add_argument("--repo", default=DEFAULT_REPO)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    top = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        capture_output=True, text=True, check=False,
    )
    repo_dir = Path(top.stdout.strip()) if top.returncode == 0 and top.stdout.strip() else Path.cwd()
    res = publish_release(
        repo_dir, args.version, args.commit,
        repository=args.repo, dry_run=args.dry_run,
        say=lambda msg: print(msg, file=sys.stderr),
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 1 if res.get("state") == "failed" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
