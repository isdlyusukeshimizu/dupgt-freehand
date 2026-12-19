"""Offline tests for the Foundry two-turn check."""

import io
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import verify_chat as agent

ENDPOINT = "https://example.services.ai.azure.com/api/projects/demo-proj"
FIRST = (
    "1位『第七軌道の夜明け』（予測評価 4.99）\n2位『深宇宙の郵便船』（予測評価 3.98）"
)
NEXT = "1位『深宇宙の郵便船』（予測評価 3.98）\n2位『日曜だけの喫茶店』（予測評価 1.98）\n除外した作品：『第七軌道の夜明け』"


def answer(text):
    return {
        "id": "resp_1",
        "agent_session_id": "session-abc",
        "status": "completed",
        "output": [
            {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": text}],
            }
        ],
    }


class AgentTest(unittest.TestCase):
    def setUp(self):
        self.opener = Mock()
        self.log = io.StringIO()
        self.az = Mock(
            return_value=subprocess.CompletedProcess(["az"], 0, "private-token\n")
        )
        self.sleep = Mock()
        for cm in [
            patch.object(
                agent.urllib.request, "build_opener", return_value=self.opener
            ),
            patch.object(agent.subprocess, "run", self.az),
            patch.object(agent.time, "sleep", self.sleep),
            redirect_stdout(self.log),
            redirect_stderr(self.log),
        ]:
            cm.__enter__()
            self.addCleanup(cm.__exit__, None, None, None)
        self.addCleanup(self.assertNotIn, "private-token", self.log)

    def replies(self, *steps):
        self.opener.open.reset_mock()
        self.opener.open.side_effect = [
            HTTPError(
                "https://example",
                step,
                "oops",
                {},
                io.BytesIO(b'{"error":{"code":"Denied","message":"private-token"}}'),
            )
            if isinstance(step, int)
            else step
            if isinstance(step, Exception)
            else io.BytesIO(json.dumps(step).encode())
            for step in steps
        ]

    def requests(self):
        return [call.args[0] for call in self.opener.open.call_args_list]

    def test_two_turn_check_only_invokes_endpoint(self):
        self.replies(answer(FIRST), answer(NEXT))
        agent.check(ENDPOINT)
        self.assertEqual(len(self.requests()), 2)
        for r in self.requests():
            self.assertEqual(r.full_url, ENDPOINT + agent.RESPONSES + "?api-version=v1")
            self.assertEqual(r.method, "POST")
        second = json.loads(self.requests()[1].data)
        self.assertEqual(second["previous_response_id"], "resp_1")
        self.assertEqual(second["agent_session_id"], "session-abc")
        self.assertNotIn("reader-01", second["input"])
        self.assertIn("PASS", self.log.getvalue())

    def test_wrong_scores_order_or_exclusion_fail(self):
        for first, second in [
            (FIRST.replace("4.99", "4.98"), NEXT),
            (FIRST, NEXT.replace("3.98", "3.99")),
            (FIRST, NEXT.replace("日曜だけの喫茶店", "第七軌道の夜明け")),
            (FIRST, "\n".join(NEXT.splitlines()[1::-1])),
            (FIRST, NEXT + "\n3位『第七軌道の夜明け』（予測評価 4.99）"),
        ]:
            self.replies(answer(first), answer(second))
            with self.assertRaises(RuntimeError):
                agent.check(ENDPOINT)


if __name__ == "__main__":
    unittest.main()
