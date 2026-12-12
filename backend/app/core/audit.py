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


def log(event: str, path: Path = None, **fields: Any) -> Dict[str, Any]:
    path = path or settings.audit_path
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event, **fields}
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False, default=_jsonable) + "\n")
    return entry
