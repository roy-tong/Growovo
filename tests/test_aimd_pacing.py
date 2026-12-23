"""AIMD pacing: budget reservation under concurrency, fail-closed state, unknown outcomes."""
import json
import multiprocessing
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.domains.scheduler import aimd_pacing
from core.domains.scheduler.aimd_pacing import AimdController, AimdLockError


def _cap_profile(max_per_hour: int) -> dict:
    return {
        "start_tier": "cap",
        "tiers": {"cap": {"base_gap_sec": 1.0, "max_per_hour": max_per_hour}},
        "climb_order": ("cap",),
        "jitter_min": 0.0,
        "jitter_max": 0.0,
        "min_gap_floor_sec": 1.0,
        "publish_gap_floor_sec": 1.0,
        "daily_shared_cap": 100,
        "first_429_cooldown_sec": 900,
        "second_429_cooldown_sec": 3600,
        "climb_clean_sec": 3600,
        "max_consecutive_errors": 3,
    }


def _reserve_worker(data_dir, profile, start_event, results):
    aimd_pacing.PROFILES["test_cap"] = profile
    ctrl = AimdController(data_dir, channel="x", profile="test_cap")
    start_event.wait(5)
    plan = ctrl.reserve(action="reply")
    results.put(bool(plan.get("reserved")))


class AimdReservationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="aimd-")
        self.data = Path(self.tmp.name)
        self.clock = [1000.0]
        self.profile = _cap_profile(3)

    def tearDown(self):
        self.tmp.cleanup()

    def _ctrl(self, **kw):
        with mock.patch.dict(aimd_pacing.PROFILES, {"test_cap": self.profile}):
            return AimdController(self.data, channel="x", profile="test_cap",
                                  now_fn=lambda: self.clock[0], **kw)

    def test_two_workers_cannot_both_pass_on_a_stale_copy(self):
        first, second = self._ctrl(), self._ctrl()
        # Both loaded the same empty state; a read-only plan would let both through.
        self.assertFalse(first.plan_next()["blocked"])
        self.assertFalse(second.plan_next()["blocked"])
        self.assertTrue(first.reserve()["reserved"])
        self.clock[0] += 5.0
        second_plan = second.reserve()
        self.assertTrue(second_plan["reserved"])
        # hour_used counts this reservation too: the hour is now two slots deep.
        self.assertEqual(2, second_plan["hour_used"])
        # The on-disk state carries both reservations, not two divergent copies.
        on_disk = json.loads(aimd_pacing.state_path(self.data, "x").read_text(encoding="utf-8"))
        self.assertEqual(2, len(on_disk["hour_ts"]))
        self.assertEqual(2, on_disk["daily_count"])
        self.assertEqual(2, len(on_disk["pending_reservations"]))

    def test_multiprocess_reservation_never_exceeds_the_hourly_cap(self):
        if not hasattr(os, "fork"):
            self.skipTest("fork is unavailable")
        # Zero gaps isolate the hourly cap: without them every worker would only
        # see the humanized wait and never reach the cap comparison.
        profile = _cap_profile(3)
        profile["tiers"]["cap"]["base_gap_sec"] = 0.0
        profile["min_gap_floor_sec"] = 0.0
        ctx = multiprocessing.get_context("fork")
        start_event = ctx.Event()
        results = ctx.Queue()
        workers = [ctx.Process(target=_reserve_worker, args=(str(self.data), profile, start_event, results))
                   for _ in range(8)]
        for worker in workers:
            worker.start()
        start_event.set()
        reserved = [results.get(timeout=10) for _ in workers]
        for worker in workers:
            worker.join(10)
        self.assertEqual(3, sum(1 for ok in reserved if ok), reserved)
        on_disk = json.loads(aimd_pacing.state_path(self.data, "x").read_text(encoding="utf-8"))
        self.assertEqual(3, len(on_disk["hour_ts"]))
        self.assertEqual(3, on_disk["daily_count"])

    def test_unknown_outcome_keeps_the_reserved_budget(self):
        ctrl = self._ctrl()
        plan = ctrl.reserve()
        step = ctrl.record_outcome({"result": "indeterminate"}, reservation_id=plan["reservation_id"])
        self.assertEqual("unknown", step["outcome_class"])
        self.assertEqual("retained", step["reservation"])
        self.assertEqual(1, ctrl.status()["daily_count"])
        self.assertEqual(1, ctrl.status()["pending_reservations"])
        pending = ctrl.state["pending_reservations"][plan["reservation_id"]]
        self.assertTrue(pending["needs_reconciliation"])

    def test_failed_outcome_keeps_the_reserved_budget(self):
        ctrl = self._ctrl()
        plan = ctrl.reserve()
        step = ctrl.record_outcome({"result": "failed", "error": "tab gone"}, reservation_id=plan["reservation_id"])
        self.assertEqual("error", step["outcome_class"])
        self.assertEqual("retained", step["reservation"])
        self.assertEqual(1, ctrl.status()["daily_count"])

    def test_definite_no_execution_releases_the_slot(self):
        ctrl = self._ctrl()
        plan = ctrl.reserve()
        step = ctrl.record_outcome({"result": "skipped", "reason": "target_isolated"},
                                   reservation_id=plan["reservation_id"])
        self.assertEqual("released", step["reservation"])
        status = ctrl.status()
        self.assertEqual(0, status["daily_count"])
        self.assertEqual(0, status["hour_used"])
        self.assertEqual(0, status["pending_reservations"])

    def test_committed_outcome_consumes_the_slot(self):
        ctrl = self._ctrl()
        plan = ctrl.reserve()
        step = ctrl.record_outcome({"result": "committed"}, reservation_id=plan["reservation_id"])
        self.assertEqual("committed", step["status"])
        self.assertEqual("retained", step["reservation"])
        self.assertEqual(1, ctrl.status()["daily_count"])
        self.assertEqual(0, ctrl.status()["pending_reservations"])

    def test_reserve_reports_wait_instead_of_taking_a_blocked_slot(self):
        ctrl = self._ctrl()
        self.assertTrue(ctrl.reserve()["reserved"])
        second = ctrl.reserve()
        # The humanized gap (1s at the same clock tick) is still open: report the
        # wait, take nothing, and leave the on-disk state untouched.
        self.assertFalse(second["blocked"])
        self.assertFalse(second["reserved"])
        self.assertEqual("humanized_gap", second["wait_reason"])
        self.assertEqual(1, second["hour_used"])
        self.assertEqual(1, ctrl.status()["daily_count"])

    def test_late_settlements_preserve_other_reservations_and_daily_cap(self):
        self.profile = _cap_profile(10)
        self.profile["daily_shared_cap"] = 2
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                data = self.data / ("reverse" if reverse else "late")
                clock = [1000.0]
                controllers = []
                for _ in range(2):
                    with mock.patch.dict(aimd_pacing.PROFILES, {"test_cap": self.profile}):
                        ctrl = AimdController(data, channel="x", profile="test_cap",
                                              now_fn=lambda: clock[0])
                    controllers.append(ctrl)
                first, second = controllers
                ra = first.reserve()
                clock[0] += 10
                rb = second.reserve()
                order = ((second, rb), (first, ra)) if reverse else ((first, ra), (second, rb))
                for ctrl, reservation in order:
                    step = ctrl.record_outcome({"result": "committed"},
                                               reservation_id=reservation["reservation_id"])
                    self.assertEqual("retained", step["reservation"])
                with mock.patch.dict(aimd_pacing.PROFILES, {"test_cap": self.profile}):
                    third = AimdController(data, channel="x", profile="test_cap", now_fn=lambda: clock[0])
                self.assertFalse(third.reserve()["reserved"])
                disk = json.loads(third.path.read_text(encoding="utf-8"))
                self.assertEqual(2, disk["daily_count"])
                self.assertEqual({}, disk["pending_reservations"])

    def test_final_receipt_replay_is_idempotent(self):
        ctrl = self._ctrl()
        plan = ctrl.reserve()
        first = ctrl.record_outcome({"result": "committed"}, reservation_id=plan["reservation_id"])
        replay = ctrl.record_outcome({"result": "committed"}, reservation_id=plan["reservation_id"])
        self.assertEqual("retained", first["reservation"])
        self.assertEqual("replayed", replay["reservation"])
        self.assertEqual(1, ctrl.status()["daily_count"])
        self.assertEqual(0, ctrl.status()["pending_reservations"])

    def test_previous_day_release_does_not_refund_current_day(self):
        ctrl = self._ctrl()
        old = ctrl.reserve()
        self.clock[0] += 86400
        current = self._ctrl()
        self.assertTrue(current.reserve()["reserved"])
        step = current.record_outcome({"result": "skipped", "reason": "target_isolated"},
                                      reservation_id=old["reservation_id"])
        self.assertEqual("released", step["reservation"])
        self.assertEqual(1, current.status()["daily_count"])

    def test_lock_failure_refuses_to_reserve(self):
        ctrl = self._ctrl()
        with mock.patch.object(aimd_pacing, "exclusive_lock", side_effect=AimdLockError("no lock")):
            with self.assertRaises(AimdLockError):
                ctrl.reserve()
        self.assertFalse(aimd_pacing.state_path(self.data, "x").exists())


class AimdFailClosedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="aimd-stop-")
        self.data = Path(self.tmp.name)
        self.profile = _cap_profile(30)

    def tearDown(self):
        self.tmp.cleanup()

    def _ctrl(self):
        with mock.patch.dict(aimd_pacing.PROFILES, {"test_cap": self.profile}):
            return AimdController(self.data, channel="x", profile="test_cap")

    def _write_state(self, payload):
        path = aimd_pacing.state_path(self.data, "x")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8")

    def test_corrupt_state_file_fails_closed_and_is_quarantined(self):
        self._write_state("{not json")
        ctrl = self._ctrl()
        status = ctrl.status()
        self.assertTrue(status["hard_stopped"])
        self.assertEqual("state_corrupt", status["hard_stop_signal"])
        self.assertTrue(status["state_corrupt"])
        self.assertTrue(ctrl.plan_next()["blocked"])
        quarantined = list(aimd_pacing.state_path(self.data, "x").parent.glob("aimd-x.json.corrupt-*"))
        self.assertEqual(1, len(quarantined))

    def test_structurally_invalid_state_fails_closed(self):
        self._write_state({"schema": aimd_pacing.SCHEMA, "hour_ts": "oops", "hard_stopped": False})
        status = self._ctrl().status()
        self.assertTrue(status["hard_stopped"])
        self.assertEqual("state_corrupt", status["hard_stop_signal"])

    def test_empty_negative_and_wrong_pending_states_fail_closed(self):
        for raw in ({}, {"daily_count": -7}, {"pending_reservations": []}):
            with self.subTest(raw=raw):
                data = self.data / str(len(list(self.data.iterdir())))
                path = aimd_pacing.state_path(data, "x")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(raw), encoding="utf-8")
                with mock.patch.dict(aimd_pacing.PROFILES, {"test_cap": self.profile}):
                    ctrl = AimdController(data, channel="x", profile="test_cap")
                self.assertTrue(ctrl.status()["hard_stopped"])
                self.assertEqual("state_corrupt", ctrl.status()["hard_stop_signal"])
                self.assertFalse(ctrl.reserve()["reserved"])

    def test_hard_stop_survives_state_file_deletion_until_cleared(self):
        ctrl = self._ctrl()
        step = ctrl.record_outcome({"result": "failed", "error": "captcha required"})
        self.assertEqual("hard_stop", step["status"])
        aimd_pacing.state_path(self.data, "x").unlink()
        again = self._ctrl()
        self.assertTrue(again.status()["hard_stopped"])
        self.assertEqual("captcha", again.status()["hard_stop_signal"])
        again.clear_hard_stop(by="roy", reason="resolved with the platform")
        self.assertFalse(self._ctrl().status()["hard_stopped"])
        self.assertFalse(aimd_pacing.stop_marker_path(self.data, "x").exists())

    def test_corrupt_state_requires_a_named_operator(self):
        self._write_state("[]")
        ctrl = self._ctrl()
        self.assertTrue(ctrl.status()["hard_stopped"])
        with self.assertRaises(ValueError):
            ctrl.clear_hard_stop(by="", reason="")
        ctrl.clear_hard_stop(by="roy", reason="state rebuilt from the ledger")
        self.assertFalse(ctrl.status()["hard_stopped"])


class AimdQueueRunnerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="aimd-run-")
        self.data = Path(self.tmp.name)
        self.profile = _cap_profile(30)

    def tearDown(self):
        self.tmp.cleanup()

    def test_live_run_settles_reservations_per_outcome(self):
        clock = [1000.0]
        outcomes = iter([{"result": "committed"}, {"result": "indeterminate"},
                         {"result": "skipped", "reason": "target_isolated"}])

        def executor(**kw):
            return next(outcomes)

        with mock.patch.dict(aimd_pacing.PROFILES, {"test_cap": self.profile}):
            got = aimd_pacing.run_paced_queue(
                self.data, [{"id": "a", "text": "hi"}, {"id": "b", "text": "hi"}, {"id": "c", "text": "hi"}],
                channel="x", profile="test_cap", go=True, executor=executor,
                sleep_fn=lambda s: clock.__setitem__(0, clock[0] + s),
                now_fn=lambda: clock[0], log=lambda s: None,
            )
        self.assertEqual(1, got["committed"])
        # committed + indeterminate keep their slots; the definite skip released its own.
        self.assertEqual(2, got["status"]["daily_count"])
        self.assertEqual(1, got["status"]["pending_reservations"])

    def test_dry_run_never_reserves(self):
        with mock.patch.dict(aimd_pacing.PROFILES, {"test_cap": self.profile}):
            got = aimd_pacing.run_paced_queue(
                self.data, [{"id": "a", "text": "hi"}], channel="x", profile="test_cap", go=False,
                executor=lambda **kw: {"result": "dry-run"}, sleep_fn=lambda s: None,
                log=lambda s: None,
            )
        self.assertEqual(0, got["status"]["daily_count"])
        self.assertEqual(0, got["status"]["pending_reservations"])
        self.assertEqual("", got["halt_reason"])

    def test_live_run_still_trips_the_consecutive_error_breaker(self):
        clock = [1000.0]
        calls = []

        def executor(**kw):
            calls.append(kw["campaign"])
            return {"result": "failed", "error": "fill did not land"}

        items = [{"id": "e%d" % i, "text": "hi"} for i in range(1, 6)]
        with mock.patch.dict(aimd_pacing.PROFILES, {"test_cap": self.profile}):
            got = aimd_pacing.run_paced_queue(
                self.data, items, channel="x", profile="test_cap", go=True, executor=executor,
                sleep_fn=lambda s: clock.__setitem__(0, clock[0] + s),
                now_fn=lambda: clock[0], log=lambda s: None,
            )
        self.assertEqual("consecutive_errors", got["halt_reason"])
        self.assertEqual(3, got["errors"])
        # The fourth and fifth items were never dispatched.
        self.assertEqual(["e1", "e2", "e3"], calls)
        # Failed attempts keep their reserved slots.
        self.assertEqual(3, got["status"]["daily_count"])


if __name__ == "__main__":
    unittest.main()
