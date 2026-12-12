import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def workflow(name):
    path = ROOT / "definitions/local-project-automations" / name / "tarball/workflow.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ProjectWorkflows(unittest.TestCase):
    def test_macos_uses_maintainer_keychain_item_before_inherited_credentials(self):
        io = workflow("project-issues-upkeep").io
        with patch.object(io.sys, "platform", "darwin"), patch.dict(os.environ, {"GH_TOKEN": "wrong-fixture"}), \
                patch.object(io.subprocess, "run") as call, patch.object(io, "output") as output:
            call.return_value = subprocess.CompletedProcess([], 0, stdout="fixture-maintainer\n", stderr="")
            output.return_value = "enyst"
            self.assertEqual(io.github_env()["GH_TOKEN"], "fixture-maintainer")
            self.assertEqual(call.call_args.args[0],
                             ["/usr/bin/security", "find-generic-password", "-s", "openhands", "-a", "ENYST_GH_TOKEN", "-w"])
            output.return_value = "another-user"
            with self.assertRaisesRegex(RuntimeError, "enyst"):
                io.github_env()
            call.return_value = subprocess.CompletedProcess([], 44, stdout="", stderr="")
            with self.assertRaisesRegex(RuntimeError, "Keychain"):
                io.github_env()

    def test_macos_slack_reads_only_configured_bot_keychain_credential(self):
        slack = workflow("respond-in-slack")
        with patch.object(slack.io.sys, "platform", "darwin"), patch.dict(os.environ, {
            "SLACK_BOT_TOKEN": "unused-env-token", "SLACK_TEAM_ID": "T1", "SLACK_BOT_USER_ID": "U1",
            "SLACK_CHANNEL_ID": "",
        }), patch.object(slack.io.subprocess, "run") as call, patch.object(slack, "api") as api:
            self.assertEqual(slack.run(True)["status"], "unconfigured")
            call.assert_not_called()
            api.assert_not_called()
            call.return_value = subprocess.CompletedProcess([], 0, stdout="fixture-bot-key\n", stderr="")
            api.return_value = {"user_id": "different", "team_id": "T1"}
            with patch.dict(os.environ, {"SLACK_CHANNEL_ID": "C1"}), self.assertRaisesRegex(RuntimeError, "team"):
                slack.run(True)
            self.assertEqual(call.call_args.args[0],
                             ["/usr/bin/security", "find-generic-password", "-s", "openhands", "-a", "SLACK_BOT_TOKEN", "-w"])
            api.assert_called_once_with("fixture-bot-key", "auth.test", {})

    def test_reports_distinguish_blocked_dependencies_from_ready_open_beads(self):
        slack = workflow("respond-in-slack")
        project = slack.io.Project("enyst/openhands-agent-server", Path("."), Path("."))
        rows = [
            {"id": "p-wait", "title": "Wait", "status": "open"},
            {"id": "p-manual", "title": "Manual", "status": "blocked"},
            {"id": "p-ready", "title": "Ready", "status": "open"},
        ]
        def bd(_, *args):
            return [dict(rows[0], blocked_by=["p-ready"])] if args == ("blocked",) else rows

        with patch.object(slack.io, "projects", return_value=[project]), patch.object(slack.io, "bd", bd):
            self.assertIn("1 open, 0 in progress, 2 blocked", slack.reply("status"))
            self.assertEqual(slack.reply("blocked"), f"{project.slug}: p-manual, p-wait")
            weekly = workflow("draft-weekly-updates")
            start, end = weekly.week(date(2026, 12, 14))
            draft = weekly.section(project.slug, start, end, [], weekly.io.reported_beads(project))
            self.assertIn("p-manual", draft)
            self.assertIn("p-wait", draft)
            self.assertNotIn("p-ready", draft)

    def test_upkeep_tracks_issues_and_leaves_beads_status_with_owner(self):
        upkeep = workflow("project-issues-upkeep")
        base = "https://github.com/enyst/openhands-agent-server/issues/"
        remote = [
            {"number": 1, "title": "Already linked", "state": "open"},
            {"number": 2, "title": "A new issue", "state": "open"},
            {"number": 3, "title": "Resolved remotely", "state": "closed"},
            {"number": 4, "title": "Reopened", "state": "open"},
            {"number": 5, "title": "A PR", "state": "open", "pull_request": {}},
        ]
        beads = [
            {"id": "p-1", "external_ref": base + "1", "status": "closed"},
            {"id": "p-3", "external_ref": base + "3", "labels": ["github-upkeep"]},
            {"id": "p-4", "external_ref": base + "4", "labels": ["github-upkeep", "source-closed"]},
        ]
        edits = upkeep.plan("enyst/openhands-agent-server", remote, beads)
        self.assertEqual([x[0] for x in edits], ["create", "update", "update"])
        self.assertIn(base + "2", edits[0])
        self.assertEqual(edits[1:], [
            ["update", "p-3", "--add-label", "source-closed"],
            ["update", "p-4", "--remove-label", "source-closed"],
        ])

    @unittest.skipUnless(shutil.which("bd"), "requires the local Beads CLI")
    def test_upkeep_applies_once_to_each_project_database(self):
        upkeep = workflow("project-issues-upkeep")
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "PROJECT_AUTOMATIONS_REPOS_ROOT": tmp, "PROJECT_AUTOMATIONS_STATE_DIR": str(Path(tmp) / "state")
        }), patch.object(upkeep.io, "github_env", return_value={}), patch.object(upkeep.io, "github_issues") as gh:
            for slug, directory in upkeep.io.CHECKOUTS.items():
                path = Path(tmp) / directory
                path.mkdir()
                subprocess.run(["git", "init", "--quiet"], cwd=path, check=True)
                subprocess.run(["git", "remote", "add", "origin", f"https://github.com/{slug}.git"],
                               cwd=path, check=True)
                subprocess.run(["bd", "--no-daemon", "init", "--prefix", "local", "--skip-hooks",
                                "--skip-merge-driver", "--quiet"], cwd=path, check=True, capture_output=True)
            issue = {"number": 7, "title": "Check startup", "state": "open"}
            gh.return_value = [issue]
            self.assertTrue(all(v["new"] == 1 for v in upkeep.run(True)["projects"].values()))
            self.assertTrue(all(v["new"] == 1 for v in upkeep.run(False)["projects"].values()))
            issue["state"] = "closed"
            self.assertTrue(all(v["label_changes"] == 1 for v in upkeep.run(False)["projects"].values()))
            self.assertTrue(all(v == {"new": 0, "label_changes": 0}
                                for v in upkeep.run(False)["projects"].values()))
            for project in upkeep.io.projects():
                bead, = upkeep.io.beads(project)
                self.assertEqual(bead["status"], "open")
                self.assertIn("source-closed", bead["labels"])

    def test_draft_includes_only_events_in_completed_week_and_keeps_edits(self):
        weekly = workflow("draft-weekly-updates")
        start, end = weekly.week(date(2026, 12, 14))
        activity = [
            {"number": 2, "title": "Fix startup", "created_at": "2026-12-01T10:00:00Z",
             "closed_at": "2026-12-13T23:59:59Z", "pull_request": {"merged_at": "2026-12-13T23:59:59Z"}},
            {"number": 3, "title": "New week", "created_at": "2026-12-14T00:00:00Z"},
        ]
        part = weekly.section("enyst/openhands-agent-server", start, end, activity,
                              [{"id": "p-1", "title": "Waiting for review", "status": "blocked"}])
        self.assertIn("pull/2", part)
        self.assertIn("p-1", part)
        self.assertNotIn("New week", part)
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "week.md"
            self.assertTrue(weekly.save_draft(target, part))
            target.write_text("Human edits")
            self.assertFalse(weekly.save_draft(target, "new draft"))
            self.assertEqual(target.read_text(), "Human edits")

    def test_slack_gates_and_retries(self):
        slack = workflow("respond-in-slack")
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "PROJECT_AUTOMATIONS_STATE_DIR": tmp, "SLACK_CHANNEL_ID": "C123", "SLACK_TEAM_ID": "T123",
            "SLACK_BOT_USER_ID": "U123", "SLACK_BOT_TOKEN": "fixture",
        }), patch.object(slack.io.sys, "platform", "linux"), patch.object(slack, "api") as api:
            sample = {"type": "message", "user": "U456", "text": "<@U123> help", "ts": "123.001"}
            messages = [
                dict(sample, text="Hello!"), dict(sample, bot_id="B1"),
                dict(sample, user="U123"), dict(sample, thread_ts="120.001"), sample,
            ]
            posts = []
            post_error = None

            def provider(token, method, params, **kwargs):
                if method == "auth.test":
                    return {"team_id": "T123", "user_id": "U123"}
                if method == "conversations.history":
                    self.assertEqual(params["channel"], "C123")
                    return {"messages": messages}
                self.assertEqual(method, "chat.postMessage")
                posts.append(params)
                if post_error:
                    raise post_error
                return {"ok": True}

            api.side_effect = provider
            with patch.dict(os.environ, {"SLACK_TEAM_ID": "T999"}), self.assertRaisesRegex(RuntimeError, "team"):
                slack.run(False)
            self.assertEqual(slack.run(True)["mentions"], 1)
            self.assertEqual(list(Path(tmp).iterdir()), [])
            self.assertEqual(slack.run(False)["status"], "armed")
            self.assertEqual(posts, [])
            post_error = slack.Rejected("rate_limited")
            with self.assertRaises(slack.Rejected):
                slack.run(False)
            post_error = None
            self.assertEqual(slack.run(False)["sent"], 1)
            self.assertEqual(slack.run(False)["duplicate"], 1)
            self.assertEqual(len(posts), 2)
            self.assertEqual(posts[-1]["thread_ts"], "123.001")
            sample["ts"] = "124.001"
            post_error = TimeoutError()
            with self.assertRaises(TimeoutError):
                slack.run(False)
            self.assertEqual(slack.run(False)["uncertain"], 1)
            self.assertEqual(len(posts), 3)


if __name__ == "__main__":
    unittest.main()
