"""No Azure authentication, Docker or network. Check orchestration and failure paths."""

import io
import json
import os
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import rebuild

SUB = "11111111-0000-0000-0000-000000000000"
TENANT = "22222222-0000-0000-0000-000000000000"


class ProjectDefinition(unittest.TestCase):
    def test_foundry_provider_for_clean_checkout(self):
        # Check the shipped manifest itself, independently of the mocked CLI.
        # A service host alone does not change azd's default Bicep provider.
        manifest = (rebuild.ROOT / "azure.yaml").read_text(encoding="utf-8")
        self.assertEqual(manifest.splitlines().count("infra:"), 1)
        self.assertRegex(manifest, r"(?m)^infra:\n +provider: microsoft\.foundry$")
        self.assertIn("    azure.ai.projects:", manifest)
        self.assertIn("    host: azure.ai.project\n", manifest)


class Flow(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.sub = SUB
        self.calls = []
        self.confirm = "deploy"
        self.missing = ""
        access_patch = patch("access.ensure_access")
        self.access = access_patch.start()
        self.addCleanup(access_patch.stop)
        for p in [
            patch.object(rebuild, "ROOT", self.directory),
            patch.object(rebuild, "STATE", self.directory / ".run" / "target.json"),
            patch.object(rebuild, "cmd", side_effect=self.command),
            patch.object(rebuild, "tools"),
            patch("builtins.input", side_effect=lambda *a: self.confirm),
            patch.dict(
                os.environ,
                {
                    "FOUNDRY_PROJECT_ENDPOINT": "old",
                    "AZD_FOUNDRY_ACR_PULL_ASSIGNED": "true",
                },
            ),
            redirect_stdout(io.StringIO()),
        ]:
            p.__enter__()
            self.addCleanup(p.__exit__, None, None, None)

    def command(self, *args, **kwargs):
        self.calls.append(args)
        if args[:3] == ("az", "account", "show"):
            return json.dumps(
                {
                    "environmentName": "AzureCloud",
                    "state": "Enabled",
                    "name": "Lab",
                    "id": self.sub,
                    "tenantId": TENANT,
                }
            )
        if args[:3] == ("azd", "env", "new"):
            env = self.directory / ".azure" / args[3]
            env.mkdir(parents=True)
            (env / ".env").touch()
        if args[:3] == ("azd", "env", "get-value"):
            return {
                "AZURE_SUBSCRIPTION_ID": self.sub,
                "AZURE_TENANT_ID": TENANT,
                "AZURE_LOCATION": "eastus2",
                "FOUNDRY_PROJECT_ENDPOINT": "https://sample.services.ai.azure.com/api/projects/demo",
            }[args[3]]
        if args[:3] in [
            ("docker", "buildx", "inspect"),
            ("docker", "image", "inspect"),
        ]:
            return "linux/amd64"
        if " ".join(args) == self.missing:
            raise RuntimeError("simulated failure")
        return ""

    def execute(self, step):
        with patch("sys.argv", ["rebuild.py", step]):
            rebuild.main()

    def test_check_without_provisioning(self):
        with patch("preflight.check") as check:
            self.execute("check")
            check.assert_called_once_with()
        self.assertFalse(self.calls)
        self.assertFalse(rebuild.STATE.exists())
        self.access.assert_not_called()

    def test_access_happens_after_provision_before_deploy(self):
        self.access.side_effect = RuntimeError("cancel")
        with self.assertRaisesRegex(RuntimeError, "cancel"):
            self.execute("up")
        self.assertEqual(self.calls[-1], ("azd", "provision"))
        self.assertTrue((rebuild.STATE.parent / "provisioned").exists())
        name = json.loads(rebuild.STATE.read_text())["name"]
        self.access.assert_called_once_with(name, SUB)
        self.access.side_effect = None
        self.execute("deploy")
        self.assertEqual(self.access.call_count, 2)
        self.assertEqual(self.calls.count(("azd", "provision")), 1)
        self.assertEqual(self.calls.count(("azd", "deploy", "dupgt-freehand")), 1)

    def test_preview(self):
        self.execute("preview")
        self.access.assert_not_called()
        self.assertEqual(self.calls[-1], ("azd", "provision", "--preview"))
        self.assertNotIn(("azd", "provision"), self.calls)
        self.assertFalse((self.directory / "infra").exists())
        self.assertFalse(
            any(a[:4] == ("azd", "ai", "agent", "init") for a in self.calls)
        )
        self.assertNotIn("FOUNDRY_PROJECT_ENDPOINT", os.environ)
        self.assertNotIn("AZD_FOUNDRY_ACR_PULL_ASSIGNED", os.environ)

    def test_preview_then_up_preserves_existing_bicep(self):
        infra = self.directory / "infra"
        infra.mkdir()
        main = infra / "main.bicep"
        main.write_text("// edited by the user\n")
        self.execute("preview")
        self.confirm = ""
        self.execute("up")
        self.assertEqual(self.calls.count(("azd", "provision", "--preview")), 2)
        self.assertNotIn(("azd", "provision"), self.calls)
        self.assertEqual(sum(a[:3] == ("azd", "env", "new") for a in self.calls), 1)
        self.assertFalse(
            any(a[:4] == ("azd", "ai", "agent", "init") for a in self.calls)
        )
        self.assertEqual(main.read_text(), "// edited by the user\n")

    def test_preview_failure_blocks_provision_and_deploy(self):
        self.missing = "azd provision --preview"
        with self.assertRaisesRegex(RuntimeError, "simulated failure"):
            self.execute("up")
        self.assertEqual(self.calls[-1], ("azd", "provision", "--preview"))
        self.assertNotIn(("azd", "provision"), self.calls)
        self.assertNotIn(("azd", "deploy", "dupgt-freehand"), self.calls)

    def test_cancel_and_resume(self):
        self.confirm = ""
        self.execute("up")
        self.access.assert_not_called()
        self.assertNotIn(("azd", "provision"), self.calls)
        self.confirm = "deploy"
        self.execute("up")
        self.execute("deploy")
        self.assertEqual(self.calls.count(("azd", "provision")), 1)
        self.assertEqual(self.calls.count(("azd", "deploy", "dupgt-freehand")), 2)
        self.assertEqual(sum(a[:3] == ("azd", "env", "new") for a in self.calls), 1)
        self.assertLess(
            self.calls.index(("azd", "provision")),
            self.calls.index(("azd", "deploy", "dupgt-freehand")),
        )

    def test_sub_change(self):
        self.execute("preview")
        self.sub = TENANT
        with self.assertRaises(RuntimeError):
            self.execute("up")
        self.assertNotIn(("azd", "provision"), self.calls)

    def test_no_deploy_on_error(self):
        self.missing = "azd provision"
        with self.assertRaises(RuntimeError):
            self.execute("up")
        with self.assertRaises(RuntimeError):
            self.execute("deploy")
        self.assertNotIn(("azd", "deploy", "dupgt-freehand"), self.calls)

    def test_conflict(self):
        existing = self.directory / ".azure" / "old"
        existing.mkdir(parents=True)
        (existing / ".env").touch()
        with self.assertRaises(RuntimeError):
            self.execute("up")
        self.assertNotIn(("azd", "provision"), self.calls)

    def test_verify(self):
        self.execute("preview")
        with patch("verify_chat.check") as call:
            self.execute("verify")
            call.assert_called_once_with(
                "https://sample.services.ai.azure.com/api/projects/demo"
            )
