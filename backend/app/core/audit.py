"""Append-only audit log (JSON lines) in the data folder.

Every request records where it went and, for cloud calls, the exact text that
left this machine, so you can always check what Claude saw.
"""
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

from ..settings import settings


def log(event: str, path: Path = None, **fields: Any) -> Dict[str, Any]:
    path = path or settings.audit_path
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event, **fields}
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry
