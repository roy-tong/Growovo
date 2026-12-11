"""Shared-first notification outbox with a standalone Growovo fallback (T2-3)."""
from __future__ import annotations

from . import notification_outbox_local as _local


def _shared():
    try:
        import ovo_acceptance.notification_outbox as module
        return module
    except ImportError:
        import sys
        from pathlib import Path
        for parent in Path(__file__).resolve().parents:
            for name in ("ovo-lab", "ovo-acceptance"):
                candidate = parent / name
                if (candidate / "ovo_acceptance" / "notification_outbox.py").is_file():
                    sys.path.insert(0, str(candidate))
                    import ovo_acceptance.notification_outbox as module
                    return module
    return None


_SHARED = _shared()
if _SHARED is None:
    record = _local.record
    pending = _local.pending
    deliver_pending = _local.deliver_pending
else:
    def _outbox(data_dir):
        from ..infra.ledger import _append_line, _read_jsonl_fail_loud
        from ..infra.storage import FileLock

        path = _local._path(data_dir)

        def read():
            return _read_jsonl_fail_loud(path, kind="notification outbox")

        def append(line):
            _append_line(path, line)

        return _SHARED.outbox_from_path(
            path, lock_factory=lambda p: FileLock(p.with_suffix(".lock")),
            read=read, append=append)

    def _delivery_outbox(data_dir):
        from ..infra.ledger import _append_line, _read_jsonl_fail_loud
        from ..infra.storage import FileLock

        path = _local._path(data_dir)

        def read():
            return _read_jsonl_fail_loud(path, kind="notification outbox")

        def append(line):
            _append_line(path, line)

        return _SHARED.outbox_from_path(
            path, lock_factory=lambda p: FileLock(p.with_suffix(".delivery.lock")),
            read=read, append=append)

    def record(data_dir, change):
        return _outbox(data_dir).record(change)

    def pending(data_dir):
        return _outbox(data_dir).pending()

    def deliver_pending(data_dir, sender):
        return _delivery_outbox(data_dir).deliver_pending(sender)
