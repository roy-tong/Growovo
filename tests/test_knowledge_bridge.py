"""共享平台知识接入：口径来源、只吃自家规则、回落如实报告。"""
import unittest
from pathlib import Path
from unittest import mock

from core import knowledge_bridge, platform_strategy


def _reset() -> None:
    knowledge_bridge._resolved = False
    knowledge_bridge._module = None
    knowledge_bridge._pack = None
    platform_strategy._EFFECTIVE.clear()


class KnowledgeBridgeTests(unittest.TestCase):
    def setUp(self) -> None:
        _reset()

    def tearDown(self) -> None:
        _reset()

    def test_shared_pack_is_the_limit_source(self):
        module = knowledge_bridge.shared_platforms()
        if module is None:
            self.skipTest("ovo_content 不可导入：本环境只有本地策略卡")
        report = platform_strategy.knowledge()
        self.assertEqual(report["source"], "shared")
        self.assertTrue(report["digest"].startswith("sha256:"))
        spec = platform_strategy.get("xiaohongshu")
        self.assertEqual(spec["knowledge"]["source"], "shared")
        self.assertEqual(spec["knowledge"]["pack_version"], report["pack_version"])

    def test_bridge_only_consumes_own_product_rules(self):
        module = knowledge_bridge.shared_platforms()
        if module is None:
            self.skipTest("ovo_content 不可导入：本环境只有本地策略卡")
        # 小红书同一平台有两套口径：growovo 产品推广 700，folovo 编辑型 900。
        own = knowledge_bridge.rules("xiaohongshu")
        self.assertTrue(own)
        for topic in own:
            self.assertTrue(topic.startswith(("limit.", "gate.")), topic)
        self.assertEqual(own["limit.body"]["value"]["max"], 700)
        self.assertEqual(platform_strategy.limits("xiaohongshu")["body_max"], 700)

    def test_rules_consume_the_compiled_effective_policy(self):
        compiler = knowledge_bridge.load_content_module("policy")
        if compiler is None:
            self.skipTest("ovo_content policy unavailable")
        with mock.patch.object(compiler, "compile_policy", wraps=compiler.compile_policy) as run:
            own = knowledge_bridge.rules("xiaohongshu")
        self.assertTrue(own)
        run.assert_called_once()
        self.assertEqual("product_adoption", run.call_args[0][0]["intent"])

    def test_ci_has_a_non_skipped_shared_consumer_job(self):
        workflow = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
        self.assertIn("shared-consumer:", workflow)
        self.assertIn("roy-tong/ovo-lab", workflow)
        self.assertIn("OVO_LAB_HOME", workflow)

    def test_local_fallback_is_reported_not_hidden(self):
        original = knowledge_bridge.shared_platforms
        try:
            knowledge_bridge.shared_platforms = lambda: None
            _reset()
            knowledge_bridge.shared_platforms = lambda: None
            report = platform_strategy.knowledge()
            self.assertEqual(report["source"], "local")
            self.assertIn("not importable", report["reason"])
            spec = platform_strategy.get("xiaohongshu")
            self.assertEqual(spec["limits"]["body_max"], 700)
            self.assertEqual(spec["knowledge"]["source"], "local")
        finally:
            knowledge_bridge.shared_platforms = original

    def test_get_returns_a_copy(self):
        spec = platform_strategy.get("xiaohongshu")
        spec["limits"]["body_max"] = 99999
        self.assertEqual(platform_strategy.limits("xiaohongshu")["body_max"], 700)

    def test_overlay_limits_maps_shared_topics(self):
        local = {"body_min": 300, "body_max": 700, "title_max": 20}
        shared = {
            "limit.body": {"rule_id": "growovo.x.limit.body", "value": {"min": 100, "max": 140}},
            "limit.title": {"rule_id": "growovo.x.limit.title", "value": {"max": 40}},
            "limit.images": {"rule_id": "growovo.x.limit.images", "value": {"min": 1, "max": 4}},
            "limit.hashtags": {"rule_id": "growovo.x.limit.hashtags", "value": {"max": 3}},
        }
        merged = knowledge_bridge.overlay_limits(local, shared)
        self.assertEqual((merged["body_min"], merged["body_max"]), (100, 140))
        self.assertEqual(merged["title_max"], 40)
        self.assertEqual((merged["images_min"], merged["images_max"]), (1, 4))
        self.assertEqual(merged["hashtag_max"], 3)

    def test_overlay_limits_leaves_local_alone_without_shared_rules(self):
        local = {"body_min": 300, "body_max": 700}
        self.assertEqual(knowledge_bridge.overlay_limits(local, {}), local)

    def test_drift_is_inspectable_and_changes_nothing(self):
        rows = platform_strategy.drift()
        self.assertEqual(rows, [])
        before = platform_strategy.limits("wechat")
        platform_strategy.drift()
        self.assertEqual(platform_strategy.limits("wechat"), before)

    def test_usage_record_lands_in_the_shared_format(self):
        import json
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "capabilities.jsonl"
            result = knowledge_bridge.record_usage(
                path, status="fallback", fallback="共享包不可用", detail="2026.11.30")
            if not result["recorded"]:
                self.skipTest("ovo_acceptance 不可导入：" + str(result.get("reason")))
            row = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(row["schema"], "ovo.capability-usage/1")
            self.assertEqual(row["capability"], "platform_knowledge_pack")
            self.assertEqual(row["product"], "growovo")
            self.assertEqual(row["status"], "fallback")
            self.assertEqual(row["fallback"], "共享包不可用")

    def test_loaded_pack_is_inside_the_declared_version_range(self):
        """版本固定：当前共享包必须落在 Growovo 声明的区间里，否则要报红。"""
        if knowledge_bridge.shared_platforms() is None:
            self.skipTest("ovo_content 不可导入：本环境只有本地策略卡")
        report = platform_strategy.knowledge()
        self.assertEqual(report["source"], "shared")
        self.assertTrue(report["compatible"], report.get("compatibility"))
        self.assertEqual(knowledge_bridge.KNOWLEDGE_PACK_RANGE, report["declared_range"])
        spec = platform_strategy.get("xiaohongshu")
        self.assertTrue(spec["knowledge"]["compatible"])

    def test_pack_outside_the_declared_range_is_reported_not_hidden(self):
        if knowledge_bridge.shared_platforms() is None:
            self.skipTest("ovo_content 不可导入：本环境只有本地策略卡")
        original = knowledge_bridge.KNOWLEDGE_PACK_RANGE
        try:
            knowledge_bridge.KNOWLEDGE_PACK_RANGE = {"min": "2030.01.01",
                                                    "max_exclusive": "2031.01.01"}
            # 包版本对不上也要能取策略，但结论必须是「不兼容」而不是默默通过
            self.assertEqual(700, platform_strategy.limits("xiaohongshu")["body_max"])
            compat = knowledge_bridge.compatibility()
            self.assertEqual("below_minimum", compat["state"])
            self.assertFalse(knowledge_bridge.info()["compatible"])
        finally:
            knowledge_bridge.KNOWLEDGE_PACK_RANGE = original


if __name__ == "__main__":
    unittest.main()
