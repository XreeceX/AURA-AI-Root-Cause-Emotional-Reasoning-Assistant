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

    # API server: localhost only
    host: str = "127.0.0.1"
    port: int = 8000

    # Keys you fill in yourself in .env (gitignored). Empty = not configured.
    anthropic_api_key: str = Field(default="", validation_alias="ANTHROPIC_API_KEY")
    google_client_id: str = Field(default="", validation_alias="GOOGLE_CLIENT_ID")
    google_client_secret: str = Field(default="", validation_alias="GOOGLE_CLIENT_SECRET")
    google_places_api_key: str = Field(default="", validation_alias="GOOGLE_PLACES_API_KEY")
    telegram_bot_token: str = Field(default="", validation_alias="TELEGRAM_BOT_TOKEN")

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
    def audit_path(self) -> Path:
        return self.data_dir / "logs" / "audit.jsonl"


settings = Settings()
