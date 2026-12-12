"""MCP task profile reduces host choice without changing tool behavior."""
import os
import unittest
from unittest import mock

import mcp_server


class McpProfileTest(unittest.TestCase):
    def test_default_profile_is_task_and_lists_only_task_tools(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MKT_MCP_PROFILE", None)
            listed = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        names = {tool["name"] for tool in listed["result"]["tools"]}
        self.assertEqual(10, len(names))
        self.assertIn("mkt_growth", names)
        self.assertIn("mkt_action", names)
        self.assertNotIn("mkt_voice_lint", names)

    def test_default_task_profile_refuses_hidden_tools(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MKT_MCP_PROFILE", None)
            refused = mcp_server.handle({
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": "mkt_voice_lint", "arguments": {}}})
        self.assertEqual(-32601, refused["error"]["code"])

    def test_full_profile_opt_in_exposes_all_tools_dynamically(self):
        with mock.patch.dict(os.environ, {"MKT_MCP_PROFILE": "full"}):
            listed = mcp_server.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
        names = {tool["name"] for tool in listed["result"]["tools"]}
        self.assertGreater(len(names), 10)
        self.assertIn("mkt_voice_lint", names)


if __name__ == "__main__":
    unittest.main()
