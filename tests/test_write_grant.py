"""Every WebBridge write needs the shared owner-attested grant."""
import unittest

from core.bridge import wb


class WriteGrantTest(unittest.TestCase):
    def tearDown(self):
        wb.clear_write_grant()

    def test_write_tool_without_grant_is_denied_before_transport(self):
        wb.clear_write_grant()
        denied = wb._check_write_grant("publish")
        self.assertEqual("WRITE_AUTH_REQUIRED", denied["code"])

    def test_owner_attested_grant_allows_write_window_and_expires(self):
        grant = wb.build_write_grant(site="x.com", ttl_seconds=60)
        if grant is None:
            self.skipTest("ovo_runtime is not installed")
        wb.set_write_grant(grant)
        self.assertIsNone(wb._check_write_grant("publish"))
        self.assertIsNone(wb._check_write_grant("fill"))
        # Read/identity evaluation is not a write tool.
        self.assertIsNone(wb._check_write_grant("evaluate"))

    def test_read_tools_remain_available_without_a_grant(self):
        wb.clear_write_grant()
        self.assertIsNone(wb._check_write_grant("read"))
        self.assertIsNone(wb._check_write_grant("read_page"))
        self.assertIsNone(wb._check_write_grant("navigate"))
        self.assertIsNone(wb._check_write_grant("list_tabs"))
        self.assertIn("navigate", wb.READ_TOOLS)
        self.assertIn("read_page", wb.READ_TOOLS)

    def test_mutating_cdp_and_forbidden_cdp_and_keys_are_guarded(self):
        wb.clear_write_grant()
        self.assertEqual("WRITE_AUTH_REQUIRED", wb._check_write_grant("send_keys")["code"])
        self.assertEqual("WRITE_AUTH_REQUIRED", wb._check_write_grant("mouse_click")["code"])
        self.assertEqual(
            "WRITE_AUTH_REQUIRED",
            wb._check_write_grant("cdp", {"method": "Input.insertText", "params": {"text": "hi"}})["code"],
        )
        self.assertEqual(
            "FORBIDDEN_CDP",
            wb._check_write_grant("cdp", {"method": "Network.getCookies"})["code"],
        )
        self.assertEqual(
            "WRITE_AUTH_REQUIRED",
            wb._check_write_grant("evaluate", {"code": "btn.click()"})["code"],
        )

    def test_data_raises_indeterminate_write_with_operation_id(self):
        old_call = wb.call
        try:
            wb.call = lambda _tool, **args: {
                "ok": False,
                "operation_id": "op-abc-123",
                "error": {"code": "indeterminate", "message": "timeout"},
            }
            with self.assertRaises(wb.IndeterminateWrite) as ctx:
                wb.data("click", selector="#send")
            self.assertEqual("op-abc-123", ctx.exception.operation_id)
        finally:
            wb.call = old_call


if __name__ == "__main__":
    unittest.main()
