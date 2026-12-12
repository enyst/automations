import importlib.util
from datetime import datetime, timezone
from pathlib import Path
import unittest
from unittest.mock import patch

SRC = (
    Path(__file__).resolve().parents[1]
    / "definitions/local-project-automations/agent-trace-learnings/tarball/semantic.py"
)
spec = importlib.util.spec_from_file_location("trace_semantic", SRC)
semantic = importlib.util.module_from_spec(spec)
spec.loader.exec_module(semantic)


FACT = (
    "The retry handler only records the cursor after the database transaction commits."
)
STAMP = datetime(2026, 12, 1, tzinfo=timezone.utc)


def event(message, session="alpha", event_id="m1"):
    return ("pi", session, event_id, STAMP, "/private/test-workdir", "", message)


class DistillationTests(unittest.TestCase):
    def test_selects_grounded_sentence_from_normal_unlabelled_assistant_prose(self):
        report = (
            f"We confirmed that {FACT[0].lower() + FACT[1:]} I updated the fixture."
        )
        outcome = {"available": True, "sessions": 1, "selections": [[1, 1]]}
        with patch.object(semantic, "_select", return_value=outcome) as select:
            first = semantic.distill([event(report), event(report, event_id="m2")])
            second = semantic.distill([event(report)])
        self.assertEqual(select.call_args.args[0], [[FACT]])
        self.assertEqual(first, second)
        self.assertEqual(first[0]["lesson"], FACT)
        self.assertRegex(first[0]["evidence"], r"^[a-f0-9]{24}$")
        self.assertEqual(semantic.status()["on_device_sessions"], 1)

    def test_sensitive_content_and_ungrounded_model_selection_cannot_reach_memory(self):
        text = f"""```
{FACT}
```
The cache only refreshes after AcmeCorp announces the release.
The server blocks a client when the password is secret123.
The cache under /private/test-workdir requires a restart.
Alice updates the cache after reviewing the records.
{FACT}"""
        with patch.object(
            semantic,
            "_select",
            return_value={"available": True, "sessions": 1, "selections": [[99, -1]]},
        ) as select:
            self.assertEqual(semantic.distill([event(text)]), [])
        self.assertEqual(select.call_args.args[0], [[FACT]])

    def test_unavailable_model_keeps_deterministic_path_and_limits_input_groups(self):
        with patch.object(semantic, "_select", return_value={}) as select:
            self.assertEqual(
                semantic.distill([event(FACT, str(i)) for i in range(20)]), []
            )
        self.assertEqual(len(select.call_args.args[0]), 8)
        self.assertEqual(
            semantic.status(), {"on_device_available": 0, "on_device_sessions": 0}
        )
