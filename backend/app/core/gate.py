"""The privacy gate: keyword router first, then the local-model check on whatever it cleared.

`classify` is the single entry point for deciding whether text may go to Claude. Layers:
  1. privacy.decide       fast, always on: topics, secrets, redaction
  2. semantic_privacy     a local model reads the message for meaning (about 0.5 s)
Layer 2 can only move a message from "claude" to "local", never the other way.
If layer 2 cannot run (local model offline) the default is strict: treat it as private.
"""
from typing import Iterable

from ..settings import settings
from . import privacy, semantic_privacy
from .privacy import Decision


def classify(text: str, topics: Iterable[str]) -> Decision:
    d = privacy.decide(text, topics)
    if d.route == "local" or not settings.privacy_semantic or not text.strip():
        return d
    sample = text if len(text) <= 2000 else text[:1000] + " ... " + text[-1000:]  # long text: look at both ends
    verdict = semantic_privacy.is_sensitive(sample)
    if verdict is None:
        if settings.privacy_strict:
            return Decision(route="local", text=text, reasons=["semantic check unavailable (strict mode)"])
        return d
    sensitive, category = verdict
    if sensitive:
        return Decision(route="local", text=text, reasons=[f"semantic:{category}"])
    return d
