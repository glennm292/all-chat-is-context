"""Whether the Data app Context requires is here and new enough, read from the files alone.

Kept apart from ``install.py``, which starts processes, so naming the Data app's files to read them
is never taken for running them.
"""

from pathlib import Path

# Context requires the Data app (the all-data-visible skill); a copy of that skill ships with this one.
DATA_SKILL = "all-data-visible"
# What Context reads from the Data app; an older Data app lacks it.
DATA_CATALOG_MARK = "def write_catalog("


def data_skill_dir(workspace: Path) -> Path:
    return workspace / ".agents" / "skills" / DATA_SKILL


def _catalog_state(package_root: Path) -> tuple[bool, bool]:
    """(whether the Data app's export module is under ``package_root``, whether it has the catalog Context reads)."""
    if not (package_root / "workspace_data" / "export.py").is_file():
        return False, False
    return True, DATA_CATALOG_MARK in (package_root / "workspace_data" / "export.py").read_text()


def data_app_state(workspace: Path) -> dict:
    """Whether the Data app Context requires is here and new enough, and whether the skill that installs it is."""
    _, skill_current = _catalog_state(data_skill_dir(workspace) / "assets" / "app" / "src")
    app_installed, app_current = _catalog_state(workspace / "system" / "apps" / "workspace_data" / "src")
    return {"skill_current": skill_current, "app_installed": app_installed, "app_current": app_current}
