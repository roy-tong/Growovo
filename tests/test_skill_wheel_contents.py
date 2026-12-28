from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class SkillWheelContentsTest(unittest.TestCase):
    def test_stale_skill_directory_never_enters_wheel(self):
        if importlib.util.find_spec("build") is None:
            self.skipTest("build package not installed in this environment")
        stale = ROOT / "build" / "lib" / "stale-skill-check" / "SKILL.md"
        stale.parent.mkdir(parents=True, exist_ok=True)
        stale.write_text("stale", encoding="utf-8")
        try:
            with tempfile.TemporaryDirectory() as out:
                subprocess.run(
                    [sys.executable, "-m", "build", "--wheel", "--no-isolation", "--outdir", out],
                    cwd=ROOT, check=True, capture_output=True, text=True, timeout=120,
                )
                wheel = next(Path(out).glob("*.whl"))
                with zipfile.ZipFile(wheel) as zf:
                    skill_files = [n for n in zf.namelist() if n.endswith("SKILL.md")]
                self.assertEqual([
                    "skills/github-project-ops/SKILL.md",
                    "skills/growovo-gtm/SKILL.md",
                ], sorted(skill_files))
        finally:
            if stale.exists():
                stale.unlink()


if __name__ == "__main__":
    unittest.main()
