from __future__ import annotations

import builtins
import re
import sys
from pathlib import Path
from unittest import TestCase, mock

try:
    import tomllib  # type: ignore[import-not-found]
except ModuleNotFoundError:  # pragma: no cover - Python < 3.11
    try:
        import tomli as tomllib  # type: ignore[import-not-found,no-redef]
    except ModuleNotFoundError:
        tomllib = None  # type: ignore[assignment]

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


def _load_pyproject_deps(path: Path):
    text = path.read_text(encoding="utf-8")
    if tomllib is not None:
        data = tomllib.loads(text)
        return (
            list(data["project"].get("dependencies", [])),
            list(data["project"].get("optional-dependencies", {}).get("browser", [])),
        )
    deps_m = re.search(r"(?ms)^dependencies\s*=\s*\[(.*?)\]", text)
    browser_m = re.search(r"(?ms)^\[project\.optional-dependencies\].*?^browser\s*=\s*\[(.*?)\]", text)
    deps = re.findall(r'"([^"]+)"|\'([^\']+)\'', deps_m.group(1)) if deps_m else []
    browser = re.findall(r'"([^"]+)"|\'([^\']+)\'', browser_m.group(1)) if browser_m else []
    return ([a or b for a, b in deps], [a or b for a, b in browser])


class ZeroBrowserBootTest(TestCase):
    def test_playwright_is_optional_dependency(self) -> None:
        raw_deps, raw_browser = _load_pyproject_deps(REPO / "pyproject.toml")
        deps = " ".join(raw_deps).lower()
        self.assertNotIn("playwright", deps)
        opt_browser = " ".join(raw_browser).lower()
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
