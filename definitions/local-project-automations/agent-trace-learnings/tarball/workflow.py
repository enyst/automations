"""Publish distilled trace lessons through the experimental Projects API."""

import hashlib
import json
import os
import re
import subprocess
import tempfile
from collections import defaultdict
from contextlib import nullcontext
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

import semantic
import traces
from project_automation_io import CHECKOUTS, state_lock


TOPIC = "agent-trace-learnings.md"
INDEX_LINK = f"- [Agent trace learnings]({TOPIC}). Further pages are numbered `agent-trace-learnings-2.md` and up."
MAX_MEMORY_BYTES = 64 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # The session key belongs only to the configured server.


class Projects:
    def __init__(self, base_url, session_key):
        url = urlsplit(base_url)
        if (
            url.scheme not in {"http", "https"}
            or not url.hostname
            or url.username is not None
            or (
                url.scheme == "http"
                and url.hostname not in {"localhost", "127.0.0.1", "::1"}
            )
            or url.query
            or url.fragment
        ):
            raise ValueError(
                "Set PROJECT_MEMORY_URL to an HTTPS Agent Server URL or a loopback HTTP URL"
            )
        self.base_url = base_url.rstrip("/")
        self.headers = {"Content-Type": "application/json"}
        if session_key:
            self.headers["X-Session-API-Key"] = session_key
        self.opener = build_opener(NoRedirect())

    def request(self, method, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = Request(
            self.base_url + path, data=data, method=method, headers=self.headers
        )
        with self.opener.open(req, timeout=20) as response:
            return json.load(response)


def github_origin(remote):
    # Git accepts both SCP-style SSH remotes and normal URLs. Compare the host
    # and two path segments without propagating credentials or a raw URL.
    remote = remote.strip()
    scp = re.fullmatch(r"(?:git@)?github\.com:(.+)", remote, re.I)
    if scp:
        path = scp[1]
    else:
        url = urlsplit(remote)
        if (
            url.scheme not in {"https", "http", "ssh", "git"}
            or url.hostname != "github.com"
        ):
            return ()
        path = url.path.removeprefix("/")
    path = path.rstrip("/").removesuffix(".git")
    slug = re.fullmatch(r"([a-z0-9._-]+)/([a-z0-9._-]+)", path, re.I)
    return (path.casefold(), slug[2].casefold()) if slug else ()


@lru_cache(maxsize=256)
def workspace_names(directory):
    """Use the GitHub origin so renamed checkouts and worktrees resolve correctly."""
    path = Path(directory)
    if not directory or not path.is_absolute():
        return ()
    try:
        result = subprocess.run(
            ["git", "-C", directory, "config", "--get", "remote.origin.url"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        names = github_origin(result.stdout)
        if names:
            return names
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return (path.name.casefold(),)


def project_for(row, projects):
    tag = row.get("project_id")
    if tag:
        try:
            tag = UUID(tag)
        except (ValueError, TypeError):
            tag = None
        for project in projects:
            if UUID(project["id"]) == tag:
                return project["id"]
    for name in workspace_names(row.get("project_dir", "")):
        matches = [p for p in projects if p["name"].casefold() == name]
        if len(matches) == 1:
            return matches[0]["id"]
    return None


def update_file(api, project, name, merge, preview):
    path = f"/api/projects/{UUID(project).hex}/memory/{name}"
    for _ in range(5):
        try:
            existing = api.request("GET", path)
            before, revision = existing["content"], existing["revision"]
        except HTTPError as exc:
            if exc.code != 404:
                raise
            exc.close()
            before, revision = "", None
        after, result = merge(before)
        if after == before or preview:
            return result
        try:
            api.request("PUT", path, {"content": after, "base_revision": revision})
            return result
        except HTTPError as exc:
            if exc.code != 409:
                raise
            exc.close()
    raise RuntimeError(
        "Project memory changed during five consecutive updates; replay this day"
    )


def append_index(before):
    if TOPIC in before:
        return before, "present"
    after = (before or "# Project memory\n").rstrip("\n") + "\n\n" + INDEX_LINK + "\n"
    if len(after.encode()) > MAX_MEMORY_BYTES:
        return before, "full"
    return after, "added"


def append_page(before, rows):
    text = before or "# Agent trace learnings\n"
    added, spill = 0, []
    size = len(text.encode())
    for row in rows:
        lesson = row["lesson"]
        marker = hashlib.sha256(lesson.encode()).hexdigest()[:16]
        stamp = f"<!-- trace-lesson:{marker} -->"
        if stamp in text:
            continue
        line = f"\n- {lesson} ({row['source']}, {row['observed_at'][:10]}, evidence `{row['evidence']}`) {stamp}\n"
        if size + len(line.encode()) > MAX_MEMORY_BYTES:
            spill.append(row)
        else:
            text += line
            size += len(line.encode())
            added += 1
    return text if added else before, (added, spill)


def write_lessons(api, project, rows, preview):
    remaining, total, page = rows, 0, 1
    while remaining:
        name = TOPIC if page == 1 else f"agent-trace-learnings-{page}.md"

        def merge(before):
            return append_page(before, remaining)

        if project is None:  # Preview of a project yet to be created.
            added, remaining = merge("")[1]
        else:
            added, remaining = update_file(api, project, name, merge, preview)
        total += added
        page += 1
    index = (
        "added"
        if project is None
        else update_file(api, project, "MEMORY.md", append_index, preview)
    )
    return total, index


def publish(api, rows, preview):
    result = {
        "observations": len(rows),
        "projects_created": 0,
        "projects_updated": 0,
        "lessons_added": 0,
        "full_indexes": 0,
    }
    for row in rows:
        if (
            row["source"] not in {"codex", "claude-code", "pi", "opencode", "openhands"}
            or not traces.safe_lesson(row["lesson"])
            or not re.fullmatch(r"[0-9a-f]{24}", row["evidence"])
            or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", row["observed_at"][:10])
        ):
            raise ValueError(
                "Trace collector returned a finding outside its publishable schema"
            )
    groups = defaultdict(list)
    with nullcontext() if preview else state_lock("trace-project-memory"):
        projects = api.request("GET", "/api/projects")["projects"]
        for row in rows:
            groups[project_for(row, projects)].append(row)
        # Initialize the requested default even on a quiet first day when
        # neither test repository already has a matching project.
        repo_names = {name for slug in CHECKOUTS for name in (slug, slug.split("/")[1])}
        if not rows and not any(p["name"].casefold() in repo_names for p in projects):
            groups[None] = []
        if None in groups:
            defaults = [p for p in projects if p["name"].casefold() == "learnings"]
            if len(defaults) > 1:
                raise ValueError(
                    "Multiple projects named Learnings. Give the default project a unique name before replaying."
                )
            if defaults:
                target = defaults[0]["id"]
            else:
                target = (
                    None
                    if preview
                    else api.request(
                        "POST",
                        "/api/projects",
                        {
                            "name": "Learnings",
                            "description": "Reusable lessons from local coding-agent sessions.",
                        },
                    )["id"]
                )
                result["projects_created"] = 1
            unassigned = groups.pop(None)
            groups[target].extend(unassigned)
    for project, observations in groups.items():
        if observations:
            added, indexed = write_lessons(api, project, observations, preview)
            result["lessons_added"] += added
            result["projects_updated"] += int(bool(added or indexed == "added"))
            result["full_indexes"] += int(indexed == "full")
    return result


def run(preview=False):
    destination = os.environ.get("PROJECT_MEMORY_URL") or os.environ.get(
        "AGENT_SERVER_URL", ""
    )
    injected_url = os.environ.get("AGENT_SERVER_URL", "").rstrip("/")
    key = os.environ.get("PROJECT_MEMORY_KEY")
    if key is None and destination.rstrip("/") == injected_url:
        key = os.environ.get("OH_SESSION_API_KEYS_0") or os.environ.get(
            "SESSION_API_KEY"
        )
    api = Projects(destination, key)
    day = (
        date.fromisoformat(os.environ["TRACE_DAY"])
        if os.environ.get("TRACE_DAY")
        else datetime.now(timezone.utc).date() - timedelta(days=1)
    )
    since = datetime.combine(day, time(), tzinfo=timezone.utc)
    trace_url = os.environ.get("TRACE_AGENT_SERVER_URL") or destination
    trace_key = os.environ.get("TRACE_AGENT_SERVER_KEY")
    if trace_key is None and trace_url.rstrip("/") == api.base_url:
        trace_key = key
    if os.environ.get("TRACE_LOCAL_ONLY") == "1":
        trace_url = None
    rows = traces.collect(
        since, since + timedelta(days=1), server_url=trace_url, server_key=trace_key
    )
    summary = {"day": day.isoformat(), **publish(api, rows, preview)}
    if os.environ.get("TRACE_DISTILL", "auto") != "off":
        summary.update(semantic.status())
    return summary


def smoke():
    """Dispatch fixture exercises extraction and fallback planning without I/O to live integrations."""

    class EmptyProjects:
        def request(self, method, path):
            if (method, path) != ("GET", "/api/projects"):
                raise AssertionError(
                    "Unexpected project mutation during fixture preview"
                )
            return {"projects": []}

    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    with tempfile.TemporaryDirectory() as directory:
        records = [
            {"type": "session_meta", "payload": {"cwd": "/example"}},
            {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "assistant",
                    "content": [
                        {
                            "type": "output_text",
                            "text": "Use npm ci to install dependencies from the lockfile.",
                        }
                    ],
                },
            },
        ]
        path = Path(directory) / "rollout-2026-01-01-example.jsonl"
        path.write_text(
            "".join(
                json.dumps({"timestamp": start.isoformat(), **r}) + "\n"
                for r in records
            )
        )
        os.utime(path, (start.timestamp(), start.timestamp()))
        rows = traces.collect(
            start, start + timedelta(days=1), roots={"codex": Path(directory)}
        )
        result = publish(EmptyProjects(), rows, preview=True)
        if result["lessons_added"] != 1 or result["projects_created"] != 1:
            raise RuntimeError(
                "Synthetic trace did not produce the expected project lesson"
            )
        return result
