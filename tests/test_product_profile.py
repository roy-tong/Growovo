"""产品身份与零配置接入：未知产品不得回退 OVO，档案要能驱动计划。"""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from core import brief_route, campaign_brief, product_profile, supply_strategy

BASE = Path(__file__).resolve().parents[1]
NOW = "2026-11-30T12:00:00+08:00"
CATALOG = campaign_brief.load_catalog("", data_dir=BASE / "data")


def write_repo(root, readme):
    root.mkdir(parents=True, exist_ok=True)
    (root / "README.md").write_text(readme, encoding="utf-8")
    return root


def profile_file(root, product_id, **over):
    display = over.pop("name", product_id)
    payload = {
        "schema": "growovo.product-profile/1",
        "id": product_id,
        "name": display,
        "kind": "product",
        "url": "https://%s.example" % product_id,
        "what": "%s product" % display,
        "keywords": ["%s workflow" % product_id, "%s export" % product_id],
        "audience": {"role": "independent users", "trigger": "current tool is too slow"},
        "outcomes": {"primary": {"id": "first_run", "metric": "external_first_runs", "target": 1}},
        "assets": {"primary": {"id": "demo", "kind": "demo",
                               "url": "https://%s.example/demo" % product_id, "cta": "run_demo"}},
        "business": {"type": "prosumer", "stage": "launched"},
    }
    payload.update(over)
    path = root / ("%s-profile.json" % product_id)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


class ResolveTests(unittest.TestCase):
    def test_unknown_product_is_not_default_ovo(self):
        with tempfile.TemporaryDirectory() as tmp:
            got = product_profile.resolve(Path(tmp), text="帮我推广一款照片编辑软件", catalog=CATALOG)
        self.assertEqual("needs_product_context", got["status"])
        self.assertEqual([], got["product_ids"])

    def test_named_ovo_still_matches_catalog(self):
        with tempfile.TemporaryDirectory() as tmp:
            got = product_profile.resolve(Path(tmp), text="帮我营销推广ovo", catalog=CATALOG)
        self.assertEqual("known", got["status"])
        self.assertEqual(["askovo", "growovo", "verovo"], got["product_ids"])

    def test_repo_profile_is_built_from_readme(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = write_repo(Path(tmp) / "lumen", "# Lumen Edit\n\nA local-first RAW photo editor.\n")
            got = product_profile.resolve(Path(tmp) / "data", text="找用户", catalog=CATALOG, repo=str(repo))
        self.assertEqual("known", got["status"])
        self.assertEqual(["lumen-edit"], got["product_ids"])
        self.assertIn("audience.role", got["missing"])
        self.assertEqual("repo", got["source"])

    def test_profile_file_drives_single_product_catalog(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = profile_file(Path(tmp), "lumen-edit")
            got = product_profile.resolve(Path(tmp) / "data", text="涨粉", catalog=CATALOG,
                                          profile_path=str(path))
        self.assertEqual(["lumen-edit"], got["product_ids"])
        self.assertEqual(["lumen-edit"], got["catalog"]["defaults"]["products"])
        self.assertEqual("independent users", got["catalog"]["products"][0]["audience"]["role"])


class BriefGenericTests(unittest.TestCase):
    def run_brief(self, text, **kwargs):
        tmp = tempfile.mkdtemp()
        payload = brief_route.run(text, data_dir=Path(tmp) / "data",
                                  now=NOW, out=Path(tmp) / "out", **kwargs)
        return payload, Path(payload["out"])

    def test_unknown_product_writes_intake_not_marketing(self):
        payload, out = self.run_brief("帮我推广一款照片编辑软件")
        self.assertEqual("needs_product_context", payload["route"]["status"])
        self.assertFalse((out / "jobs.json").exists())
        text = payload["markdown"]
        for ovo in ("Askovo", "Growovo", "Verovo"):
            self.assertNotIn(ovo, text)

    def test_incomplete_repo_profile_downgrades_to_research(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = write_repo(Path(tmp) / "printfarm", "# Print Farm\n\n3D print farm queue.\n")
            payload = brief_route.run("帮我持续运营相关社区", data_dir=Path(tmp) / "data",
                                      now=NOW, out=Path(tmp) / "out", repo=str(repo))
            out = Path(payload["out"])
            self.assertEqual("research", payload["route"]["shape"]["id"])
            self.assertFalse((out / "jobs.json").exists())
            handoff = json.loads((out / "handoff.json").read_text())
        self.assertEqual("ready", handoff["status"])
        self.assertTrue(handoff["product"]["repo_path"].endswith("printfarm"))

    def test_photo_editor_profile_gets_single_product_engagement(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = profile_file(Path(tmp), "lumen-edit", name="Lumen Edit")
            payload = brief_route.run("帮我推广 Lumen Edit，涨点粉丝", data_dir=Path(tmp) / "data",
                                      now=NOW, out=Path(tmp) / "out", profile_path=str(path))
        self.assertEqual(["lumen-edit"], payload["interpretation"]["products"]["ids"])
        self.assertEqual(49, payload["interpretation"]["volume"]["x_total"])
        self.assertIn("Lumen Edit", payload["markdown"])

    def test_three_non_ovo_domains_never_mention_ovo(self):
        cases = [
            ("lumen-edit", "帮我找第一批用户", "raw photo editor"),
            ("print-farm", "帮我持续运营相关社区", "print farm queue"),
            ("timescale-like", "帮我提高项目采用率", "time series database"),
        ]
        for product_id, goal, keyword in cases:
            with self.subTest(product=product_id), tempfile.TemporaryDirectory() as tmp:
                path = profile_file(Path(tmp), product_id,
                                    keywords=[keyword, "%s export" % product_id])
                payload = brief_route.run(goal, data_dir=Path(tmp) / "data", now=NOW,
                                          out=Path(tmp) / "out", profile_path=str(path))
                text = payload["markdown"]
                for ovo in ("Askovo", "Growovo", "Verovo"):
                    self.assertNotIn(ovo, text, product_id)
                self.assertEqual(product_id, payload["route"]["profile"]["id"])


class SupplyProfileTests(unittest.TestCase):
    def test_profile_keywords_drive_queries_without_strategy_argument(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            (data / "product-profile.json").write_text(json.dumps({
                "schema": "growovo.product-profile/1",
                "id": "printfarm", "name": "Print Farm", "kind": "product",
                "url": "https://printfarm.example", "what": "3D print farm queue",
                "keywords": ["print farm queue", "filament drying"],
                "audience": {"role": "farm owner", "trigger": "queue conflicts"},
            }), encoding="utf-8")
            got = supply_strategy.resolve(data)
        joined = " ".join(got["gh_topics"] + got["x_queries"]).lower()
        self.assertIn("print farm queue", joined)
        self.assertNotIn("llm cost", joined)
        self.assertEqual("profile:derive", got["source"])

    def test_profile_preset_is_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            (data / "product-profile.json").write_text(json.dumps({
                "schema": "growovo.product-profile/1",
                "id": "custom", "name": "Custom", "kind": "product",
                "url": "https://custom.example", "what": "custom",
                "keywords": ["custom"],
                "supply": {"preset": "verovo-ai-cost"},
            }), encoding="utf-8")
            got = supply_strategy.resolve(data)
        self.assertEqual("verovo-ai-cost", got["name"])
        self.assertEqual("preset", got["source"])


class IntentTests(unittest.TestCase):
    def test_activation_intent_routes_to_diagnosis(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = profile_file(Path(tmp), "lumen-edit")
            intent = {"schema": "growovo.brief-intent/1", "goal": "activation",
                      "confidence": 0.8, "rationale": "Stars but no real use"}
            payload = brief_route.run("我有不少 Star，但几乎没有真实用户", data_dir=Path(tmp) / "data",
                                      now=NOW, out=Path(tmp) / "out", profile_path=str(path),
                                      intent=intent)
        self.assertEqual("diagnosis", payload["route"]["shape"]["id"])
        self.assertFalse((Path(payload["out"]) / "jobs.json").exists())
        self.assertIn("业务诊断", payload["markdown"])

    def test_invalid_intent_goal_is_rejected(self):
        with self.assertRaises(brief_route.RouteError):
            brief_route.route("帮我推广", now=dt.datetime.fromisoformat(NOW),
                              patterns={"patterns": []}, catalog=CATALOG,
                              intent={"schema": "growovo.brief-intent/1", "goal": "nonsense"})


class HandoffTests(unittest.TestCase):
    def test_repo_handoff_starts_growth_service(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = write_repo(Path(tmp) / "lumen", "# Lumen Edit\n\nA local-first RAW photo editor.\n")
            payload = brief_route.run("帮我找第一批用户", data_dir=Path(tmp) / "data",
                                      now=NOW, out=Path(tmp) / "out", repo=str(repo))
            handoff = Path(payload["out"]) / "handoff.json"
            self.assertTrue(handoff.is_file())
            workspace = Path(tmp) / "workspace"
            result = subprocess.run(
                [sys.executable, "mkt.py", "--workspace", str(workspace),
                 "growth", "delegate", "--from-brief", str(handoff), "--by", "tester", "--json"],
                cwd=BASE, capture_output=True, text=True, timeout=120)
            self.assertEqual(0, result.returncode, result.stderr)
            got = json.loads(result.stdout)
            self.assertTrue(got["service_id"].startswith("svc-"))
            self.assertEqual("target", got["mandate"]["mode"])
            advanced = subprocess.run(
                [sys.executable, "mkt.py", "--workspace", str(workspace),
                 "growth", "advance", got["service_id"], "--by", "tester", "--json"],
                cwd=BASE, capture_output=True, text=True, timeout=120)
            self.assertEqual(0, advanced.returncode, advanced.stderr)
            self.assertEqual(got["service_id"], json.loads(advanced.stdout)["service_id"])


if __name__ == "__main__":
    unittest.main()


class ShippedConfigTests(unittest.TestCase):
    def test_packaged_copies_match_canonical_files(self):
        pairs = [
            (BASE / "data" / "product-catalog.json", BASE / "core" / "product_catalog_data.json"),
            (BASE / "data" / "brief-patterns.json", BASE / "core" / "brief_patterns_data.json"),
            (BASE / "data" / "policies" / "supply-strategy.json",
             BASE / "core" / "supply_strategy_data.json"),
        ]
        for canonical, packaged in pairs:
            with self.subTest(file=canonical.name):
                self.assertEqual(canonical.read_text(encoding="utf-8"),
                                 packaged.read_text(encoding="utf-8"))


class UrlProfileTests(unittest.TestCase):
    def test_github_url_without_network_still_identifies_product(self):
        from unittest import mock
        with mock.patch("core.product_profile._fetch_json", side_effect=RuntimeError("offline")), \
                mock.patch("core.product_profile._fetch", side_effect=RuntimeError("offline")):
            got = product_profile.from_url("https://github.com/acme/queue-tool")
        self.assertEqual("queue-tool", got["id"])
        self.assertEqual("https://github.com/acme/queue-tool", got["url"])
        self.assertTrue(got["keywords"])
        self.assertEqual("url", got["source"]["kind"])

    def test_adoption_and_real_user_phrases(self):
        patterns = brief_route.load_patterns(data_dir=BASE / "data")
        now = dt.datetime.fromisoformat(NOW)
        got = brief_route.route("帮我提高项目采用率", now=now, patterns=patterns,
                                catalog=CATALOG)
        self.assertEqual("activation", got["goal"]["id"])
        self.assertEqual("diagnosis", got["shape"]["id"])
        got = brief_route.route("帮我找第一批真实用户", now=now, patterns=patterns,
                                catalog=CATALOG)
        self.assertEqual("first_users", got["goal"]["id"])
        self.assertEqual("targeted_outreach", got["shape"]["id"])
