"""Offline regression for Freehand 0.1.3's Responses replay and MCP configuration."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from freehand.runtime.providers import Responses
from hosted import runner


class AdapterTest(unittest.TestCase):
    def test_each_request_registers_the_same_mcp_server(self):
        with TemporaryDirectory() as folder:
            base = Path(folder)
            env = runner._prepare(base, "https://offline.invalid", "offline")
            cfg = json.loads((Path(env["FREEHAND_HOME"]) / "config.json").read_text())
            mcp = cfg["mcp_servers"]["dupgt"]
            self.assertTrue(Path(mcp["command"]).is_file())
            self.assertEqual(mcp["args"], ["--bundle", str(runner.APP / "examples" / "demo")])
            self.assertNotIn(runner.TOKEN_ENV, env)
            self.assertTrue((base / "work" / "AGENTS.md").is_file())

    def test_worker_preserves_reasoning_and_call_ids(self):
        items = [
            {"type": "message", "id": None, "content": []},
            {"type": "reasoning", "id": "rs_1", "encrypted_content": "fixture"},
            {"type": "function_call", "id": "fc_1", "call_id": "call_1"},
            {"type": "function_call_output", "call_id": "call_1", "output": "ok"},
        ]
        fake = SimpleNamespace(cfg={"model": "offline", "prompt_cache_key": False},
                               items=items, prompt="offline", tools=[])
        with patch.object(Responses, "UNSENT_ID", Responses.UNSENT_ID), \
                patch("freehand.cli.run_print", return_value=0), \
                patch.object(runner.ctypes, "CDLL") as libc, \
                patch.object(runner, "_stop_descendants"):
            libc.return_value.prctl.return_value = 0
            self.assertEqual(runner._worker(), 0)
            sent = Responses().body(fake, False)["input"]
            self.assertNotIn("id", sent[0])
            self.assertEqual(sent[1:], items[1:])
