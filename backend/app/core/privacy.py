"""Privacy router: decides whether a request may go to Claude, and redacts what does.

Rules (conservative; a keyword floor, not a guarantee, which is why the audit log exists):
1. Text is normalised first (Unicode NFKC, zero-width characters removed, whitespace
   collapsed) so fullwidth letters or hidden characters do not hide a topic.
2. If it mentions a never-send topic (your list plus a built-in baseline, including
   simple word endings: bank, banks, banking, bank's) or contains a secret-looking value
   (card number, password, API key, token, private key), it goes to the LOCAL model only.
3. Otherwise personal identifiers (emails, phone numbers, ID numbers) are replaced with
   placeholders and the redacted text may go to Claude.
"""
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable, List

# Always applied (unless the profile sets `privacy.disable_baseline: true`).
BASELINE_TOPICS = (
    "health", "medical", "medication", "prescription", "diagnosis", "therapy", "therapist", "psychiatrist",
    "pregnancy", "bank", "bank account", "credit card", "debit card", "mortgage", "debt", "payslip", "tax return",
    "password", "passcode", "passport", "visa", "immigration", "lawyer", "solicitor", "divorce",
)

# Values that are never sent anywhere, even redacted: the request stays local.
SECRET_PATTERNS = {
    "card_number": re.compile(r"\b(?:\d[ -]?){13,19}\b"),
    "password": re.compile(r"(?i)\b(?:password|passcode|passphrase|pin|secret|token)\s*(?:[:=]|\bis\b)\s*\S+"),
    "iban": re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){3,7}\b"),
    "aws_key": re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    "api_key": re.compile(r"\b(?:sk|pk|rk)[-_][A-Za-z0-9_\-]{16,}\b|\bgh[pousr]_[A-Za-z0-9]{30,}\b|\bxox[abp]-[A-Za-z0-9-]{10,}\b"),
    "jwt": re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
    "private_key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "long_token": re.compile(r"\b(?=[A-Za-z0-9+/_-]*\d)(?=[A-Za-z0-9+/_-]*[A-Za-z])[A-Za-z0-9+/_-]{40,}\b"),
}

# Identifiers that are replaced with placeholders before text leaves the machine.
REDACT_PATTERNS = {
    "EMAIL": re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"),
    "PHONE": re.compile(r"(?<!\w)\+?\d[\d ()-]{7,}\d\b"),
    "ID_NUMBER": re.compile(r"\b\d{3}-\d{2}-\d{4}\b|\b[A-Z]{2}\d{6}[A-D]\b"),
}

_ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍‎‏⁠﻿­"))
_ENDINGS = r"(?:s|es|ed|ing|'s|’s)?"


@dataclass
class Decision:
    route: str  # "local" or "claude"
    text: str  # what the chosen model will receive
    reasons: List[str] = field(default_factory=list)
    redactions: List[str] = field(default_factory=list)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_ZERO_WIDTH)
    return re.sub(r"\s+", " ", text)


def _topic_regex(topic: str) -> "re.Pattern":
    words = [re.escape(w) for w in normalize(topic).lower().split()]
    return re.compile(r"\b" + r"\s+".join(words) + _ENDINGS + r"\b")


def _topic_hits(text: str, topics: Iterable[str]) -> List[str]:
    lowered = normalize(text).lower()
    return [t for t in topics if t.strip() and _topic_regex(t).search(lowered)]


def redact(text: str):
    found = []
    for label, pattern in REDACT_PATTERNS.items():
        text, n = pattern.subn(f"[{label}]", text)
        if n:
            found.append(f"{label} x{n}")
    return text, found


def decide(text: str, never_send_topics: Iterable[str]) -> Decision:
    norm = normalize(text)
    reasons = [f"secret:{name}" for name, p in SECRET_PATTERNS.items() if p.search(text) or p.search(norm)]
    reasons += [f"topic:{t}" for t in _topic_hits(text, never_send_topics)]
    if reasons:
        return Decision(route="local", text=text, reasons=reasons)
    redacted, found = redact(text)
    return Decision(route="claude", text=redacted, reasons=["no private topic"], redactions=found)
