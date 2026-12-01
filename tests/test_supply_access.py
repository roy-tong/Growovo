#!/usr/bin/env python3
"""S-01：证据采集契约接上供给发现——每条候选都要带得走的采集来路。

接线的价值不在多记一个字段，而在于：
1. 候选的来路（谁采的、凭什么读、正文哈希）跟着候选进池，事后能复核；
2. **接入不改变候选本身**：能采到的、入池的都是同一批，只是多了一栏来路；
3. 共享层不可用时如实写 `source: local`，不自造一个 `ovo.` schema 冒充。
"""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import supply_mine, supply_pool

NOW = datetime(2026, 12, 1, 22, 5, tzinfo=timezone.utc)

ITEMS = [
    {"repo": "acme/tool", "number": 1, "title": "Queue conflicts on the print farm",
     "url": "https://github.com/acme/tool/issues/1", "comments": 0,
     "created_at": "2026-11-20T00:00:00Z", "author": "maker",
     "body_len": 40, "body": "Our print queue conflicts every night.", "is_pr": False},
    {"repo": "acme/tool", "number": 2, "title": "PR: refactor",
     "url": "https://github.com/acme/tool/pull/2", "comments": 0,
     "created_at": "2026-11-20T00:00:00Z", "author": "dev",
     "body_len": 10, "body": "refactor", "is_pr": True},
]


def fake_search(query, limit):
    return {"ok": True, "total": len(ITEMS), "items": ITEMS}


class SupplyAccessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)
        (self.data / "family-facts.json").write_text(json.dumps({
            "product": {"name": "print farm", "what": "queue",
                        "keywords": ["print farm queue"]},
            "icp": [{"hypothesis": "operators with queue conflicts"}],
        }, ensure_ascii=False), encoding="utf-8")

    def mine(self):
        return supply_mine.mine_github(
            self.data, queries=["is:issue test"], per_query=20, gap=0,
            profile=None, sleep=lambda seconds: None, search=fake_search, now=NOW)

    def test_every_mined_candidate_carries_its_access(self):
        if supply_mine._acquisition_module() is None:
            self.skipTest("ovo_content not importable in this environment")
        got = self.mine()
        stored = supply_pool.load(self.data)["items"]
        self.assertEqual(1, len(stored))
        access = stored["github:acme/tool#1"]["access"]
        self.assertEqual("ovo.acquisition-record/1", access["schema"])
        self.assertEqual("growovo.gh-search", access["adapter"])
        self.assertEqual("official_api", access["access_basis"])
        self.assertEqual("https://github.com/acme/tool/issues/1", access["url"])
        self.assertTrue(access["content_hash"].startswith("sha256:"))
        self.assertEqual(NOW.isoformat(timespec="seconds"), access["fetched_at"])
        self.assertEqual({"rows": 1, "source": "shared"}, got["access"])

    def test_wiring_does_not_change_which_candidates_get_mined(self):
        shared = self.mine()
        keys_shared = sorted(supply_pool.load(self.data)["items"])
        self.tmp2 = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp2.cleanup)
        other = Path(self.tmp2.name)
        (other / "family-facts.json").write_text(
            (self.data / "family-facts.json").read_text(encoding="utf-8"), encoding="utf-8")
        with mock.patch.object(supply_mine, "_acquisition_module", return_value=None):
            local = supply_mine.mine_github(
                other, queries=["is:issue test"], per_query=20, gap=0,
                profile=None, sleep=lambda seconds: None, search=fake_search, now=NOW)
        keys_local = sorted(supply_pool.load(other)["items"])
        self.assertEqual(keys_shared, keys_local)
        self.assertEqual(shared["rows"], local["rows"])
        self.assertEqual("local", local["access"]["source"])

    def test_local_fallback_states_why_instead_of_faking_a_schema(self):
        with mock.patch.object(supply_mine, "_acquisition_module", return_value=None):
            self.mine()
        access = supply_pool.load(self.data)["items"]["github:acme/tool#1"]["access"]
        self.assertEqual("local", access["source"])
        self.assertNotIn("schema", access)
        self.assertIn("not importable", access["reason"])

    def test_hash_is_content_addressed(self):
        if supply_mine._acquisition_module() is None:
            self.skipTest("ovo_content not importable in this environment")
        a = supply_mine.with_access(
            [{"channel": "x", "action": "reply", "target": "https://x.com/a/status/1",
              "context": "same text"}],
            adapter="growovo.x-search", platform="x", access_basis="cdp_visible_page",
            fetched_at=NOW.isoformat(timespec="seconds"))[0]
        b = supply_mine.with_access(
            [{"channel": "x", "action": "reply", "target": "https://x.com/a/status/2",
              "context": "same text"}],
            adapter="growovo.x-search", platform="x", access_basis="cdp_visible_page",
            fetched_at=NOW.isoformat(timespec="seconds"))[0]
        self.assertEqual(a["access"]["content_hash"], b["access"]["content_hash"])
        self.assertEqual("cdp_visible_page", a["access"]["access_basis"])

    def test_content_angles_declare_first_party(self):
        got = supply_mine.mine_content(self.data, channels=("x",), now=NOW)
        self.assertTrue(got["ok"])
        rows = supply_pool.load(self.data)["items"]
        self.assertTrue(rows)
        for row in rows.values():
            self.assertEqual("first_party", row["access"]["access_basis"])
            self.assertEqual("growovo.content-angles", row["access"]["adapter"])

    def test_pool_keeps_the_first_sighting_access(self):
        """同一候选被两路采到时，来路保留第一次读到它的那次，不被后来的覆盖。"""
        def row(basis):
            return {"channel": "github", "action": "reply",
                    "target": "https://github.com/a/b/issues/9", "context": "c",
                    "access": {"schema": "ovo.acquisition-record/1", "access_basis": basis}}

        supply_pool.merge(self.data, [row("official_api")], now=NOW)
        supply_pool.merge(self.data, [row("cdp_visible_page")], now=NOW)
        stored = supply_pool.load(self.data)["items"]["github:a/b#9"]
        self.assertEqual("official_api", stored["access"]["access_basis"])

    def test_pool_keeps_rows_without_access_empty_instead_of_inventing_one(self):
        item = supply_pool.normalize({"channel": "x", "action": "publish",
                                      "target": "content:x:publish:slug",
                                      "title": "t", "context": "c"})
        self.assertEqual({}, item["access"])


if __name__ == "__main__":
    unittest.main()
