"""Append-only audit log (JSON lines) in the data folder.

Every request records where it went and, for cloud calls, the exact text that
left this machine, so you can always check what Claude saw.
"""
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

from ..settings import settings


def _jsonable(o: Any) -> Any:
    """Fallback encoder: SDK response blocks are pydantic models, not plain dicts."""
    if hasattr(o, "model_dump"):
        return o.model_dump()
    if hasattr(o, "__dict__"):
        return vars(o)
    return str(o)


MAX_BYTES = 20 * 1024 * 1024  # each cloud request logs its full payload, so the log grows fast
KEEP = 5


def _rotate(path: Path) -> None:
    """audit.jsonl -> audit.1.jsonl -> ... -> audit.5.jsonl (oldest dropped)."""
    if not path.exists() or path.stat().st_size < MAX_BYTES:
        return
    stem, suffix = path.stem, path.suffix
    oldest = path.with_name(f"{stem}.{KEEP}{suffix}")
    oldest.unlink(missing_ok=True)
    for i in range(KEEP - 1, 0, -1):
        src = path.with_name(f"{stem}.{i}{suffix}")
        if src.exists():
            src.rename(path.with_name(f"{stem}.{i + 1}{suffix}"))
    path.rename(path.with_name(f"{stem}.1{suffix}"))


def log(event: str, path: Path = None, **fields: Any) -> Dict[str, Any]:
    path = path or settings.audit_path
    path.parent.mkdir(parents=True, exist_ok=True)
    _rotate(path)
    entry = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event, **fields}
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False, default=_jsonable) + "\n")
    return entry
