"""Exercise RBAC decisions offline with invented IDs."""

import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

import access as a

SUB = "11111111-0000-0000-0000-000000000000"
USER = "22222222-0000-0000-0000-000000000000"
MI = "33333333-0000-0000-0000-000000000000"
ENV = "dupgt-deadbeef"
BASE = f"/subscriptions/{SUB}/resourceGroups/rg-{ENV}/providers"
ACCOUNT = BASE + "/Microsoft.CognitiveServices/accounts/sample"
PROJECT = ACCOUNT + "/projects/" + ENV
ACR = BASE + "/Microsoft.ContainerRegistry/registries/reg"
SERVER = "reg.azurecr.io"


def assignment(role, condition=None):
    return {
        "properties": {"roleDefinitionId": "/roles/" + role, "condition": condition}
    }


class Access(unittest.TestCase):
    def setUp(self):
        self.mode = "LegacyRegistryPermissions"
        self.acr = ACR
        self.login = "demo@example.com"
        self.responses = []
        self.sent = []
        self.choice = "grant"
        for cm in (
            patch.object(a, "_read", side_effect=self.read),
            patch.object(a, "_cli", side_effect=self.create),
            patch.object(a.time, "sleep"),
            patch("builtins.input", side_effect=lambda *_: self.choice),
            redirect_stdout(io.StringIO()),
        ):
            cm.__enter__()
            self.addCleanup(cm.__exit__, None, None, None)

    def read(self, *args, **kwargs):
        if args[:2] == ("az", "rest"):
            self.assertIn("assignedTo", args[-1])
            self.assertIn("atScope", args[-1])
            self.assertTrue(args[-1].startswith("https://management.azure.com" + BASE))
            return {"value": self.responses.pop(0)}
        if args[:2] == ("azd", "env"):
            if args[-1] == "FOUNDRY_PROJECT_ENDPOINT":
                return "https://sample.services.ai.azure.com/api/projects/" + ENV
            return SERVER
        if args[:2] == ("az", "cognitiveservices"):
            return {
                "id": PROJECT,
                "identity": {"principalId": MI, "type": "SystemAssigned"},
            }
        if args[:2] == ("az", "acr"):
            return {
                "id": self.acr,
                "roleAssignmentMode": self.mode,
                "loginServer": SERVER,
            }
        if args[:2] == ("az", "account"):
            return {"user": {"name": "demo@example.com", "type": "user"}}
        if args[:2] == ("az", "ad"):
            return {"id": USER}
        if args[:2] == ("azd", "auth"):
            return {"status": "authenticated", "type": "user", "email": self.login}
        raise AssertionError(args)

    def create(self, *args):
        self.sent.append(args)
        return SimpleNamespace(returncode=0, stderr="")

    def prepare(self):
        self.responses = [
            [assignment(a.FOUNDRY)],
            [assignment(a.FOUNDRY)],
            [assignment(a.READ)],
            [assignment(a.OWNER)],
            [assignment(a.OWNER)],
        ]
        self.mode = "AbacRepositoryPermissions"

    def test_existing(self):
        self.responses = [
            [assignment(role)] for role in (a.FOUNDRY, a.FOUNDRY, a.PULL, a.CONTRIBUTOR)
        ]
        a.ensure_access(ENV, SUB)
        self.assertFalse(self.sent)
        self.assertFalse(self.responses)

    def test_missing_abac_push(self):
        self.prepare()
        self.responses.extend([[], [], [assignment(a.WRITE)]])
        a.ensure_access(ENV, SUB)
        self.assertEqual(len(self.sent), 1)
        cmd = self.sent[0]
        self.assertEqual(cmd[cmd.index("--assignee-object-id") + 1], USER)
        self.assertEqual(cmd[cmd.index("--role") + 1], a.WRITE)
        self.assertEqual(cmd[cmd.index("--scope") + 1], ACR)
        self.assertFalse(self.responses)

    def test_conditional_and_custom(self):
        for row in [assignment(a.WRITE, "predicate"), assignment("custom")]:
            self.prepare()
            self.responses[3] = [row]
            a.ensure_access(ENV, SUB)
        self.assertFalse(self.sent)

    def test_concurrent_assignment(self):
        self.prepare()
        self.responses.append([assignment(a.WRITE)])
        a.ensure_access(ENV, SUB)
        self.assertFalse(self.sent)
        self.assertFalse(self.responses)

    def test_conflict_rechecked(self):
        self.prepare()
        self.responses.extend([[], [assignment(a.WRITE)]])
        with patch.object(
            a,
            "_cli",
            return_value=SimpleNamespace(returncode=1, stderr="RoleAssignmentExists"),
        ) as cli:
            a.ensure_access(ENV, SUB)
            self.assertEqual(cli.call_count, 1)
            self.assertFalse(self.responses)

    def test_decline(self):
        self.prepare()
        self.choice = ""
        a.ensure_access(ENV, SUB)
        self.assertFalse(self.sent)
        self.assertFalse(self.responses)

    def test_wrong_account_or_registry(self):
        self.login = "other@example.com"
        a.ensure_access(ENV, SUB)
        self.login = "demo@example.com"
        self.acr = ACR + "other"
        a.ensure_access(ENV, SUB)
        self.assertFalse(self.sent)

    def test_inconclusive_lookup_skips_grant_silently(self):
        with (
            patch.object(a, "_read", side_effect=a.Unknown),
            patch("builtins.input") as prompt,
            redirect_stdout(io.StringIO()) as out,
            redirect_stderr(io.StringIO()) as err,
        ):
            a.ensure_access(ENV, SUB)
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(err.getvalue(), "")
        prompt.assert_not_called()
        self.assertFalse(self.sent)

    def test_denied_grant_still_fails(self):
        self.prepare()
        self.responses.append([])
        denied = SimpleNamespace(returncode=1, stderr="AuthorizationFailed")
        with (
            patch.object(a, "_cli", return_value=denied),
            self.assertRaisesRegex(RuntimeError, "ロールを付与できません"),
        ):
            a.ensure_access(ENV, SUB)

    def test_uncertain_write_stops_before_deploy(self):
        self.prepare()
        with (
            patch.object(a, "_apply", side_effect=a.Unknown),
            self.assertRaisesRegex(RuntimeError, "付与処理中"),
        ):
            a.ensure_access(ENV, SUB)
