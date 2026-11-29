#!/usr/bin/env python3
"""Launch-state projection: scheduled, approved, executed and adopted stay separate."""
import contextlib
import datetime as dt
import io
import json
import tempfile
import unittest
from pathlib import Path
import sys
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import mkt
from core import cycle_readiness, cycle_scheduler, launch_control, scheduled_scope
from tests.test_cycle_readiness import _source, NOW


class LaunchStateDerivationTest(unittest.TestCase):
    def test_approval_required_is_not_started(self):
        got = launch_control.derive_launch_state(
            readiness_phase="READY_FOR_OWNER_APPROVAL", approval_present=False,
            job_status="pending", counts={})
        self.assertEqual("AWAITING_APPROVAL", got["state"])
        self.assertFalse(got["claim_started"])

    def test_approved_but_without_receipt_is_only_ready(self):
        got = launch_control.derive_launch_state(
            readiness_phase="READY_TO_RUN", approval_present=True,
            job_status="pending", counts={})
        self.assertEqual("READY_TO_RUN", got["state"])
        self.assertFalse(got["claim_started"])

    def test_first_committed_receipt_allows_started_claim(self):
        got = launch_control.derive_launch_state(
            readiness_phase="READY_TO_RUN", approval_present=True,
            job_status="blocked", counts={"committed": 1})
        self.assertEqual("RUNNING", got["state"])
        self.assertTrue(got["claim_started"])
        self.assertEqual(1, got["counts"]["committed"])

    def test_terminal_mixed_outcome_is_partial_not_success(self):
        got = launch_control.derive_launch_state(
            readiness_phase="READY_TO_RUN", approval_present=True,
            job_status="completed_with_errors", counts={"committed": 3,
                                                        "failed": 1})
        self.assertEqual("PARTIAL", got["state"])
        self.assertTrue(got["claim_started"])

    def test_expired_job_is_not_ready(self):
        got = launch_control.derive_launch_state(
            readiness_phase="BLOCKED", approval_present=False,
            job_status="expired", counts={})
        self.assertEqual("EXPIRED", got["state"])

    def test_expired_window_overrides_awaiting_approval_label(self):
        got = launch_control.derive_launch_state(
            readiness_phase="BLOCKED", approval_present=False,
            job_status="pending", counts={}, window_expired=True)
        self.assertEqual("EXPIRED", got["state"])
        self.assertFalse(got["claim_started"])


class ReadinessEvidenceTest(unittest.TestCase):
    def test_saved_readiness_has_stable_hash_and_is_not_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            queue = data / "state" / "queue.json"
            queue.parent.mkdir(parents=True)
            queue.write_text("[]\n", encoding="utf-8")
            report = cycle_readiness.assess(
                data, queue_path=queue, wave="check", now=NOW,
                source_dir=Path(tmp) / "source")
            saved = cycle_readiness.save_report(data, report)
            self.assertEqual(saved["sha256"], cycle_readiness.report_sha256(report))
            self.assertTrue(Path(saved["path"]).is_file())
            stored = json.loads(Path(saved["path"]).read_text())
            self.assertEqual(saved["sha256"], stored["sha256"])
            self.assertFalse(stored["report"]["claim"]["can_claim_started"])


class ReleaseAndLedgerIsolationTest(unittest.TestCase):
    def test_release_source_change_requires_reapproval(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir(parents=True)
            queue = data / "queue.json"
            queue.write_text("[]\n", encoding="utf-8")
            config = data / "jobs.json"
            job = {"id": "j1", "kind": "wave", "queue": "queue.json",
                   "at": "2026-11-29T22:00:00+08:00",
                   "expire_after_sec": 3600, "budget_sec": 600,
                   "accounts": {"github": "owner"}, "allowed_channels": ["github"],
                   "targets": {"github/reply": 1}}
            config.write_text(json.dumps({"jobs": [job]}), encoding="utf-8")
            build = "frozen-build"
            (data / "state" / "scheduled-builds" / build).mkdir(parents=True)
            path = scheduled_scope._record(data, config)
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({
                "by": "roy", "approved_at": "2026-11-28T22:00:00+08:00",
                "workspace": str(data.resolve()), "source": "old-build",
                "build": build,
                "jobs": {"j1": {
                    "job": scheduled_scope.digest(scheduled_scope.job_spec(job)),
                    "queue": str(queue.resolve()),
                    "start": "2026-11-29T22:00:00+08:00",
                    "end": "2026-11-29T23:00:00+08:00",
                }},
            }), encoding="utf-8")

            got = scheduled_scope.approval_state(data, config, job)
            self.assertEqual("source_changed", got["status"])
            self.assertEqual("old-build", got["source_sha256"])
            self.assertNotEqual(got["source_sha256"], got["current_source_sha256"])

    def test_ledger_counts_stay_scoped_to_each_job_campaign(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir(parents=True)
            ledger = data / "ledger.jsonl"
            ledger.write_text(
                json.dumps({"ts": "2026-11-29T22:10:00", "channel": "x", "action": "publish",
                            "campaign": "night-2026-11-29-wa", "target": "-",
                            "result": "committed"}) + "\n" +
                json.dumps({"ts": "2026-11-29T23:10:00", "channel": "x", "action": "reply",
                            "campaign": "night-2026-11-29-wb", "target": "https://x.example/1",
                            "result": "failed"}) + "\n",
                encoding="utf-8")
            policy = {"window": {"start_hour": 22, "end_hour": 7}}
            a = launch_control._job_ledger(
                data, {"id": "a", "at": "2026-11-29T22:00:00+08:00"}, policy)
            b = launch_control._job_ledger(
                data, {"id": "b", "at": "2026-11-29T23:00:00+08:00"}, policy)
            self.assertEqual(1, a["counts"]["committed"])
            self.assertEqual(0, a["counts"]["failed"])
            self.assertEqual(0, b["counts"]["committed"])
            self.assertEqual(1, b["counts"]["failed"])


class LaunchProjectionTest(unittest.TestCase):
    def test_launch_projection_keeps_four_layers_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            source = _source(root)
            state = data / "state"
            state.mkdir(parents=True)
            (state / "queue.json").write_text(json.dumps([{
                "id": "q1", "channel": "github", "action": "reply",
                "target": "owner/repo#1", "text": "A concrete reply",
                "actor": "peer", "context": "peer asked a concrete question",
                "source": "queue",
            }]), encoding="utf-8")
            config = state / "jobs.json"
            config.write_text(json.dumps({"jobs": [{
                "id": "launch-01", "kind": "wave",
                "at": (NOW + dt.timedelta(minutes=5)).isoformat(),
                "expire_after_sec": 3600, "budget_sec": 600,
                "queue": "queue.json",
                "accounts": {"github": "example-owner"},
                "allowed_channels": ["github"],
                "targets": {"github/reply": 1},
            }]}), encoding="utf-8")

            with mock.patch("core.platform_compliance.owner_attested_active",
                            return_value=True):
                got = launch_control.assess(
                    data, jobs_file=config, now=NOW, source_dir=source, save=True)

            self.assertTrue(Path(got["projection"]["path"]).is_file())
            stored = json.loads(Path(got["projection"]["path"]).read_text())
            self.assertEqual("AWAITING_APPROVAL", stored["projection"]["launch"]["state"])
            self.assertEqual(got["projection"]["sha256"], stored["sha256"])
            self.assertEqual(2, got["writes"])
            self.assertEqual("AWAITING_APPROVAL", got["launch"]["state"])
            self.assertFalse(got["launch"]["claim_started"])
            self.assertEqual("artifact", got["layers"]["artifact"]["layer"])
            self.assertEqual("approval", got["layers"]["approval"]["layer"])
            self.assertEqual("execution", got["layers"]["execution"]["layer"])
            self.assertEqual("business", got["layers"]["business"]["layer"])
            self.assertEqual("adoption", got["layers"]["adoption"]["layer"])
            self.assertEqual("UNKNOWN", got["layers"]["adoption"]["status"])
            self.assertEqual(1, got["layers"]["execution"]["planned"])
            self.assertIn("sha256", got["readiness"])
            self.assertEqual("NEEDS_REAPPROVAL",
                             got["release_compatibility"]["status"])
            self.assertTrue(got["release_compatibility"]["jobs"][0]["requires_reapproval"])
            self.assertEqual("MISSING", got["layers"]["approval"]["status"])

    def test_launch_cli_reports_awaiting_approval_without_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            source = _source(root)
            state = data / "state"
            state.mkdir(parents=True)
            (state / "queue.json").write_text(json.dumps([{
                "id": "q1", "channel": "github", "action": "reply",
                "target": "owner/repo#1", "text": "A concrete reply",
                "actor": "peer", "context": "peer asked a concrete question",
                "source": "queue",
            }]), encoding="utf-8")
            config = state / "jobs.json"
            config.write_text(json.dumps({"jobs": [{
                "id": "launch-01", "kind": "wave",
                "at": (NOW + dt.timedelta(minutes=5)).isoformat(),
                "expire_after_sec": 3600, "budget_sec": 600,
                "queue": "queue.json",
                "accounts": {"github": "example-owner"},
                "allowed_channels": ["github"],
                "targets": {"github/reply": 1},
            }]}), encoding="utf-8")
            output = io.StringIO()
            with mock.patch("core.platform_compliance.owner_attested_active",
                            return_value=True), contextlib.redirect_stdout(output):
                code = mkt.main([
                    "--workspace", str(data), "cycle", "launch",
                    "--file", str(config), "--job-id", "launch-01",
                    "--now", NOW.isoformat(), "--json",
                ])
            got = json.loads(output.getvalue())
            self.assertEqual(2, code)
            self.assertEqual("AWAITING_APPROVAL", got["launch"]["state"])
            self.assertFalse(got["launch"]["claim_started"])
            self.assertEqual(0, got["writes"])

    def test_job_status_card_has_window_and_approval_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            config = data / "jobs.json"
            data.mkdir(parents=True)
            config.write_text(json.dumps({"jobs": [{
                "id": "j1", "kind": "wave",
                "at": "2026-11-29T22:00:00+08:00",
                "expire_after_sec": 3600,
            }]}), encoding="utf-8")
            got = cycle_scheduler.status(
                data, config, now=dt.datetime.fromisoformat("2026-11-29T22:30:00+08:00"))
            job = got["jobs"][0]
            self.assertIn("execution_window", job)
            self.assertFalse(job["execution_window"]["expired"])
            self.assertEqual("missing", job["approval"]["status"])
            self.assertTrue(job["requires_reapproval"])


if __name__ == "__main__":
    unittest.main()
