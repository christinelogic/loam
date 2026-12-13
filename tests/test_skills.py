#!/usr/bin/env python3
"""lib/loam_skills.py and bin/library: the shared skills library, the shelves
every agent sees, and the starter vault (first release L7).

Everything runs in a throwaway install: LOAM_CONFIG names a scratch config
before anything imports loam_config, so the vault, the workspaces and the
library copy are all under a temporary folder and nothing on the box moves.

Checks: the starter vault's shape from a blank config, and from numbered
folder names; that seeding twice, or over a vault that exists, changes
nothing of the person's; the library is installed whole and an edit made in
it is named by the diff; which skill wins a name (personal over the shared
shelf over Loam's; by folder name, by frontmatter name, by a single-file
skill); the view Codex and Antigravity read (a link per personal and
unshadowed shared skill, a stale link removed, a real folder left alone,
the old `.agents/skills -> ../skills` link turned into a folder); the Claude
shelf; `behind` naming a view that is out of date; `quiet_refresh` never
raising; and the pointer line in every persona's rendered CLAUDE.md.

Run: python3 tests/test_skills.py
"""

from __future__ import annotations

import os
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="test-skills-"))
CONFIG = TMP / "loam.toml"
CONFIG.write_text(f'''
[paths]
home = "{TMP}"
vault = "{TMP}/vault"
workspaces = "{TMP}/agents"
state = "{TMP}/state"
''')
os.environ["LOAM_CONFIG"] = str(CONFIG)
sys.path.insert(0, str(ROOT / "lib"))
import loam_config as lc  # noqa: E402
import loam_skills as sk  # noqa: E402

FAILURES = 0


def check(label: str, got, want) -> None:
    global FAILURES  # noqa: PLW0603
    ok = got == want
    FAILURES += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + ("" if ok else f"\n      got  {got!r}\n      want {want!r}"))


def skill(folder: Path, name: str | None = None, text: str = "body") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(
        f"---\nname: {name or folder.name}\ndescription: {folder}\n---\n{text}\n")
    return folder


def agent(name: str) -> Path:
    ws = lc.WORKSPACES / name
    (ws / "skills").mkdir(parents=True, exist_ok=True)
    (ws / "agent.json").write_text(f'{{"name": "{name}"}}')
    return ws


def tree(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) + ("/" if p.is_dir() else "")
                  for p in root.rglob("*"))


def main() -> int:
    check("the scratch config is the one read", lc.VAULT, TMP / "vault")

    # An update still runs the old updater process after moving the checkout.
    # Exercise the incoming library command it invokes at that point.
    import loam_update  # noqa: PLC0415
    incoming = TMP / "incoming"
    reviewer = incoming / "reviewer"
    source = incoming / "plugins" / "reviewer" / "instructions.md"
    reviewer.mkdir(parents=True)
    (reviewer / "CLAUDE.md").write_text("stale instructions\n")
    source.parent.mkdir(parents=True)
    source.write_text("new instructions\n")
    library = runpy.run_path(str(ROOT / "bin" / "library"))
    with patch.object(lc, "ROOT", incoming), \
         patch.object(loam_update, "read_json", return_value={"to_commit": "new"}), \
         patch.object(loam_update, "head", return_value="new"), \
         patch.object(sk, "install_library", return_value={}), \
         patch.object(sk, "refresh", return_value=[]), \
         patch.object(subprocess, "run") as invoked:
        library["main"](["install"])
        check("an update regenerates an installed reviewer",
              [call.args[0][-1] for call in invoked.call_args_list],
              ["--migrate-persona-maps", "--reviewer"])
        (reviewer / "CLAUDE.md").unlink()
        invoked.reset_mock()
        library["main"](["install"])
        check("an update leaves an uninstalled reviewer alone",
              [call.args[0][-1] for call in invoked.call_args_list],
              ["--migrate-persona-maps"])

    # -- the starter vault, from a blank config --------------------------------
    out = subprocess.run([sys.executable, str(ROOT / "bin" / "library"), "seed-vault"],
                         capture_output=True, text=True, env=dict(os.environ))
    check("bin/library seed-vault exits 0", (out.returncode, out.stderr), (0, ""))
    starter_rel = [f"Projects/Loam/{name}" for name in sk.STARTER_PAGES]
    check("bin/library seed-vault reports all four starter pages",
          all(rel in out.stdout for rel in starter_rel), True)
    shape = [p for p in tree(lc.VAULT) if "/skills/loam-" not in p and "skills/loam-" not in p]
    check("a blank install's vault: About me, four Projects/Loam pages, Loam files, no vault README or Inbox/Daily/Images",
          shape, ["About me.md", "Attachments/", "Boards/", "Conversations/", "Projects/",
                  "Projects/Loam/",
                  "Projects/Loam/How a Loam works.html",
                  "Projects/Loam/Inside a Loam — slides.html",
                  "Projects/Loam/Loam becomes yours.html",
                  "Projects/Loam/Start here.html",
                  "System/", "System/Dictation terms.md", "System/Loam/", "System/Loam/README.md",
                  "System/Loam/skills/", "System/skills/", "System/skills/README.md"])
    check("all four starter pages match docs/starter/ byte for byte",
          all((lc.VAULT / "Projects" / "Loam" / name).read_bytes() == (sk.STARTER_DIR / name).read_bytes()
              for name in sk.STARTER_PAGES), True)
    check("...and Loam's shelf is the library, file for file",
          sk.library_diff(), {"added": [], "removed": [], "changed": []})
    shipped = sk.shelf_skills(sk.loam_dir() / "skills")
    lib_readme = (sk.loam_dir() / "README.md").read_text(encoding="utf-8")
    check("every shipped skill matches its SKILL.md frontmatter name and is listed in docs/library/README.md",
          ("loam-the-first-conversation" in shipped,
           "loam-finding-something-to-build" in shipped,
           "loam-designing-an-app" in shipped,
           all(sk.skill_name(folder) == name for name, folder in shipped.items()),
           all(f"`{name}`" in lib_readme for name in shipped)),
          (True, True, True, True, True))
    check("loam-building-a-plugin and loam-finding-something-to-build point to loam-designing-an-app",
          ("loam-designing-an-app" in (shipped["loam-building-a-plugin"] / "SKILL.md").read_text(encoding="utf-8"),
           "loam-designing-an-app" in (shipped["loam-finding-something-to-build"] / "SKILL.md").read_text(encoding="utf-8")),
          (True, True))
    check("no vault-root README.md is created on a new install",
          (lc.VAULT / "README.md").exists(), False)
    own_readme = (lc.VAULT / "System" / "skills" / "README.md").read_text()
    check("System/skills/README.md does not falsely claim Marketplace auto-installs skills",
          "Marketplace skills install here" not in own_readme, True)

    (lc.VAULT / "System" / "skills" / "README.md").write_text("mine too\n")
    (lc.VAULT / "Projects" / "Loam" / "How a Loam works.html").write_text("my copy\n")
    made = sk.seed_vault(lc.VAULT)
    check("seeding again makes nothing and does not create a vault-root README.md",
          (made, (lc.VAULT / "README.md").exists()), ([], False))
    check("...and leaves the person's shelf README and edited starter page as they wrote them",
          ((lc.VAULT / "System" / "skills" / "README.md").read_text(),
           (lc.VAULT / "Projects" / "Loam" / "How a Loam works.html").read_text()),
          ("mine too\n", "my copy\n"))

    # A fresh seed_vault() call directly reports all four starter pages in its return list.
    direct = TMP / "fresh-direct"
    made_direct = sk.seed_vault(direct)
    check("fresh seed_vault returns all four Projects/Loam starter pages in made",
          [p for p in made_direct if p.startswith("Projects/Loam/")],
          starter_rel)

    # A vault that already has one pre-existing starter file is left untouched (neither overwritten nor topped up).
    pre = TMP / "preexisting-page"
    pre_file = pre / "Projects" / "Loam" / "Loam becomes yours.html"
    pre_file.parent.mkdir(parents=True)
    pre_file.write_text("owner version\n")
    made_pre = sk.seed_vault(pre)
    check("a vault with a pre-existing starter file keeps it untouched and gets no other starter pages",
          (pre_file.read_text(),
           sorted(p.name for p in (pre / "Projects" / "Loam").iterdir()),
           any(p.startswith("Projects/Loam/") for p in made_pre)),
          ("owner version\n", ["Loam becomes yours.html"], False))

    numbered = TMP / "numbered"
    folders = {"inbox": "00_INBOX", "failure_log": "00_INBOX/from-agents/loam-wake-failures.md",
               "conversations": "15_CONVERSATIONS", "projects": "40_PROJECTS",
               "attachments": "98_ATTACHMENTS", "boards": "Boards", "system": "99_SYSTEM"}
    (numbered / "99_SYSTEM" / "conventions").mkdir(parents=True)
    (numbered / "README.md").write_text("an old vault\n")
    made = sk.seed_vault(numbered, folders)
    check("numbered folder names are used as configured, nothing else made",
          made, ["15_CONVERSATIONS/", "40_PROJECTS/",
                 "98_ATTACHMENTS/", "Boards/", "99_SYSTEM/Dictation terms.md", "99_SYSTEM/skills/", "99_SYSTEM/Loam/ (installed)"])
    check("...and an existing vault gets no About me.md or Projects/Loam starter pages",
          ((numbered / "About me.md").exists(), (numbered / "40_PROJECTS" / "Loam").exists()),
          (False, False))
    check("...an existing vault's own folders and owner README are untouched",
          ((numbered / "99_SYSTEM" / "conventions").is_dir(),
           (numbered / "README.md").read_text()), (True, "an old vault\n"))

    # -- the library, installed whole ---------------------------------------------
    loam = sk.loam_dir()
    (loam / "skills" / "loam-skills" / "SKILL.md").write_text("edited in place\n")
    (loam / "stray.md").write_text("someone's note\n")
    diff = sk.install_library()
    check("an install names an edit made in System/Loam and a file added there",
          (diff["changed"], diff["removed"]), (["skills/loam-skills/SKILL.md"], ["stray.md"]))
    check("...and replaces the folder whole", sk.library_diff(),
          {"added": [], "removed": [], "changed": []})
    check("...leaving no temporary folder beside it",
          sorted(p.name for p in loam.parent.iterdir()), ["Dictation terms.md", "Loam", "skills"])

    # -- who wins a name ----------------------------------------------------------------
    own = lc.VAULT / "System" / "skills"
    skill(own / "essay")
    skill(own / "loam-skills", text="the person's version")
    skill(own / "custom-visuals-dir", name="loam-inline-visuals", text="owner override by frontmatter")
    ada = agent("ada")
    skill(ada / "skills" / "essay")                       # shadows by folder name
    skill(ada / "skills" / "my-plans", name="loam-how-it-works")    # by frontmatter name
    (ada / "skills" / "loam-building-a-plugin.md").write_text("a single-file skill\n")
    seen = sk.seen_by(ada)
    check("the person's shelf wins a name over Loam's",
          sk.shared_skills()["loam-skills"][0], "shared")
    check("the person's shelf also shadows Loam's by frontmatter name without duplicating",
          ("custom-visuals-dir" in sk.shared_skills(),
           "loam-inline-visuals" in sk.shared_skills()), (True, False))
    check("a personal skill wins by folder name", seen["essay"][0], "personal")
    check("...by its SKILL.md's name, and by a single-file skill's stem",
          ("loam-how-it-works" in seen, "loam-building-a-plugin" in seen), (False, False))
    check("...and everything else shared is seen",
          sorted(n for n, (shelf, _f) in seen.items() if shelf != "personal"),
          sorted(({d.name for d in (sk.LIBRARY / "skills").iterdir() if d.is_dir()}
                  - {"loam-how-it-works", "loam-building-a-plugin", "loam-inline-visuals"})
                 | {"custom-visuals-dir"}))

    # -- the view (.agents/skills) -----------------------------------------------------
    view = sk.view_dir(ada)
    view.parent.mkdir(parents=True, exist_ok=True)
    view.symlink_to("../skills")                          # the layout before L7
    sk.render_view(ada)
    check("the old link to ../skills becomes a folder, and skills/ is untouched",
          (view.is_symlink(), view.is_dir(), (ada / "skills" / "essay" / "SKILL.md").is_file()),
          (False, True, True))
    check("a personal skill is a relative link into skills/",
          os.readlink(view / "essay"), "../../skills/essay")
    check("a shared one is a link to its shelf's folder",
          os.readlink(view / "loam-skills"), str(own / "loam-skills"))
    check("a shadowed one is not in the view", (view / "loam-how-it-works").exists(), False)
    (view / "gone").symlink_to(str(own / "gone"))
    skill(view / "real-one")                              # somebody made a real folder here
    check("behind() names a stale link", sk.behind(ada)[-1:],
          ["ada .agents/skills: gone should not be there"])
    sk.render_view(ada)
    check("a stale link is removed; a real folder is left where it is",
          ((view / "gone").is_symlink(), (view / "real-one" / "SKILL.md").is_file()),
          (False, True))
    sk.render_claude_shelf()
    check("with both rendered, nothing is behind", sk.behind(), [])
    skill(own / "new-for-all")
    check("a skill added to a shelf makes every view and the shelf behind",
          sorted(sk.behind()), ["ada .agents/skills: new-for-all missing or stale",
                                "claude shelf: new-for-all missing or stale"])
    sk.refresh()
    check("refresh brings them current", sk.behind(), [])

    # -- the Claude shelf -------------------------------------------------------------------
    shelf = sk.claude_shelf_dir()
    check("the Claude shelf is above every workspace", shelf, lc.WORKSPACES / ".claude" / "skills")
    check("...and holds every shared skill, shadowed or not (Claude Code keeps the closer)",
          sorted(p.name for p in shelf.iterdir()),
          sorted(sk.shared_skills()))

    # -- a start never fails over skills -------------------------------------------------------
    broken = agent("broken")
    (broken / ".agents").write_text("a file where a folder should be")
    try:
        sk.quiet_refresh(broken)
        raised = False
    except Exception:  # noqa: BLE001
        raised = True
    check("quiet_refresh never raises", raised, False)

    # -- the pointer line, in the rendered CLAUDE.md ------------------------------------------
    out = subprocess.run(
        [sys.executable, "-c",
         "import importlib.machinery, importlib.util, sys;"
         f"l = importlib.machinery.SourceFileLoader('p', {str(ROOT / 'bin' / 'provision')!r});"
         "s = importlib.util.spec_from_loader('p', l); m = importlib.util.module_from_spec(s);"
         "l.exec_module(m); print(m.skills_line())"],
        capture_output=True, text=True, env=dict(os.environ))
    line = out.stdout.strip()
    check("provision's pointer line names both shelves and the rule",
          (str(lc.VAULT / "System" / "skills") in line,
           str(lc.VAULT / "System" / "Loam" / "skills") in line,
           "wins over a shared one of the same name" in line, line.count("\n")),
          (True, True, True, 0))

    print(f"\n{'OK' if not FAILURES else f'{FAILURES} FAILED'}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        import shutil
        shutil.rmtree(TMP, ignore_errors=True)
