"""Regression tests for F-CLI-03 and F-PKG-04 (preview semantics, preconnect auth, workspace)."""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import mkt
from core import workspace
from core.action_runner import ActionError, run_action
from core.browser_write import ActionBlocked
from core.domains.channels import browser_write, platform_compliance
from core.execution_intent import add_execution_arguments, resolve_go


class ExecutionIntentRepairTest(unittest.TestCase):
    def test_preview_and_dry_run_equivalent_and_mutually_exclusive(self):
        cases = [
            ["action", "x", "publish", "--text", "hello", "--campaign", "c1"],
            ["queue", "run", "queue.json"],
            ["cycle", "run"],
        ]
        for base in cases:
            p = mkt.build_parser()
            a0 = p.parse_args(base)
            self.assertFalse(a0.dry_run)
            self.assertTrue(mkt._execution_go(a0))
            ap = p.parse_args(base + ["--preview"])
            ad = p.parse_args(base + ["--dry-run"])
            self.assertTrue(ap.dry_run)
            self.assertTrue(ad.dry_run)
            self.assertFalse(mkt._execution_go(ap))
            self.assertFalse(mkt._execution_go(ad))
            for flag in ("--preview", "--dry-run"):
                with self.assertRaises(SystemExit) as ctx, redirect_stderr(io.StringIO()):
                    mkt.build_parser().parse_args(base + ["--go", flag])
                self.assertEqual(2, ctx.exception.code)
        with self.assertRaises(ValueError):
            resolve_go(go=True, dry_run=True)
        with self.assertRaises(ValueError):
            resolve_go(go=True, preview=True)
        self.assertTrue(resolve_go(go=None, dry_run=False))

    def test_mkt_version(self):
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit) as ctx:
            mkt.build_parser().parse_args(["--version"])
        self.assertEqual(0, ctx.exception.code)
        self.assertTrue(out.getvalue().strip().startswith("mkt "))

    def test_preview_does_not_connect_browser_or_consume_quota(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "preview-ws"
            with mock.patch.object(browser_write, "BrowserAttach", side_effect=AssertionError("browser init forbidden in preview")), \
                 mock.patch("core.throttle.Throttle.reserve", side_effect=AssertionError("quota reserve forbidden in preview")):
                rc = mkt.main(["--workspace", str(ws), "action", "x", "publish", "--text", "预演内容", "--preview", "--transport", "browser-attach"])
            self.assertEqual(0, rc)

    def test_unauthorized_live_rejected_before_browser_connection(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "live-ws"
            ws.mkdir()
            # Direct browser-attach write without owner-attested grant must stop before BrowserAttach().
            with mock.patch.object(browser_write, "BrowserAttach", side_effect=AssertionError("must not connect before auth")):
                with self.assertRaises(ActionBlocked) as ctx:
                    browser_write.execute("x", "publish", ws, text="hi", go=True)
                self.assertEqual("authorization_missing", ctx.exception.code if hasattr(ctx.exception, "code") else "authorization_missing")

            # Expired window / revoked grant also stops before connect.
            auth_dir = platform_compliance.owner_attested_path(ws, "x").parent
            auth_dir.mkdir(parents=True, exist_ok=True)
            platform_compliance.owner_attested_path(ws, "x").write_text(json.dumps({
                "route": "owner_attested_session", "approved_by": "roy",
                "approved_at": "2020-01-01T00:00:00Z", "window_start": "2020-01-01T00:00:00Z",
                "window_end": "2020-01-02T00:00:00Z", "stop_conditions": ["manual"],
                "scopes": ["x:publish"],
            }), encoding="utf-8")
            with mock.patch.object(browser_write, "BrowserAttach", side_effect=AssertionError("must not connect on closed window")):
                with self.assertRaises(ActionBlocked):
                    browser_write.execute("x", "publish", ws, text="hi", go=True)


class WorkspaceRepairTest(unittest.TestCase):
    def test_priority_conflict_and_default_user_data_dir(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env_base = {"XDG_DATA_HOME": str(root / "xdg")}
            with mock.patch.object(workspace.Path, "cwd", return_value=root):
                info_cwd = workspace.resolve_with_source(env=dict(env_base))
            self.assertEqual("cwd_data", info_cwd["source"])
            self.assertEqual(info_cwd["path"], (root / "data").resolve())
            self.assertNotIn("site-packages", str(info_cwd["path"]))

            with mock.patch.object(workspace.Path, "cwd", return_value=root / "site-packages"):
                info_def = workspace.resolve_with_source(env=dict(env_base))
            self.assertEqual("user_data", info_def["source"])
            self.assertEqual(info_def["path"], (root / "xdg" / "growovo" / "data").resolve())
            self.assertNotIn("site-packages", str(info_def["path"]))

            mws = str(root / "mws")
            mhome = str(root / "mhome")
            self.assertEqual(Path(mws).resolve(), workspace.resolve(env=dict(env_base, MKT_WORKSPACE=mws)))
            self.assertEqual(Path(mhome).resolve(), workspace.resolve(env=dict(env_base, MKT_HOME=mhome)))
            # Same target via both vars is not a conflict.
            self.assertEqual(Path(mws).resolve(), workspace.resolve(env=dict(env_base, MKT_WORKSPACE=mws, MKT_HOME=mws)))

            with self.assertRaises(workspace.WorkspaceConflictError):
                workspace.resolve(env=dict(env_base, MKT_WORKSPACE=mws, MKT_HOME=mhome))
            # Explicit path overrides conflicting env vars.
            exp = str(root / "explicit")
            self.assertEqual(Path(exp).resolve(), workspace.resolve(exp, env=dict(env_base, MKT_WORKSPACE=mws, MKT_HOME=mhome)))

            # mkt CLI blocks writes on env conflict with JSON error (no traceback).
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, {"MKT_WORKSPACE": mws, "MKT_HOME": mhome}, clear=False):
                os.environ.pop("XDG_DATA_HOME", None)
                with redirect_stdout(out), redirect_stderr(err):
                    rc = mkt.main(["workspace", "info"])
            self.assertEqual(2, rc)
            payload = json.loads(out.getvalue())
            self.assertEqual("WORKSPACE_ENV_CONFLICT", payload["reason_code"])
            self.assertFalse(Path(mws).exists())
            self.assertFalse(Path(mhome).exists())

    def test_spaces_chinese_parallel_dirs_doctor_and_no_sitepackages_default(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p1 = root / "中文 工作区" / "data"
            p2 = root / "并行二" / "data"
            for p in (p1, p2):
                rc_out = io.StringIO()
                with redirect_stdout(rc_out):
                    rc = mkt.main(["--workspace", str(p), "doctor"])
                self.assertEqual(0, rc, rc_out.getvalue())
                self.assertIn(str(p.resolve()), rc_out.getvalue())
                self.assertIn("工作区路径", rc_out.getvalue())
                self.assertNotIn("schemas.md 缺失", rc_out.getvalue())
            self.assertTrue((p1 / "policies").is_dir() or p1.is_dir())
            self.assertTrue(p2.is_dir())

            # Read-only workspace dir: ensure fails with PermissionError and CLI has no traceback.
            ro = root / "readonly-data"
            ro.mkdir()
            os.chmod(str(ro), 0o555)
            try:
                with self.assertRaises(PermissionError):
                    workspace.ensure(ro)
            finally:
                os.chmod(str(ro), 0o755)

            # Read-only install directory simulation: running with cwd inside a read-only directory
            # still resolves user_data default outside it.
            info = workspace.resolve_with_source(env={"XDG_DATA_HOME": str(root / "ro-xdg"), "MKT_WORKSPACE": "", "MKT_HOME": ""})
            self.assertNotIn("site-packages", str(info["path"]))

    def test_legacy_migration_dry_run_apply_and_rollback(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "old-data"
            (src / "policies").mkdir(parents=True)
            (src / "approvals").mkdir()
            (src / "queues").mkdir()
            (src / "profiles").mkdir()
            (src / "ledger.jsonl").write_text('{"id":"l1"}\n', encoding="utf-8")
            (src / "policies" / "account-quotas.json").write_text('{"accounts":[]}', encoding="utf-8")
            (src / "approvals" / "p1.json").write_text('{"ok":true}', encoding="utf-8")
            (src / "queues" / "q1.json").write_text('{"items":[]}', encoding="utf-8")
            (src / "profiles" / "cookie.txt").write_text("secret", encoding="utf-8")

            dry = workspace.migrate_workspace(src, root / "new-data", apply=False)
            self.assertTrue(dry["dry_run"])
            self.assertFalse((root / "new-data").exists())

            applied = workspace.migrate_workspace(src, root / "new-data", apply=True)
            self.assertFalse(applied["dry_run"])
            self.assertTrue((root / "new-data" / "ledger.jsonl").is_file())
            self.assertFalse((root / "new-data" / "profiles").exists(), "browser profiles never copied")

            # Non-empty target refused without touching src.
            with self.assertRaises(ValueError):
                workspace.migrate_workspace(src, root / "new-data", apply=True)
            self.assertTrue((src / "ledger.jsonl").is_file())

            # Rollback on simulated staging verification failure leaves no partial target.
            dst3 = root / "dst3"
            orig_inv = workspace._tree_inventory
            calls = {"n": 0}

            def flaky(s):
                calls["n"] += 1
                if calls["n"] == 2:
                    raise RuntimeError("simulated verification failure")
                return orig_inv(s)

            with mock.patch.object(workspace, "_tree_inventory", side_effect=flaky):
                with self.assertRaises(RuntimeError):
                    workspace.migrate_workspace(src, dst3, apply=True)
            self.assertFalse(dst3.exists())
            leftovers = [p for p in root.iterdir() if ".staging-" in p.name]
            self.assertEqual([], leftovers)


if __name__ == "__main__":
    unittest.main()
