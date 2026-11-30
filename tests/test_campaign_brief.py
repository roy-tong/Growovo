"""一句话简报的契约测试：默认值、时间窗、总量闭合、原创上限与作业配置。"""
import datetime as dt
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from core import campaign_brief, cycle_scheduler, output_strategy, scheduled_scope

BASE = Path(__file__).resolve().parents[1]
NOW = dt.datetime.fromisoformat("2026-11-30T11:39:00+08:00")
ONE_LINE = "帮我营销推广ovo"
FULL = ("用growovo的能力启动一个新的定时任务，目标是营销推广ovo的使用，并增长x的粉丝、"
        "github的star。时间从今天中午12点到明天早上8点。主要在x和github上。"
        "x的发送总量为480条，按总量目标拆解到每个波次。"
        "其中原创贴每个波次、每个产品最多1条。其余都为回帖和私信。")


class InterpretTests(unittest.TestCase):
    def test_one_line_fills_defaults(self):
        got = campaign_brief.interpret(ONE_LINE, now=NOW)
        self.assertEqual(["askovo", "growovo", "verovo"], got["products"]["ids"])
        self.assertEqual(["x", "github"], got["channels"])
        self.assertEqual("default", got["window"]["source"])
        self.assertEqual("2026-11-30T20:00:00+08:00", got["window"]["start"])
        self.assertEqual("2026-12-01T07:00:00+08:00", got["window"]["end"])
        self.assertEqual(11, got["volume"]["wave_count"])
        self.assertEqual(264, got["volume"]["x_total"])
        self.assertEqual(24, got["volume"]["per_wave_x"])
        self.assertEqual(1, got["constraints"]["max_originals_per_wave_per_product"])
        self.assertEqual(["followers", "stars"], got["metrics"])
        self.assertTrue(any(row["field"] == "window" for row in got["assumptions"]))
        self.assertTrue(any(row["field"] == "volume" for row in got["assumptions"]))

    def test_full_sentence_is_parsed(self):
        got = campaign_brief.interpret(FULL, now=NOW)
        self.assertEqual("2026-11-30T12:00:00+08:00", got["window"]["start"])
        self.assertEqual("2026-12-01T08:00:00+08:00", got["window"]["end"])
        self.assertEqual(20, got["volume"]["wave_count"])
        self.assertEqual(480, got["volume"]["x_total"])
        self.assertEqual(24, got["volume"]["per_wave_x"])
        self.assertEqual(60, got["volume"]["github_total"])
        self.assertEqual({"x/publish": 1, "x/reply": 6, "x/message": 1,
                          "github/reply": 1}, got["mix_per_product_per_wave"])
        self.assertEqual(["followers", "stars", "first_use"], got["metrics"])
        self.assertEqual("brief", got["constraints"]["originals_source"])

    def test_tonight_window(self):
        got = campaign_brief.interpret("今晚8点到明早7点推广 ovo", now=NOW)
        self.assertEqual("2026-11-30T20:00:00+08:00", got["window"]["start"])
        self.assertEqual("2026-12-01T07:00:00+08:00", got["window"]["end"])
        self.assertEqual(11, got["volume"]["wave_count"])

    def test_x_only_drops_github(self):
        got = campaign_brief.interpret("只在x上推广 ovo", now=NOW)
        self.assertEqual(["x"], got["channels"])
        self.assertEqual(0, got["mix_per_product_per_wave"]["github/reply"])
        self.assertEqual(0, got["volume"]["github_total"])

    def test_product_alias_does_not_match_family(self):
        got = campaign_brief.interpret("帮我推广 Growovo", now=NOW)
        self.assertEqual(["growovo"], got["products"]["ids"])
        self.assertEqual("brief", got["products"]["source"])

    def test_non_divisible_total_is_adjusted_explicitly(self):
        got = campaign_brief.interpret(FULL, now=NOW, total=481)
        adjustments = [row for row in got["assumptions"] if row["source"] == "adjustment"]
        self.assertTrue(adjustments)
        self.assertEqual(480, got["volume"]["x_total"])
        self.assertEqual(24, got["volume"]["per_wave_x"])

    def test_daily_quota_blocks_oversized_total(self):
        with tempfile.TemporaryDirectory() as tmp:
            policies = Path(tmp) / "policies"
            policies.mkdir()
            (policies / "account-quotas.json").write_text(json.dumps({
                "version": 1,
                "accounts": [{"platform": "x", "handle": "@elliwoodtong",
                              "daily_caps": {"publish": 100},
                              "shared_daily_caps": [{"actions": ["publish", "reply"],
                                                     "cap": 100}]}],
            }), encoding="utf-8")
            with self.assertRaises(campaign_brief.BriefError) as ctx:
                campaign_brief.interpret(FULL, now=NOW, data_dir=tmp)
            self.assertIn("超过账号日额度", str(ctx.exception))


class PlanTests(unittest.TestCase):
    def _plan(self, **kwargs):
        got = campaign_brief.interpret(FULL, now=NOW, **kwargs)
        catalog = campaign_brief.load_catalog("", data_dir=BASE / "data")
        return got, campaign_brief.compile_plan(campaign_brief.build_campaign(got, catalog))

    def test_total_closes_and_originals_are_capped(self):
        got, plan = self._plan()
        self.assertEqual({"x": 480, "github": 60}, plan["campaign"]["totals"])
        self.assertEqual({"x/publish": 60, "x/reply": 360, "x/message": 60,
                          "github/reply": 60}, plan["campaign"]["by_action"])
        self.assertEqual(3, plan["campaign"]["max_originals_per_wave"])
        self.assertEqual(20, len(plan["waves"]))
        for wave in plan["waves"]:
            for product_id, mix in wave["allocations"].items():
                self.assertLessEqual(mix["x/publish"], 1, product_id)
                self.assertEqual(8, sum(value for key, value in mix.items()
                                        if key.startswith("x/")))
        self.assertEqual([], output_strategy.lint_strategy(plan))

    def test_jobs_bind_strategy_and_waves(self):
        got, plan = self._plan()
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir()
            out = Path(tmp) / "out"
            jobs = campaign_brief.build_jobs(
                plan, jobs_path=out / "jobs.json", strategy_path=out / "execution-plan.json",
                accounts={"x": "@elliwoodtong", "github": "roy-tong"}, channels=["x", "github"],
                data_dir=data_dir)
            out.mkdir(parents=True, exist_ok=True)
            (out / "execution-plan.json").write_text(
                json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            config = out / "jobs.json"
            config.write_text(json.dumps(jobs, ensure_ascii=False), encoding="utf-8")
            loaded = cycle_scheduler._load_config(config)
            binding = scheduled_scope.strategy_binding(config, loaded["jobs"][0])
            self.assertEqual(plan["strategy_sha256"], binding["sha256"])
            self.assertEqual([], binding["item_ids"])
        self.assertEqual(20, len(jobs["jobs"]))
        self.assertEqual("DRAFT_NOT_ARMED", jobs["plan_status"])
        self.assertEqual(plan["strategy_sha256"], jobs["strategy_sha256"])
        self.assertEqual([0, 19], [jobs["jobs"][0]["slot"], jobs["jobs"][-1]["slot"]])
        self.assertEqual({"x/publish": 3, "x/reply": 18, "x/message": 3,
                          "github/reply": 3}, jobs["jobs"][0]["targets"])
        self.assertEqual(["x", "github"], jobs["jobs"][0]["allowed_channels"])

    def test_run_writes_reviewable_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir()
            out = Path(tmp) / "brief"
            payload = campaign_brief.run(FULL, data_dir=data_dir, out=str(out), now=NOW.isoformat())
            try:
                for name in ("brief.json", "campaign.json", "execution-plan.json",
                             "execution-plan.md", "brief.md", "jobs.json"):
                    self.assertTrue((out / name).is_file(), name)
                self.assertIn("480 条", payload["markdown"])
                self.assertEqual("needs_preparation", payload["gates"]["supply"]["status"])
                self.assertEqual(540, payload["gates"]["supply"]["required_items"])
                self.assertFalse(payload["gates"]["started"]["claim_started"])
                with self.assertRaises(campaign_brief.BriefError):
                    campaign_brief.run(FULL, data_dir=data_dir, out=str(out), now=NOW.isoformat())
                campaign_brief.run(FULL, data_dir=data_dir, out=str(out), now=NOW.isoformat(),
                                   force=True)
            finally:
                pass

    def test_generated_jobs_load_in_scheduler(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir()
            out = Path(tmp) / "brief"
            campaign_brief.run(FULL, data_dir=data_dir, out=str(out), now=NOW.isoformat())
            settings = cycle_scheduler._load_config(out / "jobs.json")
            self.assertEqual(20, len(settings["jobs"]))
            self.assertEqual("execution-plan.json", settings["strategy"])


class CliTests(unittest.TestCase):
    def test_cli_brief(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "brief"
            result = subprocess.run(
                [sys.executable, "mkt.py", "brief", FULL, "--now", NOW.isoformat(),
                 "--out", str(out)],
                cwd=BASE, capture_output=True, text=True, timeout=120)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertIn("X 总量 | 480 条", result.stdout)
            self.assertTrue((out / "jobs.json").is_file())


if __name__ == "__main__":
    unittest.main()
