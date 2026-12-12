"""Privacy router: decides whether a request may go to Claude, and redacts what does.

Rules (Phase 0, deliberately simple and conservative):
1. If the text mentions a never-send topic from the profile, or contains a
   secret-looking value (card number, password), it goes to the LOCAL model only.
2. Otherwise personal identifiers (emails, phone numbers, ID numbers) are
   replaced with placeholders, and the redacted text may go to Claude.
"""
import re
from dataclasses import dataclass, field
from typing import Iterable, List

# Values that are never sent anywhere, even redacted: the request stays local.
SECRET_PATTERNS = {
    "card_number": re.compile(r"\b(?:\d[ -]?){13,19}\b"),
    "password": re.compile(r"(?i)\b(?:password|passcode|pin)\s*[:=]\s*\S+"),
    "iban": re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){3,7}\b"),
}

# Identifiers that are replaced with placeholders before text leaves the machine.
REDACT_PATTERNS = {
    "EMAIL": re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"),
    "PHONE": re.compile(r"(?<!\w)\+?\d[\d ()-]{7,}\d\b"),
    "ID_NUMBER": re.compile(r"\b\d{3}-\d{2}-\d{4}\b|\b[A-Z]{2}\d{6}[A-D]\b"),
}


@dataclass
class Decision:
    route: str  # "local" or "claude"
    text: str  # what the chosen model will receive
    reasons: List[str] = field(default_factory=list)
    redactions: List[str] = field(default_factory=list)


def _topic_hits(text: str, topics: Iterable[str]) -> List[str]:
    lowered = text.lower()
    return [t for t in topics if re.search(r"\b" + re.escape(t.lower()) + r"\b", lowered)]


def redact(text: str):
    found = []
    for label, pattern in REDACT_PATTERNS.items():
        text, n = pattern.subn(f"[{label}]", text)
        if n:
            found.append(f"{label} x{n}")
    return text, found


def decide(text: str, never_send_topics: Iterable[str]) -> Decision:
    reasons = [f"secret:{name}" for name, p in SECRET_PATTERNS.items() if p.search(text)]
    reasons += [f"topic:{t}" for t in _topic_hits(text, never_send_topics)]
    if reasons:
        return Decision(route="local", text=text, reasons=reasons)
    redacted, found = redact(text)
    return Decision(route="claude", text=redacted, reasons=["no private topic"], redactions=found)
