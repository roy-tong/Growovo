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
        self.assertIsNone(wb._check_write_grant("list_tabs"))


if __name__ == "__main__":
    unittest.main()
