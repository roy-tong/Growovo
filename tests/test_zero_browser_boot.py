from __future__ import annotations

import ast
import builtins
import sys
from pathlib import Path
from unittest import TestCase, mock

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


class ZeroBrowserBootTest(TestCase):
    def test_playwright_is_optional_dependency(self) -> None:
        text = (REPO / "pyproject.toml").read_text(encoding="utf-8")
        try:
            import tomllib
        except ModuleNotFoundError:
            data = {
                "project": {
                    "dependencies": ast.literal_eval("[" + text.split("dependencies = [", 1)[1].split("]", 1)[0] + "]"),
                    "optional-dependencies": {
                        "browser": ast.literal_eval("[" + text.split("browser = [", 1)[1].split("]", 1)[0] + "]")
                    },
                }
            }
        else:
            data = tomllib.loads(text)
        deps = " ".join(data["project"]["dependencies"]).lower()
        self.assertNotIn("playwright", deps)
        opt_browser = " ".join(data["project"]["optional-dependencies"].get("browser", [])).lower()
        self.assertIn("playwright", opt_browser)

    def test_core_modules_import_without_playwright(self) -> None:
        real_import = builtins.__import__

        def block_playwright(name, *args, **kwargs):
            if name == "playwright" or name.startswith("playwright."):
                raise ModuleNotFoundError("playwright intentionally blocked")
            return real_import(name, *args, **kwargs)

        with mock.patch("builtins.__import__", side_effect=block_playwright):
            for mod in ("core.domains.misc.strategy_portfolio", "core.domains.campaigns.tactics"):
                sys.modules.pop(mod, None)
            import core.domains.misc.strategy_portfolio as sp  # noqa: F401
            import core.domains.campaigns.tactics as tac
            self.assertGreater(len(tac.TACTICS), 0)
