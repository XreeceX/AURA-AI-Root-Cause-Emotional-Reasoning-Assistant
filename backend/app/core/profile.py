"""Your personal profile (me.yaml), kept in the data folder, never in the repo."""
import copy
import shutil
from pathlib import Path
from typing import Any, Dict

import yaml

from ..settings import REPO_ROOT, settings

EXAMPLE_PATH = REPO_ROOT / "profile.example.yaml"

# Top-level sections that are never sent to a cloud model.
LOCAL_ONLY_SECTIONS = ("private", "privacy")  # even the list of sensitive topics is sensitive


def ensure_profile(path: Path = None) -> Path:
    """Create me.yaml from the example template if it doesn't exist yet."""
    path = path or settings.profile_path
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(EXAMPLE_PATH, path)
    return path


def load_profile(path: Path = None) -> Dict[str, Any]:
    path = path or settings.profile_path
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def cloud_view(profile: Dict[str, Any]) -> Dict[str, Any]:
    """The part of the profile a cloud model may see: everything except local-only sections."""
    view = copy.deepcopy(profile)
    for key in LOCAL_ONLY_SECTIONS:
        view.pop(key, None)
    return view


def private_topics(profile: Dict[str, Any]):
    return list((profile.get("privacy") or {}).get("never_send_topics") or [])
