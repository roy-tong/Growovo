"""Single-call preview-only preflight packer (`mkt preflight-pack`).

Always runs with ``dry=True``; validates target eligibility, dedupe, suppression,
and quota headroom without executing any live send, reply, or follow action.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Sequence


def preflight_pack(
    *,
    channel: str,
    actions: Sequence[Mapping[str, Any]],
    suppressed_ids: Iterable[str] = (),
    already_done_ids: Iterable[str] = (),
    wave_target: int = 0,
    channel_paused: bool = False,
) -> Dict[str, Any]:
    """Simulate a wave preflight (`dry: True`) and classify skips honestly."""
    suppressed = {str(x) for x in suppressed_ids}
    done = {str(x) for x in already_done_ids}
    ready: List[Dict[str, Any]] = []
    skipped: List[Dict[str, str]] = []
    cap = int(wave_target) if wave_target and wave_target > 0 else len(actions)

    for item in actions:
        aid = str(item.get("id") or "")
        text = str(item.get("text") or "").strip()
        if channel_paused:
            skipped.append({"id": aid, "reason": "channel_paused"})
            continue
        if aid and aid in done:
            skipped.append({"id": aid, "reason": "already_done"})
            continue
        if aid and aid in suppressed:
            skipped.append({"id": aid, "reason": "suppressed"})
            continue
        if not text:
            skipped.append({"id": aid, "reason": "text_empty"})
            continue
        if len(ready) >= cap:
            skipped.append({"id": aid, "reason": "wave_target_met"})
            continue
        ready.append({"id": aid, "channel": channel, "preview_chars": len(text)})

    return {
        "dry": True,
        "live_executed": False,
        "channel": channel,
        "ready_count": len(ready),
        "skipped_count": len(skipped),
        "ready": ready,
        "skipped": skipped,
        "boundary": "Preview-only preflight; no external actions executed and no account credentials touched.",
    }
