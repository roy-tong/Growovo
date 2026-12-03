#!/usr/bin/env python3
"""策略单源：一份文件定值，代码只留结构、缺省和事故下限。

守的是四件事：

1. 文件写了的键以文件为准，没写的键逐个进 `defaulted`——不再有"文件少写一个键
   就静默继承代码值、报告里看不出来"的形态。
2. 文件写出比事故教训更激进的节奏（X 的 `min_gap_sec: 30`）会被抬到下限，
   记进 `floors_applied`；作业级 `policy_overrides` 是 Owner 对单个作业签的
   例外，不抬——这条边界单独锁住，免得哪天被"顺手统一"。
3. 来源哈希分两个：`file_sha256` 是这一波读到的配置文件，`effective_sha256`
   是合并结果。升级代码不该让人误以为配置变了，反之亦然。
4. 配置之间自相矛盾（每波目标多于每波上限、间隔与小时额度不可能同时成立）
   必须出事实，而不是等排程时少排几条、看起来像缺货。
"""
import datetime as dt
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import engagement_cycle as cycle
from core import policy_source, scheduled_scope
from core.ledger import Ledger


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class PolicySourceTest(unittest.TestCase):
    def setUp(self):
        cycle._WARNED_POLICY_LOADS.clear()  # noqa: SLF001

    def _data(self, tmp, payload=None, text=None):
        data = Path(tmp)
        (data / "policies").mkdir(exist_ok=True)
        if payload is not None or text is not None:
            (data / "policies" / "engagement-cycle.json").write_text(
                text if text is not None else json.dumps(payload), encoding="utf-8")
        return data

    def test_file_values_win_and_defaults_are_named_one_by_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = self._data(tmp, {"platforms": {"x": {"publish": {
                "min_gap_sec": 300, "per_hour": 12}}}})
            loaded = policy_source.load(data)
        policy, report = loaded["policy"], loaded["report"]
        self.assertEqual(12, policy["platforms"]["x"]["publish"]["per_hour"])
        self.assertNotIn("platforms.x.publish.per_hour", report["defaulted"])
        # 文件没写的键必须点名，不能假装它们也是配置值。
        self.assertIn("window.start_hour", report["defaulted"])
        self.assertTrue(report["plan"]["defaults"])
        self.assertFalse(report["defaults"])
        self.assertEqual("ok", report["status"])

    def test_a_missing_file_is_declared_not_pretended(self):
        with tempfile.TemporaryDirectory() as tmp:
            loaded = policy_source.load(self._data(tmp))
        self.assertEqual("missing", loaded["report"]["status"])
        self.assertTrue(loaded["report"]["defaults"])
        self.assertEqual("", loaded["report"]["file_sha256"])
        self.assertEqual(cycle.DEFAULT_POLICY["interleave"]["priority"],
                         loaded["policy"]["interleave"]["priority"])

    def test_task_parameters_belong_to_the_plan_not_the_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = self._data(tmp, {"version": 1,
                                    "supply": {"wave_targets": {"x/publish": 99}},
                                    "interleave": {"max_actions_per_wave": 99},
                                    "window": {"waves_per_night": 99}})
            (data / "plans").mkdir(exist_ok=True)
            (data / "plans" / "engagement-plan.json").write_text(json.dumps({
                "schema": "growovo.engagement-plan/1", "version": 1,
                "plan_id": "fixture", "waves_per_night": 2,
                "max_actions_per_wave": 3,
                "wave_targets": {"x/publish": 1},
            }), encoding="utf-8")
            loaded = policy_source.load(data)
        self.assertEqual({"x/publish": 1}, loaded["plan"]["wave_targets"])
        self.assertEqual(2, loaded["plan"]["waves_per_night"])
        self.assertEqual(3, loaded["plan"]["max_actions_per_wave"])
        self.assertNotIn("wave_targets", loaded["policy"]["supply"])
        self.assertNotIn("max_actions_per_wave", loaded["policy"]["interleave"])
        self.assertNotIn("waves_per_night", loaded["policy"]["window"])
        self.assertEqual("ok", loaded["report"]["plan"]["status"])
        self.assertTrue(loaded["report"]["plan"]["legacy_from_policy"])

    def test_a_broken_file_falls_back_and_says_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            loaded = policy_source.load(self._data(tmp, text='{"platforms": {"x"'))
        self.assertEqual("invalid", loaded["report"]["status"])
        self.assertTrue(loaded["report"]["defaults"])
        self.assertTrue(loaded["report"]["error"])
        self.assertEqual(cycle.DEFAULT_POLICY["platforms"], loaded["policy"]["platforms"])

    def test_a_wrong_typed_section_is_refused_but_the_rest_still_loads(self):
        with tempfile.TemporaryDirectory() as tmp:
            loaded = policy_source.load(self._data(tmp, {
                "platforms": [1, 2], "interleave": {"max_actions_per_wave": 40}}))
        report = loaded["report"]
        self.assertEqual([{"key": "platforms", "expected": "dict", "got": "list"}],
                         report["invalid_sections"])
        self.assertEqual(cycle.DEFAULT_POLICY["platforms"], loaded["policy"]["platforms"])
        self.assertEqual(40, loaded["plan"]["max_actions_per_wave"])
        self.assertNotIn("max_actions_per_wave", loaded["policy"]["interleave"])

    def test_a_file_without_the_core_sections_is_incomplete_not_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            loaded = policy_source.load(self._data(tmp, {"bridge": {"session": "x"}}))
        self.assertFalse(loaded["report"]["complete"])
        self.assertEqual(["platforms", "interleave", "supply"],
                         loaded["report"]["missing_sections"])

    def test_a_file_without_a_version_cannot_be_pinned(self):
        with tempfile.TemporaryDirectory() as tmp:
            unversioned = policy_source.load(self._data(tmp, {"bridge": {"session": "a"}}))
        self.assertIn("POLICY_VERSION_MISSING",
                      [row["code"] for row in unversioned["report"]["self_check"]])
        with tempfile.TemporaryDirectory() as tmp:
            versioned = policy_source.load(self._data(
                tmp, {"version": 2, "bridge": {"session": "a"}}))
        self.assertEqual(2, versioned["report"]["version"])
        self.assertNotIn("POLICY_VERSION_MISSING",
                         [row["code"] for row in versioned["report"]["self_check"]])

    def test_the_two_hashes_answer_different_questions(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = self._data(tmp, {"platforms": {"x": {"publish": {"min_gap_sec": 300}}}})
            first = policy_source.load(data)["report"]
            (data / "policies" / "engagement-cycle.json").write_text(
                json.dumps({"platforms": {"x": {"publish": {"min_gap_sec": 600}}}}),
                encoding="utf-8")
            second = policy_source.load(data)["report"]
        self.assertNotEqual(first["file_sha256"], second["file_sha256"])
        self.assertNotEqual(first["effective_sha256"], second["effective_sha256"])
        with tempfile.TemporaryDirectory() as tmp:
            data = self._data(tmp, text='{"bridge": {"session": "a"}}')
            report = policy_source.report(data)
        self.assertEqual(_sha('{"bridge": {"session": "a"}}'), report["file_sha256"])


class FloorsTest(unittest.TestCase):
    def setUp(self):
        cycle._WARNED_POLICY_LOADS.clear()  # noqa: SLF001

    def _data(self, tmp, payload):
        data = Path(tmp)
        (data / "policies").mkdir()
        (data / "policies" / "engagement-cycle.json").write_text(
            json.dumps(payload), encoding="utf-8")
        return data

    def test_a_policy_file_below_the_429_floor_is_raised_and_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = self._data(tmp, {"platforms": {"x": {
                "publish": {"min_gap_sec": 30}, "reply": {"min_gap_sec": 15}}}})
            loaded = policy_source.load(data)
        policy, report = loaded["policy"], loaded["report"]
        self.assertEqual(300, policy["platforms"]["x"]["publish"]["min_gap_sec"])
        self.assertEqual(120, policy["platforms"]["x"]["reply"]["min_gap_sec"])
        self.assertEqual(["platforms.x.publish.min_gap_sec",
                          "platforms.x.reply.min_gap_sec"],
                         [row["key"] for row in report["floors_applied"]])
        self.assertEqual(30, report["floors_applied"][0]["was"])

    def test_a_policy_file_above_the_floor_is_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = self._data(tmp, {"platforms": {"x": {"publish": {"min_gap_sec": 900}}}})
            loaded = policy_source.load(data)
        self.assertEqual(900, loaded["policy"]["platforms"]["x"]["publish"]["min_gap_sec"])
        self.assertEqual([], loaded["report"]["floors_applied"])

    def test_a_signed_job_override_stays_an_explicit_exception(self):
        """Owner 对单个作业签的例外不受长期策略下限约束，这是有意的边界。

        依据是同一条：`policy_overrides` 随队列内容、账号、窗口绑进审批记录，
        并且 signed immediate window 要靠它跑完一批链接贴。若在这里也抬到下限，
        审批预览与执行会一起变成 1 条，Owner 签的内容被静默改小。
        """
        with tempfile.TemporaryDirectory() as tmp:
            data = self._data(tmp, {"bridge": {"session": "x"}})
            token = scheduled_scope._active.set(  # noqa: SLF001
                {"policy_overrides": {"platforms": {"x": {"publish": {"min_gap_sec": 30}}}}})
            try:
                policy = scheduled_scope.effective_policy(data)
            finally:
                scheduled_scope._active.reset(token)  # noqa: SLF001
        self.assertEqual(30, policy["platforms"]["x"]["publish"]["min_gap_sec"])


class SelfCheckTest(unittest.TestCase):
    def test_targets_above_the_wave_cap_are_a_fact(self):
        policy = json.loads(json.dumps(cycle.DEFAULT_POLICY))
        # 与 2026-11-30 线上策略文件同形：5+41+15+0 = 61 > 54。
        policy["supply"]["wave_targets"] = {"x/publish": 5, "x/reply": 41,
                                            "github/reply": 15, "discord/publish": 0}
        facts = policy_source.self_check(policy)
        # 41 条/波的 x/reply 目标在 9 小时窗口内也超出 20 条/小时产能：
        # 两个事实都要出现，不能只报上限、不报目标不可达。
        self.assertEqual(["WAVE_TARGETS_EXCEED_CAP", "TARGET_UNREACHABLE"],
                         [row["code"] for row in facts])
        self.assertIn("61", facts[0]["fact"])
        self.assertIn("x/reply", facts[1]["fact"])

    def test_a_gap_that_makes_per_hour_impossible_is_a_fact(self):
        policy = json.loads(json.dumps(cycle.DEFAULT_POLICY))
        policy["platforms"]["x"]["publish"]["per_hour"] = 20
        facts = policy_source.self_check(policy)
        self.assertIn("MIN_GAP_EXCEEDS_HOURLY_CAP", [row["code"] for row in facts])

    def test_plan_feasibility_flags_target_above_capacity(self):
        """方案里的模拟：20 条/小时、360 秒间隔、3 小时窗口、每夜目标 60。"""
        policy = json.loads(json.dumps(cycle.DEFAULT_POLICY))
        policy["window"] = {"start_hour": 22, "end_hour": 1, "waves_per_night": 1}
        policy["platforms"] = {"x": {"publish": {"min_gap_sec": 360, "per_hour": 20,
                                                 "per_night": 500}}}
        policy["supply"]["wave_targets"] = {"x/publish": 60}
        plan = policy_source.feasibility(policy)
        self.assertFalse(plan["feasible"])
        row = plan["actions"]["x/publish"]
        self.assertEqual(30.0, row["nightly_capacity"])
        self.assertEqual(60, row["nightly_target"])
        self.assertEqual(30.0, row["gap"])
        self.assertEqual(0.5, row["coverage"])
        facts = policy_source.self_check(policy)
        self.assertIn("TARGET_UNREACHABLE", [item["code"] for item in facts])

    def test_plan_feasibility_accepts_a_reachable_target(self):
        plan = policy_source.feasibility(cycle.DEFAULT_POLICY)
        self.assertTrue(plan["feasible"])
        self.assertEqual([], plan["gaps"])

    def test_exactly_feasible_pacing_is_not_flagged(self):
        policy = json.loads(json.dumps(cycle.DEFAULT_POLICY))
        policy["platforms"]["x"]["publish"].update({"min_gap_sec": 300, "per_hour": 12})
        self.assertEqual([], policy_source.self_check(policy))

    def test_the_shipped_defaults_are_self_consistent(self):
        self.assertEqual([], policy_source.self_check(cycle.DEFAULT_POLICY))


class WaveBudgetTest(unittest.TestCase):
    """单波预算：`window.budget_sec` 原来只写在策略文件里，没人读。

    真上限一直是 CLI 的 3000 秒缺省，一波排到 25–30 条就撞 `wave_budget`，
    把 `max_actions_per_wave` 抬到 61 也到不了。接上以后只有两种情况：显式给的
    正数（签名作业绑进审批的那个）优先，其余取策略文件。
    """

    def test_an_explicit_budget_wins_over_the_policy(self):
        """签名作业把 min(budget_sec, expire_after_sec) 绑进了审批，不能被文件改大。"""
        self.assertEqual(1200, policy_source.wave_budget_sec(
            {"window": {"budget_sec": 3600}}, 1200))

    def test_zero_means_the_policy_window(self):
        self.assertEqual(3600, policy_source.wave_budget_sec(
            {"window": {"budget_sec": 3600}}, 0))
        self.assertEqual(3600, policy_source.wave_budget_sec(
            {"window": {"budget_sec": 3600}}))

    def test_no_policy_value_or_garbage_falls_back_to_the_old_default(self):
        self.assertEqual(3000, policy_source.wave_budget_sec({}))
        self.assertEqual(3000, policy_source.wave_budget_sec(None))
        self.assertEqual(3000, policy_source.wave_budget_sec({"window": {}}))
        self.assertEqual(3000, policy_source.wave_budget_sec(
            {"window": {"budget_sec": "一小时"}}))
        self.assertEqual(3000, policy_source.wave_budget_sec({"window": {"budget_sec": 0}}))

    def test_the_shipped_default_carries_a_budget_so_it_is_not_invisible(self):
        self.assertEqual(3000, cycle.DEFAULT_POLICY["window"]["budget_sec"])

    def test_plan_with_a_zero_budget_reads_the_policy_window(self):
        """CLI 传 0 时，每波上限才真的由策略文件决定。"""
        policy = json.loads(json.dumps(cycle.DEFAULT_POLICY))
        policy["platforms"]["x"]["reply"]["min_gap_sec"] = 90
        policy["window"]["budget_sec"] = 100
        rows = [{"channel": "x", "action": "reply",
                 "target": "https://x.com/a/status/%d" % i, "text": "t",
                 "their_text": "peer", "actor": "u%d" % i, "source": "queue"}
                for i in range(3)]
        now = dt.datetime(2026, 11, 20, 22, 5, tzinfo=dt.timezone(dt.timedelta(hours=8)))
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "ledger.jsonl")
            from_policy = cycle.plan(rows, policy, ledger=ledger, now=now, budget_sec=0)
            explicit = cycle.plan(rows, policy, ledger=ledger, now=now, budget_sec=3000)
        self.assertEqual(2, len(from_policy["scheduled"]))
        self.assertEqual(["wave_budget"], [s["reason"] for s in from_policy["skipped"]])
        self.assertEqual(3, len(explicit["scheduled"]))


class SmokeWatchesTheFloorsTest(unittest.TestCase):
    def test_smoke_checks_the_floor_not_a_frozen_number(self):
        """自检原来写死 `channel_gap("x") == 90`，缺省抬到 300 后静默失真。"""
        self.assertTrue(cycle.smoke()["ok"])
        original = cycle.FLOORS
        try:
            cycle.FLOORS = dict(original, **{"platforms.x.publish.min_gap_sec": 3600})
            self.assertFalse(cycle.smoke()["checks"]["x_gap"])
        finally:
            cycle.FLOORS = original


if __name__ == "__main__":
    unittest.main()
