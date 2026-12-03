#!/usr/bin/env python3
"""Large scheduled jobs must pass feasibility before approval (AGENTS.md)."""
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core import cycle_feasibility, policy_source, scheduled_scope
from core.throttle import Throttle


def queue_row(index: int) -> dict:
    return {"channel": "x", "action": "reply",
            "target": "https://x.com/a/status/%d" % index,
            "text": "peer context reply", "their_text": "peer context",
            "actor": "a%d" % index}


class CycleFeasibilityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)
        (self.data / "policies").mkdir()
        for index in range(5):
            (self.data / ("q%d.json" % index)).write_text(
                json.dumps([queue_row(index)]), encoding="utf-8")
        jobs = [{"id": "w%d" % index, "kind": "wave",
                 "at": "2026-12-01T22:%02d:00+08:00" % index,
                 "queue": "q%d.json" % index,
                 "accounts": {"x": "owner"}} for index in range(5)]
        self.config = self.data / "jobs.json"
        self.config.write_text(json.dumps({"version": 1, "jobs": jobs}),
                               encoding="utf-8")
        attested = mock.patch("core.platform_compliance.owner_attested_active",
                              return_value=True)
        attested.start()
        self.addCleanup(attested.stop)

    def write_jobs(self, jobs):
        self.config.write_text(json.dumps({"version": 1, "jobs": jobs}),
                               encoding="utf-8")

    def write_policy(self, policy):
        (self.data / "policies" / "engagement-cycle.json").write_text(
            json.dumps(policy), encoding="utf-8")

    def test_large_feasible_job_gets_a_receipt(self):
        receipt, path = cycle_feasibility.evaluate(self.data, self.config)
        self.assertEqual("FEASIBLE", receipt["status"])
        self.assertEqual(5, receipt["waves"])
        self.assertEqual(5, receipt["actions"])
        self.assertTrue(path.is_file())

    def test_unrelated_nightly_target_does_not_make_five_rows_infeasible(self):
        policy = json.loads(json.dumps(policy_source.DEFAULT_POLICY))
        policy["supply"]["wave_targets"] = {"x/reply": 41}
        self.write_policy(policy)

        receipt, _ = cycle_feasibility.evaluate(self.data, self.config)

        self.assertEqual("FEASIBLE", receipt["status"])
        self.assertEqual(5, receipt.get("layers", {}).get("queue", {}).get("scheduled"))
        self.assertEqual(369, receipt.get("layers", {}).get("business", {}).get("configured_target"))
        self.assertFalse(receipt.get("layers", {}).get("policy", {}).get("feasible"))

    def test_actual_cross_wave_hourly_shortfall_is_infeasible(self):
        policy = json.loads(json.dumps(policy_source.DEFAULT_POLICY))
        policy["window"]["waves_per_night"] = 1
        policy["platforms"]["x"]["reply"].update(per_hour=1, per_night=20)
        policy["supply"]["wave_targets"] = {"x/reply": 1}
        self.write_policy(policy)
        jobs = json.loads(self.config.read_text())["jobs"]
        jobs[1]["at"] = "2026-12-01T22:30:00+08:00"
        self.write_jobs(jobs)

        receipt, _ = cycle_feasibility.evaluate(self.data, self.config)

        self.assertEqual("INFEASIBLE", receipt["status"])
        self.assertEqual(1, receipt.get("layers", {}).get("queue", {}).get("scheduled"))
        with self.assertRaisesRegex(cycle_feasibility.FeasibilityError, "INFEASIBLE"):
            cycle_feasibility.require_feasible(self.data, self.config)

    def test_independent_accounts_do_not_share_projected_hourly_usage(self):
        policy = json.loads(json.dumps(policy_source.DEFAULT_POLICY))
        policy["window"]["waves_per_night"] = 1
        policy["platforms"]["x"]["reply"].update(per_hour=1, per_night=20)
        policy["supply"]["wave_targets"] = {"x/reply": 1}
        self.write_policy(policy)
        jobs = json.loads(self.config.read_text())["jobs"][:2]
        jobs[0]["accounts"] = {"x": "alice"}
        jobs[1]["accounts"] = {"x": "bob"}
        jobs[1]["at"] = "2026-12-01T22:30:00+08:00"
        self.write_jobs(jobs)

        receipt, _ = cycle_feasibility.evaluate(self.data, self.config)

        self.assertEqual("FEASIBLE", receipt["status"])
        self.assertEqual(2, receipt.get("layers", {}).get("queue", {}).get("scheduled"))

    def test_future_window_uses_its_own_quota_day(self):
        policy = json.loads(json.dumps(policy_source.DEFAULT_POLICY))
        policy["window"]["waves_per_night"] = 1
        policy["supply"]["wave_targets"] = {"x/reply": 1}
        self.write_policy(policy)
        (self.data / "policies" / "account-quotas.json").write_text(json.dumps({
            "accounts": [{"platform": "x", "handle": "owner",
                          "daily_caps": {"reply": 5}}],
        }), encoding="utf-8")
        from core import throttle
        with mock.patch.object(throttle, "_now", return_value=__import__("datetime").datetime(
                2026, 12, 1, 12, 0, tzinfo=__import__("datetime").timezone.utc)):
            Throttle(self.data / "state", account="owner").daily_charge("x", "reply", 5)
        jobs = json.loads(self.config.read_text())["jobs"]
        for job in jobs:
            job["at"] = job["at"].replace("2026-12-01", "2026-12-02")
        self.write_jobs(jobs)

        receipt, _ = cycle_feasibility.evaluate(self.data, self.config)

        self.assertEqual("FEASIBLE", receipt["status"])
        self.assertEqual(5, receipt.get("layers", {}).get("queue", {}).get("scheduled"))

    def test_ambiguous_account_quota_is_indeterminate(self):
        (self.data / "policies" / "account-quotas.json").write_text(json.dumps({
            "accounts": [
                {"platform": "x", "handle": "owner", "daily_caps": {"reply": 1}},
                {"platform": "x", "handle": "@owner", "daily_caps": {"reply": 2}},
            ],
        }), encoding="utf-8")

        receipt, _ = cycle_feasibility.evaluate(self.data, self.config)

        self.assertEqual("INDETERMINATE", receipt["status"])
        self.assertFalse(receipt["feasible"])

    def test_approval_binds_the_evaluated_projection_digest(self):
        receipt, _ = cycle_feasibility.evaluate(self.data, self.config)
        approved = scheduled_scope.approve(self.data, self.config, by="owner")
        record = json.loads(scheduled_scope._record(self.data, self.config).read_text())

        self.assertIsInstance(receipt.get("projection_sha256"), str)
        self.assertEqual(receipt.get("projection_sha256"), approved.get("projection_sha256"))
        self.assertEqual(receipt.get("projection_sha256"), record.get("projection_sha256"))
        self.assertEqual(receipt.get("projection_sha256"),
                         record["jobs"]["w0"].get("projection_sha256"))

    def test_queue_change_between_evaluation_and_approval_is_rejected(self):
        cycle_feasibility.evaluate(self.data, self.config)
        (self.data / "q0.json").write_text(json.dumps([queue_row(99)]), encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "feasibility_projection_changed"):
            scheduled_scope.approve(self.data, self.config, by="owner")

    def test_policy_change_after_approval_is_rejected(self):
        now = dt.datetime.now().astimezone()
        job = {"id": "now", "kind": "wave", "at": now.isoformat(),
               "expire_after_sec": 3600, "queue": "q0.json",
               "accounts": {"x": "owner"}, "policy_overrides": {"window": {
                   "start_at": (now - dt.timedelta(minutes=1)).isoformat(),
                   "end_at": (now + dt.timedelta(hours=1)).isoformat()}}}
        self.write_jobs([job])
        cycle_feasibility.evaluate(self.data, self.config)
        scheduled_scope.approve(self.data, self.config, by="owner")
        policy = json.loads(json.dumps(policy_source.DEFAULT_POLICY))
        policy["platforms"]["github"]["reply"]["min_gap_sec"] = 60
        self.write_policy(policy)

        with self.assertRaisesRegex(ValueError, "scheduled_policy_changed"):
            with scheduled_scope.activate(self.data, self.config, job):
                pass

    def test_nightly_and_shared_daily_usage_carry_across_jobs(self):
        policy = json.loads(json.dumps(policy_source.DEFAULT_POLICY))
        policy["window"]["waves_per_night"] = 1
        policy["platforms"]["x"]["reply"].update(per_hour=20, per_night=5)
        policy["supply"]["wave_targets"] = {"x/reply": 1, "x/publish": 1}
        self.write_policy(policy)
        (self.data / "policies" / "account-quotas.json").write_text(json.dumps({
            "accounts": [{"platform": "x", "handle": "owner",
                          "shared_daily_caps": [{"actions": ["publish", "reply"],
                                                 "cap": 1}]}],
        }), encoding="utf-8")
        first = dict(queue_row(0), action="publish", target="", actor="")
        (self.data / "q0.json").write_text(json.dumps([first]), encoding="utf-8")

        receipt, _ = cycle_feasibility.evaluate(self.data, self.config)

        self.assertEqual("INFEASIBLE", receipt["status"])
        self.assertEqual(1, receipt["layers"]["queue"]["scheduled"])

    def test_projection_has_no_quota_or_ledger_side_effects(self):
        cycle_feasibility.evaluate(self.data, self.config)

        self.assertFalse((self.data / "ledger.jsonl").exists())
        self.assertFalse((self.data / "state" / ".throttle.lock").exists())
        self.assertFalse(list((self.data / "state").glob("mkt-daily-*.json")))

    def test_corrupt_quota_state_is_indeterminate(self):
        state = self.data / "state"
        state.mkdir()
        (state / "mkt-daily-utc-2026-12-01.json").write_text("not json", encoding="utf-8")

        receipt, _ = cycle_feasibility.evaluate(self.data, self.config)

        self.assertEqual("INDETERMINATE", receipt["status"])
        self.assertFalse(receipt["feasible"])

    def test_two_after_midnight_jobs_share_the_same_utc_quota_day(self):
        policy = json.loads(json.dumps(policy_source.DEFAULT_POLICY))
        policy["window"]["waves_per_night"] = 1
        policy["supply"]["wave_targets"] = {"x/reply": 1}
        self.write_policy(policy)
        (self.data / "policies" / "account-quotas.json").write_text(json.dumps({
            "accounts": [{"platform": "x", "handle": "owner",
                          "daily_caps": {"reply": 1}}],
        }), encoding="utf-8")
        jobs = json.loads(self.config.read_text())["jobs"][:2]
        jobs[0]["at"] = "2026-12-02T00:30:00+08:00"
        jobs[1]["at"] = "2026-12-02T00:35:00+08:00"
        self.write_jobs(jobs)

        receipt, _ = cycle_feasibility.evaluate(self.data, self.config)

        self.assertEqual("INFEASIBLE", receipt["status"])
        self.assertEqual(1, receipt["layers"]["queue"]["scheduled"])

    def test_structural_quota_corruption_is_indeterminate_in_projection(self):
        state = self.data / "state"
        state.mkdir()
        path = state / "mkt-daily-utc-2026-12-01.json"
        for payload in ([], {"x/reply": "bad"}, {"accounts": []},
                        {"accounts": {"owner": {"x/reply": False}}}):
            with self.subTest(payload=payload):
                path.write_text(json.dumps(payload), encoding="utf-8")
                receipt, _ = cycle_feasibility.evaluate(self.data, self.config)
                self.assertEqual("INDETERMINATE", receipt["status"])

    def test_digest_ignores_approver_with_non_capacity_skip_and_no_job_owner(self):
        rows = [dict(queue_row(0), id="row-a"),
                dict(queue_row(0), id="row-b", text="different wording")]
        (self.data / "q0.json").write_text(json.dumps(rows), encoding="utf-8")

        receipt, _ = cycle_feasibility.evaluate(self.data, self.config)
        self.assertEqual("FEASIBLE", receipt["status"])
        approved = scheduled_scope.approve(self.data, self.config, by="reviewer")

        self.assertEqual(receipt["projection_sha256"], approved["projection_sha256"])

    def test_corrupt_quota_preserves_indeterminate_through_public_paths_and_cli(self):
        state = self.data / "state"
        state.mkdir()
        (state / "mkt-daily-utc-2026-12-01.json").write_text("not json", encoding="utf-8")

        with self.assertRaisesRegex(cycle_feasibility.FeasibilityError, "INDETERMINATE"):
            cycle_feasibility.require_feasible(self.data, self.config)
        with self.assertRaisesRegex(ValueError, "INDETERMINATE"):
            scheduled_scope.approve(self.data, self.config, by="owner")

        import mkt
        emitted = []
        with mock.patch("mkt._emit", side_effect=lambda row: emitted.append(row) or 0):
            code = mkt.main(["--workspace", str(self.data), "cycle", "jobs-approve",
                             "--file", str(self.config), "--by", "owner"])
        self.assertEqual(3, code)
        self.assertTrue(emitted[-1]["reason"].startswith("INDETERMINATE"))
        self.assertEqual("INDETERMINATE", emitted[-1]["feasibility"]["status"])

    def test_malformed_business_target_returns_structured_indeterminate_cli_receipt(self):
        jobs = json.loads(self.config.read_text())["jobs"]
        jobs[0]["targets"] = {"x/reply": "many"}
        self.write_jobs(jobs)

        try:
            receipt, _ = cycle_feasibility.evaluate(self.data, self.config)
        except ValueError:
            receipt = None
        self.assertIsNotNone(receipt)
        if receipt is None:
            return
        self.assertEqual("INDETERMINATE", receipt["status"])
        with self.assertRaisesRegex(cycle_feasibility.FeasibilityError, "INDETERMINATE"):
            cycle_feasibility.require_feasible(self.data, self.config)

        import mkt
        emitted = []
        with mock.patch("mkt._emit", side_effect=lambda row: emitted.append(row) or 0):
            code = mkt.main(["--workspace", str(self.data), "cycle", "feasibility",
                             "--file", str(self.config)])
        self.assertEqual(3, code)
        self.assertEqual("INDETERMINATE", emitted[-1]["status"])
        self.assertFalse(emitted[-1]["ok"])

    def test_business_targets_are_compared_per_night_not_against_global_totals(self):
        policy = json.loads(json.dumps(policy_source.DEFAULT_POLICY))
        policy["window"]["waves_per_night"] = 1
        policy["supply"]["wave_targets"] = {"x/reply": 2}
        self.write_policy(policy)
        jobs = json.loads(self.config.read_text())["jobs"][:2]
        jobs[1]["at"] = "2026-12-02T22:01:00+08:00"
        self.write_jobs(jobs)

        receipt, _ = cycle_feasibility.evaluate(self.data, self.config)
        business = receipt["layers"]["business"]

        self.assertEqual(4, business["configured_target"])
        self.assertEqual(2, sum(row["gap"] for row in business["gaps"]))

    def test_non_mapping_ovo_is_indeterminate_through_evaluation_approval_and_cli(self):
        jobs = json.loads(self.config.read_text())["jobs"]
        jobs[0]["ovo"] = "not-a-mapping"
        self.write_jobs(jobs)

        try:
            evaluated, _ = cycle_feasibility.evaluate(self.data, self.config)
        except Exception as exc:
            evaluated = exc
        self.assertIsInstance(evaluated, dict)
        if isinstance(evaluated, dict):
            self.assertEqual("INDETERMINATE", evaluated["status"])

        try:
            scheduled_scope.approve(self.data, self.config, by="owner")
            direct = ""
        except Exception as exc:
            direct = str(exc)
        self.assertIn("INDETERMINATE: invalid_scheduled_targets", direct)

        import mkt
        for action in ("feasibility", "jobs-approve"):
            with self.subTest(action=action):
                emitted = []
                argv = ["--workspace", str(self.data), "cycle", action,
                        "--file", str(self.config)]
                if action == "jobs-approve":
                    argv += ["--by", "owner"]
                with mock.patch("mkt._emit", side_effect=lambda row: emitted.append(row) or 0):
                    try:
                        code = mkt.main(argv)
                    except Exception as exc:
                        code = exc
                self.assertEqual(3, code)
                self.assertTrue(emitted)
                if emitted:
                    self.assertEqual("INDETERMINATE", emitted[-1].get("status") or
                                     (emitted[-1].get("feasibility") or {}).get("status"))

    def test_unreadable_queue_is_indeterminate_not_feasible(self):
        (self.data / "q0.json").write_text("not json", encoding="utf-8")
        receipt, _ = cycle_feasibility.evaluate(self.data, self.config)
        self.assertEqual("INDETERMINATE", receipt["status"])
        self.assertFalse(receipt["feasible"])
        with self.assertRaisesRegex(cycle_feasibility.FeasibilityError, "INDETERMINATE"):
            cycle_feasibility.require_feasible(self.data, self.config)

    def test_unreadable_small_job_cannot_skip_the_gate(self):
        self.config.write_text(json.dumps({
            "version": 1, "jobs": [{"id": "w1", "kind": "wave",
                                    "at": "2026-12-01T22:00:00+08:00", "queue": "q0.json"}],
        }), encoding="utf-8")
        (self.data / "q0.json").write_text("not json", encoding="utf-8")
        with self.assertRaisesRegex(cycle_feasibility.FeasibilityError, "INDETERMINATE"):
            cycle_feasibility.require_feasible(self.data, self.config)

    def test_small_job_does_not_require_a_receipt(self):
        self.config.write_text(json.dumps({
            "version": 1,
            "jobs": [{"id": "w1", "kind": "wave",
                      "at": "2026-12-01T22:00:00+08:00", "queue": "q0.json"}],
        }), encoding="utf-8")
        got = cycle_feasibility.require_feasible(self.data, self.config)
        self.assertEqual("NOT_REQUIRED", got["status"])

    def test_all_rows_skipped_for_non_capacity_reason_is_infeasible(self):
        projection = []
        for index in range(5):
            projection.append({
                "job_id": "w%d" % index, "queued": 1, "scheduled": [],
                "skipped": [{"channel": "x", "action": "reply",
                             "reason": "account_authorization_required"}],
                "capacity": {"blockers": {}, "eligible": {}},
            })
        with mock.patch.object(scheduled_scope, "approve",
                               return_value={"projection": projection,
                                             "projection_sha256": "fixture"}):
            receipt, _ = cycle_feasibility.evaluate(self.data, self.config)
        self.assertEqual("INFEASIBLE", receipt["status"])
        self.assertFalse(receipt["layers"]["execution"]["feasible"])
        self.assertTrue(all(not row["executable"]
                            for row in receipt["layers"]["queue"]["jobs"]))
        self.assertTrue(any("account_authorization_required" in row["non_capacity_skips"]
                            for row in receipt["layers"]["queue"]["jobs"]))

    def test_execution_recheck_is_idempotent(self):
        prepared = {"scheduled": [{"channel": "x", "action": "reply"}],
                    "skipped": [{"channel": "x", "action": "reply",
                                 "reason": "hour_quota_exhausted"}]}
        first = cycle_feasibility.recheck_execution(prepared, {"x/reply": 2})
        second = cycle_feasibility.recheck_execution(prepared, {"x/reply": 2})
        self.assertEqual(first, second)
        self.assertEqual("DEGRADED", first["status"])

    def test_execution_recheck_separates_capacity_from_authorization(self):
        targets = {"x/reply": 2}
        capacity_only = {
            "scheduled": [{"channel": "x", "action": "reply"}],
            "skipped": [{"channel": "x", "action": "reply",
                         "reason": "hour_quota_exhausted"}],
        }
        degraded = cycle_feasibility.recheck_execution(capacity_only, targets)
        self.assertEqual("DEGRADED", degraded["status"])
        self.assertEqual({"x/reply": 1}, degraded["shortfalls"])
        blocked = cycle_feasibility.recheck_execution({
            "scheduled": [],
            "skipped": [{"channel": "x", "action": "reply",
                         "reason": "account_authorization_required"}],
        }, targets)
        self.assertEqual("BLOCKED", blocked["status"])
        self.assertIn("account_authorization_required", blocked["blocking_reasons"])
        partial = cycle_feasibility.recheck_execution(capacity_only, targets, max_actions=1)
        self.assertEqual("PASS", partial["status"])
        self.assertEqual("NOT_REQUIRED",
                         cycle_feasibility.recheck_execution(capacity_only, {})["status"])


if __name__ == "__main__":
    unittest.main()
