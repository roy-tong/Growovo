"""The wheel must carry the configs `mkt brief` and `mkt supply` read."""
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
PAIRS = [
    BASE / "data" / "product-catalog.json",
    BASE / "data" / "brief-patterns.json",
    BASE / "data" / "policies" / "supply-strategy.json",
    BASE / "data" / "policies" / "reply-growth.json",
]


class PackagedDataTests(unittest.TestCase):
    def test_packaged_schemas_md_matches_canonical(self):
        canonical = BASE / "data" / "schemas.md"
        packaged = BASE / "core" / "schemas.md"
        self.assertTrue(packaged.is_file(), packaged)
        self.assertEqual(canonical.read_text(encoding="utf-8"), packaged.read_text(encoding="utf-8"))

    def test_packaged_copies_match_canonical_files(self):
        for canonical in PAIRS:
            packaged = BASE / "core" / (canonical.stem.replace("-", "_") + "_data.json")
            with self.subTest(file=canonical.name):
                self.assertTrue(packaged.is_file(), packaged)
                self.assertEqual(canonical.read_text(encoding="utf-8"),
                                 packaged.read_text(encoding="utf-8"))
