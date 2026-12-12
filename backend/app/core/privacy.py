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
# Grown from `evals/privacy_eval.py`: the first version only matched the exact words I thought of
# and kept 26% of natural private phrasings local. Words that are mostly harmless on their own
# ("scan", "operation", "rent", "will") are left out on purpose; the semantic check covers those.
BASELINE_TOPICS = (
    # health
    "health", "medical", "medication", "medicine", "prescription", "diagnosis", "diagnosed", "therapy", "therapist", "psychiatrist",
    "counsellor", "counselling", "counselor", "pregnancy", "pregnant", "doctor", "gp", "nhs", "hospital", "clinic", "nurse", "surgeon",
    "surgery", "dentist", "physiotherapy", "chemotherapy", "chemo", "blood test", "blood pressure", "test results", "sick note",
    "symptom", "symptoms", "illness", "disease", "cancer", "diabetes", "diabetic", "asthma", "migraine", "hiv", "mri", "cholesterol",
    "rash", "fever", "inhaler", "antidepressant", "antidepressants", "anxiety", "depressed", "depression", "panic attack",
    "panic attacks", "mental health", "in pain", "std", "sti",
    # money
    "bank", "bank account", "account balance", "sort code", "overdraft", "credit card", "debit card", "credit score", "mortgage",
    "debt", "loan", "remortgage", "remortgaging", "payslip", "salary", "pension", "savings", "investments", "tax return", "tax bill", "insurance claim", "i owe",
    "net worth", "bankruptcy",
    # identity
    "passport", "visa", "immigration", "national insurance", "driving licence", "driving license", "driver's license", "date of birth",
    "dob", "home address", "social security", "ssn", "id card", "birth certificate",
    # legal
    "lawyer", "solicitor", "attorney", "barrister", "speeding ticket", "speeding fine", "divorce", "court", "custody", "sued", "lawsuit", "legal action", "tribunal", "my will", "last will",
    # credentials
    "password", "passcode", "passphrase", "2fa", "recovery phrase", "seed phrase", "verification code", "one-time code", "otp", "cvv",
)

# Values that are never sent anywhere, even redacted: the request stays local.
SECRET_PATTERNS = {
    "card_number": re.compile(r"\b(?:\d[ -]?){13,19}\b"),
    "password": re.compile(r"(?i)\b(?:password|passcode|passphrase|pin|secret|token)\s*(?:[:=]|\bis\b)\s*\S+"),
    "iban": re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){3,7}(?:[ ]?[A-Z0-9]{1,4})?\b"),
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
