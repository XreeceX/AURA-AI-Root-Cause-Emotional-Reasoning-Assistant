"""AURA settings.

Personal data never lives inside this repository (it is public on GitHub).
Everything personal goes in ``data_dir``, which defaults to an ``AURA-data``
folder next to the repo (e.g. ``X:\\AURA-data``) and can be moved with the
``AURA_DATA_DIR`` environment variable.
"""
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = REPO_ROOT.parent / "AURA-data"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AURA_", env_file=REPO_ROOT / ".env", extra="ignore")

    data_dir: Path = DEFAULT_DATA_DIR

    # Claude: main brain and cheap triage model
    claude_model: str = "claude-opus-5-5"
    claude_triage_model: str = "claude-haiku-5-5"
    claude_effort: str = "medium"  # low | medium | high | xhigh | max
    claude_max_tokens: int = 16000

    # Local model for the private tier (served by Ollama)
    ollama_url: str = "http://127.0.0.1:11434"
    local_model: str = "qwen3:8b"
    embed_model: str = "nomic-embed-text"  # local embeddings for semantic memory search

    # Semantic privacy check (a local model reads each message before it can go to Claude)
    privacy_semantic: bool = True
    privacy_model: str = ""  # empty = use local_model
    # strict: if the check cannot run (local model offline) the message is treated as private.
    privacy_strict: bool = True

    # Spend caps for Claude (USD). Local-model use is free and not counted.
    daily_budget_usd: float = 3.0
    monthly_budget_usd: float = 30.0

    # Local speech-to-text (faster-whisper). Audio never leaves this machine.
    stt_model: str = "small"  # tiny | base | small | medium | large-v3 ...  (small is ~460 MB)
    stt_device: str = "cpu"  # cpu | cuda | auto  (cuda needs CUDA 12 libraries)
    stt_language: str = ""  # e.g. "en"; empty = detect

    # Web lookups (restaurants, jobs) send your SEARCH WORDS to openstreetmap.org / remotive.com /
    # arbeitnow.com, never your data. Off by default; every lookup is written to the audit log.
    web_lookups_enabled: bool = False

    # Proactive features
    scheduler_enabled: bool = True
    brief_time: str = "07:30"  # local time, HH:MM
    brief_use_model: bool = True  # polish the brief with the local model (falls back to plain text)
    reminder_lead_minutes: int = 15

    # API server: localhost only
    host: str = "127.0.0.1"
    port: int = 8000

    # Keys you fill in yourself in .env (gitignored). Empty = not configured.
    anthropic_api_key: str = Field(default="", validation_alias="ANTHROPIC_API_KEY")
    google_client_id: str = Field(default="", validation_alias="GOOGLE_CLIENT_ID")
    google_client_secret: str = Field(default="", validation_alias="GOOGLE_CLIENT_SECRET")
    google_places_api_key: str = Field(default="", validation_alias="GOOGLE_PLACES_API_KEY")
    telegram_bot_token: str = Field(default="", validation_alias="TELEGRAM_BOT_TOKEN")
    telegram_chat_id: str = Field(default="", validation_alias="TELEGRAM_CHAT_ID")  # the ONLY chat AURA will obey
    # Tools you may approve from your phone. Anything outward-facing (e.g. send_draft) stays dashboard-only.
    phone_approve_tools: str = "forget,delete_event"

    @property
    def allowed_hosts(self):
        return {"127.0.0.1", "localhost", "::1"}

    @property
    def allowed_origins(self):
        return {f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}"}

    @property
    def db_url(self) -> str:
        return f"sqlite:///{(self.data_dir / 'aura.db').as_posix()}"

    @property
    def profile_path(self) -> Path:
        return self.data_dir / "profile" / "me.yaml"

    @property
    def models_dir(self) -> Path:
        return self.data_dir.parent / "AURA-models"

    @property
    def backup_dir(self) -> Path:
        return self.data_dir.parent / "AURA-backups"

    @property
    def paused_path(self) -> Path:
        return self.data_dir / "PAUSED"

    @property
    def style_guide_path(self) -> Path:
        return self.data_dir / "style" / "style_guide.md"

    @property
    def ingest_dir(self) -> Path:
        return self.data_dir / "ingest"

    @property
    def audit_path(self) -> Path:
        return self.data_dir / "logs" / "audit.jsonl"


settings = Settings()
