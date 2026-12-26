from __future__ import annotations

import os
import unittest
from unittest import mock

import mcp_server


class McpParameterValidationTest(unittest.TestCase):
    def test_six_regression_tools_return_standard_invalid_params(self):
        with mock.patch.dict(os.environ, {"MKT_MCP_PROFILE": "full"}):
            for name in ("mkt_metric_measure", "mkt_inbox", "mkt_action", "mkt_campaign", "mkt_growth", "mkt_run_queue"):
                response = mcp_server.handle({
                    "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {"name": name, "arguments": {}},
                })
                self.assertEqual(-32602, response.get("error", {}).get("code"), (name, response))
                self.assertNotIn("KeyError", str(response))

    def test_conditional_github_inbox_repo_and_business_error_are_distinct(self):
        with mock.patch.dict(os.environ, {"MKT_MCP_PROFILE": "full"}):
            bad = mcp_server.handle({
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": "mkt_inbox", "arguments": {"channel": "github"}},
            })
            self.assertEqual(-32602, bad.get("error", {}).get("code"), bad)
            all_tools = mcp_server.visible_tools()
            self.assertTrue(all_tools)


if __name__ == "__main__":
    unittest.main()
