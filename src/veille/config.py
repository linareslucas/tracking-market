"""Application settings, loaded from environment variables / .env."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="VEILLE_", extra="ignore")

    env: str = "dev"
    database_url: str = "postgresql+psycopg://veille:veille@localhost:5432/veille"
    raw_storage_dir: Path = Path("./data/raw")
    timezone: str = "Europe/Paris"
    log_level: str = "INFO"
    log_json: bool = True

    # Outbound HTTP etiquette
    http_user_agent: str = "veille-marches/0.1 (public procurement monitoring)"
    http_timeout_s: float = 60.0
    http_max_retries: int = 5

    # Resource caps (VPS: 4 vCPU, 7.6 GB RAM)
    duckdb_memory_limit: str = "1GB"

    # Public base URL of the web app (links in e-mails)
    public_url: str = "https://tracking-market.agence-indivisible.fr"

    # Outgoing e-mail (digest, alerts). Port 587 + STARTTLS, or 465 + SSL.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_security: str = "starttls"  # starttls | ssl | none
    mail_from: str = ""
    mail_from_name: str = "Tracking Market"

    # Digest: lists matches scored at least this much first; others are only counted.
    digest_min_score: int = 40
    # At most this many notices per search in the e-mail; the rest are linked.
    digest_max_items: int = 15

    # Enabled connectors for the scheduler (comma-separated)
    enabled_connectors: str = "dummy"

    # LLM (phase 2)
    llm_provider: str = "anthropic"
    llm_model: str = "claude-haiku-5-5"
    llm_effort: str = "low"
    # Hard daily cap on LLM spend (the API bills in USD). 0 disables qualification.
    llm_daily_budget_usd: float = 1.0
    # Long descriptions are cut (explicitly marked) to bound the cost of one call.
    llm_max_description_chars: int = 12000

    # The agency itself: its site (projects, skills) and its SIREN (contracts won, from DECP)
    # are what the AI compares the open procedures with ("sélection du jour").
    agency_name: str = "Indivisible"
    agency_site_url: str = "https://dev.agence-indivisible.fr"
    agency_siren: str = "839042611"
    # The daily choice compares a dozen files in one call: worth more thinking than a triage.
    llm_picks_effort: str = "high"

    @property
    def enabled_connector_list(self) -> list[str]:
        return [c.strip() for c in self.enabled_connectors.split(",") if c.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
