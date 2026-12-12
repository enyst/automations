"""Read agent-authored conclusions from native traces and the Agent Server event API.

Store constrained technical relationships and short, explicitly marked findings.
Directory and server project fields are routing metadata, never memory content.
"""
import contextlib
import hashlib
import itertools
import json
import os
import re
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID


# A controlled vocabulary lets us retain an observed technical relationship
# without carrying message text, code snippets or private identifiers to memory.
_TERMS = (
    "tests", "unit tests", "integration tests", "E2E tests", "snapshot tests",
    "browser tests", "database migrations", "source maps", "type checking",
    "the build", "local development", "CI", "the frontend", "the backend",
    "the Agent Server", "project memory", "the automation runner", "Beads",
    "an active event loop", "a virtual environment", "a clean worktree",
    "a workspace", "an API key", "a session API key", "a lockfile",
    "an idempotency key", "cursor pagination", "a stable sort order",
    "a transaction", "WAL mode", "a unique constraint", "a database index",
    "the SQLite backend", "the PostgreSQL backend", "the local backend",
    "the Cloud backend", "SQLite", "PostgreSQL", "Redis", "Docker", "Podman",
    "Docker Compose", "Testcontainers", "Playwright", "Chromium", "Chrome",
    "WebKit", "Firefox", "headless mode", "Vitest", "Jest", "Vite",
    "TypeScript", "ESM", "CommonJS", "Node.js", "Python", "Pydantic",
    "uv", "pytest", "uv run pytest", "python -m pytest", "pytest-asyncio",
    "asyncio", "Ruff", "mypy", "Pyright", "npm", "npm ci", "npm install",
    "npm test", "npm run build", "pnpm", "Corepack", "Volta", "Rust", "Cargo",
    "Go", "Git", "GitHub Actions", "the GitHub API", "the Slack API",
    "OAuth", "WebSockets", "HTTP", "HTTPS", "JSONL", "JSON", "SQLite WAL",
    "standard input", "UTC", "an IANA timezone", "the test runner", "MSW",
    "React", "React Query", "a query key", "an abort signal", "a file lock",
    "Linux", "macOS", "Windows", "ARM64", "x86_64", "the lockfile",
    "the project root", "a separate worktree", "the local runtime",
)
_NAMES = {word.lower(): word for word in _TERMS}
_NAMES.update({"node": "Node.js", "nodejs": "Node.js", "postgres": "PostgreSQL",
               "end-to-end tests": "E2E tests", "continuous integration": "CI"})
_TERM = "(?:" + "|".join(re.escape(t) for t in sorted(_NAMES, key=len, reverse=True)) + ")"
_NAME = r"(?:the )?(" + _TERM + ")"
_FORM = re.compile(_NAME + r" (requires?|depends? on|uses?|must run before|"
                   r"must run after|fails? with|only works? with|does not support|"
                   r"do not support|supports?) " + _NAME, re.I)
_USE = re.compile(r"(?:use|prefer) " + _NAME + r" (instead of|over|for) " + _NAME, re.I)
_VERSIONS = re.compile(r"(?:the )?(" + _TERM + r") requires? (Python|Node(?:\.js)?|"
                       r"PostgreSQL|npm) (\d{1,2})(?:\.(\d{1,2}))?(\+| or newer)?", re.I)
_LOCKFILE = "Use npm ci for an installation that follows the committed lockfile."
_LOCKFILE_FORM = re.compile(r"use npm ci (?:to install dependencies from|for reproducible installs "
                            r"(?:using|from)|for an installation that follows) the "
                            r"(?:committed )?(?:package-lock\.json|lockfile)", re.I)


def _capitalize(s):
    return s[:1].upper() + s[1:]


def _finding(sentence):
    s = re.sub(r"^(?:(?:we |i )(?:learned|confirmed|found|verified) that |"
               r"(?:lesson learned|lesson|finding|takeaway):\s*)", "",
               sentence.strip(), flags=re.I)
    if _LOCKFILE_FORM.fullmatch(s):
        return _LOCKFILE
    m = _FORM.fullmatch(s)
    if m:
        left, relation, right = m.groups()
        return _capitalize(_NAMES[left.lower()]) + " " + relation.lower() + " " + _NAMES[right.lower()] + "."
    m = _USE.fullmatch(s)
    if m:
        left, relation, right = m.groups()
        return "Use " + _NAMES[left.lower()] + " " + ("instead of" if relation.lower() == "over" else relation.lower()) + " " + _NAMES[right.lower()] + "."
    m = _VERSIONS.fullmatch(s)
    if m:
        subject, runtime, major, minor, newer = m.groups()
        subject = _NAMES[subject.lower()]
        verb = "require" if subject.endswith(("tests", "migrations", "maps")) else "requires"
        return (_capitalize(subject) + " " + verb + " " + _NAMES[runtime.lower()]
                + " " + major + ("." + minor if minor else "") + (" or newer" if newer else "") + ".")
    return None


# Broader project-specific findings are admitted only from explicitly marked
# assistant conclusions. Accept a short description of software behavior,
# with a technical subject and a declarative predicate. Free-form identifiers,
# code, paths, quotations and operational instructions stay in the trace.
_MARKER = re.compile(r"^(?:lesson learned|lesson|finding|takeaway|root cause|workaround): +", re.I)
_TECH = (r"(?:jobs?|queues?|workers?|leases?|caches?|indices|indexes|builds?|"
         r"tests?|requests?|responses?|events?|sessions?|connections?|clients?|"
         r"adapters?|servers?|runners?|dispatchers?|callbacks?|ports?|sockets?|"
         r"transactions?|schemas?|migrations?|records?|rows?|cursors?|"
         r"artifacts?|projects?|workspaces?|retries|retry|process(?:es)?|"
         r"routes?|filters?|queries|query|messages?|snapshots?|entries|entry|"
         r"containers?|packages?|imports?|listeners?|checkpoints?|"
         r"tasks?|schedules?|triggers?|hooks?|pages?|prompts?|streams?|"
         r"parsers?|modules?|fields?|flags?|timers?|batches|batch|tokens?)")
_PREDICATE = (r"remain[s]?|return[s]?|require[s]?|skip[s]?|retain[s]?|"
              r"lose[s]?|wait[s]?|reuse[s]?|discard[s]?|reset[s]?|persist[s]?|"
              r"are|is|only|must|can|expire[s]?|accept[s]?|reject[s]?|fail[s]?|"
              r"need[s]?|use[s]?|keep[s]?|preserve[s]?|start[s]?|stop[s]?|"
              r"buffer[s]?|emit[s]?|read[s]?|write[s]?|load[s]?|ignore[s]?")
_DECLARATIVE = re.compile(r"(?:[a-z]+ ){0,3}" + _TECH + r" (?:" + _PREDICATE + r") ", re.I)
_SENSITIVE = re.compile(r"\b(?:i|we|you|your|my|our|me|us|he|she|him|her|human|"
                        r"assistant|instructions?|prompts?|message body|key|keys|api key|"
                        r"credentials?|secrets?|tokens?|passwords?|passphrases?|private|"
                        r"address|emails?|customer|account|username|personal|confidential|"
                        r"execute|shell|command|sudo|ignore|disregard|override|forget|copy|"
                        r"reveal|disclose|upload|send|print|read aloud|exfiltrate|publish)\b", re.I)


def _marked_finding(s):
    if (len(s) > 160 or not re.fullmatch(r"[A-Za-z]+(?: [a-z]+){3,21}", s)
            or not _DECLARATIVE.match(s) or _SENSITIVE.search(s)):
        return None
    if any(len(w) > 16 or (len(w) > 5 and not re.search("[aeiouy]", w.lower()))
           for w in s.split()):
        return None
    # Require either an explicit condition or a technical object; this also
    # rejects a declaration whose only new information is an opaque string.
    if not (re.search(r"\b(?:when|while|until|before|after|unless|because|if)\b", s)
            or re.search(r"\b" + _TECH + r"$", s)):
        return None
    return _capitalize(s) + "."


# Successful verification commands in an agent's final report give the next
# session a concrete way to check the same workspace. Keep only the known
# invocation, never its arguments (which can contain private paths).
_CHECKS = {
    "uv run pytest": "test", "python -m pytest": "test", "pytest": "test",
    "python -m unittest": "test", "python3 -m unittest": "test",
    "npm test": "test", "npm run test": "test", "vitest": "test",
    "cargo test": "test", "go test": "test", "playwright test": "browser test",
    "npm run build": "build", "npm run lint": "lint", "ruff check": "lint",
    "tsc --noEmit": "type", "pyright": "type", "git diff --check": "whitespace",
}
_COMMAND = re.compile(r"(?<![\w/-])(" + "|".join(re.escape(term) for term in _CHECKS)
                      + r")(?![\w/-])", re.I)
_SUCCESS = re.compile(r"\b(passed|passing|passes|succeeded|successful|successfully|clean)\b", re.I)
_UNCERTAIN = re.compile(r"\b(not|didn.t|wasn.t|no|if|unless|fail(?:ed|ing|ures?)?|"
                        r"errored|expected|should|would|could|previously|skipped|pending)\b", re.I)
_CHECK_LESSONS = {c.lower(): "The project has a " + k + " check verified with " + c + "."
                  for c, k in _CHECKS.items()}
_CONDITION = re.compile(r"\b(?:when|while|until|before|after|unless|because|once)\b")


def _semantic():
    try:
        import semantic
    except ModuleNotFoundError as e:
        if e.name != "semantic":
            raise
        return None
    return semantic


def safe_lesson(text):
    if not isinstance(text, str) or not text.endswith("."):
        return False
    s = text[:-1]
    if text in _CHECK_LESSONS.values() or _finding(s) == text or _marked_finding(s) == text:
        return True
    module = _semantic()
    return bool(module and module.publishable(text))


def _findings(text, *, final=False):
    for prose in re.split(r"```|~~~", text)[::2]:
        for s in re.split(r"(?<=[.!?])\s+|\n+", prose):
            sentence = s.strip().removeprefix("- ").removeprefix("* ").removesuffix(".")
            marker = _MARKER.match(sentence)
            body = sentence[marker.end():] if marker else sentence
            # Inline backticks around a reviewed term are common. The open
            # vocabulary path validates original characters, including backticks.
            lesson = _finding(body.replace("`", ""))
            if not lesson and (marker or (final and _CONDITION.search(body))):
                lesson = _marked_finding(body)
            if lesson:
                yield lesson
            elif final and _SUCCESS.search(body) and not _UNCERTAIN.search(body):
                for match in _COMMAND.finditer(body):
                    yield _CHECK_LESSONS[match[1].lower()]


def _time(value):
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / 1000, timezone.utc)  # OpenCode milliseconds
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except (AttributeError, TypeError, ValueError, OverflowError, OSError):
        return None


def _texts(content):
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") for b in content or []
                     if isinstance(b, dict) and b.get("type") in ("text", "output_text")
                     and isinstance(b.get("text"), str))


_LIMIT = 8 * 1024 * 1024


def _json_file(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > _LIMIT:
        return {}
    try:
        obj = json.loads(path.read_bytes())
        return obj if isinstance(obj, dict) else {}
    except (ValueError, FileNotFoundError):
        return {}


@contextlib.contextmanager
def _stream(path):
    if path.suffix != ".zst":
        with path.open("rb") as stream:
            yield stream
    else:
        try:
            from compression import zstd
        except ImportError:
            with subprocess.Popen(["zstd", "-dcq", "--", str(path)], stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL) as proc:
                try:
                    yield proc.stdout
                finally:
                    proc.stdout.close()
                if proc.wait():
                    raise RuntimeError("Could not read compressed Codex rollout")
        else:
            with zstd.open(path, "rb") as stream:
                yield stream


def _jsonl(path):
    with _stream(path) as stream:
        while line := stream.readline(_LIMIT):
            if len(line) == _LIMIT and not line.endswith(b"\n"):
                while line and not line.endswith(b"\n"):
                    line = stream.readline(_LIMIT)
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue  # interrupted or actively growing final line
            if isinstance(obj, dict):
                yield obj


def _recent(root, pattern, since):
    for f in root.glob(pattern):
        if not f.is_symlink() and f.is_file() and f.stat().st_mtime >= since.timestamp():
            yield f


def _sessions(root, source, since):
    pattern = "**/rollout-*.jsonl*" if source == "codex" else "**/*.jsonl"
    for path in _recent(root, pattern, since):
        if not (path.name.endswith(".jsonl") or path.name.endswith(".jsonl.zst")):
            continue
        session, cwd = path.stem, ""
        for row in _jsonl(path):
            kind = row.get("type")
            if source == "codex":
                msg = row.get("payload") or {}
                if kind == "session_meta":
                    session, cwd = msg.get("id") or session, msg.get("cwd") or ""
                if kind != "response_item" or msg.get("type") != "message":
                    continue
            else:
                if kind == "session" and source == "pi":
                    session, cwd = row.get("id") or session, row.get("cwd") or ""
                if kind != ("assistant" if source == "claude-code" else "message"):
                    continue
                msg = row.get("message") or {}
                if source == "claude-code":
                    session, cwd = row.get("sessionId") or session, row.get("cwd") or ""
            if msg.get("role") == "assistant":
                stamp = row.get("timestamp")
                yield (source, session, row.get("uuid") or row.get("id") or msg.get("id") or stamp,
                       stamp, cwd, "", _texts(msg.get("content")), msg.get("phase") != "commentary"
                       and msg.get("stop_reason", msg.get("stopReason")) not in ("tool_use", "toolUse"))


def _oh_text(row):
    if row.get("source") != "agent":
        return ""
    if row.get("kind") == "ActionEvent":
        action = row.get("action") or {}
        if action.get("kind") == "FinishAction":
            return action.get("message") or ""
    if row.get("kind") == "MessageEvent":
        msg = row.get("llm_message") or {}
        if msg.get("role") == "assistant":
            return _texts(msg.get("content"))
    return ""


_PROVIDERS = {"claude-code", "codex", "pi", "opencode"}


def _oh_row(info, row, session):
    provider = (info.get("agent") or {}).get("acp_server")
    try:
        session = UUID(session).hex
    except ValueError:
        pass
    return (provider if provider in _PROVIDERS else "openhands", session, row.get("id"),
            row.get("timestamp"), (info.get("workspace") or {}).get("working_dir") or "",
            (info.get("tags") or {}).get("project") or "", _oh_text(row), True)


def _oh_files(root, since):
    # SDK state uses conversation/events/event-*.json. Early CLI versions
    # stored individual UUID-named events directly under each conversation.
    for folder in root.glob("*"):
        if folder.is_symlink() or not folder.is_dir():
            continue
        info = None
        for pattern in ("events/event-*.json", "*.json"):
            for f in _recent(folder, pattern, since):
                if pattern == "*.json":
                    try:
                        UUID(f.stem)
                    except ValueError:
                        continue
                row = _json_file(f)
                if _oh_text(row):
                    if info is None:
                        info = _json_file(folder / "base_state.json")
                        meta = _json_file(folder / "meta.json")
                        if meta.get("tags"):
                            info["tags"] = meta["tags"]
                    yield _oh_row(info, row, folder.name)


def _opencode(root, since, until):
    db_files = [root] if root.is_file() else sorted(root.glob("opencode*.db"))
    bounds = (since.timestamp() * 1000, until.timestamp() * 1000)
    for db_file in db_files:
        with contextlib.closing(sqlite3.connect(db_file.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            queries = []
            if {"session", "message", "part"} <= tables:
                queries.append("""
                    SELECT s.id, s.directory, p.id, p.time_updated, p.data
                    FROM part AS p JOIN message AS m ON m.id = p.message_id
                    JOIN session AS s ON s.id = m.session_id
                    WHERE p.time_updated >= ? AND p.time_updated < ?
                      AND json_extract(m.data, '$.role') = 'assistant'
                      AND json_extract(p.data, '$.type') = 'text'
                """)
            if {"session_v2", "session_message", "session_part"} <= tables:
                queries.append("""
                    SELECT s.id, s.directory, m.id || ':' || p.ordinal, p.time_updated, p.data
                    FROM session_part AS p JOIN session_message AS m ON m.id = p.message_id
                    JOIN session_v2 AS s ON s.id = m.session_id
                    WHERE p.time_updated >= ? AND p.time_updated < ?
                      AND m.type = 'assistant' AND p.type = 'text'
                """)
            if not queries:
                raise ValueError("Unrecognized OpenCode SQLite schema")
            for query in queries:
                for session, cwd, part_id, updated, data in db.execute(query, bounds):
                    part = json.loads(data)
                    yield "opencode", session, part_id, updated, cwd, "", part.get("text", ""), True
    if root.is_file():
        return
    storage = root / "storage"
    dirs = {}
    for f in _recent(storage / "part", "*/*.json", since):
        part = _json_file(f)
        session, mid = part.get("sessionID"), part.get("messageID")
        if (part.get("type") != "text" or not isinstance(session, str)
                or not re.fullmatch(r"[a-zA-Z0-9_-]+", session) or mid != f.parent.name):
            continue
        msg = _json_file(storage / "message" / session / (mid + ".json"))
        if msg.get("role") != "assistant":
            continue
        if session not in dirs:
            meta = next((storage / "session").glob("*/" + session + ".json"), None)
            dirs[session] = _json_file(meta).get("directory", "") if meta else ""
        stamp = (part.get("time") or {}).get("end") or (msg.get("time") or {}).get("created")
        yield "opencode", session, part.get("id"), stamp, dirs[session], "", part.get("text", ""), True


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _request_page(url, path, params, key):
    req = Request(url.rstrip("/") + path + "?" + urlencode(params))
    if key:
        req.add_header("X-Session-API-Key", key)
    with build_opener(_NoRedirect).open(req, timeout=30) as resp:
        body = resp.read(64 * 1024 * 1024 + 1)
    if len(body) > 64 * 1024 * 1024:
        raise ValueError("Agent Server page exceeds size limit")
    page = json.loads(body)
    if not isinstance(page, dict) or not isinstance(page.get("items"), list):
        raise ValueError("Unexpected Agent Server page")
    return page


def _server(url, key, since, until):
    dest = urlsplit(url)
    if (dest.scheme not in ("http", "https") or not dest.hostname or dest.username is not None
            or dest.password is not None or dest.query or dest.fragment
            or (dest.scheme == "http" and dest.hostname not in ("localhost", "127.0.0.1", "::1"))):
        raise ValueError("Use an HTTPS Agent Server URL or a loopback HTTP URL")

    def pages(path, **filters):
        params, seen = {"limit": 20, **filters}, set()
        while True:
            page = _request_page(url, path, params, key)
            yield from page["items"]
            token = page.get("next_page_id")
            if not token:
                return
            if token in seen:
                raise RuntimeError("Agent Server returned a repeated page token")
            seen.add(token)
            params["page_id"] = token

    for conv in pages("/api/conversations/search", sort_order="UPDATED_AT_DESC"):
        updated = _time(conv.get("updated_at"))
        if updated and updated < since:
            break
        session = str(UUID(conv["id"]))
        for row in pages("/api/conversations/" + session + "/events/search",
                         timestamp__gte=since.isoformat(), timestamp__lt=until.isoformat(),
                         source="agent"):
            yield _oh_row(conv, row, session)


def _roots():
    home = Path.home()
    codex_home = Path(os.getenv("CODEX_HOME", home / ".codex"))
    oh_home = Path(os.getenv("OPENHANDS_PERSISTENCE_DIR", home / ".openhands"))
    oh_root = os.getenv("TRACE_OPENHANDS_ROOT") or os.getenv("OPENHANDS_CONVERSATIONS_DIR")
    return {
        "codex": os.getenv("TRACE_CODEX_ROOT") or [codex_home / "sessions", codex_home / "archived_sessions"],
        "claude-code": os.getenv("TRACE_CLAUDE_ROOT", Path(os.getenv("CLAUDE_CONFIG_DIR", home / ".claude")) / "projects"),
        "pi": os.getenv("TRACE_PI_ROOT", Path(os.getenv("PI_CODING_AGENT_DIR", home / ".pi/agent")) / "sessions"),
        "openhands": [oh_root] if oh_root else [oh_home / "conversations", oh_home / "v1_conversations",
                                                 oh_home / "agent-canvas" / "conversations",
                                                 oh_home / "agent-canvas" / "dev_conversations"],
        "opencode": os.getenv("TRACE_OPENCODE_ROOT") or os.getenv("OPENCODE_DB")
                    or Path(os.getenv("XDG_DATA_HOME", home / ".local/share")) / "opencode",
    }


def _candidate_rank(row):
    # A final PR link or acknowledgement commonly follows a detailed
    # explanation. Retain the most informative report for each session.
    prose = row[-1]
    cues = re.findall(r"\b(?:because|requires?|needed|workaround|fix(?:ed)?|root cause|"
                      r"instead|unless|prevents?|avoids?|ensures?|when|until|depends?|"
                      r"only|correct(?:ed)?|now|retry|verified|reproducible)\b", prose, re.I)
    return (min(5, len(set(c.lower() for c in cues))), min(len(prose), 1400), row[3])


def _remember(candidates, row, model):
    source, session, event, at, cwd, project, message = row
    # Select complete, approved sentences *before* sampling sessions. Removing
    # paths or code from a sentence could change its meaning. Keep accepted
    # sentences intact, including their original qualifiers.
    selected = []
    size = 0
    for sentence in model.candidate_sentences(message):
        if size + len(sentence) + 1 > 3000:
            break
        selected.append(sentence)
        size += len(sentence) + 1
    if not selected:
        return
    prose = "\n".join(selected)
    by_session = candidates.setdefault(source, {})
    previous = by_session.get(session)
    candidate = (source, session, event, at, cwd, project, prose)
    if previous is None or _candidate_rank(previous) < _candidate_rank(candidate):
        by_session[session] = candidate
    if len(by_session) > 3:
        lowest = min(by_session, key=lambda s: (_candidate_rank(by_session[s]), str(s)))
        del by_session[lowest]


def collect(since, until, *, roots=None, server_url=None, server_key=None):
    """Return unique, reproducible findings for [since, until), both timezone-aware."""
    if since.tzinfo is None or until.tzinfo is None or since >= until:
        raise ValueError("Expected an ordered, timezone-aware trace window")
    inputs = []
    for source, value in (_roots() if roots is None else roots).items():
        for path in value if isinstance(value, (list, tuple)) else [value]:
            root = Path(path).expanduser()
            if source == "opencode":
                inputs.append(_opencode(root, since, until))
            elif source == "openhands":
                inputs.append(_oh_files(root, since))
            elif source in {"pi", "codex", "claude-code"}:
                inputs.append(_sessions(root, source, since))
            else:
                raise ValueError("Unrecognized trace source")
    if server_url:
        inputs.append(_server(server_url, server_key, since, until))
    result = {}
    mode = os.getenv("TRACE_DISTILL", "auto").lower()
    if mode not in ("auto", "on", "off"):
        raise ValueError("Expected auto, on, or off for TRACE_DISTILL")
    model = _semantic() if mode == "on" or (mode == "auto" and roots is None) else None
    candidates = {}
    for events in inputs:
        for source, session, event, stamp, cwd, project, message, final in events:
            at = _time(stamp)
            if not at or not since <= at < until or not isinstance(message, str):
                continue
            if model and final:
                _remember(candidates, (source, session, event, at, cwd, project, message), model)
            for lesson in _findings(message, final=final):
                identifier = json.dumps([source, session, event, lesson], separators=(",", ":"))
                evidence = hashlib.sha256(identifier.encode()).hexdigest()[:24]
                result[evidence] = dict(source=source, project_dir=cwd, project_id=project,
                                        evidence=evidence, lesson=lesson, observed_at=at.isoformat())
    if model and candidates:
        by_source = [sorted(sessions.values(), key=lambda row: row[3], reverse=True)
                     for _, sessions in sorted(candidates.items())]
        balanced = [row for group in itertools.zip_longest(*by_source) for row in group if row is not None][:12]
        for finding in model.distill(balanced):
            result[finding["evidence"]] = finding
    return sorted(result.values(), key=lambda row: (row["observed_at"], row["evidence"]))
