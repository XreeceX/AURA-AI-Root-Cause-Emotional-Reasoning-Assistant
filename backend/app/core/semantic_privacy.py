"""Semantic privacy check: asks the LOCAL model whether a message is sensitive.

Keywords alone kept only ~7% of unfamiliar private phrasings local (see evals/privacy_eval.py),
because people do not say "health"; they say "I get dizzy whenever I stand up". This second
pass runs on this machine (nothing is sent anywhere) and catches meaning, not words.

It runs only on text the keyword router already cleared, so it can only make routing safer.
If the local model cannot answer, `is_sensitive` returns None and the caller decides
(default: strict, treat as sensitive).
"""
import json
import urllib.error
import urllib.request
from collections import OrderedDict
from typing import Optional, Tuple

from ..settings import settings

CATEGORIES = ["health", "finance", "identity", "legal", "credentials", "relationships", "other_private", "none"]

SYSTEM = (
    "You are the privacy gate of a personal assistant. Decide whether the user's message reveals sensitive "
    "personal information about the user or people close to them. Sensitive means: health, symptoms, treatment or "
    "mental health; money, income, debts or accounts; identity documents or personal identifiers; legal or police "
    "matters; passwords, codes or keys; sexuality, intimate or relationship matters; family or children's personal "
    "problems; anything confidential. NOT sensitive: general knowledge questions, everyday planning and errands, "
    "entertainment, shopping, travel plans, work tasks, public facts, writing help. When a message describes the "
    "user's OWN private situation, it is sensitive even without any obvious keyword. Answer with JSON only."
)

SCHEMA = {
    "type": "object",
    "properties": {"sensitive": {"type": "boolean"}, "category": {"type": "string", "enum": CATEGORIES}},
    "required": ["sensitive", "category"],
}

_cache: "OrderedDict[str, Tuple[bool, str]]" = OrderedDict()
CACHE_SIZE = 500


def _ask(text: str) -> Tuple[bool, str]:
    body = json.dumps({
        "model": settings.privacy_model or settings.local_model, "stream": False, "think": False, "format": SCHEMA,
        "options": {"temperature": 0, "num_predict": 40},
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": text[:2000]}],
    }).encode("utf-8")
    req = urllib.request.Request(f"{settings.ollama_url}/api/chat", data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        verdict = json.loads(json.load(r)["message"]["content"])
    return bool(verdict["sensitive"]), str(verdict.get("category", "other_private"))


def is_sensitive(text: str) -> Optional[Tuple[bool, str]]:
    """(sensitive, category), or None when the local model could not give an answer."""
    key = " ".join(text.lower().split())
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    try:
        verdict = _ask(text)
    except (urllib.error.URLError, OSError, KeyError, ValueError, TypeError):
        return None
    _cache[key] = verdict
    if len(_cache) > CACHE_SIZE:
        _cache.popitem(last=False)
    return verdict


def clear_cache() -> None:
    _cache.clear()
