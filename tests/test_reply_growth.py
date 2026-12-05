#!/usr/bin/env python3
"""跨平台回复增长策略：注册表、选帖、草稿、主页和漏斗验收。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MKT = ROOT / "mkt.py"

from core import reply_growth


PLATFORMS = {
    "x", "github", "xiaohongshu", "linkedin", "reddit", "zhihu",
    "hackernews", "discord", "youtube",
}


def target(platform="x", **overrides):
    row = {
        "platform": platform,
        "url": "https://example.invalid/post/1",
        "topic_fit": True,
        "audience_overlap": True,
        "can_add_value": True,
        "source_context_complete": True,
        "community_rules_reviewed": True,
        "post_age_minutes": 8,
        "reply_count": 4,
        "same_author_actions_today": 0,
    }
    row.update(overrides)
    return row


def draft(platform="x", **overrides):
    row = {
        "platform": platform,
        "target_url": "https://example.invalid/post/1",
        "source_text": "原作者认为小账号应该先参与讨论。",
        "source_excerpt": "小账号应该先参与讨论",
        "body": "补充一个边界：如果无法给讨论增加新信息，这条帖子就不该进入回复队列。",
        "contribution_type": "add_context",
        "read_full_post": True,
        "makes_claim": False,
        "prior_bodies": [],
        "authorship": "human_original",
        "ai_edited": False,
    }
    row.update(overrides)
    return row


def profile(platform="x", **overrides):
    row = {
        "platform": platform,
        "bio": "记录真实增长实验和失败复盘",
        "pinned_items": ["https://example.invalid/best"],
        "recent_originals": ["a", "b", "c"],
        "topic_consistent": True,
        "proof_refs": ["case:demo"],
        "profile_readme": "研究主题、代表贡献与项目入口",
        "pinned_repositories": ["owner/repo"],
        "readme_quickstart": True,
        "account_history": True,
        "community_participation": True,
        "headline": "Growth engineer",
        "about": "真实增长实验",
        "featured_items": ["case"],
        "featured_answers": ["answer"],
        "server_profile": "builder",
        "participation_history": True,
        "channel_description": "engineering experiments",
        "channel_links": ["https://example.invalid"],
        "playlists": ["experiments"],
    }
    row.update(overrides)
    return row


class RegistryTests(unittest.TestCase):
    def test_registry_covers_nine_platforms_and_many_specific_patterns(self):
        registry = reply_growth.load_registry()
        self.assertEqual(PLATFORMS, set(registry["platforms"]))
        patterns = [pattern for spec in registry["platforms"].values()
                    for pattern in spec["reply_patterns"]]
        self.assertGreaterEqual(len(patterns), 54)
        self.assertEqual(len(patterns), len({row["id"] for row in patterns}))
        self.assertEqual([], reply_growth.lint_registry(registry))

    def test_restricted_platforms_do_not_claim_bulk_automation(self):
        registry = reply_growth.load_registry()
        for name in ("x", "xiaohongshu", "zhihu", "hackernews"):
            self.assertEqual("manual_only", registry["platforms"][name]["execution"])
        self.assertEqual("existing_authorized_path",
                         registry["platforms"]["github"]["execution"])

    def test_every_platform_has_sources_target_rules_profile_and_metrics(self):
        for name, spec in reply_growth.load_registry()["platforms"].items():
            with self.subTest(platform=name):
                self.assertGreaterEqual(len(spec["target_strategies"]), 4)
                self.assertGreaterEqual(len(spec["reply_patterns"]), 6)
                self.assertTrue(spec["profile_required"])
                self.assertTrue(spec["metrics"])
                self.assertTrue(any(ref["kind"] == "official"
                                    for ref in spec["source_refs"]))


class TargetTests(unittest.TestCase):
    def test_complete_relevant_candidate_is_eligible(self):
        result = reply_growth.assess_target(target())
        self.assertEqual("ELIGIBLE", result["status"])
        self.assertGreaterEqual(result["score"], 70)
        self.assertEqual([], result["missing_inputs"])
        self.assertFalse(result["send_authorized"])

    def test_unknown_evidence_stays_needs_review(self):
        row = target()
        del row["audience_overlap"]
        result = reply_growth.assess_target(row)
        self.assertEqual("NEEDS_REVIEW", result["status"])
        self.assertIn("audience_overlap", result["missing_inputs"])

    def test_explicit_off_topic_or_protected_target_is_rejected(self):
        self.assertEqual("REJECTED", reply_growth.assess_target(
            target(topic_fit=False))["status"])
        self.assertEqual("REJECTED", reply_growth.assess_target(
            target(protected=True))["status"])

    def test_same_author_cap_and_late_reply_are_visible(self):
        capped = reply_growth.assess_target(target(same_author_actions_today=2))
        self.assertEqual("REJECTED", capped["status"])
        late = reply_growth.assess_target(target(post_age_minutes=240))
        self.assertIn("freshness_window_passed", late["warnings"])

    def test_github_rewards_reproducible_context_without_requiring_freshness(self):
        row = target("github", post_age_minutes=10000, reply_count=30,
                     reproduction_available=True)
        result = reply_growth.assess_target(row)
        self.assertEqual("ELIGIBLE", result["status"])
        self.assertNotIn("freshness_window_passed", result["warnings"])
        self.assertIn("reproduction_available", result["positive_signals"])


class DraftTests(unittest.TestCase):
    def test_valid_draft_is_ready_for_human_review_not_auto_send(self):
        result = reply_growth.review_draft(draft())
        self.assertEqual("PASS", result["status"])
        self.assertTrue(result["human_review_required"])
        self.assertFalse(result["send_authorized"])

    def test_generic_praise_follow_bait_and_duplicates_are_rejected(self):
        for body in ("Great post!", "写得好，欢迎关注我", "check my profile"):
            with self.subTest(body=body):
                self.assertEqual("FAIL", reply_growth.review_draft(
                    draft(body=body))["status"])
        duplicate = draft(prior_bodies=[draft()["body"] + "  "])
        self.assertIn("duplicate_body", reply_growth.review_draft(duplicate)["errors"])

    def test_source_excerpt_and_full_reading_are_required(self):
        missing = draft(source_excerpt="原文没有这句话")
        self.assertIn("source_excerpt_mismatch",
                      reply_growth.review_draft(missing)["errors"])
        unread = draft(read_full_post=False)
        self.assertIn("full_source_not_read", reply_growth.review_draft(unread)["errors"])

    def test_factual_claim_requires_traceable_evidence(self):
        row = draft(makes_claim=True, evidence_refs=[])
        self.assertIn("claim_evidence_missing", reply_growth.review_draft(row)["errors"])
        row["evidence_refs"] = ["case:observed-1"]
        self.assertEqual("PASS", reply_growth.review_draft(row)["status"])

    def test_x_link_is_tactical_warning_but_xhs_contact_is_blocked(self):
        x_result = reply_growth.review_draft(draft(body="完整分析见 https://example.invalid/a"))
        self.assertNotEqual("FAIL", x_result["status"])
        self.assertIn("external_link_default_avoid", x_result["warnings"])
        xhs = draft("xiaohongshu", body="可以加微信 abc123 继续聊")
        self.assertIn("external_contact_or_redirection",
                      reply_growth.review_draft(xhs)["errors"])

    def test_github_link_needs_relevant_context(self):
        row = draft("github", body="我写的项目可以解决：https://example.invalid/repo")
        self.assertIn("link_context_missing", reply_growth.review_draft(row)["errors"])
        row["link_context_complete"] = True
        row["self_link_relevant"] = True
        self.assertEqual("PASS", reply_growth.review_draft(row)["status"])

    def test_hacker_news_rejects_generated_or_ai_edited_text(self):
        row = draft("hackernews", authorship="ai_generated")
        self.assertIn("human_authorship_required", reply_growth.review_draft(row)["errors"])
        row = draft("hackernews", ai_edited=True)
        self.assertIn("human_authorship_required", reply_growth.review_draft(row)["errors"])


class ProfileTests(unittest.TestCase):
    def test_complete_x_profile_is_ready(self):
        result = reply_growth.audit_profile(profile())
        self.assertEqual("READY", result["status"])
        self.assertEqual([], result["missing_inputs"])

    def test_missing_profile_proof_cannot_pass(self):
        row = profile(pinned_items=[])
        result = reply_growth.audit_profile(row)
        self.assertEqual("NEEDS_WORK", result["status"])
        self.assertIn("pinned_items", result["missing_inputs"])

    def test_github_profile_checks_repository_conversion_path(self):
        result = reply_growth.audit_profile(profile("github"))
        self.assertEqual("READY", result["status"])
        row = profile("github", readme_quickstart=False)
        self.assertIn("readme_quickstart", reply_growth.audit_profile(row)["errors"])

    def test_xhs_profile_rejects_external_contact(self):
        row = profile("xiaohongshu", bio="成长记录，微信 abc123")
        self.assertIn("external_contact_or_redirection",
                      reply_growth.audit_profile(row)["errors"])


class FunnelAndCaseTests(unittest.TestCase):
    def test_funnel_separates_visibility_profile_follow_and_value(self):
        result = reply_growth.measure_funnel({
            "committed_replies": 20, "reply_impressions": 1000,
            "author_replies": 2, "profile_visits": 100,
            "new_followers": 10, "qualified_conversations": 2,
            "first_value": 1,
        })
        self.assertEqual(0.1, result["rates"]["profile_visit_per_impression"])
        self.assertEqual(0.1, result["rates"]["follow_per_profile_visit"])
        self.assertEqual(0.1, result["rates"]["qualified_conversation_per_reply"])
        self.assertEqual("observed_funnel_not_causal_attribution", result["boundary"])

    def test_zero_denominator_returns_null_not_zero(self):
        result = reply_growth.measure_funnel({"committed_replies": 0})
        self.assertIsNone(result["rates"]["profile_visit_per_impression"])

    def test_combined_case_requires_target_draft_and_profile(self):
        result = reply_growth.review_case({
            "target": target(), "draft": draft(), "profile": profile(),
        })
        self.assertEqual("READY_FOR_HUMAN_REVIEW", result["status"])
        self.assertFalse(result["send_authorized"])
        result = reply_growth.review_case({
            "target": target(topic_fit=False), "draft": draft(), "profile": profile(),
        })
        self.assertEqual("NEEDS_WORK", result["status"])


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)

    def run_cli(self, *args):
        env = os.environ.copy()
        env["MKT_HOME"] = str(self.data)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return subprocess.run([sys.executable, str(MKT), *args], text=True,
                              capture_output=True, timeout=60, env=env)

    def test_platforms_and_lint(self):
        done = self.run_cli("reply-growth", "platforms", "--json")
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        self.assertEqual(PLATFORMS, {row["id"] for row in json.loads(done.stdout)})
        done = self.run_cli("reply-growth", "lint")
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)

    def test_review_file_end_to_end(self):
        path = self.data / "case.json"
        path.write_text(json.dumps({"target": target(), "draft": draft(),
                                    "profile": profile()}, ensure_ascii=False),
                        encoding="utf-8")
        done = self.run_cli("reply-growth", "review", "--file", str(path), "--json")
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        payload = json.loads(done.stdout)
        self.assertEqual("READY_FOR_HUMAN_REVIEW", payload["status"])
        self.assertFalse(payload["send_authorized"])
        self.assertFalse((self.data / "ledger.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
