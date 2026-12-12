"""Draft the last completed UTC week's activity for local editing."""
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import project_automation_io as io


def week(today):
    end = today - timedelta(days=today.weekday())
    return end - timedelta(days=7), end


def inline(value):
    # Titles are provider data; keep links and formatting under draft control.
    value = " ".join(value.split())
    for char in "\\\x60*_[]<>#":
        value = value.replace(char, "\\" + char)
    return value


def section(slug, start, end, issues, beads):
    groups = {"Merged pull requests": [], "Opened issues": [], "Closed issues": [],
              "In progress now": [], "Blocked now": []}

    def within(timestamp):
        return bool(timestamp and start.isoformat() <= timestamp[:10] < end.isoformat())

    for issue in sorted(issues, key=lambda x: x["number"]):
        pr = issue.get("pull_request")
        kind = "pull" if pr is not None else "issues"
        link = f"https://github.com/{slug}/{kind}/{int(issue['number'])}"
        item = f"{inline(issue['title'])} ([#{issue['number']}]({link}))"
        if pr is not None:
            if within(pr.get("merged_at")):
                groups["Merged pull requests"].append(item)
        else:
            if within(issue.get("created_at")):
                groups["Opened issues"].append(item)
            if within(issue.get("closed_at")):
                groups["Closed issues"].append(item)
    for bead in sorted(beads, key=lambda b: (b.get("priority", 2), b["id"])):
        group = {"blocked": "Blocked now", "in_progress": "In progress now"}.get(bead["status"])
        if group:
            groups[group].append(f"{inline(bead['id'])} — {inline(bead['title'])}")
    parts = [f"## {slug}"]
    for title, items in groups.items():
        if items:
            parts.extend([f"### {title}", "\n".join(f"- {item}" for item in items)])
    if len(parts) == 1:
        parts.append("No merged PRs, issue activity, or active Beads to report.")
    return "\n\n".join(parts)


def save_draft(path, content):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    # Link a completed private file without ever replacing the user's draft.
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as temp:
        tmp = Path(temp.name)
        try:
            temp.write(content)
            temp.flush()
            os.fsync(temp.fileno())
            try:
                os.link(tmp, path)
                return True
            except FileExistsError:
                return False
        finally:
            tmp.unlink(missing_ok=True)


def run(preview=True):
    start, end = week(datetime.now(timezone.utc).date())
    name = f"weekly-{start.isoformat()}.md"
    path = io.state_dir() / "drafts" / name
    if path.exists() and not preview:
        return {"status": "exists", "draft": name}
    env = io.github_env()
    parts = [f"# Weekly update, {start} through {end - timedelta(days=1)}"]
    for project in io.projects():
        parts.append(section(project.slug, start, end, io.github_issues(project, env, start), io.reported_beads(project)))
    if preview:
        return {"status": "preview", "draft": name, "projects": len(parts) - 1}
    created = save_draft(path, "\n\n".join(parts) + "\n")
    return {"status": "created" if created else "exists", "draft": name}


def smoke():
    start, end = week(datetime(2026, 12, 14).date())
    issue = {"number": 2, "title": "Fix startup", "created_at": "2026-12-10T00:00:00Z"}
    draft = section("enyst/openhands-agent-server", start, end, [issue], [])
    assert "issues/2" in draft
    return {"status": "smoke", "projects": 1}
