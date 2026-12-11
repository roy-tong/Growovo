"""Shared-first error semantics with a standalone Growovo fallback (T2-3)."""
from __future__ import annotations

from typing import Any, Dict

SCHEMA = "growovo.error/1"


def _shared():
    try:
        import ovo_acceptance.error_semantics as module
        return module
    except ImportError:
        import sys
        from pathlib import Path
        for parent in Path(__file__).resolve().parents:
            for name in ("ovo-lab", "ovo-acceptance"):
                candidate = parent / name
                if (candidate / "ovo_acceptance" / "error_semantics.py").is_file():
                    sys.path.insert(0, str(candidate))
                    import ovo_acceptance.error_semantics as module
                    return module
    return None


_SHARED = _shared()
if _SHARED is None:
    from .error_semantics_local import *  # noqa: F401,F403
else:
    CODES = _SHARED.CODES
    FAMILIES = _SHARED.FAMILIES

    class SemanticError(_SHARED.SemanticError):
        @property
        def payload(self) -> Dict[str, Any]:
            body = super().payload
            body["semantics"] = SCHEMA
            return body

    def classify(exc: BaseException) -> str:
        return _SHARED.classify(exc)

    def describe(exc: BaseException) -> Dict[str, Any]:
        body = _SHARED.describe(exc)
        body["semantics"] = SCHEMA
        return body

    def human_lines(payload: Dict[str, Any]) -> list:
        return _SHARED.human_lines(payload)
