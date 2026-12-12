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


def looks_private(*texts: str) -> bool:
    """True if any text trips the privacy router (used to flag new items private automatically)."""
    from .gate import classify

    topics = private_topics(load_profile())
    return any(classify(t, topics).route == "local" for t in texts if t)


def private_topics(profile: Dict[str, Any]):
    """Your never-send topics plus the built-in baseline (unless you turn the baseline off)."""
    from .privacy import BASELINE_TOPICS

    priv = profile.get("privacy") or {}
    mine = [str(t) for t in priv.get("never_send_topics") or []]
    return mine if priv.get("disable_baseline") else list(dict.fromkeys(mine + list(BASELINE_TOPICS)))
