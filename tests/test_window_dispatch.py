import datetime as dt
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

from core import cycle_report, reply_growth, scheduled_scope, window_dispatch


class WindowDispatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / "data"
        self.now = dt.datetime.now().astimezone().replace(microsecond=0)
        self.end = self.now + dt.timedelta(minutes=5)
        self.file = self.root / "window.json"
        self.file.write_text(json.dumps({"mode": "adaptive_window", "goal": "earn qualified replies",
                                         "start": self.now.isoformat(), "end": self.end.isoformat(),
                                         "batches_dir": "batches"}))
        self.adapter = {"schema": "growovo.host-adapter/1", "adapter_id": "model", "version": "1",
                        "producer_id": "host", "argv": [sys.executable],
                        "authorization": {"authorized_by": "tester"}}

    def batch(self, jid):
        p = self.root / "batches" / jid / "jobs.json"
        p.parent.mkdir(parents=True)
        doc = {"jobs": [{"id": jid, "kind": "readiness", "at": self.now.isoformat(),
                         "expire_after_sec": 200}]}
        p.write_text(json.dumps(doc))
        scheduled_scope.approve(self.data, p, by="tester")
        return p

    def serve(self, planner=None, **kwargs):
        return window_dispatch.serve(self.data, self.file, adapter=self.adapter, once=True,
                                     go=True, clock=lambda: self.now, planner=planner, **kwargs)

    def test_wait_interrupted_by_new_signed_batch_and_cli_executes_only_selected(self):
        self.batch("later")
        def wait(adapter, request):
            return {"reason": "await new inbound", "wait_until": self.end.isoformat()}
        self.assertEqual(0, self.serve(wait)["executed"])
        self.serve(lambda *_: self.fail("unchanged context woke the host"))
        self.batch("new-inbound")
        worker = self.root / "host.py"
        worker.write_text("import json,sys\nr=json.load(open(sys.argv[1]))\n"
                          "assert len(r['jobs']) == 2\n"
                          "print(json.dumps(dict(producer_id='host',job_id='new-inbound',"
                          "strategy_id='observe',reason='collect new supply evidence')))\n")
        self.adapter["argv"].append(str(worker))
        got = self.serve(window_dispatch.ask_host)
        self.assertTrue(got["ok"], got.get("last"))
        self.assertEqual(1, got["executed"])
        state = json.loads((self.data / "state/cycle-jobs-state.json").read_text())
        self.assertIn("new-inbound", state["jobs"])
        self.assertNotIn("later", state["jobs"])

    def test_checks_fresh_window_and_rejects_unsigned_or_invented_job(self):
        path = self.batch("signed")
        self.batch("unsigned")
        scheduled_scope._record(self.data, self.root / "batches/unsigned/jobs.json").unlink()
        def invent(_, request):
            self.assertEqual(["signed"], [row["job_id"] for row in request["jobs"]])
            return {"job_id": "unsigned", "strategy_id": "observe", "reason": "urgent"}
        self.assertFalse(self.serve(invent)["ok"])
        changed = json.loads(path.read_text())
        changed["jobs"][0]["opportunity"] = "different"
        path.write_text(json.dumps(changed))
        self.assertEqual([], self.serve(lambda *_: self.fail("unsigned job"))["jobs"])
        self.now = self.end
        self.assertEqual("window_closed", self.serve()["reason"])

    def test_local_candidate_can_fill_empty_window_and_is_not_reviewed_twice(self):
        candidate = self.root / "batches/candidates/example.json"
        candidate.parent.mkdir(parents=True)
        shutil.copyfile(Path(__file__).resolve().parents[1] / "examples/reply-growth-review.json", candidate)
        def choose(_, request):
            return {"candidate_id": request["candidates"][0]["candidate_id"],
                    "strategy_id": "x-active-discussion", "reason": "review the active conversation"}
        got = self.serve(choose)
        self.assertEqual("READY_FOR_HUMAN_REVIEW", got["last"]["review"])
        self.assertEqual([], self.serve()["candidates"])
        self.assertFalse((self.data / "ledger.jsonl").exists())

    def test_candidate_id_mistaken_for_job_does_not_crash_or_dispatch(self):
        candidate = self.root / "batches/candidates/example.json"
        candidate.parent.mkdir(parents=True)
        shutil.copyfile(Path(__file__).resolve().parents[1] / "examples/reply-growth-review.json", candidate)
        def hallucinate(_, request):
            return {"job_id": request["candidates"][0]["candidate_id"], "strategy_id": "observe",
                    "reason": "mistook a research candidate for an approved action"}
        got = self.serve(hallucinate)
        self.assertFalse(got["ok"])
        self.assertIn("outside current options", got["last"]["error"])
        self.assertEqual(0, got["executed"])

    def test_postmortem_attributes_only_receipts_from_selected_window(self):
        directory = self.data / "state/engagement-2026-12-04"
        directory.mkdir(parents=True)
        def receipt(jid):
            path = directory / ("wave-" + jid + ".json")
            path.write_text(json.dumps({"wave": jid, "scheduled_job_id": jid, "ok": True,
                                        "results": [{"channel": "x", "action": "reply", "result": "success"}]}))
            return str(path)
        selected, unrelated = receipt("chosen"), receipt("other")
        rows = [{"job_id": "chosen", "kind": "wave", "summary_path": selected},
                {"job_id": "different", "kind": "wave", "summary_path": unrelated},
                {"job_id": "empty", "kind": "wave", "summary_path": ""}]
        result = window_dispatch.wave_postmortems(self.data, rows, self.now)
        report, = result["night_reports"]
        self.assertEqual(["chosen"], [row["wave"] for row in report["receipts"]])
        self.assertEqual(1, report["totals"]["committed"])
        self.assertEqual(["different", "empty"], [row["job_id"] for row in result["missing_wave_receipts"]])

    def test_review_waits_for_requested_time_and_restart_reuses_record(self):
        spec = json.loads(self.file.read_text())
        review_at = self.end + dt.timedelta(minutes=10)
        spec["review_at"] = review_at.isoformat()
        self.file.write_text(json.dumps(spec))
        self.now = self.end
        self.assertEqual("waiting_for_review", self.serve()["reason"])
        self.now = review_at
        path = Path(self.serve()["postmortem"])
        first = path.read_bytes()
        self.now += dt.timedelta(minutes=2)
        self.assertEqual(str(path), self.serve()["postmortem"])
        self.assertEqual(first, path.read_bytes())

    def test_legacy_summary_with_flat_copy_counted_once(self):
        night = self.data / "state/engagement-2026-12-04"
        nested = night / "wave-story" / "name.json"
        nested.parent.mkdir(parents=True)
        nested.write_text(json.dumps({"wave": "story/name", "results": []}))
        self.assertEqual(("2026-12-04", [nested]), cycle_report._source_paths(self.data, ""))
        flat = night / "wave-signed.json"
        shutil.copyfile(nested, flat)
        self.assertEqual([flat], cycle_report.wave_files(night))

    def test_missing_metric_and_observed_zero_remain_distinct(self):
        result = reply_growth.measure_funnel({"new_followers": 0, "profile_visits": 2})
        self.assertIsNone(result["counts"]["first_value"])
        self.assertEqual(0, result["rates"]["follow_per_profile_visit"])
        self.assertIsNone(result["rates"]["profile_visit_per_impression"])
