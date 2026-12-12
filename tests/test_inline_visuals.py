#!/usr/bin/env python3
"""Verify inline visual support across thread snippets, provisioning, and the shared library."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AGENTS / "lib"))

import loam_threads as threads  # noqa: E402

fails = 0


def check(label: str, cond: bool, detail: str = "") -> None:
    global fails
    fails += not cond
    print(f"{'PASS' if cond else 'FAIL'}  {label}{'' if cond else '  | ' + detail}")


def load_provision():
    path = AGENTS / "bin" / "provision"
    loader = importlib.machinery.SourceFileLoader("provision_visuals_test", str(path))
    spec = importlib.util.spec_from_loader("provision_visuals_test", loader)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main() -> int:
    # 1. Thread list snippet replaces visual fences with plain labels, leaving ordinary fences alone.
    visual_reply = (
        "Here is the comparison.\n\n"
        "```visual Pour-over grinders\n"
        "<table><tr><td>Ode Gen 2</td><td>$345</td></tr></table>\n"
        "```\n\n"
        "Ode Gen 2 wins for filter coffee."
    )
    snip = threads._snippet(visual_reply)
    check(
        "thread snippet replaces visual fence with plain title and keeps prose",
        "Visual: Pour-over grinders" in snip
        and "Ode Gen 2 wins for filter coffee." in snip
        and "<table" not in snip,
        repr(snip),
    )

    visual_only = "```visual\n<h3>Quarterly spend</h3><svg viewBox='0 0 100 40'></svg>\n```"
    snip_only = threads._snippet(visual_only)
    check(
        "visual-only snippet derives heading label without raw tags",
        snip_only == "Visual: Quarterly spend",
        repr(snip_only),
    )

    ordinary_html = "Example:\n\n```html\n<div class='demo'>hi</div>\n```"
    snip_html = threads._snippet(ordinary_html)
    check(
        "ordinary ```html code block is not treated as a visual fence",
        "<div class='demo'>hi</div>" in snip_html and "Visual:" not in snip_html,
        repr(snip_html),
    )

    nested_example = "Use this:\n\n````md\n```visual Demo\n<p>hi</p>\n```\n````"
    snip_nested = threads._snippet(nested_example)
    check(
        "visual fence inside an outer non-visual code fence is left intact",
        "```visual Demo" in snip_nested,
        repr(snip_nested),
    )

    # 2. Provisioned CLAUDE.md carries one sentence pointing to loam-inline-visuals.
    prov = load_provision()
    rendered = prov.claude_md("Iris", Path("/tmp/iris"))
    check(
        "provision claude_md Surface paragraph points to loam-inline-visuals",
        "`visual`" in rendered and "`loam-inline-visuals`" in rendered,
        repr(rendered[:600]),
    )

    # 3. Shared library carries the rewritten skill and updated index / docs.
    skill = AGENTS / "docs" / "library" / "skills" / "loam-inline-visuals" / "SKILL.md"
    readme = AGENTS / "docs" / "library" / "README.md"
    reach = AGENTS / "docs" / "library" / "skills" / "loam-what-you-can-reach" / "SKILL.md"
    how = AGENTS / "docs" / "library" / "skills" / "loam-how-it-works" / "SKILL.md"
    skill_text = skill.read_text("utf-8")
    reach_text = reach.read_text("utf-8")
    how_text = how.read_text("utf-8")
    check("loam-inline-visuals skill exists with frontmatter",
          skill.is_file() and "name: loam-inline-visuals" in skill_text)
    check("loam-inline-visuals opens with settled principles and preview section",
          "**How it appears.**" in skill_text
          and "**What a visual is for.**" in skill_text
          and "**How to think about one.**" in skill_text
          and "**You can look.**" in skill_text
          and "When, what and whether to draw is yours to judge." in skill_text
          and "preview_visual" in skill_text
          and "loam visual" in skill_text)
    examples_section = skill_text.split("## Examples", 1)[1] if "## Examples" in skill_text else ""
    check("loam-inline-visuals examples are all drawings (no table/card examples)",
          "<table" not in examples_section
          and "compact cards" not in skill_text.lower()
          and "Pour-over grinders" not in skill_text
          and examples_section.count("<svg ") == 3)
    check("library README lists loam-inline-visuals",
          "loam-inline-visuals" in readme.read_text("utf-8"))
    check("loam-what-you-can-reach mentions inline visuals, skill, and preview",
          "loam-inline-visuals" in reach_text and "preview_visual" in reach_text
          and "compact cards" not in reach_text.lower())
    check("loam-how-it-works describes inline visuals and preview",
          "loam-inline-visuals" in how_text and "preview_visual" in how_text
          and "compact cards" not in how_text.lower())

    # 4. CLI `bin/loam visual` and MCP `engineer_server.py` `preview_visual` work end-to-end.
    import json
    import os
    import shutil
    import subprocess
    import tempfile

    chrome = (
        os.environ.get("LOAM_VISUAL_CHROME")
        or os.environ.get("APP_PREVIEW_CHROME")
        or shutil.which("chromium-headless-shell")
        or ("/usr/bin/chromium-headless-shell" if os.access("/usr/bin/chromium-headless-shell", os.X_OK) else None)
        or ("/usr/local/bin/chromium-headless-shell" if os.access("/usr/local/bin/chromium-headless-shell", os.X_OK) else None)
        or shutil.which("chromium")
        or shutil.which("google-chrome")
    )
    with tempfile.TemporaryDirectory(prefix="loam-vprev-py-") as td:
        out_png = Path(td) / "out.png"
        sample = '<svg viewBox="0 0 240 80"><rect x="10" y="10" width="220" height="60" rx="8" fill="var(--persona-teal)"/></svg>'
        res = subprocess.run(
            [str(AGENTS / "bin" / "loam"), "visual", "--width", "390", "--mode", "dark",
             "--app-url", "", "--out", str(out_png)],
            input=sample, capture_output=True, text=True, timeout=30,
        )
        try:
            meta = json.loads(res.stdout) if res.stdout.strip() else {}
        except ValueError:
            meta = {}

        # Test MCP engineer_server.py preview_visual over stdio JSON-RPC.
        env = {**os.environ, "LOAM_APP_URL": "", "TMPDIR": td}
        mcp_in = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
                "name": "preview_visual",
                "arguments": {"html": sample, "width": 760, "mode": "light"},
            }}),
        ]) + "\n"
        mres = subprocess.run(
            [sys.executable, str(AGENTS / "mcp" / "engineer_server.py")],
            input=mcp_in, capture_output=True, text=True, env=env, timeout=30,
        )
        frames = [json.loads(l) for l in mres.stdout.splitlines() if l.strip()]
        content = (frames[1].get("result") or {}).get("content", []) if len(frames) >= 2 else []
        first_text = content[0].get("text", "") if content and content[0].get("type") == "text" else ""
        try:
            mcp_meta = json.loads(first_text) if first_text.strip() else {}
        except ValueError:
            mcp_meta = {}

        if chrome:
            check(
                "bin/loam visual renders PNG at 390 dark in local mode",
                res.returncode == 0 and meta.get("ok") is True and out_png.is_file()
                and out_png.read_bytes()[:4] == b"\x89PNG"
                and meta.get("width") == 390 and meta.get("column_width") == 362
                and meta.get("mode") == "dark",
                f"rc={res.returncode} stdout={res.stdout[:200]!r} stderr={res.stderr[:200]!r}",
            )
            check(
                "MCP engineer_server preview_visual returns text metadata and PNG image block",
                mres.returncode == 0 and len(content) == 2
                and content[0].get("type") == "text"
                and mcp_meta.get("ok") is True
                and content[1].get("type") == "image"
                and content[1].get("mimeType") == "image/png"
                and len(content[1].get("data", "")) > 200,
                f"rc={mres.returncode} content_types={[c.get('type') for c in content]} text={first_text[:300]!r} stderr={mres.stderr[-300:]!r}",
            )
        else:
            check(
                "bin/loam visual explains cleanly when no Chromium is installed",
                res.returncode != 0 and meta.get("ok") is False
                and "chromium" in str(meta.get("error", "")).lower(),
                f"rc={res.returncode} stdout={res.stdout[:200]!r} stderr={res.stderr[:200]!r}",
            )
            check(
                "MCP engineer_server preview_visual returns text error when no Chromium is installed",
                mres.returncode == 0 and len(content) == 1
                and content[0].get("type") == "text"
                and mcp_meta.get("ok") is False
                and "chromium" in str(mcp_meta.get("error", "")).lower(),
                f"rc={mres.returncode} content_types={[c.get('type') for c in content]} text={first_text[:300]!r} stderr={mres.stderr[-300:]!r}",
            )

    print(f"\n{'OK' if not fails else 'FAILED'}: {fails} failure(s)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
