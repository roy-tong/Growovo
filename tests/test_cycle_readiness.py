#!/usr/bin/env python3
"""Readiness and source-baseline contracts for restarting scheduled work."""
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
from core import cycle_readiness, engagement_cycle, run_manifest


NOW = dt.datetime(2026, 11, 29, 22, 30, tzinfo=dt.timezone(dt.timedelta(hours=8)))


def _source(root: Path) -> Path:
    source = root / "source"
    (source / "core").mkdir(parents=True)
    (source / "channels").mkdir()
    (source / "mkt.py").write_text("# entry\n", encoding="utf-8")
    (source / "core" / "a.py").write_text("A = 1\n", encoding="utf-8")
    return source


class ReadinessBlockTest(unittest.TestCase):
    def test_stale_baseline_blocks_read_only_and_names_the_recovery_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            source = _source(root)
            queue = data / "state" / "queue.json"
            queue.parent.mkdir(parents=True)
            queue.write_text("[]\n", encoding="utf-8")
            baseline = data / "state" / "night-source-2026-11-29.json"
            baseline.write_text(json.dumps({"night": "2026-11-29", "source_sha256": "old-build"}),
                                encoding="utf-8")
            before = baseline.read_text(encoding="utf-8")

            got = cycle_readiness.assess(
                data, queue_path=queue, wave="recovery", now=NOW, source_dir=source)

            self.assertEqual("BLOCKED", got["phase"])
            self.assertFalse(got["claim"]["can_claim_started"])
            self.assertTrue(any(row["code"] == "SOURCE_BASELINE_CHANGED"
                                for row in got["blockers"]), got)
            self.assertEqual(0, got["writes"])
            self.assertEqual(before, baseline.read_text(encoding="utf-8"))

    def test_jobs_preview_is_owner_approval_required_not_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            source = _source(root)
            state = data / "state"
            state.mkdir(parents=True)
            queue = state / "queue.json"
            queue.write_text(json.dumps([{
                "id": "q1", "channel": "github", "action": "reply",
                "target": "owner/repo#1", "text": "A concrete reply",
                "actor": "peer", "context": "peer asked a concrete question",
                "source": "queue",
            }]), encoding="utf-8")
            config = state / "jobs.json"
            config.write_text(json.dumps({"jobs": [{
                "id": "recovery-01", "kind": "wave",
                "at": (NOW + dt.timedelta(minutes=5)).isoformat(),
                "expire_after_sec": 3600, "budget_sec": 600,
                "queue": "queue.json",
                "accounts": {"github": "example-owner"},
                "allowed_channels": ["github"],
                "targets": {"github/reply": 1},
            }]}), encoding="utf-8")

            with mock.patch("core.platform_compliance.owner_attested_active",
                            return_value=True):
                got = cycle_readiness.assess(
                    data, jobs_file=config, now=NOW, source_dir=source)

            self.assertEqual("READY_FOR_OWNER_APPROVAL", got["phase"])
            self.assertTrue(got["approval"]["required"])
            self.assertFalse(got["approval"]["present"])
            self.assertFalse(got["claim"]["can_claim_started"])
            self.assertEqual(1, got["execution"]["planned"])
            self.assertEqual(0, got["writes"])


class InvalidBaselineReadinessTest(unittest.TestCase):
    def test_malformed_baseline_fails_closed_as_a_blocker(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            source = _source(root)
            queue = data / "state" / "queue.json"
            queue.parent.mkdir(parents=True)
            queue.write_text("[]\n", encoding="utf-8")
            baseline = data / "state" / "night-source-2026-11-29.json"
            baseline.write_text("{not-json", encoding="utf-8")

            got = cycle_readiness.assess(
                data, queue_path=queue, wave="invalid", now=NOW, source_dir=source)

            self.assertEqual("BLOCKED", got["phase"])
            self.assertIn("SOURCE_BASELINE_INVALID",
                          [row["code"] for row in got["blockers"]])
            self.assertEqual("{not-json", baseline.read_text(encoding="utf-8"))


class ExpiredJobReadinessTest(unittest.TestCase):
    def test_expired_job_window_is_blocked_even_before_approval(self):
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
                "id": "expired-01", "kind": "wave",
                "at": (NOW - dt.timedelta(hours=2)).isoformat(),
                "expire_after_sec": 3600, "budget_sec": 600,
                "queue": "queue.json",
                "accounts": {"github": "example-owner"},
                "allowed_channels": ["github"],
                "targets": {"github/reply": 1},
            }]}), encoding="utf-8")
            with mock.patch("core.platform_compliance.owner_attested_active",
                            return_value=True):
                got = cycle_readiness.assess(
                    data, jobs_file=config, now=NOW, source_dir=source)
            self.assertEqual("BLOCKED", got["phase"])
            self.assertIn("JOB_WINDOW_EXPIRED", [row["code"] for row in got["blockers"]])
            self.assertFalse(got["claim"]["can_claim_started"])


class ReadinessCliTest(unittest.TestCase):
    def test_parser_registers_readiness_and_baseline_commands(self):
        parser = mkt.build_parser()
        ready = parser.parse_args(["cycle", "readiness", "--queue", "queue.json", "--save"])
        rotate = parser.parse_args([
            "cycle", "baseline-rotate", "--night", "2026-11-29", "--by", "roy",
            "--reason", "v1.0.2 release", "--expected-current", "abc",
        ])
        status = parser.parse_args([
            "cycle", "baseline-status", "--night", "2026-11-29",
        ])
        self.assertEqual("readiness", ready.action)
        self.assertTrue(ready.save)
        self.assertEqual("baseline-rotate", rotate.action)
        self.assertEqual("baseline-status", status.action)

    def test_readiness_cli_returns_blocked_without_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            queue = data / "state" / "queue.json"
            queue.parent.mkdir(parents=True)
            queue.write_text("[]\n", encoding="utf-8")
            baseline = data / "state" / "night-source-2026-11-29.json"
            baseline.write_text(json.dumps({"night": "2026-11-29", "source_sha256": "old"}),
                                encoding="utf-8")
            before = baseline.read_text(encoding="utf-8")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = mkt.main([
                    "--workspace", str(data), "cycle", "readiness",
                    "--queue", str(queue), "--now", "2026-11-29T22:30:00+08:00",
                ])
            got = json.loads(output.getvalue())
            self.assertEqual(2, code)
            self.assertEqual("BLOCKED", got["phase"])
            self.assertEqual(0, got["writes"])
            self.assertEqual(before, baseline.read_text(encoding="utf-8"))


class BaselineRotationTest(unittest.TestCase):
    def test_rotation_requires_operator_reason_and_exact_current_fingerprint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            source = _source(root)
            baseline = data / "state" / "night-source-2026-11-29.json"
            baseline.parent.mkdir(parents=True)
            baseline.write_text(json.dumps({"night": "2026-11-29", "source_sha256": "old-build"}),
                                encoding="utf-8")
            current = run_manifest.source_fingerprint(source)["sha256"]

            with self.assertRaises(ValueError):
                run_manifest.rotate_source_baseline(
                    data, night="2026-11-29", source_dir=source,
                    by="", reason="release", expected_current=current)
            with self.assertRaises(ValueError):
                run_manifest.rotate_source_baseline(
                    data, night="2026-11-29", source_dir=source,
                    by="roy", reason="release", expected_current="wrong", interactive=True)

            got = run_manifest.rotate_source_baseline(
                data, night="2026-11-29", source_dir=source,
                by="roy", reason="v1.0.2 release", expected_current=current,
                interactive=True)

            self.assertEqual("rotated", got["action"])
            self.assertEqual(current, got["source_sha256"])
            self.assertEqual("old-build", got["previous_source_sha256"])
            self.assertEqual("roy", got["history"][-1]["by"])
            self.assertEqual("tty", got["history"][-1]["attested_via"])
            self.assertEqual(current, run_manifest.assert_source_stable(
                data, night="2026-11-29", source_dir=source))

    def test_a_script_cannot_rotate_the_baseline_on_the_owner_s_behalf(self):
        """drive.py 之前就是这么干的：探到源码变更就自动轮换，把门禁推平。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            source = _source(root)
            baseline = data / "state" / "night-source-2026-11-29.json"
            baseline.parent.mkdir(parents=True)
            baseline.write_text(json.dumps({"night": "2026-11-29", "source_sha256": "old-build"}),
                                encoding="utf-8")
            before = baseline.read_text(encoding="utf-8")
            current = run_manifest.source_fingerprint(source)["sha256"]

            with self.assertRaisesRegex(ValueError, "interactive"):
                run_manifest.rotate_source_baseline(
                    data, night="2026-11-29", source_dir=source,
                    by="roy (drive.py auto: 恢复波次)", reason="自动轮换",
                    expected_current=current, interactive=False)

            self.assertEqual(before, baseline.read_text(encoding="utf-8"))

    def test_rotating_to_the_same_fingerprint_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            source = _source(root)
            current = run_manifest.source_fingerprint(source)["sha256"]
            baseline = data / "state" / "night-source-2026-11-29.json"
            baseline.parent.mkdir(parents=True)
            baseline.write_text(json.dumps({"night": "2026-11-29", "source_sha256": current}),
                                encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "already_current"):
                run_manifest.rotate_source_baseline(
                    data, night="2026-11-29", source_dir=source, by="roy",
                    reason="routine", expected_current=current, interactive=True)

    def test_status_is_read_only_when_no_baseline_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            source = _source(root)

            got = run_manifest.source_baseline_status(
                data, night="2026-11-29", source_dir=source)

            self.assertEqual("not_initialized", got["status"])
            self.assertFalse((data / "state" / "night-source-2026-11-29.json").exists())


if __name__ == "__main__":
    unittest.main()
