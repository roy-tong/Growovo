#!/usr/bin/env python3
"""G-01：搜索策略跟着产品事实走，不跟着代码里的领域常量走。

2026-11-30 复审指出的问题：`supply_mine` 把 GitHub topics、X 查询串和「相关性
特征」写成了 Verovo 的 AI 成本场景常量，产品一换领域（摄影软件、3D 打印、开源
数据库），挖掘器仍然只会在 AI 账单话题里找机会——发现能力被锁死在一个领域。

用例全部离线：临时目录 + 假事实包 + 假搜索函数，不碰网络、gh CLI 或真实账号。
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import supply_mine  # noqa: E402
from core import supply_strategy  # noqa: E402

REPO_DATA = ROOT / "data"
NOW = dt.datetime(2026, 11, 21, 12, 0)


def facts(name: str, keywords, tags=("founders",), value_events=("首屏留存",)) -> dict:
    return {
        "product": {"name": name, "what": "%s 的产品说明" % name,
                    "keywords": list(keywords)},
        "icp": [{"hypothesis": "一个很长的假设句，不该被当成搜索词：我们希望每个团队都能"
                              "在预算内买到想要的工具并持续复盘结果。",
                 "tags": list(tags)}],
        "value_events": [{"name": item} for item in value_events],
    }


class Workspace:
    """临时工作区：只放 family-facts 和（可选的）策略文件。"""

    def __init__(self, fact_pack=None, policy=None):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        (self.data / "policies").mkdir()
        if fact_pack is not None:
            (self.data / "family-facts.json").write_text(
                json.dumps(fact_pack, ensure_ascii=False), encoding="utf-8")
        if policy is not None:
            (self.data / "policies" / "supply-strategy.json").write_text(
                json.dumps(policy, ensure_ascii=False), encoding="utf-8")

    def close(self):
        self.tmp.cleanup()


class DerivedStrategyFollowsTheProduct(unittest.TestCase):
    """三个非 AI 成本领域：派生的搜索词必须落在自己的领域里。"""

    DOMAINS = (
        ("lightroom 替代", ("raw photo editor", "color grading", "tethered capture")),
        ("3d 打印农场", ("slicer settings", "filament drying", "print farm queue")),
        ("timescale 替代", ("time series database", "retention policy", "query planner")),
    )

    def _resolve(self, name, keywords):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "policies").mkdir()
            (data / "family-facts.json").write_text(
                json.dumps(facts(name, keywords), ensure_ascii=False), encoding="utf-8")
            got = supply_strategy.resolve(data, "product-facts")
            self.assertEqual("derive:family-facts", got["source"])
            return got

    def test_each_domain_gets_its_own_queries(self):
        for name, keywords in self.DOMAINS:
            with self.subTest(domain=name):
                strat = self._resolve(name, keywords)
                topics = " ".join(strat["gh_topics"])
                queries = " ".join(strat["x_queries"])
                for keyword in keywords:
                    self.assertIn(keyword.lower(), topics, strat["gh_topics"])
                    self.assertIn(keyword.lower(), queries, strat["x_queries"])
                for foreign in ("llm cost", "ai invoice", "token accounting", "finops"):
                    self.assertNotIn(foreign, topics, "换领域后仍在搜别的领域")

    def test_generic_words_and_whole_sentences_are_not_search_terms(self):
        strat = self._resolve("3d 打印农场", ("print farm queue", "open source",
                                             "software", "tool"))
        topics = [item.strip('"') for item in strat["gh_topics"]]
        self.assertIn("print farm queue", topics)
        for generic in ("open source", "software", "tool"):
            self.assertNotIn(generic, topics)
        for term in topics:
            self.assertLessEqual(len(term.split(" ")), 4, term)
            self.assertNotIn("假设句", term)

    def test_on_topic_gate_uses_the_domain_not_the_ai_cost_list(self):
        strat = self._resolve("3d 打印农场", ("slicer settings", "filament drying",
                                             "print farm queue"))
        self.assertTrue(supply_strategy.on_topic(
            "Slicer settings for PETG keep failing on my print farm queue", strat))
        self.assertFalse(supply_strategy.on_topic(
            "Prompt caching cut our API bill by 40%", strat),
            "别的领域的关键词不该继续命中")
        self.assertFalse(supply_strategy.on_topic(
            "stablecoin decimals matter more than users think", strat))


class PresetIsAPolicyChoice(unittest.TestCase):
    def test_workspace_can_pick_a_different_preset(self):
        policy = {"version": 1, "default": "print-farm",
                  "presets": {"print-farm": {
                      "gh_topics": ["\"print farm queue\""],
                      "x_queries": ["\"filament drying\" lang:en"],
                      "on_topic_markers": ["print farm", "filament"]}},
                  "keep_words": ["error", "fail"]}
        space = Workspace(facts("3d 打印农场", ("print farm queue",)), policy=policy)
        try:
            strat = supply_strategy.resolve(space.data)
            self.assertEqual("print-farm", strat["name"])
            self.assertEqual(["\"print farm queue\""], strat["gh_topics"])
            self.assertEqual("ok", strat["load"]["status"])
        finally:
            space.close()

    def test_unknown_preset_says_what_is_available(self):
        space = Workspace(facts("whatever", ("some product term",)))
        try:
            with self.assertRaises(supply_strategy.StrategyError) as ctx:
                supply_strategy.resolve(space.data, "nope")
            self.assertIn("product-facts", str(ctx.exception))
        finally:
            space.close()

    def test_workspace_without_policy_uses_the_shipped_one(self):
        """临时工作区没有策略文件时回落仓库自带策略，并按自己的事实派生搜索词。"""
        space = Workspace(fact_pack=facts("print farm", ("print farm queue", "filament drying")))
        try:
            strat = supply_strategy.resolve(space.data)
            self.assertEqual("fallback_packaged", strat["load"]["status"])
            self.assertTrue(strat["gh_topics"])
            self.assertIn("print farm queue", " ".join(strat["gh_topics"]))
        finally:
            space.close()

    def test_no_profile_and_no_facts_fails_loudly(self):
        """没有产品档案、也没有事实包时，不静默回落到别的产品。"""
        space = Workspace()
        try:
            with self.assertRaises(supply_strategy.StrategyError):
                supply_strategy.resolve(space.data)
        finally:
            space.close()

    def test_derive_without_facts_fails_loudly(self):
        space = Workspace()
        try:
            with self.assertRaises(supply_strategy.StrategyError):
                supply_strategy.resolve(space.data, "product-facts")
        finally:
            space.close()


class MiningUsesTheStrategy(unittest.TestCase):
    def test_github_mining_searches_the_domain_terms(self):
        space = Workspace(facts("3d 打印农场", ("print farm queue", "slicer settings")))
        try:
            calls = []

            def fake_search(query, limit):
                calls.append(query)
                return {"ok": True, "total": 0, "items": []}

            got = supply_mine.mine_github(
                space.data, strat=supply_strategy.resolve(space.data, "product-facts"),
                gap=0, sleep=lambda _s: None, search=fake_search, now=NOW)
            self.assertTrue(got["ok"])
            self.assertTrue(calls)
            self.assertTrue(any("print farm queue" in query for query in calls), calls)
            self.assertFalse(any("llm cost" in query for query in calls))
            self.assertEqual("product-facts", got["strategy"]["name"])
        finally:
            space.close()

    def test_x_mining_reports_which_strategy_ran(self):
        strat = supply_strategy.resolve(REPO_DATA, "verovo-ai-cost")
        space = Workspace()
        try:
            got = supply_mine.mine_x(space.data, queries=["q"], strat=strat,
                                     attach=_NoTab(), now=NOW)
            self.assertFalse(got["ok"])
            self.assertEqual("tab_not_found", got["reason"])
        finally:
            space.close()


class _NoTab:
    """最短的 attach 替身：只为验证「找不到标签页」这条早退路径。"""

    def attach_site(self, site, prefer_visible=True):
        from core.browser_attach import BridgeError
        raise BridgeError("tab_not_found", "没有可用的 X 标签页")


class SupplyMineHasNoDomainConstants(unittest.TestCase):
    """挖掘器源码里不许再出现某个产品的领域词。"""

    # 这几条是原来写死在模块里的 X 查询串；派生策略不该再把它们带回来。
    # 内容角度卡（`angle_seeds`）属于 Growovo 自己的素材，不在此列。
    FORBIDDEN = ('"llm cost" -filter:replies', '"api bill" openai',
                 '"agent observability" lang:en', 'finops llm lang:en',
                 '+ "nasdaq"')

    def test_source_is_domain_agnostic(self):
        source = Path(supply_mine.__file__).read_text(encoding="utf-8").lower()
        for term in self.FORBIDDEN:
            self.assertNotIn(term, source, "supply_mine 里仍有领域常量：%s" % term)

    def test_queries_are_quoted_phrases(self):
        space = Workspace(facts("3d 打印农场", ("print farm queue",)))
        try:
            got = supply_mine.gh_queries(14, today=dt.date(2026, 11, 21),
                                         strat=supply_strategy.resolve(
                                             space.data, "product-facts"))
            for query in got:
                self.assertTrue(re.search(r'"[^"]+"', query), query)
        finally:
            space.close()


if __name__ == "__main__":
    unittest.main()
