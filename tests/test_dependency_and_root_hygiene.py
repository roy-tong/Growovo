"""Dependency single-source and repository-root hygiene guards."""
from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

ALLOWED_ROOT_DIRS = frozenset({
    ".github", "channels", "core", "data", "docs", "examples",
    "scripts", "skills", "tests", "transports", "website",
})
ALLOWED_ROOT_FILES = frozenset({
    ".git", ".gitignore", "AGENTS.md", "CHANGELOG.md", "CODE_OF_CONDUCT.md",
    "CONTRIBUTING.md", "LICENSE", "README.en.md", "README.md", "SECURITY.md",
    "canary-tick.command", "launch.command", "llms.txt", "mcp_server.py", "mkt.py",
    "mkt_launcher.py", "pyproject.toml", "requirements.txt", "setup.py",
})
# Legacy ratchet: these two .command scripts are referenced by code and tests; never add new ones.
ALLOWED_COMMAND_FILES = frozenset({"canary-tick.command", "launch.command"})


class DependencyAndRootHygieneTest(unittest.TestCase):
    def test_requirements_delegates_to_pyproject(self):
        lines = [
            line.strip() for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        self.assertEqual(lines, ["-e .[browser]"])
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('dependencies = ["ovo-lab>=', pyproject)
        self.assertIn("browser = [", pyproject)
        self.assertIn("playwright>=1.40", pyproject)

    def test_root_directory_and_artifact_whitelist_ratchet(self):
        current_dirs = {p.name for p in ROOT.iterdir() if p.is_dir() and p.name not in (
            ".git", "build", "dist", ".venv", "profiles", "__pycache__", ".pytest_cache", "临时工作区",
        ) and not p.name.endswith(".egg-info")}
        current_files = {p.name for p in ROOT.iterdir() if not p.is_dir()}
        unexpected_dirs = sorted(current_dirs - ALLOWED_ROOT_DIRS)
        unexpected_files = sorted(current_files - ALLOWED_ROOT_FILES)
        self.assertEqual(unexpected_dirs, [], "unregistered root directories: %s" % unexpected_dirs)
        self.assertEqual(unexpected_files, [], "unregistered root files: %s" % unexpected_files)
        command_files = {p.name for p in ROOT.glob("*.command")}
        self.assertEqual(set(), command_files - ALLOWED_COMMAND_FILES)


if __name__ == "__main__":
    unittest.main()
