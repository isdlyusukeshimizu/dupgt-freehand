"""Test the check command without network, credentials or installed CLIs."""

import io
import json
import subprocess
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import preflight as pf


class Preflight(unittest.TestCase):
    def test_combine_roles_and_respect_notactions(self):
        contrib = {"actions": ["*"], "notActions": ["microsoft.authorization/*/write"]}
        self.assertEqual(pf._access({"value": [contrib]}), [pf.ACTIONS[-1]])
        rbac = {"actions": ["Microsoft.Authorization/roleAssignments/*"]}
        self.assertEqual(pf._access({"value": [rbac, contrib]}), [])
        self.assertIsNone(pf._access({"value": [rbac], "nextLink": "another"}))
        self.assertIsNone(pf._access({"value": [dict(rbac, condition="x")]}))

    def test_quota_exact_sku(self):
        row = {"name": {"value": pf.SKU.lower()}, "currentValue": 4, "limit": 14}
        self.assertEqual(pf._quota([row]), 10)
        self.assertIsNone(pf._quota([dict(row, name={"value": pf.SKU + "-test"})]))
        self.assertIsNone(pf._quota([dict(row, limit=None)]))
        self.assertIsNone(pf._quota([row, row]))

    def setUp(self):
        self.data = {
            "az version": "2.85.0",
            "azd version": "azd version 1.37.3",
            "azd ai agent": "Version: 1.4.0",
            "azd ai project": "azure.ai.projects 1.1.4",
            "docker version": "linux",
            "docker buildx inspect": "Platforms: linux/arm64, linux/amd64",
            "az account show": {
                "user": {"name": "masked@example.test"},
                "id": "11111111-1111-1111-1111-111111111111",
                "state": "Enabled",
                "environmentName": "AzureCloud",
            },
            "az account get-access-token": "masked",
            "azd auth status": None,
            "azd auth login --check-status": {
                "status": "Logged-in",
                "principalName": "masked@example.test",
            },
            "az rest --method GET": {"value": [{"actions": ["*"]}]},
            "az cognitiveservices usage list": [
                {"name": {"value": pf.SKU}, "currentValue": 3, "limit": 13}
            ],
        }

    def fake(self, args, **kw):
        cmd = " ".join(args)
        for name, val in self.data.items():
            if cmd.startswith(name):
                return subprocess.CompletedProcess(
                    args,
                    int(val is None),
                    val if isinstance(val, str) else json.dumps(val),
                    "masked",
                )
        raise AssertionError(cmd)

    def run_checks(self):
        out = io.StringIO()
        with (
            patch("preflight.subprocess.run", side_effect=self.fake),
            redirect_stdout(out),
        ):
            pf.check()
        self.assertNotIn("masked", out.getvalue())
        return out.getvalue()

    def test_ok(self):
        self.assertIn("空き 10", self.run_checks())

    def test_azd_auth_versions(self):
        self.data["azd auth login --check-status"] = {"status": "success"}
        self.assertIn("同じユーザー", self.run_checks())
        self.data["azd auth status"] = {
            "status": "authenticated",
            "type": "user",
            "email": "masked@example.test",
        }
        self.assertNotIn("[未確認]", self.run_checks())
        self.data["azd auth status"]["email"] = "someone@example.test"
        with self.assertRaisesRegex(RuntimeError, "ユーザーが異なります"):
            self.run_checks()

    def test_uncertainty_reported(self):
        self.data["az rest --method GET"] = None
        self.data["az cognitiveservices usage list"] = []
        self.assertEqual(self.run_checks().count("[未確認]"), 2)

    def test_denied(self):
        self.data["az rest --method GET"] = {"value": [{"actions": ["*/read"]}]}
        with self.assertRaisesRegex(RuntimeError, "roleAssignments/write"):
            self.run_checks()

    def test_logout(self):
        self.data["azd auth login --check-status"] = {"status": "Logged-out"}
        with self.assertRaisesRegex(RuntimeError, "azd auth login"):
            self.run_checks()

    def test_old_extension(self):
        self.data["azd ai project"] = "1.1.3"
        with self.assertRaisesRegex(RuntimeError, "1.1.4"):
            self.run_checks()

    def test_unsupported_builder(self):
        self.data["docker buildx inspect"] = "Platforms: linux/arm64"
        with self.assertRaisesRegex(RuntimeError, "linux/amd64"):
            self.run_checks()
