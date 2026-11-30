"""目标路由的契约测试：形态随目标变化，只有明确窗口+总量才排 campaign。"""
import datetime as dt
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from core import brief_route, campaign_brief

BASE = Path(__file__).resolve().parents[1]
NOW = "2026-11-30T11:39:00+08:00"
CURRENT = dt.datetime.fromisoformat(NOW)
FULL = ("用growovo的能力启动一个新的定时任务，目标是营销推广ovo的使用，并增长x的粉丝、"
        "github的star。时间从今天中午12点到明天早上8点。主要在x和github上。"
        "x的发送总量为480条，按总量目标拆解到每个波次。"
        "其中原创贴每个波次、每个产品最多1条。其余都为回帖和私信。")


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.catalog = campaign_brief.load_catalog("", data_dir=BASE / "data")
        self.patterns = brief_route.load_patterns(data_dir=BASE / "data")

    def decide(self, text, **kwargs):
        return brief_route.route(text, now=CURRENT, patterns=self.patterns,
                                 catalog=self.catalog, **kwargs)

    def test_vague_marketing_routes_to_engagement(self):
        got = self.decide("帮我营销推广ovo")
        self.assertEqual("audience", got["goal"]["id"])
        self.assertEqual("community_engagement", got["shape"]["id"])
        self.assertFalse(got["explicit"]["volume"])

    def test_validation_routes_to_research(self):
        got = self.decide("帮我验证这个需求是否真实")
        self.assertEqual("validate_demand", got["goal"]["id"])
        self.assertEqual("research", got["shape"]["id"])

    def test_seed_users_route_to_targeted_outreach(self):
        for text in ("帮我找前20个种子用户", "帮我找第一批用户", "帮我做一次冷邮件外联"):
            got = self.decide(text)
            self.assertEqual("first_users", got["goal"]["id"], text)
            self.assertEqual("targeted_outreach", got["shape"]["id"], text)

    def test_followers_route_to_engagement(self):
        got = self.decide("帮我涨X粉丝")
        self.assertEqual("audience", got["goal"]["id"])
        self.assertEqual("community_engagement", got["shape"]["id"])

    def test_explicit_window_and_total_route_to_campaign(self):
        got = self.decide(FULL)
        self.assertEqual("campaign", got["shape"]["id"])
        self.assertTrue(got["explicit"]["volume"])
        self.assertTrue(got["explicit"]["window"])

    def test_explicit_goal_and_shape_override_brief(self):
        got = self.decide("帮我营销推广ovo", goal="validate_demand")
        self.assertEqual("research", got["shape"]["id"])
        got = self.decide("帮我营销推广ovo", shape="targeted_outreach")
        self.assertEqual("targeted_outreach", got["shape"]["id"])

    def test_patterns_are_grounded_and_bounded(self):
        self.assertEqual(580, self.patterns["source"]["posts_read"])
        self.assertIn("不是流行率", self.patterns["method"])
        self.assertTrue(self.patterns["source"]["url"].startswith("https://"))


class PlanShapeTests(unittest.TestCase):
    def run_shape(self, text, **kwargs):
        tmp = tempfile.mkdtemp()
        payload = brief_route.run(text, data_dir=Path(tmp) / "data",
                                  now=NOW, out=Path(tmp) / "out", **kwargs)
        return payload, Path(payload["out"])

    def test_research_plan_has_no_jobs(self):
        payload, out = self.run_shape("帮我验证这个需求是否真实", products="askovo")
        self.assertEqual("research", payload["route"]["shape"]["id"])
        self.assertTrue((out / "plan.md").is_file())
        self.assertFalse((out / "jobs.json").exists())
        self.assertTrue(payload["plan"]["questions"])
        self.assertIn("继续", payload["markdown"])

    def test_outreach_plan_is_small_batch(self):
        payload, out = self.run_shape("帮我找前20个种子用户", products="askovo")
        self.assertEqual("targeted_outreach", payload["route"]["shape"]["id"])
        self.assertFalse((out / "jobs.json").exists())
        self.assertEqual(30, payload["plan"]["pool"]["target"])
        self.assertEqual(6, payload["plan"]["pool"]["daily"])
        self.assertIn("不群发", payload["markdown"])

    def test_engagement_uses_daily_waves_without_dms(self):
        payload, out = self.run_shape("帮我营销推广ovo")
        self.assertEqual("community_engagement", payload["route"]["shape"]["id"])
        self.assertEqual(7, len(payload["jobs"]["jobs"]))
        self.assertEqual(24, payload["plan"]["campaign"]["wave_interval_hours"])
        self.assertEqual({"x": 147, "github": 21}, payload["plan"]["campaign"]["totals"])
        self.assertEqual(0, payload["jobs"]["jobs"][0]["targets"].get("x/message", 0))
        starts = [job["at"] for job in payload["jobs"]["jobs"]]
        self.assertEqual("2026-11-30T20:00:00+08:00", starts[0])
        self.assertEqual("2026-12-06T20:00:00+08:00", starts[-1])

    def test_engagement_with_dms_adds_one_per_product_per_day(self):
        payload, out = self.run_shape("帮我营销推广ovo，可以发私信", shape="community_engagement")
        self.assertEqual({"x": 168, "github": 21}, payload["plan"]["campaign"]["totals"])
        self.assertEqual(3, payload["jobs"]["jobs"][0]["targets"]["x/message"])

    def test_campaign_keeps_hourly_waves_and_total(self):
        payload, out = self.run_shape(FULL)
        self.assertEqual("campaign", payload["route"]["shape"]["id"])
        self.assertEqual(20, len(payload["jobs"]["jobs"]))
        self.assertEqual(1, payload["plan"]["campaign"]["wave_interval_hours"])
        self.assertEqual({"x": 480, "github": 60}, payload["plan"]["campaign"]["totals"])


class CliRouteTests(unittest.TestCase):
    def test_cli_research_does_not_create_jobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            result = subprocess.run(
                [sys.executable, "mkt.py", "brief", "帮我验证这个需求是否真实",
                 "--products", "askovo", "--now", NOW, "--out", str(out)],
                cwd=BASE, capture_output=True, text=True, timeout=120)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertIn("执行计划：验证需求", result.stdout)
            self.assertFalse((out / "jobs.json").exists())

    def test_cli_goal_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            result = subprocess.run(
                [sys.executable, "mkt.py", "brief", "帮我营销推广ovo",
                 "--goal", "first_users", "--now", NOW, "--out", str(out)],
                cwd=BASE, capture_output=True, text=True, timeout=120)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertIn("执行计划：找到第一批用户", result.stdout)


if __name__ == "__main__":
    unittest.main()
