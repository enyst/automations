"""Answer new top-level mentions in one configured project channel."""
import json
import os
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing, nullcontext

import project_automation_io as io


class Rejected(RuntimeError):
    """Slack definitively declined the call, so the next run may retry."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def api(token, method, params, *, write=False):
    base = "https://slack.com/api/" + method
    if write:
        request = urllib.request.Request(base, data=json.dumps(params).encode(),
                                         headers={"Content-Type": "application/json"})
    else:
        request = urllib.request.Request(base + "?" + urllib.parse.urlencode(params))
    request.add_header("Authorization", "Bearer " + token)
    opener = urllib.request.build_opener(NoRedirect)
    for attempt in range(2):
        try:
            with opener.open(request, timeout=20) as response:
                result = json.load(response)
            break
        except urllib.error.HTTPError as error:
            if error.code == 429:
                # A limited history page needs time before the next page can
                # proceed. Restarting every poll at page one would stall.
                delay = error.headers.get("Retry-After", "")
                if not attempt and delay.isdigit() and int(delay) <= 60:
                    time.sleep(int(delay))
                    continue
                raise Rejected("Slack rate limit reached") from None
            if 400 <= error.code < 500:
                raise Rejected(f"Slack declined {method} (HTTP {error.code})") from None
            raise
    if not result.get("ok"):
        raise Rejected("Slack declined " + method + ": " + str(result.get("error", "unknown")))
    return result


def history(token, channel, oldest, latest):
    params = {"channel": channel, "oldest": oldest, "latest": latest, "inclusive": "true", "limit": 100}
    messages = []
    while True:
        page = api(token, "conversations.history", params)
        rows = page["messages"]
        messages.extend(rows)
        cursor = page.get("response_metadata", {}).get("next_cursor")
        if cursor:
            if cursor == params.get("cursor"):
                raise RuntimeError("Slack returned a repeated history cursor")
            params["cursor"] = cursor
        elif page.get("has_more"):
            # Time-based pagination when a response omits a cursor.
            if not rows or rows[-1]["ts"] >= params["latest"]:
                raise RuntimeError("Slack history did not advance")
            params["latest"] = rows[-1]["ts"]
            params.pop("cursor", None)
        else:
            return sorted(messages, key=lambda message: message["ts"])


def command(message, bot):
    text = message.get("text", "")
    mention = f"<@{bot}>"
    if (message.get("type") != "message" or not message.get("user") or message["user"] == bot
            or message.get("subtype") or message.get("hidden") or message.get("bot_id") or message.get("app_id")
            or not re.fullmatch(r"[0-9]+\.[0-9]+", message.get("ts", ""))
            or message.get("thread_ts", message["ts"]) != message["ts"] or mention not in text):
        return None
    return text.replace(mention, "").strip(" \t\r\n,:.!?").lower()


def reply(request):
    if request not in ("status", "blocked"):
        return "Mention me with “status” for project counts or “blocked” for blocked Beads IDs."
    lines = []
    for project in io.projects():
        beads = io.reported_beads(project)
        if request == "status":
            counts = {s: sum(b["status"] == s for b in beads) for s in ("open", "in_progress", "blocked")}
            detail = f"{counts['open']} open, {counts['in_progress']} in progress, {counts['blocked']} blocked"
        else:
            blocked = sorted(b["id"] for b in beads if b["status"] == "blocked")
            detail = ", ".join(blocked[:10]) or "No blocked Beads"
            if len(blocked) > 10:
                detail += f" (+{len(blocked) - 10} more)"
        lines.append(f"{project.slug}: {detail}")
    return "\n".join(lines)


def connect(path):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS cursors (scope TEXT PRIMARY KEY, ts TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS replies (
            scope TEXT, ts TEXT, status TEXT NOT NULL, PRIMARY KEY(scope,ts));
    """)
    return db


def previous(path, scope):
    if not path.exists():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT ts FROM cursors WHERE scope=?", (scope,)).fetchone()
        return row[0] if row else None


def advance(db, scope, latest):
    with db:
        db.execute("""INSERT INTO cursors VALUES (?,?) ON CONFLICT(scope)
                      DO UPDATE SET ts=MAX(ts,excluded.ts)""", (scope, latest))


def deliver(db, scope, token, channel, ts, text):
    # Reserve durably before sending. On a lost response the message may have
    # reached Slack; retain the reservation and surface it for human inspection.
    with db:
        inserted = db.execute("INSERT OR IGNORE INTO replies VALUES (?,?, 'pending')", (scope, ts))
        if not inserted.rowcount:
            row = db.execute("SELECT status FROM replies WHERE scope=? AND ts=?", (scope, ts)).fetchone()
            return "duplicate" if row[0] == "sent" else "uncertain"
    try:
        api(token, "chat.postMessage", {"channel": channel, "thread_ts": ts, "text": text,
                                        "mrkdwn": False, "unfurl_links": False, "unfurl_media": False}, write=True)
    except Rejected:
        with db:
            db.execute("DELETE FROM replies WHERE scope=? AND ts=?", (scope, ts))
        raise
    with db:
        db.execute("UPDATE replies SET status='sent' WHERE scope=? AND ts=?", (scope, ts))
    return "sent"


def run(preview=True):
    team, channel, bot = (os.environ.get(key) for key in ("SLACK_TEAM_ID", "SLACK_CHANNEL_ID", "SLACK_BOT_USER_ID"))
    token = io.credential("SLACK_BOT_TOKEN") if team and channel and bot else None
    if not token:
        if preview:
            return {"status": "unconfigured", "mentions": 0}
        raise RuntimeError("Configure the Slack token, team, channel and bot user before enabling replies")
    identity = api(token, "auth.test", {})
    if identity.get("team_id") != team or identity.get("user_id") != bot:
        raise RuntimeError("Slack token does not match the configured team and bot user")
    # Serialize overlapping polls, including retries, so one run cannot move
    # the cursor past another run's failed delivery.
    with nullcontext() if preview else io.state_lock("slack.lock"):
        return poll(token, team, channel, bot, preview)


def poll(token, team, channel, bot, preview):
    scope = f"{team}/{channel}/{bot}"
    path = io.state_dir() / "slack.sqlite"
    now = time.time()
    latest = f"{now:.6f}"
    oldest = previous(path, scope)
    if oldest is None and not preview:
        # Establish membership/read access before arming, without answering any
        # messages written before the first enabled run.
        history(token, channel, f"{now - 1:.6f}", latest)
        with closing(connect(path)) as db:
            advance(db, scope, latest)
        return {"status": "armed", "mentions": 0}
    messages = history(token, channel, oldest or f"{now - 300:.6f}", latest)
    requests = [(msg["ts"], cmd) for msg in messages if (cmd := command(msg, bot)) is not None]
    if preview:
        for _, cmd in requests:
            reply(cmd)
        return {"status": "preview", "mentions": len(requests)}
    counts = {"sent": 0, "duplicate": 0, "uncertain": 0}
    with closing(connect(path)) as db:
        for ts, cmd in requests:
            counts[deliver(db, scope, token, channel, ts, reply(cmd))] += 1
        advance(db, scope, latest)
    return {"status": "needs_review" if counts["uncertain"] else "completed", **counts}


def smoke():
    message = {"type": "message", "user": "U456", "text": "<@U123> help", "ts": "123.001"}
    assert "status" in reply(command(message, "U123"))
    assert command(dict(message, bot_id="B1"), "U123") is None
    return {"status": "smoke", "mentions": 1, "sent": 0}
