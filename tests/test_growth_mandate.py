import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from core import growth_mandate


ROOT = Path(__file__).resolve().parents[1]
MKT = ROOT / "mkt.py"


class GrowthMandateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name) / "data"
        self.data.mkdir()
        self.repo = Path(self.tmp.name) / "repo"
        self.repo.mkdir()
        (self.repo / "README.md").write_text(
            "# OVO\n\nProfessional managed growth for agent-era products.\n\n"
            "```bash\npython3 mkt.py demo\n```\n",
            encoding="utf-8")
        (self.repo / "AGENTS.md").write_text("rules", encoding="utf-8")
        (self.repo / "llms.txt").write_text("docs", encoding="utf-8")

    def delegate(self):
        return growth_mandate.delegate(
            self.data,
            objective="持续获得真实用户并减少负责人的日常运营劳动",
            repo_path=self.repo,
            slug="owner/ovo",
            channels=["github"],
            human_minutes=30,
            mode="ongoing",
            success_criteria=["获得真实试用", "解决首次使用障碍"],
            authorization_ref="owner-grant-1",
            budget_ref="budget-1",
            reporting={"cadence": "weekly"},
            by="owner",
        )

    def test_delegate_reuses_growth_service_and_persists_business_mandate(self):
        report = self.delegate()
        self.assertEqual("growovo.business-status/1", report["schema"])
        self.assertEqual("ongoing", report["mandate"]["mode"])
        self.assertEqual("owner-grant-1", report["mandate"]["authorization_ref"])
        self.assertEqual("weekly", report["mandate"]["reporting"]["cadence"])
        self.assertEqual(["github"], report["mandate"]["channels"])
        service_id = report["service_id"]
        stored = growth_mandate._service(self.data, service_id)
        self.assertEqual("growovo.growth-service/1", stored["schema"])
        self.assertEqual(service_id, stored["business_mandate"]["service_id"])
        self.assertEqual("持续获得真实用户并减少负责人的日常运营劳动",
                         stored["business_mandate"]["objective"])
        self.assertEqual("diagnose-product", report["next_action"]["technical_action"])

    def test_same_objective_reuses_the_existing_long_running_service(self):
        first = self.delegate()
        time.sleep(1.05)
        second = self.delegate()
        self.assertEqual(first["service_id"], second["service_id"])
        services = list((self.data / "state" / "growth-services").glob("*.json"))
        self.assertEqual(1, len(services))

    def test_local_repositories_without_slug_do_not_share_a_mandate(self):
        second_repo = Path(self.tmp.name) / "second"
        shutil.copytree(self.repo, second_repo)
        first = self.delegate()
        second = growth_mandate.delegate(
            self.data,
            objective="持续获得真实用户并减少负责人的日常运营劳动",
            repo_path=second_repo, channels=["github"], human_minutes=30,
            mode="ongoing", success_criteria=["获得真实试用", "解决首次使用障碍"],
            authorization_ref="owner-grant-1", budget_ref="budget-1",
            reporting={"cadence": "weekly"}, by="owner")
        self.assertNotEqual(first["service_id"], second["service_id"])

    def test_business_text_leads_with_business_result_not_internal_state(self):
        report = self.delegate()
        text = growth_mandate.render(report)
        self.assertIn("# 增长业务委托", text)
        self.assertIn("持续获得真实用户", text)
        self.assertIn("专业判断", text)
        self.assertIn("下一步", text)
        self.assertNotIn("diagnose-product", text)
        self.assertNotIn("growovo.growth-service", text)

    def test_advance_completes_only_the_professional_diagnosis_step(self):
        report = self.delegate()
        advanced = growth_mandate.advance(self.data, report["service_id"], by="owner")
        self.assertEqual("waiting_measurement", advanced["status"])
        self.assertEqual("measurement_gap", advanced["diagnosis"]["primary_bottleneck"])
        self.assertEqual("baseline-observe", advanced["next_action"]["technical_action"])
        self.assertTrue(advanced["advanced"])
        self.assertIn("专业诊断", advanced["achieved"][0])
        stored = growth_mandate._service(self.data, report["service_id"])
        action = next(row for row in stored["actions"] if row["id"] == "diagnose-product")
        self.assertEqual("completed", action["status"])
        self.assertEqual(0, stored["metrics"]["human_minutes_total"])
        ledger = self.data / "ledger.jsonl"
        self.assertFalse(ledger.exists(), "advance must not perform an external write")

    def test_repeated_advance_does_not_complete_another_action(self):
        report = self.delegate()
        growth_mandate.advance(self.data, report["service_id"], by="owner")
        again = growth_mandate.advance(self.data, report["service_id"], by="owner")
        self.assertEqual([], again["advanced"])
        stored = growth_mandate._service(self.data, report["service_id"])
        self.assertEqual(1, stored["metrics"]["accepted_tasks"])

    def test_advance_wakes_host_adapter_but_does_not_execute_without_named_owner(self):
        report = self.delegate()
        script = Path(self.tmp.name) / "host.py"
        script.write_text(
            "import json, os, sys\n"
            "json.load(open(sys.argv[1]))\n"
            "proposal = {'schema': 'growovo.growth-cycle-proposal/1',\n"
            "  'producer_id': 'fixture-host@1', 'proposals': [{'proposal_id': 'p1',\n"
            "  'action_class': 'observe', 'action_id': 'baseline-observe',\n"
            "  'rationale': 'collect the missing baseline'}]}\n"
            "json.dump(proposal, open(os.path.join(sys.argv[2], 'proposal.json'), 'w'))\n",
            encoding="utf-8")
        adapter = Path(self.tmp.name) / "adapter.json"
        adapter.write_text(json.dumps({
            "schema": "growovo.host-adapter/1", "adapter_id": "fixture-host",
            "version": "1", "producer_id": "fixture-host@1",
            "argv": [sys.executable, str(script), "{request}", "{workspace}"],
            "timeout_seconds": 10,
            "authorization": {"authorized_by": "owner", "scope": "growth_cycle_proposal"},
        }), encoding="utf-8")
        advanced = growth_mandate.advance(
            self.data, report["service_id"], by="owner", host_adapter=adapter)
        self.assertEqual("proposed", advanced["technical"]["cycle"]["status"])
        self.assertEqual([], advanced["technical"]["cycle"]["executions"])
        self.assertTrue(advanced["decision_required"])
        self.assertFalse((self.data / "ledger.jsonl").exists())

    def test_delegate_refuses_an_empty_objective_before_creating_a_service(self):
        with self.assertRaisesRegex(ValueError, "objective"):
            growth_mandate.delegate(
                self.data, objective=" ", repo_path=self.repo, by="owner")
        self.assertFalse((self.data / "state" / "growth-services").exists())

    def test_cli_delegates_advances_and_renders_business_first(self):
        env = dict(os.environ, MKT_HOME=str(self.data))
        delegated = subprocess.run(
            [sys.executable, str(MKT), "growth", "delegate",
             "--objective", "持续获得真实用户", "--repo", str(self.repo),
             "--slug", "owner/ovo", "--channel", "github", "--by", "owner", "--json"],
            cwd=ROOT, env=env, text=True, capture_output=True)
        self.assertEqual(0, delegated.returncode, delegated.stdout + delegated.stderr)
        payload = json.loads(delegated.stdout)
        service_id = payload["service_id"]
        advanced = subprocess.run(
            [sys.executable, str(MKT), "growth", "advance", service_id,
             "--by", "owner", "--json"],
            cwd=ROOT, env=env, text=True, capture_output=True)
        self.assertEqual(0, advanced.returncode, advanced.stdout + advanced.stderr)
        self.assertEqual("baseline-observe", json.loads(advanced.stdout)["next_action"]["technical_action"])
        human = subprocess.run(
            [sys.executable, str(MKT), "growth", "business", service_id],
            cwd=ROOT, env=env, text=True, capture_output=True)
        self.assertEqual(0, human.returncode, human.stdout + human.stderr)
        self.assertIn("# 增长业务委托", human.stdout)
        self.assertNotIn("baseline-observe", human.stdout)


if __name__ == "__main__":
    unittest.main()
