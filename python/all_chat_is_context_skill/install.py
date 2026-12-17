"""Install (or update) the Context app in a Minds workspace, and report on it.

Subcommands (run from the workspace root):

- ``check``    read-only: is this a workspace Context can run in (a chat app that starts and
               takes messages, the routines command), is Context already here, and how much
               conversation the first sort will read, with its estimated cost.
- ``install``  copy the app in (keeping an existing install's port and all of its data), register its
               program (through the workspace's own ``app-install`` where apps keep records, minds-v0.12
               and later; written here on an older workspace), install and start it, and add the
               sorting routine. Nothing is sorted until
               the routine's first run, which starts at once.
- ``verify``   the app answers, its API describes itself, its own tests pass, and the routine is there.
- ``status``   where the app is, its port, whether it runs, and how many topics it holds.
"""

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

from all_chat_is_context_skill.data_app import (
    DATA_SKILL,
    data_app_state,
    data_skill_dir,
)

HERE = Path(__file__).resolve().parent
SKILL_ROOT = HERE.parent.parent
APP_TEMPLATE = SKILL_ROOT / "assets" / "app"
APP_NAME = "context"
PACKAGE = "context"
ROUTINE = "context-sorting"
PORT_PLACEHOLDER = "__PORT__"
FIRST_PORT = 8080
CHAT_API = "http://127.0.0.1:8010"
CANONICAL_WORKSPACE = Path("/home/user/workspace")
# Ports the workspace's own services hold without declaring them where we scan.
RESERVED_PORTS = {8000, 8010, 8030, 8040, 8081}
# Measured on a real workspace: sorting 710 messages from scratch and writing 9 topics cost $0.77.
DOLLARS_PER_MESSAGE = 0.0011
# The chat app routes Context drives; a chat app without them cannot carry a topic's conversation.
CHAT_ROUTES = ["/api/chats/create", "/api/chats/{chat_id}/message", "/api/agents"]

# Where the workspace keeps an app's own venv. Its presence marks the current layout, where each app is
# a standalone uv project with its own lock and venv; an older workspace installs apps as uv tools.
# own-process: other-tree -- the installer runs the target workspace's own link helper in that workspace, which
# may be on another release than the checkout this script runs from
VENV_LINKS = Path("system/scripts/workspace_bare_scripts/venv_links.py")

LEGACY_COMMAND = (
    'bash -c "python3 system/scripts/forward_port.py --manifest system/apps/{package}/app.toml'
    ' --url http://localhost:{port} && exec {name}"'
)
STANDALONE_COMMAND = (
    'bash -c "python3 system/scripts/workspace_bare_scripts/venv_links.py ensure-project system/apps/{package}'
    " && uv sync --locked --project system/apps/{package}"
    " && python3 system/scripts/forward_port.py --manifest system/apps/{package}/app.toml --url http://localhost:{port}"
    ' && exec system/apps/{package}/.venv/bin/{name}"'
)

PROGRAM_CONF = """[program:{name}]
command=python3 system/services/oom_priority/bin/oom_tag_service.py user {command}
directory={workspace}
autostart=true
autorestart=true
startsecs=30
startretries=5
stopasgroup=true
killasgroup=true
stdout_logfile=/var/log/supervisor/{name}-stdout.log
stderr_logfile=/var/log/supervisor/{name}-stderr.log
stdout_logfile_maxbytes=10MB
stderr_logfile_maxbytes=10MB
stdout_logfile_backups=3
stderr_logfile_backups=3
"""


# A workspace whose apps keep a record (system/config/apps/<name>.toml) has this library; there the workspace's
# ``app-install`` registers the app and generates its program file, an app's routines live in its own directory,
# and a hand-written program file or a manifest ``[[references]]`` table is refused.
APP_INSTALL_LIB = Path("system/libs/app_install")
RECORDS_DIR = Path("system/config/apps")
# The app's own routines, on a workspace whose apps keep records.
APP_ROUTINES = "routines"
# Where a routine of the app lived before apps kept their routines; a reference to it there is not carried over.
WORKSPACE_ROUTINES = "system/routines/"


# Context requires the Data app (the all-data-visible skill): the person's data is theirs to read directly, so
# Context has a Data entry and a data view beside work with data behind it. A copy of that skill ships here.
BUNDLED_DATA_SKILL = SKILL_ROOT / "assets" / DATA_SKILL


class InstallError(Exception):
    """A step of the install could not be completed."""


def _say(line: str) -> None:
    sys.stderr.write(line + "\n")


def _app_dir(workspace: Path) -> Path:
    return workspace / "system" / "apps" / PACKAGE


def _conf_path(workspace: Path) -> Path:
    return workspace / "system" / "supervisord.conf.d" / f"{APP_NAME}.conf"


def _data_dir(workspace: Path) -> Path:
    return workspace / "data" / ".apps" / APP_NAME


def standalone_layout(workspace: Path) -> bool:
    """Whether apps here are standalone uv projects with their own venvs (the current layout)."""
    return (workspace / VENV_LINKS).is_file()


def app_records_layout(workspace: Path) -> bool:
    """Whether apps here are registered through ``app-install`` and keep a record (minds-v0.12 and later)."""
    return (workspace / APP_INSTALL_LIB).is_dir()


def _record_path(workspace: Path) -> Path:
    return workspace / RECORDS_DIR / f"{APP_NAME}.toml"


def recorded_port(workspace: Path) -> int | None:
    try:
        port = tomllib.loads(_record_path(workspace).read_text(encoding="utf-8")).get("port")
    except (OSError, tomllib.TOMLDecodeError):
        return None
    return port if isinstance(port, int) else None


def routine_paths(workspace: Path) -> list[Path]:
    """Where the sorting routine may be: the app's own folder (minds-v0.12 and later), or the workspace's."""
    return [_app_dir(workspace) / APP_ROUTINES / f"{ROUTINE}.toml", workspace / "system" / "routines" / f"{ROUTINE}.toml"]


def has_routine(workspace: Path) -> bool:
    return any(path.exists() for path in routine_paths(workspace))


def check_workspace(workspace: Path) -> None:
    # own-process: other-tree -- names the target workspace's port helper, which the app's program runs there,
    # to check that workspace has it before writing a program that needs it
    for required in ("system/apps", "system/supervisord.conf.d", "system/scripts/forward_port.py", "system/routines"):
        if not (workspace / required).exists():
            raise InstallError(f"{workspace} does not look like a Minds workspace (no {required})")


def chat_routes_missing() -> list[str]:
    """The chat app routes Context needs that this workspace's chat app does not offer."""
    try:
        with urllib.request.urlopen(CHAT_API + "/api/schema", timeout=10) as response:
            paths = json.loads(response.read())["paths"]
    except (urllib.error.URLError, OSError, ValueError, KeyError):
        return ["the chat app's API document (is the chat app running on 8010?)"]
    return [route for route in CHAT_ROUTES if route not in paths]


# What the bundled app's transcript reader (assets/app/src/context/transcripts.py) reads, restated here because
# the check runs before Context is installed anywhere, so that reader is in no venv this script can import from.
# Keep the two in step: the count below is the estimate of what the first sort will read.
MNGR_ROOT = Path(os.environ.get("MNGR_HOST_DIR", "/home/user/.mngr"))
INJECTED = re.compile(r"^\s*(<[a-z-]+[ >]|Base directory for this skill|Caveat: |\[Request interrupted)")


def _transcript_files() -> list[Path]:
    found = []
    for base in (MNGR_ROOT / "agents", MNGR_ROOT / "preserved"):
        found += [p for p in base.glob("*/events/*/common_transcript/events.jsonl") if "/events/logs/" not in str(p)]
    return found


def _message_count(path: Path) -> int:
    count = 0
    for line in path.read_text().splitlines():
        record = json.loads(line)
        if record.get("type") != "step" or record.get("source") not in ("user", "agent"):
            continue
        text = record.get("message")
        if not isinstance(text, str) or not text.strip():
            continue
        if record["source"] == "user" and INJECTED.match(text):
            continue
        count += 1
    return count


def history_size(workspace: Path) -> tuple[int, int]:
    """Conversations and messages the first sort will read, counted the way Context reads them."""
    count, messages = 0, 0
    for path in _transcript_files():
        found = _message_count(path)
        if found:
            count, messages = count + 1, messages + found
    return count, messages


def existing_port(workspace: Path) -> int | None:
    recorded = recorded_port(workspace)
    if recorded is not None:
        return recorded
    try:
        match = re.search(r"--url http://localhost:(\d+)", _conf_path(workspace).read_text(encoding="utf-8"))
    except OSError:
        return None
    return int(match.group(1)) if match else None


def used_ports(workspace: Path) -> set[int]:
    ports = set(RESERVED_PORTS)
    texts = [p.read_text(encoding="utf-8") for p in (workspace / "system" / "supervisord.conf.d").glob("*.conf")]
    for extra in (workspace / "system" / "supervisord.conf", workspace / "data" / ".state" / "apps.toml"):
        if extra.exists():
            texts.append(extra.read_text(encoding="utf-8"))
    for text in texts:
        ports.update(int(p) for p in re.findall(r"(?:localhost|127\.0\.0\.1):(\d{4,5})", text))
    return ports


def _listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.3)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def pick_port(workspace: Path, requested: int | None) -> int:
    current = existing_port(workspace)
    if requested:
        if requested in used_ports(workspace) and requested != current:
            raise InstallError(f"port {requested} is already used in this workspace")
        return requested
    if current:
        return current
    taken = used_ports(workspace)
    return next(p for p in range(FIRST_PORT, 65535) if p not in taken and not _listening(p))


def copy_app(workspace: Path, port: int | None) -> Path:
    """Copy the app in, filling in its port when it is known. Replaces code, never data (data lives under
    data/.apps/context), and keeps the app's own routines, which live in its folder on minds-v0.12 and later."""
    target = _app_dir(workspace)
    kept_routines = None
    if (target / APP_ROUTINES).is_dir():
        kept_routines = {p.name: p.read_bytes() for p in (target / APP_ROUTINES).iterdir() if p.is_file()}
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(
        APP_TEMPLATE,
        target,
        ignore=shutil.ignore_patterns("__pycache__", "*.egg-info", ".pytest_cache", ".venv", "uv.lock"),
    )
    if kept_routines is not None:
        (target / APP_ROUTINES).mkdir(exist_ok=True)
        for name, content in kept_routines.items():
            (target / APP_ROUTINES / name).write_bytes(content)
    if port is not None:
        fill_port(target, port)
    return target


def fill_port(app_dir: Path, port: int) -> None:
    """The port the app falls back to when its program passes none."""
    for name in ("runner.py", "live.py"):
        path = app_dir / "src" / PACKAGE / name
        path.write_text(path.read_text(encoding="utf-8").replace(PORT_PLACEHOLDER, str(port)), encoding="utf-8")


def split_references(manifest: Path) -> list[dict]:
    """Take the ``[[references]]`` tables (and the comment lines just above each) out of the manifest, which an
    app with a record may not carry, and answer what they said so they can go into the record instead."""
    text = manifest.read_text(encoding="utf-8")
    references = tomllib.loads(text).get("references", [])
    kept: list[str] = []
    skipping = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped == "[[references]]":
            while kept and kept[-1].lstrip().startswith("#"):
                kept.pop()
            skipping = True
            continue
        if skipping and (stripped.startswith("[") or stripped == ""):
            skipping = False
        if not skipping:
            kept.append(line)
    manifest.write_text("\n".join(kept).rstrip("\n") + "\n", encoding="utf-8")
    return references


def keep_existing_references(manifest: Path, workspace: Path) -> None:
    """Drop the manifest's references to paths that are not in the workspace, which app-install refuses."""
    references = split_references(manifest)
    kept = [r for r in references if (workspace / r["path"]).exists()]
    blocks = "".join(f"\n[[references]]\npath = {json.dumps(r['path'])}\nnote = {json.dumps(r.get('note', ''))}\n" for r in kept)
    manifest.write_text(manifest.read_text(encoding="utf-8") + blocks, encoding="utf-8")


def _app_install(workspace: Path, *args: str) -> None:
    # own-process: other-tree -- the target workspace's own app-install registers the app in that workspace,
    # which may be on another release than the checkout this installer runs from
    _run(["uv", "run", "--no-sync", "app-install", "--repo-root", str(workspace), *args], workspace)


def register(workspace: Path, requested_port: int | None) -> int:
    """Register the copied app through the workspace's app-install and answer the port its record holds.

    An app with a record is regenerated from its manifest; one installed before records is converted, which keeps
    its port and moves its routine into its folder and its references into the record; a new one is added, then
    given its references (all but the routine's, which is added into the app's folder afterwards)."""
    app_dir = _app_dir(workspace)
    manifest = app_dir / "app.toml"
    if _record_path(workspace).exists():
        split_references(manifest)
        _app_install(workspace, "regenerate", APP_NAME)
    elif _conf_path(workspace).exists():
        keep_existing_references(manifest, workspace)
        _app_install(workspace, "migrate", PACKAGE, "--replace-program-files")
    else:
        references = split_references(manifest)
        _app_install(workspace, "add", PACKAGE, *(["--port", str(requested_port)] if requested_port else []))
        for reference in references:
            if reference["path"].startswith(WORKSPACE_ROUTINES) or not (workspace / reference["path"]).exists():
                continue
            _app_install(
                workspace, "reference", "add", APP_NAME, reference["path"], "--note", reference.get("note", "")
            )
    port = recorded_port(workspace)
    if port is None:
        raise InstallError(f"app-install registered no port for {APP_NAME}")
    fill_port(app_dir, port)
    return port


def write_conf(workspace: Path, port: int) -> None:
    directory = CANONICAL_WORKSPACE if CANONICAL_WORKSPACE.resolve() == workspace.resolve() else workspace
    template = STANDALONE_COMMAND if standalone_layout(workspace) else LEGACY_COMMAND
    command = template.format(name=APP_NAME, package=PACKAGE, port=port)
    _conf_path(workspace).write_text(
        PROGRAM_CONF.format(name=APP_NAME, command=command, workspace=directory), encoding="utf-8"
    )


def _run(cmd: list[str], workspace: Path) -> str:
    proc = subprocess.run(cmd, cwd=workspace, capture_output=True, text=True)
    if proc.returncode != 0:
        raise InstallError(f"{' '.join(cmd)} failed:\n{(proc.stderr or proc.stdout).strip()[-1500:]}")
    return proc.stdout


def install_package(workspace: Path) -> None:
    if not standalone_layout(workspace):
        _run(["uv", "tool", "install", "-e", f"system/apps/{PACKAGE}", "--reinstall"], workspace)
        _run(["uv", "sync", "--all-packages"], workspace)
        return
    # The app's own lock, seeded from the root lock so it starts on the built-ins' versions and
    # resolves from the warm cache; then its own venv, linked where the workspace keeps venvs.
    app_dir = _app_dir(workspace)
    root_lock = workspace / "uv.lock"
    if root_lock.is_file() and not (app_dir / "uv.lock").exists():
        shutil.copyfile(root_lock, app_dir / "uv.lock")
    _run(["python3", str(VENV_LINKS), "ensure-project", f"system/apps/{PACKAGE}"], workspace)
    _run(["uv", "lock"], app_dir)
    _run(["uv", "sync", "--locked"], app_dir)


def sync_python(workspace: Path) -> list[str]:
    """The interpreter that has the context package: the app's own venv, or the root venv."""
    if standalone_layout(workspace):
        return [f"system/apps/{PACKAGE}/.venv/bin/python"]
    return ["uv", "run", "--no-sync", "python"]


def start(workspace: Path, port: int, timeout: float = 90.0) -> None:
    _run(["supervisorctl", "reread"], workspace)
    _run(["supervisorctl", "update"], workspace)
    subprocess.run(["supervisorctl", "restart", APP_NAME], cwd=workspace, capture_output=True, text=True)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(1)
    raise InstallError(f"the app did not answer on port {port}; see /var/log/supervisor/{APP_NAME}-stderr.log")


def add_routine(workspace: Path) -> bool:
    """Add the sorting routine unless it is there; answers whether it was added."""
    if has_routine(workspace):
        return False
    # own-process: other-tree -- the routine is added by the target workspace's own routines command, in that
    # workspace, which may be on another release than the checkout this script runs from
    _run([
        "uv", "run", "--no-sync", "routines", "add", ROUTINE,
        "--title", "Context: sort new conversations",
        "--what", "Files new conversations into topics in Context and rewrites the topics that changed.",
        "--app", APP_NAME, "--every", "10m", "--timeout", "30m",
        "--", "env", "CONTEXT_DATA_DIR=data/.apps/context", *sync_python(workspace), "-m", "context.sync",
    ], workspace)
    return True


def ensure_data_app(workspace: Path, skip_start: bool) -> dict:
    """Put the all-data-visible skill in place (from the copy bundled here when the workspace has none, or an older
    one) and install or update the Data app from it."""
    state = data_app_state(workspace)
    report = {"skill_added": False, "app_installed_or_updated": False}
    if not state["skill_current"]:
        target = data_skill_dir(workspace)
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(BUNDLED_DATA_SKILL, target, ignore=shutil.ignore_patterns("__pycache__"))
        report["skill_added"] = True
    if not skip_start and not (state["app_installed"] and state["app_current"]):
        if report["skill_added"]:
            # The skill's package is a workspace member: install it into the root venv before running it.
            _run(["uv", "sync", "--all-packages"], workspace)
        # own-process: other-tree -- the all-data-visible skill this step may just have copied in is the target
        # workspace's, and its package is in no venv this process started with, so an import could not load it
        _run(["uv", "run", "--no-sync", ".agents/skills/all-data-visible/python/all_data_visible_skill/install.py", "install"], workspace)
        report["app_installed_or_updated"] = True
    return report


def install(workspace: Path, requested_port: int | None, skip_start: bool) -> dict:
    check_workspace(workspace)
    missing = chat_routes_missing()
    if missing:
        raise InstallError("this workspace's chat app lacks what Context needs: " + ", ".join(missing))
    data_app = ensure_data_app(workspace, skip_start)
    records = app_records_layout(workspace)
    chosen_port = None if records else pick_port(workspace, requested_port)
    was_installed = _app_dir(workspace).exists()
    app_dir = copy_app(workspace, chosen_port)
    if chosen_port is None:
        port = register(workspace, requested_port)
    else:
        port = chosen_port
        write_conf(workspace, port)
    _data_dir(workspace).mkdir(parents=True, exist_ok=True)
    report = {"app": APP_NAME, "dir": str(app_dir.relative_to(workspace)), "port": port, "updated": was_installed,
              "data_app": data_app}
    if not skip_start:
        install_package(workspace)
        start(workspace, port)
        report["routine_added"] = add_routine(workspace)
    report["started"] = not skip_start
    return report


def verify(workspace: Path) -> int:
    port = existing_port(workspace)
    if port is None:
        _say("Context is not installed here.")
        return 1
    failures = []
    for path, check in (("/health", lambda body: body.get("status") == "ok"),
                        ("/api/topics", lambda body: isinstance(body.get("topics"), list)),
                        ("/api/schema", lambda body: "/api/topics" in body.get("paths", {}))):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as response:
                if not check(json.loads(response.read())):
                    failures.append(f"{path} answered something unexpected")
        except (urllib.error.URLError, OSError, ValueError) as e:
            failures.append(f"{path}: {e}")
    if not has_routine(workspace):
        failures.append("the sorting routine is missing")
    if not data_app_state(workspace)["app_current"]:
        failures.append("the Data app Context requires is missing or too old; re-run install")
    pytest = [".venv/bin/python", "-m", "pytest", "-q"] if standalone_layout(workspace) else ["uv", "run", "--no-sync", "pytest", "-q"]
    tests = subprocess.run(pytest, cwd=_app_dir(workspace), capture_output=True, text=True)
    if tests.returncode != 0:
        failures.append("the app's tests failed:\n" + tests.stdout.strip()[-1500:])
    for failure in failures:
        _say("FAIL " + failure)
    if not failures:
        _say("ok: Context answers on port %d, describes its API, passes its tests, and has its sorting routine." % port)
    return 1 if failures else 0


def status(workspace: Path) -> dict:
    data = _data_dir(workspace)
    topics = json.loads((data / "topics.json").read_text()) if (data / "topics.json").is_file() else []
    sorted_state = json.loads((data / "sort_state.json").read_text()) if (data / "sort_state.json").is_file() else {}
    return {
        "installed": _app_dir(workspace).exists(),
        "port": existing_port(workspace),
        "program": subprocess.run(["supervisorctl", "status", APP_NAME], capture_output=True, text=True).stdout.strip(),
        "routine": has_routine(workspace),
        "topics": [t["name"] for t in topics],
        "conversations_sorted": len(sorted_state),
    }


def check(workspace: Path) -> dict:
    check_workspace(workspace)
    conversations, messages = history_size(workspace)
    return {
        "workspace_ok": True,
        "chat_routes_missing": chat_routes_missing(),
        "already_installed": _app_dir(workspace).exists(),
        "port": existing_port(workspace),
        "conversations": conversations,
        "messages": messages,
        "first_sort_estimate_usd": round(messages * DOLLARS_PER_MESSAGE, 2),
        "data_app": data_app_state(workspace),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "install", "verify", "status"):
        p = sub.add_parser(name)
        p.add_argument("--workspace", type=Path, default=Path.cwd(), help="the workspace repo root")
        if name == "install":
            p.add_argument("--port", type=int, help="serve on this port (default: keep, else the lowest free >= 8080)")
            p.add_argument("--skip-start", action="store_true", help="copy files only; do not install, start, or schedule")
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    try:
        if args.command == "check":
            print(json.dumps(check(workspace), indent=2))
        elif args.command == "install":
            print(json.dumps(install(workspace, args.port, args.skip_start), indent=2))
        elif args.command == "verify":
            sys.exit(verify(workspace))
        else:
            print(json.dumps(status(workspace), indent=2))
    except InstallError as e:
        _say(f"error: {e}")
        sys.exit(2)


if __name__ == "__main__":
    main()
