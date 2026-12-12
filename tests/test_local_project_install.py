import contextlib
import io
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import local_project_automations as local


class Service:
    def __init__(self):
        self.row = None
        self.archive = None
        self.changes = []

    def request(self, method, path, body=None, raw=False):
        if method == "GET":
            return self.archive if raw else self.row
        if path.endswith("/validate"):
            return {"valid": True}
        self.changes.append(method)
        if "/uploads?" in path:
            self.archive = body
            return {"status": "COMPLETED", "tarball_path": "test-location"}
        if method == "POST":
            self.row = {"id": "test", "preset_metadata": {"template": body["template"]}}
        self.row.update(body)
        return self.row


class LocalInstaller(unittest.TestCase):
    def test_promote_a_verified_bundle_without_duplicate_upload_or_registration(self):
        service = Service()
        slug = "agent-trace-learnings"
        with contextlib.redirect_stdout(io.StringIO()):
            local.install(service, slug, "smoke", b"fixture", None)
            self.assertEqual(service.row["state"], "INACTIVE")
            for _ in range(2):
                local.install(service, slug, "run", b"fixture", local.owned([service.row], slug))
        self.assertEqual(service.changes, ["POST", "POST", "PATCH"])
        self.assertEqual(service.row["state"], "ACTIVE")
        self.assertEqual(service.row["entrypoint"], "python3 main.py run")

    def test_install_preserves_unrelated_definition_and_rejects_remote_origins(self):
        slug = "respond-in-slack"
        with self.assertRaises(local.DeploymentError):
            local.owned([{"name": local.SCHEDULES[slug]["name"]}], slug)
        self.assertEqual(local.definition(slug, "run", "bundle")["state"], "INACTIVE")
        with self.assertRaises(local.DeploymentError):
            local.LocalService("https://example.com")
