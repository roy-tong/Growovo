"""Regression tests for Growovo product capability upgrades (2026-12-15).

Covers:
1. X background-tab Draft.js CDP Input.insertText fallback + pre-dispatch claim hygiene
2. X native media upload validation/attachment, quote-tweet flow, and X Articles lint/DOM cleanliness gate
3. Precision target filter (denylist, paused products, multi-signal pain keywords, supply_mine integration)
4. AIMD adaptive pacing (48/h cruise, 429 downshift 30/h -> 25/h, 60m clean recovery, hard-stop latch)
5. Awesome directory PR compliance preflight/tracker + two-tier KOL early-reply radar
"""
from __future__ import annotations

import base64
import json
import random
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import mkt
from core import action_claims, aimd_pacing, awesome_pr, kol_radar, supply_mine, target_filter, x_article
from core.bridge import wb, x_engine
from core.domains.channels import browser_write


def _write_owner_attested_x(data_dir: Path, scopes=("x:publish", "x:reply", "x:quote", "x:article")):
    pol = data_dir / "policies" / "owner-attested-x.json"
    pol.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    pol.write_text(json.dumps({
        "version": 1,
        "route": "owner_attested_session",
        "platform": "x",
        "transport": "browser-attach",
        "approved_by": "roy",
        "approved_at": now.isoformat(timespec="seconds"),
        "window_start": (now - timedelta(hours=1)).isoformat(timespec="seconds"),
        "window_end": (now + timedelta(days=2)).isoformat(timespec="seconds"),
        "scopes": list(scopes),
        "account": "@elliwoodtong",
        "stop_conditions": ["captcha"],
        "revoked": False,
    }), encoding="utf-8")


class XEngineBackgroundAndRichPrimitivesTest(unittest.TestCase):
    def test_write_text_falls_back_to_cdp_insert_text_when_fill_drops_in_background_tab(self):
        text = "Verovo caught 3x cache double-counting in 110+ repos."
        box_reads = [
            {"value": {"found": True, "inDialog": True, "len": 0, "flatLen": 0}},   # initial BOX
            {"value": {"found": True, "inDialog": True, "len": 0, "flatLen": 0}},   # after wb.fill (dropped!)
            {"value": {"found": True, "inDialog": True, "len": len(text), "flatLen": len(text)}},  # after Input.insertText
        ]

        def fake_ev(tab, code):
            if code == x_engine.CLEAR_BOX:
                return {"value": {"ok": True, "len": 0}}
            if code == x_engine.FOCUS_COMPOSER:
                return {"value": {"ok": True, "focused": True, "inDialog": True, "len": 0}}
            if code == x_engine.BOX:
                return box_reads.pop(0)
            raise AssertionError("unexpected ev: %s" % code[:40])

        with mock.patch.object(x_engine.wb, "ev", side_effect=fake_ev), \
             mock.patch.object(x_engine.wb, "fill", return_value={"success": True}), \
             mock.patch.object(x_engine.wb, "call", return_value={"ok": True}) as mock_call:
            res = x_engine._write_text(42, text)

        self.assertTrue(res["ok"])
        self.assertEqual(res["method"], "cdp_insert_text")
        self.assertEqual(res["len"], len(text))
        mock_call.assert_called_once_with("cdp", tabId=42, method="Input.insertText", params={"text": text})

    def test_validate_media_paths_enforces_x_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            imgs = []
            for i in range(5):
                p = root / f"img{i}.png"
                p.write_bytes(b"\x89PNG\r\n\x1a\n1234")
                imgs.append(p)
            vid = root / "demo.mp4"
            vid.write_bytes(b"ftypmp42")
            bad = root / "doc.pdf"
            bad.write_bytes(b"%PDF-1.4")

            self.assertEqual(len(x_engine.validate_media_paths(imgs[:4])), 4)
            self.assertEqual(len(x_engine.validate_media_paths([vid])), 1)
            with self.assertRaises(ValueError):
                x_engine.validate_media_paths(imgs)  # >4 images
            with self.assertRaises(ValueError):
                x_engine.validate_media_paths([imgs[0], vid])  # mixed image + video
            with self.assertRaises(ValueError):
                x_engine.validate_media_paths([bad])  # unsupported ext

    def test_pre_dispatch_fill_failure_releases_claim_as_not_dispatched_for_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            _write_owner_attested_x(data)
            fake = mock.Mock()
            fake.ensure_managed_tab.return_value = 9
            fake.probe_visibility.return_value = "visible"
            fake.observe_identity.return_value = {
                "enforced": True, "mode": "cdp_observed",
                "observed_platform_identity": "x:elliwoodtong",
                "handle": "elliwoodtong",
                "identity_proof_ref": "browser-attach:9@now",
                "browser_context": "webbridge-session:test",
                "observed_at": "2026-12-15T12:00:00+08:00",
            }
            fail_engine = {"kind": "reply", "ok": False, "err": "fill did not land", "len": 0}
            ok_engine = {"kind": "reply", "ok": True,
                         "status": {"id": "2132999000111222333", "url": "https://x.com/elliwoodtong/status/2132999000111222333", "source": "toast"}}
            with mock.patch.object(browser_write, "BrowserAttach", return_value=fake), \
                 mock.patch.object(wb, "write_window_session", return_value=mock.MagicMock(__enter__=lambda s: None, __exit__=lambda *a: None)), \
                 mock.patch.object(browser_write.x_engine, "reply_native", side_effect=[fail_engine, ok_engine]):
                r1 = browser_write.execute(
                    "x", "reply", data,
                    text="Concrete token accounting note.",
                    target="https://x.com/someone/status/1234567890",
                    go=True, log=lambda *_: None,
                )
                self.assertEqual(r1["ledger_result"], "failed")
                self.assertEqual(r1["claim_state"], "not_dispatched")
                self.assertTrue(r1["pre_dispatch_retryable"])

                # Retrying the exact same item must NOT be blocked by action_claim_exists!
                r2 = browser_write.execute(
                    "x", "reply", data,
                    text="Concrete token accounting note.",
                    target="https://x.com/someone/status/1234567890",
                    go=True, log=lambda *_: None,
                )
                self.assertEqual(r2["ledger_result"], "committed")
                self.assertEqual(r2["readback_ref"], "2132999000111222333")

    def test_quote_native_routes_and_commits_through_browser_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            _write_owner_attested_x(data)
            fake = mock.Mock()
            fake.ensure_managed_tab.return_value = 9
            fake.probe_visibility.return_value = "visible"
            fake.observe_identity.return_value = {
                "enforced": True, "mode": "cdp_observed",
                "observed_platform_identity": "x:elliwoodtong",
                "handle": "elliwoodtong",
                "identity_proof_ref": "browser-attach:9@now",
                "browser_context": "webbridge-session:test",
                "observed_at": "2026-12-15T12:00:00+08:00",
            }
            quote_out = {"kind": "quote", "ok": True,
                         "status": {"id": "2132999000999888777", "url": "https://x.com/elliwoodtong/status/2132999000999888777", "source": "toast"}}
            with mock.patch.object(browser_write, "BrowserAttach", return_value=fake), \
                 mock.patch.object(wb, "write_window_session", return_value=mock.MagicMock(__enter__=lambda s: None, __exit__=lambda *a: None)), \
                 mock.patch.object(browser_write.x_engine, "quote_native", return_value=quote_out) as mock_q:
                res = browser_write.execute(
                    "x", "quote", data,
                    text="3 days later: 4 more repos merged fixes from our billing fixtures.",
                    target="https://x.com/elliwoodtong/status/2132656320721670233",
                    go=True, log=lambda *_: None,
                )
            self.assertEqual(res["ledger_result"], "committed")
            self.assertEqual(res["receipt"]["id"], "2132999000999888777")
            mock_q.assert_called_once()


class XArticleCleanlinessGateTest(unittest.TestCase):
    def test_lint_catches_stray_test_heading_and_passes_clean_article(self):
        dirty = x_article.lint_article(
            "I Audited 110+ Open-Source AI Cost Trackers.",
            "## Findings\n\nReal body content with more than 120 characters so length check passes cleanly.\n\nI. Test Headin",
        )
        self.assertFalse(dirty["ok"])
        self.assertTrue(any(e["code"] == "forbidden_body_artifact" for e in dirty["errors"]))

        with tempfile.TemporaryDirectory() as tmp:
            cover = Path(tmp) / "cover.png"
            cover.write_bytes(b"\x89PNG\r\n\x1a\n12345")
            clean = x_article.lint_article(
                "I Audited 110+ Open-Source AI Cost Trackers.",
                "## Findings\n\nWe audited 110+ open-source AI cost trackers and submitted 17 merged upstream PRs.\n\nTry the zero-upload checkup locally.",
                cover_image=str(cover),
            )
            self.assertTrue(clean["ok"])
            self.assertEqual(clean["stats"]["image_count"], 1)
            self.assertIn("zero-upload checkup locally.", clean["expected_tail"])

    def test_verify_editor_dom_clean_blocks_stray_artifact_before_publish(self):
        res = x_article.verify_editor_dom_clean(
            {
                "editorReady": True,
                "paywall": False,
                "titleText": "I Audited 110+ Open-Source AI Cost Trackers.",
                "bodyText": "Clean paragraph here. Try the zero-upload checkup locally. I. Test Headin",
                "bodyTail": "Try the zero-upload checkup locally. I. Test Headin",
            },
            expected_title="I Audited 110+ Open-Source AI Cost Trackers.",
            expected_tail="Try the zero-upload checkup locally.",
        )
        self.assertFalse(res["ok"])
        codes = {i["code"] for i in res["issues"]}
        self.assertIn("dirty_dom_artifact", codes)


class PrecisionTargetFilterTest(unittest.TestCase):
    def _policy(self):
        return target_filter.normalize_policy({
            "version": "2026-12-14",
            "active_flagships": ["verovo", "vidovo"],
            "paused_outbound_products": ["growovo", "askovo", "folovo"],
            "hard_denylist_repos": ["BurntSushi/ripgrep", "gitleaks/gitleaks"],
            "min_stars": 50,
            "no_links_in_x_reply": True,
            "verovo_track": {
                "require_min_keyword_matches": 2,
                "required_keywords": ["token", "cost", "billing", "claude code", "cache_creation", "otel"],
            },
            "vidovo_track": {
                "require_min_keyword_matches": 2,
                "required_keywords": ["360", "equirectangular", "insta360", "otio", "fcpxml", "capcut"],
            },
        })

    def test_blocks_denylist_paused_product_and_weak_matches(self):
        pol = self._policy()
        items = [
            {"channel": "github", "target": "https://github.com/BurntSushi/ripgrep/issues/1",
             "title": "token cost billing issue", "stars": 50000},
            {"channel": "github", "target": "https://github.com/org/claude-tracker/issues/2",
             "title": "Claude Code token billing double-counts cache_creation", "stars": 400},
            {"channel": "github", "target": "https://github.com/org/random-app/issues/3",
             "title": "Add token refresh button", "stars": 200},
            {"channel": "github", "target": "https://github.com/org/spatial/issues/4",
             "title": "Insta360 equirectangular 360 export to CapCut FCPXML", "stars": 120},
            {"channel": "x", "action": "reply", "product": "askovo",
             "target": "https://x.com/u/status/1", "context": "token cost billing"},
        ]
        res = target_filter.filter_items(items, pol)
        self.assertEqual(res["kept_count"], 2)
        self.assertEqual(res["dropped_count"], 3)
        self.assertEqual(res["summary_by_track"], {"verovo": 1, "vidovo": 1})
        self.assertIn("denylisted_repo", res["summary_by_reason"])
        self.assertIn("insufficient_pain_signals", res["summary_by_reason"])
        self.assertIn("paused_product", res["summary_by_reason"])

    def test_supply_mine_applies_workspace_target_filter_automatically(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            pfile = data / "policies" / "target-filter.json"
            pfile.parent.mkdir(parents=True, exist_ok=True)
            pfile.write_text(json.dumps({
                "hard_denylist_repos": ["BurntSushi/ripgrep"],
                "verovo_track": {
                    "require_min_keyword_matches": 2,
                    "required_keywords": ["token", "billing", "cache_creation"],
                },
            }), encoding="utf-8")

            fake_items = [
                {"repo": "BurntSushi/ripgrep", "title": "token billing bug", "body": "cache_creation",
                 "url": "https://github.com/BurntSushi/ripgrep/issues/10", "author": "a", "comments": 0, "is_pr": False},
                {"repo": "acme/cc-cost", "title": "Claude token billing wrong", "body": "cache_creation mismatch",
                 "url": "https://github.com/acme/cc-cost/issues/11", "author": "b", "comments": 0, "is_pr": False},
            ]
            out = supply_mine.mine_github(
                data,
                queries=["token billing"],
                gap=0,
                search=lambda q, lim: {"ok": True, "total": 2, "items": fake_items},
                strat={"name": "test", "source": "test", "gh_topics": ["token"], "x_queries": [],
                       "on_topic_markers": ["token"], "off_topic_markers": []},
            )
            self.assertTrue(out["ok"])
            self.assertTrue(out["precision_filter"]["active"])
            self.assertEqual(out["precision_filter"]["kept"], 1)
            self.assertEqual(out["precision_filter"]["dropped"], 1)
            self.assertEqual(out["rows"], 1)


class AimdPacingTest(unittest.TestCase):
    def test_aimd_downshift_climb_and_hard_stop_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            clock = [1_700_000_000.0]
            ctrl = aimd_pacing.AimdController(
                Path(tmp), channel="x", profile="owner_attested_x_48",
                now_fn=lambda: clock[0], rng=random.Random(7),
            )
            self.assertEqual(ctrl.status()["tier"], "cruise_48")

            # Commit one item -> humanized gap around 72s [-6, +14]
            ctrl.record_outcome({"result": "committed"})
            plan = ctrl.plan_next("reply")
            self.assertFalse(plan["blocked"])
            self.assertGreaterEqual(plan["wait_sec"], 62.0)
            self.assertLessEqual(plan["wait_sec"], 86.0)

            # 1st 429 -> 15m cooldown + safe_30
            d1 = ctrl.record_outcome({"result": "failed", "error": "HTTP 429 rate limit exceeded"})
            self.assertEqual(d1["status"], "429_downshift_30")
            self.assertEqual(d1["tier"], "safe_30")
            self.assertEqual(d1["cooldown_sec"], 900)

            # After 61m clean -> climb_40; another 61m clean -> cruise_48
            clock[0] += 3660.0
            self.assertEqual(ctrl.evaluate_climb(), "climb_40")
            clock[0] += 3660.0
            self.assertEqual(ctrl.evaluate_climb(), "cruise_48")

            # Two 429s within 2h -> 60m cooldown + conservative_25 lock (no auto climb)
            ctrl.record_outcome({"result": "failed", "error": "HTTP 429"})
            clock[0] += 1000.0
            d2 = ctrl.record_outcome({"result": "failed", "error": "too many requests"})
            self.assertEqual(d2["status"], "429_downshift_25")
            self.assertEqual(d2["tier"], "conservative_25")
            clock[0] += 7200.0
            self.assertIsNone(ctrl.evaluate_climb())

            # Hard stop on captcha
            hs = ctrl.record_outcome({"result": "failed", "error": "captcha challenge"})
            self.assertTrue(hs["halt"])
            self.assertTrue(ctrl.plan_next()["blocked"])
            self.assertEqual(ctrl.plan_next()["reason"], "hard_stopped")

    def test_run_paced_queue_skips_neutral_and_halts_on_three_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            items = [
                {"id": "i1", "action": "reply", "target": "https://x.com/a/status/1", "text": "ok 1"},
                {"id": "i2", "action": "reply", "target": "https://x.com/a/status/2", "text": "skip"},
                {"id": "i3", "action": "reply", "target": "https://x.com/a/status/3", "text": "err 1"},
                {"id": "i4", "action": "reply", "target": "https://x.com/a/status/4", "text": "err 2"},
                {"id": "i5", "action": "reply", "target": "https://x.com/a/status/5", "text": "err 3"},
                {"id": "i6", "action": "reply", "target": "https://x.com/a/status/6", "text": "never"},
            ]
            replies = iter([
                {"result": "committed"},
                {"result": "rejected", "reason": "action_claim_exists", "dispatched": False},
                {"result": "failed", "error": "fill did not land"},
                {"result": "failed", "error": "fill did not land"},
                {"result": "failed", "error": "fill did not land"},
            ])
            clock = [1_700_000_000.0]
            res = aimd_pacing.run_paced_queue(
                Path(tmp), items, go=True,
                executor=lambda **kw: next(replies),
                sleep_fn=lambda s: clock.__setitem__(0, clock[0] + s),
                now_fn=lambda: clock[0],
                log=lambda _: None,
            )
            self.assertEqual(res["committed"], 1)
            self.assertEqual(res["skipped"], 1)
            self.assertEqual(res["errors"], 3)
            self.assertEqual(res["halt_reason"], "consecutive_errors")
            self.assertEqual(len(res["results"]), 5)


class AwesomePrAndKolRadarTest(unittest.TestCase):
    def test_awesome_pr_detects_web_form_ban_and_data_file_and_glama_prereq(self):
        def fake_gh(args):
            path = args[1]
            if path == "repos/hesreallyhim/awesome-claude-code":
                return {"ok": True, "out": json.dumps({"stargazers_count": 60047, "archived": False})}
            if path == "repos/hesreallyhim/awesome-claude-code/contents/CONTRIBUTING.md":
                txt = "Do not open a pull request. Use the issue form at https://github.com/hesreallyhim/awesome-claude-code/issues/new?template=recommend-resource.yml . Minimum 100 stars."
                return {"ok": True, "out": json.dumps({"content": base64.b64encode(txt.encode()).decode()})}
            if path == "repos/hesreallyhim/awesome-claude-code/contents/README.md":
                return {"ok": True, "out": json.dumps({"content": base64.b64encode(b"# Awesome Claude Code").decode()})}
            if path == "repos/hesreallyhim/awesome-claude-code/pulls?state=open&per_page=100":
                return {"ok": True, "out": "[]"}
            return {"ok": False, "err": "404"}

        chk = awesome_pr.check_target("hesreallyhim/awesome-claude-code", "roy-tong/Verovo",
                                      product_stars=341, gh_run=fake_gh)
        self.assertTrue(chk["ok"])
        self.assertEqual(chk["verdict"], "human_web_form_only")
        self.assertFalse(chk["cli_pr_allowed"])
        self.assertEqual(chk["rules"]["min_stars_required"], 100)

        rules = awesome_pr.inspect_contributing("Edit contents.json in alphabetical order, not README.md.")
        self.assertEqual(rules["target_file_hints"], ["contents.json"])
        self.assertTrue(rules["alphabetical_required"])

        def fake_pr_gh(args):
            if "pulls/22678" in args[1]:
                return {"ok": True, "out": json.dumps({"state": "open", "merged": False, "mergeable": True, "mergeable_state": "clean"})}
            if "issues/22678/comments" in args[1]:
                return {"ok": True, "out": json.dumps([{"user": {"login": "bot"}, "body": "Please submit to glama.ai and add a Dockerfile."}])}
            return {"ok": False, "err": "404"}

        status = awesome_pr.check_open_prs(["punkpeye/awesome-mcp-servers#22678"], gh_run=fake_pr_gh)
        self.assertEqual(status["needs_action"], 1)
        self.assertIn("glama_registry", status["prs"][0]["action_items"])
        self.assertIn("dockerfile_required", status["prs"][0]["action_items"])

    def test_kol_radar_prioritizes_golden_30m_visual_first_reply(self):
        now = datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc)
        wl = {
            "handles": {
                "hughhoufilm": {"handle": "hughhoufilm", "tier": "tier1", "track": "vidovo"},
                "builder_bob": {"handle": "builder_bob", "tier": "tier2", "track": "verovo"},
            }
        }
        pol = target_filter.normalize_policy({
            "verovo_track": {"require_min_keyword_matches": 2, "required_keywords": ["claude code", "token", "billing"]},
            "vidovo_track": {"require_min_keyword_matches": 2, "required_keywords": ["360", "insta360", "capcut"]},
        })
        cands = [
            {"target": "https://x.com/builder_bob/status/1", "actor": "@builder_bob",
             "context": "My Claude Code token billing just spiked 3x today",
             "published_at": (now - timedelta(minutes=12)).isoformat(),
             "engagement": {"replies": 2, "likes": 85}},
            {"target": "https://x.com/hughhoufilm/status/2", "actor": "@hughhoufilm",
             "context": "Reframing Insta360 360 footage into CapCut takes forever",
             "published_at": (now - timedelta(minutes=25)).isoformat(),
             "engagement": {"replies": 4, "likes": 120}},
            {"target": "https://x.com/stale/status/3", "actor": "@stale",
             "context": "Claude Code token billing",
             "published_at": (now - timedelta(hours=20)).isoformat(),
             "engagement": {"replies": 50, "likes": 5}},
        ]
        res = kol_radar.rank_opportunities(cands, wl, filter_policy=pol, now=now)
        self.assertEqual(res["actionable_count"], 2)
        self.assertEqual(res["skipped_count"], 1)
        self.assertEqual(res["opportunities"][0]["actor"], "@hughhoufilm")
        self.assertEqual(res["opportunities"][0]["recommendation"], "maintainer_visual_reply_no_link")
        self.assertEqual(res["opportunities"][1]["recommendation"], "golden_visual_first_reply_no_link")
        self.assertTrue(res["opportunities"][1]["no_external_link"])

    def test_cli_parser_exposes_all_new_commands(self):
        parser = mkt.build_parser()
        a1 = parser.parse_args(["x", "quote", "--tweet-url", "https://x.com/a/status/1",
                                "--text", "hi", "--media", "/tmp/a.png", "--dry-run"])
        self.assertEqual(a1.action, "quote")
        self.assertEqual(a1.media, ["/tmp/a.png"])
        a2 = parser.parse_args(["x", "article", "--title", "T", "--body-file", "/tmp/a.md", "--dry-run"])
        self.assertEqual(a2.action, "article")
        a3 = parser.parse_args(["cycle", "pace-status", "--channel", "x"])
        self.assertEqual(a3.action, "pace-status")
        a4 = parser.parse_args(["supply", "filter", "--file", "/tmp/q.json"])
        self.assertEqual(a4.action, "filter")
        a5 = parser.parse_args(["github", "awesome-check", "--repo", "a/b", "--product-repo", "c/d"])
        self.assertEqual(a5.action, "awesome-check")


if __name__ == "__main__":
    unittest.main()
