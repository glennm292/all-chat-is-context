"""Refresh this skill's copy of the app (assets/app), and of the all-data-visible skill it requires
(assets/all-data-visible), from a workspace where Context is installed and changed.

For the skill's maintainer: run from that workspace's root after changing system/apps/context, before
publishing a new version. The port the workspace serves on goes back to the placeholder the installer fills in.
"""

import argparse
import re
import shutil
import sys
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent.parent
TARGET = SKILL_ROOT / "assets" / "app"
PORT_DEFAULTS = {
    "runner.py": r'PORT = int\(os\.environ\.get\("CONTEXT_PORT", "\d+"\)\)',
    "live.py": r"os\.environ\.get\('CONTEXT_PORT', '\d+'\)",
}
PLACEHOLDERS = {
    "runner.py": 'PORT = int(os.environ.get("CONTEXT_PORT", "__PORT__"))',
    "live.py": "os.environ.get('CONTEXT_PORT', '__PORT__')",
}


def main() -> None:
    argparse.ArgumentParser(description=__doc__).parse_args()
    source = Path.cwd() / "system" / "apps" / "context"
    if not source.is_dir():
        sys.exit(f"No Context app at {source}")
    if TARGET.exists():
        shutil.rmtree(TARGET)
    shutil.copytree(source, TARGET, ignore=shutil.ignore_patterns("__pycache__", "*.egg-info", ".pytest_cache", ".venv", "uv.lock", "routines"))
    # The installer adds the sorting routine itself, where the target workspace keeps it; a copy in the app's
    # folder would stand in for it on minds-v0.12 and later and be ignored on an older workspace.
    for name, pattern in PORT_DEFAULTS.items():
        path = TARGET / "src" / "context" / name
        text, count = re.subn(pattern, PLACEHOLDERS[name], path.read_text())
        if count != 1:
            sys.exit(f"Could not put the port placeholder back in {name}")
        path.write_text(text)
    print(f"Refreshed {TARGET} from {source}")
    # The Data app Context requires travels with it, as the all-data-visible skill that installs it.
    data_skill = Path.cwd() / ".agents" / "skills" / "all-data-visible"
    if not data_skill.is_dir():
        sys.exit(f"No all-data-visible skill at {data_skill}; Context requires it")
    bundled = SKILL_ROOT / "assets" / "all-data-visible"
    if bundled.exists():
        shutil.rmtree(bundled)
    shutil.copytree(data_skill, bundled, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "node_modules"))
    print(f"Refreshed {bundled} from {data_skill}")
    write_bundle_listing(bundled)


# The reference that names every file of the bundled skill, so an agent (and the skill checks) can reach each one.
BUNDLE_LISTING = SKILL_ROOT / "references" / "bundled-data-skill.md"


def write_bundle_listing(bundled: Path) -> None:
    """List the bundled all-data-visible skill file by file: a uv project (a folder with a pyproject.toml) once,
    every other file on its own line."""
    repo_root = SKILL_ROOT.parent.parent.parent
    nodes: set[Path] = set()
    for path in sorted(bundled.rglob("*")):
        relative = path.relative_to(bundled)
        if not path.is_file() or any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
            continue
        node = path
        for parent in path.parents:
            if parent == bundled:
                break
            if (parent / "pyproject.toml").is_file():
                node = parent
        nodes.add(node)
    lines = [
        "# The bundled all-data-visible skill",
        "",
        "Context requires the Data app, so this skill carries a copy of the all-data-visible skill that installs it.",
        "The installer puts that copy in place as `.agents/skills/all-data-visible/` when the workspace has none or an",
        "older one, and from then on that skill is the one to follow. Nothing here is read in place. The copy is",
        "refreshed by `python/all_chat_is_context_skill/refresh_assets.py`, which also rewrites this list.",
        "",
        "What it holds:",
        "",
    ]
    lines += [f"- `{node.relative_to(repo_root).as_posix()}`" for node in sorted(nodes)]
    BUNDLE_LISTING.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Listed the bundle in {BUNDLE_LISTING}")


if __name__ == "__main__":
    main()
