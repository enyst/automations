"""Local project data used by the upkeep, weekly draft, and Slack workflows."""
from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

CHECKOUTS = {
    "enyst/openhands-experimental": "OpenHands",
    "enyst/openhands-agent-server": "openhands-agent-server",
}


@dataclass(frozen=True)
class Project:
    slug: str
    path: Path
    db: Path


def state_dir():
    return Path(os.environ.get("PROJECT_AUTOMATIONS_STATE_DIR",
                               Path.home() / ".local/state/openhands-project-automations")).expanduser()


@contextmanager
def state_lock(name):
    state = state_dir()
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (state / name).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def output(args, **kwargs):
    # Command arguments or stderr can contain private issue text.
    # launchd and GUI-launched Agent Servers can have only the system PATH.
    # Preserve the configured PATH's priority, then try the native install dirs.
    env = kwargs.pop("env", os.environ).copy()
    env["PATH"] = os.pathsep.join([env.get("PATH", os.defpath), str(Path.home() / "go/bin"),
                                   str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin"])
    proc = subprocess.run(args, text=True, capture_output=True, timeout=120, env=env, **kwargs)
    if proc.returncode:
        raise RuntimeError(f"{Path(args[0]).name} {args[1]} failed (exit {proc.returncode})")
    return proc.stdout


def projects():
    root = Path(os.environ.get("PROJECT_AUTOMATIONS_REPOS_ROOT", Path.home() / "repos")).expanduser()
    result = []
    for slug, directory in CHECKOUTS.items():
        path = (root / directory).resolve()
        origin = output(["git", "remote", "get-url", "origin"], cwd=path).strip().removesuffix(".git")
        if origin.lower() not in {f"https://github.com/{slug}", f"git@github.com:{slug}",
                                  f"ssh://git@github.com/{slug}"}:
            raise RuntimeError(f"Expected origin {slug} for {directory}")
        beads = path / ".beads"
        metadata = json.loads((beads / "metadata.json").read_text())
        name = metadata["database"]
        db = beads / name
        if not name or Path(name).name != name or not db.is_file():
            raise RuntimeError(f"Missing project Beads database for {slug}")
        result.append(Project(slug, path, db))
    return result


def bd(project, *args):
    raw = output(["bd", "--db", str(project.db), "--no-daemon", "--json", *args], cwd=project.path)
    return json.loads(raw) if raw.strip() else None


def beads(project):
    return bd(project, "list", "--all", "--limit", "0") or []


def reported_beads(project):
    # bd list preserves the owner's status. bd blocked separately reports
    # unresolved dependency edges, including open and in-progress issues.
    blocked = {row["id"] for row in (bd(project, "blocked") or [])}
    return [dict(row, status="blocked") if row["id"] in blocked and row["status"] in ("open", "in_progress")
            else row for row in beads(project)]


def credential(account, env_name=None):
    if sys.platform != "darwin":
        return os.environ.get(env_name or account)
    key = subprocess.run(["/usr/bin/security", "find-generic-password", "-s", "openhands",
                          "-a", account, "-w"], capture_output=True, text=True, timeout=15)
    if key.returncode == 44:  # macOS errSecItemNotFound
        return None
    if key.returncode:
        raise RuntimeError(f"Unable to read the {account} Keychain item")
    return key.stdout.strip() or None


def github_env():
    env = dict(os.environ, GH_HOST="github.com", GH_PROMPT_DISABLED="1")
    key = credential("ENYST_GH_TOKEN", "GH_TOKEN")
    if key:
        env["GH_TOKEN"] = key
    elif sys.platform == "darwin":
        raise RuntimeError("The ENYST_GH_TOKEN item in the openhands Keychain service is unavailable")
    login = output(["gh", "api", "user", "--jq", ".login"], env=env).strip()
    if login != "enyst":
        raise RuntimeError("The GitHub credential must identify enyst")
    return env


def github_issues(project, env, since: date | None = None):
    query = {"state": "all", "per_page": 100}
    if since is not None:
        query["since"] = since.isoformat() + "T00:00:00Z"
    path = f"repos/{project.slug}/issues?{urlencode(query)}"
    # The Issues API includes PRs and their merged_at field. Retain only the
    # metadata used in drafts and Beads, even when the repository is private.
    select = (".[] | {number,title,state,created_at,closed_at} + "
              "(if .pull_request then {pull_request:{merged_at:.pull_request.merged_at}} else {} end) | @json")
    rows = output(["gh", "api", path, "--paginate", "--jq", select], env=env)
    return [json.loads(row) for row in rows.splitlines()]
