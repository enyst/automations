#!/usr/bin/env python3
"""Package, test, and install the four local OpenHands project automations."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

from deploy_jev import DeploymentError, NoRedirect, bundle

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ROOT / "definitions/local-project-automations"
SCHEDULES = json.loads((PACKAGES / "schedules.json").read_text())
API = "/api/automation/v1"


def stage(slug, dest):
    source = PACKAGES / slug / "tarball"
    files = [source / "workflow.py", PACKAGES / "main.py", ROOT / "scripts/project_automation_io.py"]
    if slug == "agent-trace-learnings":
        files.extend(source / name for name in ("traces.py", "semantic.py", "distill.swift"))
    for path in files:
        if path.is_symlink() or not path.is_file():
            raise DeploymentError(f"expected regular source file: {path.name}")
        shutil.copyfile(path, dest / path.name)


def loopback(url):
    parts = urllib.parse.urlsplit(url)
    return (parts.scheme in ("http", "https") and parts.hostname in ("localhost", "127.0.0.1", "::1")
            and not (parts.username or parts.password or parts.query or parts.fragment or parts.path.strip("/")))


class LocalService:
    def __init__(self, base):
        if not loopback(base):
            raise DeploymentError("expected_loopback_canvas_origin")
        self.base = base.rstrip("/")
        self.key = os.environ.get("OPENHANDS_AUTOMATION_API_KEY") or (
            Path.home() / ".openhands/agent-canvas/api-key.txt").read_text().strip()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)
        services = self.request("GET", "/server_info").get("runtime_services", {}).get("services", {})
        if not all(loopback(services.get(name, {}).get("url_from_agent", "")) for name in ("automation", "agent_server")):
            raise DeploymentError("expected_local_automation_and_agent_server")

    def request(self, method, path, body=None, raw=False):
        headers = {"X-Session-API-Key": self.key}
        data = None
        if body is not None:
            binary = isinstance(body, bytes)
            data = body if binary else json.dumps(body).encode()
            headers["Content-Type"] = "application/gzip" if binary else "application/json"
        request = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with self.opener.open(request, timeout=45) as response:
                data = response.read()
                return data if raw else json.loads(data)
        except urllib.error.HTTPError as error:
            raise DeploymentError(f"{method} {path.split('?')[0]} returned HTTP {error.code}") from None

    def list(self):
        result = []
        while True:
            page = self.request("GET", f"{API}?limit=100&offset={len(result)}")
            result.extend(page["automations"])
            if len(result) >= page["total"]:
                return result
            if not page["automations"]:
                raise DeploymentError("incomplete_automation_listing")


def template_id(slug):
    return f"enyst/automations:local/{slug}"


def owned(rows, slug):
    matches = [r for r in rows if ((r.get("preset_metadata") or {}).get("template") or {}).get("id") == template_id(slug)]
    if len(matches) > 1:
        raise DeploymentError(f"{slug}: duplicate template")
    if not matches and any(r["name"] == SCHEDULES[slug]["name"] for r in rows):
        raise DeploymentError(f"{slug}: an unrelated automation already has this name")
    return matches[0] if matches else None


def definition(slug, mode, tarball_path):
    setting = SCHEDULES[slug]
    return {
        "name": setting["name"], "description": setting["description"],
        "trigger": {"type": "cron", "schedule": setting["schedule"], "timezone": "Europe/Stockholm"},
        "state": "ACTIVE" if setting["enabled"] and mode == "run" else "INACTIVE",
        "entrypoint": f"python3 main.py {mode}", "timeout": 600, "keep_alive": False,
        "tarball_path": tarball_path,
    }


def matches(observed, desired):
    return all(
        all(observed.get("trigger", {}).get(k) == v for k, v in value.items())
        if key == "trigger" else observed.get(key) == value
        for key, value in desired.items()
    )


def install(service, slug, mode, package, existing):
    path = f"{API}/{existing['id']}" if existing else None
    if existing and service.request("GET", path + "/tarball", raw=True) == package:
        location = existing["tarball_path"]
    else:
        upload = service.request("POST", f"{API}/uploads?name={slug}", package)
        if upload.get("status") != "COMPLETED":
            raise DeploymentError(f"{slug}: upload incomplete")
        location = upload["tarball_path"]
    desired = definition(slug, mode, location)
    if not existing or not matches(existing, desired):
        validated = service.request("POST", API + "/validate", {"endpoint": "/v1", "draft": desired})
        if not validated["valid"]:
            raise DeploymentError(f"{slug}: local preflight rejected the definition")
        if existing:
            service.request("PATCH", path, desired)
        else:
            created = service.request("POST", API, {
                **desired, "template": {"id": template_id(slug), "version": "1"},
            })
            path = f"{API}/{created['id']}"
    row = service.request("GET", path)
    if not matches(row, desired) or not owned([row], slug):
        raise DeploymentError(f"{slug}: installed configuration differs from requested settings")
    print(slug, row["id"], row["state"], row["entrypoint"], flush=True)


def dispatch(service, slug, row):
    if not row:
        raise DeploymentError(f"{slug}: install before dispatch")
    path = f"{API}/{row['id']}"
    run = service.request("POST", path + "/dispatch")
    run_id = run["id"]
    print(slug, run_id, run["status"], flush=True)
    deadline = time.monotonic() + (row.get("timeout") or 600) + 60
    while time.monotonic() < deadline:
        runs = service.request("GET", path + "/runs?limit=100")["runs"]
        status = next((r["status"] for r in runs if r["id"] == run_id), None)
        if status == "COMPLETED":
            print(slug, run_id, status, flush=True)
            return
        if status and status not in {"PENDING", "RUNNING", "DISPATCHING"}:
            raise DeploymentError(f"{slug}: run {run_id} ended {status}")
        time.sleep(2)
    raise DeploymentError(f"{slug}: timed out waiting for {run_id}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("smoke", "preview", "install", "dispatch"))
    parser.add_argument("--only", choices=SCHEDULES)
    parser.add_argument("--mode", choices=("smoke", "preview", "run"), help="required for install")
    parser.add_argument("--url", default="http://127.0.0.1:8000", help="loopback Canvas ingress for install and dispatch")
    args = parser.parse_args()
    if bool(args.mode) != (args.command == "install"):
        parser.error("--mode is used only with install and is required there")
    service = LocalService(args.url) if args.command in ("install", "dispatch") else None
    rows = service.list() if service else []
    for slug in [args.only] if args.only else SCHEDULES:
        if args.command == "dispatch":
            dispatch(service, slug, owned(rows, slug))
            continue
        with tempfile.TemporaryDirectory() as tmp:
            stage(slug, Path(tmp))
            if service:
                archive, _ = bundle(Path(tmp), (service.key,))
                install(service, slug, args.mode, archive, owned(rows, slug))
            else:
                print(slug, flush=True)
                env = os.environ.copy()
                if (args.command == "preview" and slug == "agent-trace-learnings"
                        and not (env.get("PROJECT_MEMORY_URL") or env.get("AGENT_SERVER_URL"))):
                    if not loopback(args.url):
                        raise DeploymentError("expected_loopback_canvas_origin")
                    env["AGENT_SERVER_URL"] = args.url
                    if not (env.get("SESSION_API_KEY") or env.get("OH_SESSION_API_KEYS_0")):
                        env["SESSION_API_KEY"] = (Path.home() / ".openhands/agent-canvas/api-key.txt").read_text().strip()
                subprocess.run([sys.executable, "-B", "main.py", args.command], cwd=tmp, check=True, env=env)


if __name__ == "__main__":
    try:
        main()
    except DeploymentError as error:
        sys.exit(str(error))
