"""Every WebBridge write needs the shared owner-attested grant & BrowserSession."""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from core.bridge import wb


class WriteGrantTest(unittest.TestCase):
    def tearDown(self):
        wb.clear_write_grant()
        wb.clear_revocations()

    def test_write_tool_without_grant_is_denied_before_transport(self):
        wb.clear_write_grant()
        denied = wb._check_write_grant("publish")
        self.assertEqual("WRITE_AUTH_REQUIRED", denied["code"])
        res = wb.call("publish", text="hello")
        self.assertFalse(res["ok"])
        self.assertEqual("WRITE_AUTH_REQUIRED", res["error"]["code"])

    def test_owner_attested_grant_allows_write_window_and_expires(self):
        grant = wb.build_write_grant(site="x.com", account_ref="@elliwoodtong", ttl_seconds=60)
        if grant is None:
            self.skipTest("ovo_runtime is not installed")
        wb.set_write_grant(grant)
        self.assertIsNone(wb._check_write_grant("publish"))
        self.assertIsNone(wb._check_write_grant("fill"))
        self.assertIsNone(wb._check_write_grant("evaluate", {"code": "document.visibilityState"}))

    def test_write_grant_binds_task_plan_and_target(self):
        plan = "sha256:" + "a" * 64
        grant = wb.build_write_grant(
            site="x.com", account_ref="@elliwoodtong", task_id="TASK-1",
            plan_sha256=plan,
            allowed_targets=("https://x.com/elliwoodtong/status/1",),
        )
        if grant is None:
            self.skipTest("ovo_runtime is not installed")
        wb.set_write_grant(grant)
        self.assertIsNone(wb._check_write_grant("fill", {
            "task_id": "TASK-1", "plan_sha256": plan,
            "url": "https://x.com/elliwoodtong/status/1"}))
        denied_task = wb._check_write_grant("fill", {
            "task_id": "TASK-2", "plan_sha256": plan})
        self.assertEqual("WRITE_AUTH_DENIED", denied_task["code"])
        denied_plan = wb._check_write_grant("fill", {
            "task_id": "TASK-1", "plan_sha256": "sha256:" + "b" * 64})
        self.assertEqual("WRITE_AUTH_DENIED", denied_plan["code"])
        denied_target = wb._check_write_grant("fill", {
            "task_id": "TASK-1", "plan_sha256": plan,
            "url": "https://x.com/elliwoodtong/status/2"})
        self.assertEqual("WRITE_AUTH_DENIED", denied_target["code"])

    def test_unpinned_evaluate_including_fetch_xhr_request_submit_is_denied(self):
        wb.clear_write_grant()
        for sneaky_js in (
            "fetch('/api/tweet', {method: 'POST', body: 'hi'})",
            "document.querySelector('form').requestSubmit()",
            "(() => { const x = new XMLHttpRequest(); x.open('POST', '/send'); x.send(); })()",
            "btn.click()",
        ):
            with self.subTest(js=sneaky_js):
                denied = wb.call("evaluate", tabId=1, code=sneaky_js)
                self.assertFalse(denied["ok"])
                self.assertEqual("WRITE_AUTH_REQUIRED", denied["error"]["code"])

    def test_read_tools_remain_available_without_a_grant(self):
        wb.clear_write_grant()
        self.assertIsNone(wb._check_write_grant("read"))
        self.assertIsNone(wb._check_write_grant("read_page"))
        self.assertIsNone(wb._check_write_grant("navigate"))
        self.assertIsNone(wb._check_write_grant("list_tabs"))
        self.assertIsNone(wb._check_write_grant("evaluate", {"code": "document.visibilityState"}))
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

    def test_focus_emulation_is_environment_control_and_tolerates_older_shared_runtimes(self):
        wb.clear_write_grant()
        focus = {"method": "Emulation.setFocusEmulationEnabled", "params": {"enabled": True}}
        # Current ovo-lab: environment control needs no write grant.
        self.assertIsNone(wb._check_write_grant("cdp", focus))
        # An installed ovo-lab that predates the environment-control tier only
        # exposes is_read_only_cdp_call; the gate must fall back, not crash.
        import types

        legacy = types.SimpleNamespace(
            is_forbidden_cdp_call=lambda m: False,
            is_read_only_cdp_call=lambda m, p: m == "Emulation.setFocusEmulationEnabled",
        )
        with mock.patch("importlib.import_module", return_value=legacy):
            self.assertIsNone(wb._check_write_grant("cdp", focus))
            self.assertEqual(
                "WRITE_AUTH_REQUIRED",
                wb._check_write_grant("cdp", {"method": "Input.insertText", "params": {"text": "hi"}})["code"],
            )

    def test_write_window_session_is_fail_closed_on_lease_conflict_and_missing_account(self):
        shared = wb._runtime_browser()
        if shared is None:
            self.skipTest("ovo_runtime is not installed")
        from ovo_runtime.lease import SiteLeaseError, SiteLeaseManager

        with tempfile.TemporaryDirectory() as tmp:
            # Empty account_ref must be rejected fail-closed
            with self.assertRaises(shared.ScopeViolationError):
                with wb.write_window_session(site="x.com", account_ref="", data_dir=tmp):
                    pass

            # Lease held by another job must reject fail-closed (never lease=None)
            lease_mgr = SiteLeaseManager(str(Path(tmp) / "state" / "site-leases"), ttl_seconds=60)
            held = lease_mgr.acquire("x.com", owner="other-job", task_id="t-other")
            try:
                with self.assertRaises(SiteLeaseError):
                    with wb.write_window_session(
                        site="x.com",
                        account_ref="@elliwoodtong",
                        task_id="t-growovo",
                        data_dir=tmp,
                        lease_wait_seconds=0.0,
                    ):
                        pass
            finally:
                held.release()

    def test_wb_call_routes_through_browser_session_and_respects_revocation(self):
        shared = wb._runtime_browser()
        if shared is None:
            self.skipTest("ovo_runtime is not installed")

        dispatched = []
        with tempfile.TemporaryDirectory() as tmp:
            with wb.write_window_session(
                site="x.com",
                account_ref="@elliwoodtong",
                task_id="t-1",
                data_dir=tmp,
            ) as session:
                self.assertTrue(session.require_signature)
                self.assertTrue(session.require_account_binding)
                self.assertIsNotNone(session.site_lease)
                with mock.patch.object(
                    session.transport,
                    "execute",
                    side_effect=lambda action, params: (dispatched.append(action) or {"ok": True, "operation_id": "op-1"}),
                ):
                    ok_res = wb.call("fill", selector="textarea", text="hi")
                    self.assertTrue(ok_res["ok"])
                    self.assertEqual(["fill"], dispatched)
                    self.assertEqual("op-1", wb.last_operation_id())

                    # Revoke active grant -> subsequent write must be denied
                    wb.revoke_grant(session._grant_id())
                    denied = wb.call("click", selector="#send")
                    self.assertFalse(denied["ok"])
                    self.assertEqual("WRITE_AUTH_DENIED", denied["error"]["code"])
                    self.assertEqual(["fill"], dispatched)

    def test_contextvar_isolates_concurrent_write_sessions(self):
        shared = wb._runtime_browser()
        if shared is None:
            self.skipTest("ovo_runtime is not installed")

        seen = {}
        barrier = threading.Barrier(2)

        def _worker(site, account, tmp):
            with wb.write_window_session(site=site, account_ref=account, task_id=site, data_dir=tmp) as sess:
                barrier.wait(timeout=5)
                seen[site] = (wb.active_session().site, wb.active_session().account_ref, sess.account_ref)

        with tempfile.TemporaryDirectory() as tmp:
            t1 = threading.Thread(target=_worker, args=("x.com", "@acct_x", tmp))
            t2 = threading.Thread(target=_worker, args=("github.com", "@acct_gh", tmp))
            t1.start()
            t2.start()
            t1.join(timeout=10)
            t2.join(timeout=10)
        self.assertEqual(("x.com", "@acct_x", "@acct_x"), seen["x.com"])
        self.assertEqual(("github.com", "@acct_gh", "@acct_gh"), seen["github.com"])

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

    def test_x_engine_pinned_scripts_require_grant_for_writes_and_block_unpinned_js(self):
        shared = wb._runtime_browser()
        if shared is None:
            self.skipTest("ovo_runtime is not installed")
        from core.bridge import x_engine

        # Without a write grant: pinned read snapshot is allowed; write helpers are denied.
        wb.clear_write_grant()
        self.assertIsNone(wb._check_write_grant("evaluate", {"code": x_engine.PAGE_SNAPSHOT}))
        for write_js in (
            x_engine.OPEN_COMPOSER,
            x_engine.CLICK_REPLY_BTN,
            x_engine.CLEAR_BOX,
            x_engine.CLICK_SEND,
        ):
            denied = wb.call("evaluate", tabId=1, code=write_js)
            self.assertFalse(denied["ok"])
            self.assertEqual("WRITE_AUTH_REQUIRED", denied["error"]["code"])

        # Inside an owner-attested write session: pinned read & write helpers pass;
        # arbitrary/unpinned JS still fails closed with WRITE_AUTH_DENIED.
        dispatched = []
        with tempfile.TemporaryDirectory() as tmp:
            with wb.write_window_session(
                site="x.com",
                account_ref="@elliwoodtong",
                task_id="t-x-pinned",
                data_dir=tmp,
            ) as session:
                with mock.patch.object(
                    session.transport,
                    "execute",
                    side_effect=lambda action, params: (
                        dispatched.append(action) or {"ok": True, "data": {"value": {"ok": True}}}
                    ),
                ):
                    for pinned_js in (
                        x_engine.PAGE_SNAPSHOT,
                        x_engine.OPEN_COMPOSER,
                        x_engine.CLICK_REPLY_BTN,
                        x_engine.CLICK_SEND,
                    ):
                        ok = wb.call("evaluate", tabId=1, code=pinned_js)
                        self.assertTrue(ok["ok"], f"Expected pinned script to pass: {ok}")
                    for unpinned_js in (
                        "fetch('/api/tweet', {method: 'POST'})",
                        "btn.click()",
                        "(() => { const s = 'dynamic'; return s; })()",
                    ):
                        denied = wb.call("evaluate", tabId=1, code=unpinned_js)
                        self.assertFalse(denied["ok"])
                        self.assertEqual("WRITE_AUTH_DENIED", denied["error"]["code"])


if __name__ == "__main__":
    unittest.main()
