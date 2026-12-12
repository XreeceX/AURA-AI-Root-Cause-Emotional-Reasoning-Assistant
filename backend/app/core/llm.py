"""Model clients and the single `ask` entry point.

- Claude (cloud): planning and writing, only ever sees privacy-routed, redacted text
  plus the cloud view of your profile.
- Local model via Ollama: everything the privacy router marks private.
"""
import json
import os
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from ..settings import settings
from . import audit
from .gate import classify
from .profile import cloud_view, load_profile, private_topics

SYSTEM_PROMPT = (
    "You are AURA, a personal assistant for one person. "
    "Be concise and practical. Use the profile below to personalise answers. "
    "Placeholders like [EMAIL] or [PHONE] stand for details removed for privacy: keep them as they are. "
    "You cannot take actions yet: when an action is needed, say exactly what you would do and ask for approval."
)

FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclass
class Answer:
    route: str
    model: str
    text: str
    reasons: List[str] = field(default_factory=list)
    redactions: List[str] = field(default_factory=list)
    dry_run: bool = False
    payload: Optional[Dict[str, Any]] = None


# ---------- status ----------

def _claude_credentials() -> str:
    if settings.anthropic_api_key.strip():
        return "api key (.env)"
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "api key (env)"
    if os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return "auth token (env)"
    if (Path.home() / ".config" / "anthropic").exists():
        return "ant sign-in profile"
    return "none"


def _ollama_models() -> Optional[List[str]]:
    try:
        with urllib.request.urlopen(f"{settings.ollama_url}/api/tags", timeout=2) as r:
            return [m["name"] for m in json.load(r).get("models", [])]
    except (urllib.error.URLError, OSError, ValueError):
        return None


def status() -> Dict[str, Any]:
    try:
        import anthropic  # noqa: F401
        sdk = True
    except ImportError:
        sdk = False
    models = _ollama_models()
    return {
        "claude": {"sdk_installed": sdk, "credentials": _claude_credentials(), "model": settings.claude_model},
        "local": {
            "ollama_running": models is not None,
            "model": settings.local_model,
            "model_pulled": bool(models) and any(m.split(":")[0] == settings.local_model.split(":")[0] for m in models),
            "embeddings_ready": bool(models) and any(m.split(":")[0] == settings.embed_model.split(":")[0] for m in models),
        },
    }


# ---------- request building ----------

def _system_blocks(profile: Dict[str, Any], cloud: bool) -> List[Dict[str, Any]]:
    view = cloud_view(profile) if cloud else profile
    profile_text = "Profile:\n" + yaml.safe_dump(view, sort_keys=True, allow_unicode=True)
    return [
        {"type": "text", "text": SYSTEM_PROMPT},
        # Stable prefix: cached so repeat requests are cheaper.
        {"type": "text", "text": profile_text, "cache_control": {"type": "ephemeral"}},
    ]


def build_claude_request(text: str, profile: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "model": settings.claude_model,
        "max_tokens": settings.claude_max_tokens,
        "betas": [FALLBACK_BETA],
        "fallbacks": "default",  # on a safety decline, the API retries on a fallback model
        "output_config": {"effort": settings.claude_effort},
        "system": _system_blocks(profile, cloud=True),
        "messages": [{"role": "user", "content": text}],
    }


def build_local_request(text: str, profile: Dict[str, Any]) -> Dict[str, Any]:
    system = "\n\n".join(b["text"] for b in _system_blocks(profile, cloud=False))
    return {
        "model": settings.local_model,
        "stream": False,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": text}],
    }


# ---------- calls ----------

def create_claude_message(request: Dict[str, Any]):
    """Single Claude call. Returns the raw response; maps SDK errors to RuntimeError."""
    import anthropic

    key = settings.anthropic_api_key.strip()
    # An empty .env slot must not override another credential source.
    client = anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()
    try:
        return client.beta.messages.create(**request)
    except anthropic.AuthenticationError:
        raise RuntimeError("Claude sign-in missing or invalid: set ANTHROPIC_API_KEY in X:\\AURA\\.env.") from None
    except anthropic.RateLimitError:
        raise RuntimeError("Claude rate limit reached after retries. Try again shortly.") from None
    except anthropic.APIStatusError as e:
        raise RuntimeError(f"Claude API error {e.status_code}: {e.message}") from None
    except anthropic.APIConnectionError:
        raise RuntimeError("Could not reach the Claude API. Check the internet connection.") from None


def refusal_text(response) -> str:
    category = getattr(response.stop_details, "category", None) if response.stop_details else None
    return f"(Claude declined this request{f': {category}' if category else ''}.)"


def call_claude(request: Dict[str, Any]) -> str:
    response = create_claude_message(request)
    if response.stop_reason == "refusal":
        return refusal_text(response)
    return "".join(b.text for b in response.content if b.type == "text").strip()


def chat_local(request: Dict[str, Any]) -> Dict[str, Any]:
    """One Ollama chat call. Returns the full assistant message (content and any tool_calls)."""
    data = json.dumps(request).encode("utf-8")
    req = urllib.request.Request(f"{settings.ollama_url}/api/chat", data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.load(r)["message"]
    except (urllib.error.URLError, OSError) as e:
        raise RuntimeError(f"Local model unavailable ({e}). Is Ollama running with `{settings.local_model}` pulled?") from None
    except (KeyError, ValueError) as e:
        raise RuntimeError(f"Local model returned an unexpected reply ({e}).") from None


def call_local(request: Dict[str, Any]) -> str:
    return (chat_local(request).get("content") or "").strip()


# ---------- entry point ----------

def ask(text: str, dry_run: bool = False, force_local: bool = False, profile: Dict[str, Any] = None) -> Answer:
    profile = load_profile() if profile is None else profile
    decision = classify(text, private_topics(profile))
    if force_local and decision.route == "claude":
        decision.route, decision.text = "local", text
        decision.reasons = ["forced local"]

    if decision.route == "claude":
        request = build_claude_request(decision.text, profile)
        model = settings.claude_model
    else:
        request = build_local_request(decision.text, profile)
        model = settings.local_model

    answer = Answer(route=decision.route, model=model, text="", reasons=decision.reasons,
                    redactions=decision.redactions, dry_run=dry_run)
    if dry_run:
        answer.payload = request
        audit.log("dry_run", route=decision.route, model=model, reasons=decision.reasons)
        return answer

    # Record what leaves the machine before it leaves.
    audit.log("request", route=decision.route, model=model, reasons=decision.reasons,
              redactions=decision.redactions,
              sent_to_cloud=request if decision.route == "claude" else None)
    try:
        answer.text = call_claude(request) if decision.route == "claude" else call_local(request)
        audit.log("response", route=decision.route, model=model, ok=True)
    except RuntimeError as e:
        audit.log("response", route=decision.route, model=model, ok=False, error=str(e))
        raise
    return answer


def answer_dict(a: Answer) -> Dict[str, Any]:
    return asdict(a)
