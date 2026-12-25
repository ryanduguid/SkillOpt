"""Tests for plugins/copilot/skillopt/mcp_server.py JSON-RPC error handling."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sys
import unittest
from unittest import mock

MODULE_PATH = os.path.abspath(
    os.path.join(
        os.path.dirname(__file__),
        "..",
        "plugins",
        "copilot",
        "skillopt",
        "mcp_server.py",
    )
)
SPEC = importlib.util.spec_from_file_location("copilot_skillopt_mcp_server_test", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
mcp_server = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mcp_server)


class TestCopilotSkillOptMcpServer(unittest.TestCase):
    def test_main_emits_parse_error_for_malformed_json(self):
        output = io.StringIO()
        stdin = io.StringIO("{bad json\n\n{\"jsonrpc\":\"2.0\",\"id\":7,\"method\":\"ping\"}\n")
        with mock.patch.object(sys, "stdin", stdin), contextlib.redirect_stdout(output):
            self.assertEqual(mcp_server.main(), 0)

        lines = [json.loads(line) for line in output.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["error"]["code"], -32700)
        self.assertEqual(lines[0]["error"]["message"], "parse error")
        self.assertIsNone(lines[0]["id"])
        self.assertEqual(lines[1], {"jsonrpc": "2.0", "id": 7, "result": {}})

    def test_handle_rejects_non_dict_json_values_without_raising(self):
        for payload in ([], [1, 2], "hello", 123, True, None):
            with self.subTest(payload=payload):
                resp = mcp_server.handle(payload)
                self.assertEqual(resp["jsonrpc"], "2.0")
                self.assertIsNone(resp["id"])
                self.assertEqual(resp["error"]["code"], -32600)
                self.assertIn("JSON object", resp["error"]["message"])

    def test_main_handles_non_dict_json_line(self):
        output = io.StringIO()
        with mock.patch.object(sys, "stdin", io.StringIO("[]\n")), \
                contextlib.redirect_stdout(output):
            self.assertEqual(mcp_server.main(), 0)

        resp = json.loads(output.getvalue())
        self.assertEqual(resp["error"]["code"], -32600)
        self.assertIsNone(resp["id"])

    def test_tools_call_rejects_non_object_params_arguments_and_unhashable_name(self):
        for bad_params in (["bad"], 0, False, "bad"):
            with self.subTest(bad_params=bad_params):
                resp_params = mcp_server.handle(
                    {"id": 1, "method": "tools/call", "params": bad_params}
                )
                self.assertEqual(resp_params["error"]["code"], -32602)
                self.assertIn("params must be an object", resp_params["error"]["message"])

        resp_null_params = mcp_server.handle({"id": 1, "method": "tools/call", "params": None})
        self.assertEqual(resp_null_params["error"]["code"], -32602)
        self.assertIn("unknown tool", resp_null_params["error"]["message"])

        resp_name = mcp_server.handle({"id": 2, "method": "tools/call", "params": {"name": ["bad"]}})
        self.assertEqual(resp_name["error"]["code"], -32602)
        self.assertIn("unknown tool", resp_name["error"]["message"])

        for bad_args in (["bad"], 0, False, "bad"):
            with self.subTest(bad_args=bad_args):
                resp_args = mcp_server.handle(
                    {
                        "id": 3,
                        "method": "tools/call",
                        "params": {"name": "skillopt_list_configs", "arguments": bad_args},
                    }
                )
                self.assertEqual(resp_args["error"]["code"], -32602)
                self.assertIn("arguments must be an object", resp_args["error"]["message"])

        resp_null_args = mcp_server.handle(
            {
                "id": 4,
                "method": "tools/call",
                "params": {"name": "skillopt_list_configs", "arguments": None},
            }
        )
        self.assertIn("content", resp_null_args["result"])

    def test_standard_methods_and_list_configs_still_succeed(self):
        init = mcp_server.handle({"id": 1, "method": "initialize"})
        self.assertEqual(init["result"]["serverInfo"]["name"], "skillopt")

        self.assertIsNone(mcp_server.handle({"method": "notifications/initialized"}))

        listed = mcp_server.handle({"id": 2, "method": "tools/list"})
        tool_names = {t["name"] for t in listed["result"]["tools"]}
        self.assertEqual(tool_names, {"skillopt_list_configs", "skillopt_train", "skillopt_eval"})

        called = mcp_server.handle(
            {"id": 3, "method": "tools/call", "params": {"name": "skillopt_list_configs"}}
        )
        self.assertIn("content", called["result"])

        unknown = mcp_server.handle({"id": 4, "method": "nope"})
        self.assertEqual(unknown["error"]["code"], -32601)


if __name__ == "__main__":
    unittest.main()
