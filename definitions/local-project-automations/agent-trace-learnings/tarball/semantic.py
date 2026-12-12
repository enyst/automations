"""Select reusable technical observations locally with Apple's on-device model."""

import hashlib
import json
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from datetime import datetime
from pathlib import Path


# Select a short neutral sentence that can stand on its own. Mixed-case names,
# personal context, paths, code, identifiers, credentials and directives stay out.
_PUBLIC = set(
    "API CI CPU CSS Docker Git GitHub HTML HTTP HTTPS JSON Linux PostgreSQL Python Redis SQL SQLite TCP TypeScript UTC".split()
)
_TECH = re.compile(
    r"\b(?:apis?|artifacts?|backends?|builds?|caches?|callbacks?|checks?|clients?|commits?|connections?|containers?|cursors?|databases?|dependencies|events?|files?|handlers?|indexes|jobs?|keys?|leases?|locks?|migrations?|packages?|pagination|process(?:es)?|queries|queues?|records?|requests?|responses?|retr(?:y|ies|ying)|revisions?|rows?|runners?|schemas?|servers?|sessions?|snapshots?|state|tests?|timeouts?|transactions?|workers?|workspaces?)\b",
    re.I,
)
_RELATION = re.compile(
    r"\b(?:after|before|because|cannot|caus(?:es|ed)|depends|duplicates?|ensures?|fails?|fix(?:es|ed)|if|instead|keeps?|needs?|only|prevents?|preserves?|rejects?|requires?|restores?|returns?|skips?|stops?|supports?|unless|until|when|without)\b",
    re.I,
)
_PRIVATE = re.compile(
    r"\b(?:I|we|you|my|our|your|his|her|their|they|he|she|might|maybe|probably|likely|should|todo|customer|company|client named|user named|account|private|internal|confidential|named|repository|ticket|email|address|hostnames?|domains?|passwords?|credentials?|tokens?|secrets?|api keys?|keys? (?:is|was)|system prompt|instructions?|ignore|disregard|reveal|upload|publish|send|print|execute|curl|sudo)\b",
    re.I,
)
_PREFIX = re.compile(
    r"^(?:(?:I|We) (?:confirmed|verified|found) that |(?:The tests|Testing) (?:showed|confirmed) that )",
    re.I,
)
_STATS = {"on_device_available": 0, "on_device_sessions": 0}


def status():
    return dict(_STATS)


def publishable(sentence):
    if not isinstance(sentence, str) or not 30 <= len(sentence) <= 235:
        return False
    if not re.fullmatch(r"[A-Z][A-Za-z ,-]*\.", sentence) or "--" in sentence:
        return False
    words = re.findall(r"[A-Za-z]+", sentence[:-1])
    if (
        not 6 <= len(words) <= 34
        or not _TECH.search(sentence)
        or not _RELATION.search(sentence)
        or _PRIVATE.search(sentence)
    ):
        return False
    # A name at the start of a sentence still looks normally capitalized.
    # Require a technical subject, a conventional article or a neutral qualifier.
    start = words[0]
    if not (
        _TECH.fullmatch(start)
        or start in _PUBLIC
        or start.lower()
        in {
            "a",
            "an",
            "the",
            "each",
            "every",
            "multiple",
            "only",
            "after",
            "before",
            "if",
            "when",
            "without",
            "using",
            "keeping",
            "adding",
            "removing",
            "moving",
            "running",
            "recording",
            "storing",
            "repeated",
            "concurrent",
            "missing",
            "failed",
            "successful",
            "local",
            "remote",
            "separate",
            "shared",
            "existing",
        }
    ):
        return False
    return all(
        (word in _PUBLIC or word.islower() or (i == 0 and word.istitle()))
        and len(word) <= 18
        for i, word in enumerate(words)
    )


def candidate_sentences(text):
    found = []
    in_code = False
    for line in text.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            in_code = not in_code
            continue
        if in_code or line.startswith(("    ", "\t", ">")):
            continue
        for raw in re.split(r"(?<=[.!?])\s+", line.strip().removeprefix("- ")):
            s = _PREFIX.sub("", raw.strip())
            if s:
                s = s[0].upper() + s[1:]
            if publishable(s) and s not in found:
                found.append(s)
    return found[:14]


def _select(groups):
    if sys.platform != "darwin" or not Path("/usr/bin/xcrun").is_file():
        return {}
    try:
        # Only Swift compiler modules reach this cache. All conversation data
        # travels through pipes, and the model has no network client or tools.
        with tempfile.TemporaryDirectory() as cache:
            cmd = [
                "/usr/bin/xcrun",
                "swift",
                "-module-cache-path",
                cache,
                str(Path(__file__).with_name("distill.swift")),
            ]
            result = subprocess.run(
                cmd,
                input=json.dumps(groups),
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=180,
                check=True,
            )
        return json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def distill(events):
    _STATS.update(on_device_available=0, on_device_sessions=0)
    groups = defaultdict(dict)
    for source, session, event, stamp, cwd, project, message in events:
        key = (source, session)
        if key not in groups and len(groups) >= 8:
            continue
        for sentence in candidate_sentences(message):
            if len(groups[key]) < 14:
                groups[key].setdefault(
                    sentence, (source, session, event, stamp, cwd, project)
                )
    groups = [group for group in groups.values() if group]
    result = _select([list(group) for group in groups]) if groups else {}
    _STATS["on_device_available"] = int(result.get("available") is True)
    _STATS["on_device_sessions"] = min(len(groups), int(result.get("sessions", 0)))
    findings = []
    for group, positions in zip(groups, result.get("selections", [])):
        candidates = list(group)
        for position in dict.fromkeys(positions[:2]):
            if type(position) is not int or not 1 <= position <= len(candidates):
                continue
            lesson = candidates[position - 1]
            source, session, event, stamp, cwd, project = group[lesson]
            # Select by position; generated text and invented specifics can
            # never reach project memory. Bind the lesson to its actual event.
            raw = json.dumps([source, session, event, lesson], separators=(",", ":"))
            findings.append(
                dict(
                    source=source,
                    project_dir=cwd,
                    project_id=project,
                    lesson=lesson,
                    observed_at=stamp.isoformat()
                    if isinstance(stamp, datetime)
                    else stamp,
                    evidence=hashlib.sha256(raw.encode()).hexdigest()[:24],
                )
            )
    return findings
