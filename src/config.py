"""Application configuration and constants."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

CANONICAL_REFUSAL = (
    "I don't know. I could not find information to answer this question "
    "in the available documents."
)
GENERIC_NOT_FOUND = "Document or section not found."
VALID_TEAMS = {"hr", "finance", "general"}
PUBLIC_TEAM_TAG = "all"


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables and optional .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Secure Knowledge Assistant"
    docs_dir: Path = Path(os.getenv("DOCS_DIR", "./sample_docs"))
    data_dir: Path = Path(os.getenv("DATA_DIR", "./data"))
    qdrant_url: str = os.getenv("QDRANT_URL", "")
    qdrant_path: Path = Path(os.getenv("QDRANT_PATH", "./data/qdrant"))
    qdrant_collection: str = os.getenv("QDRANT_COLLECTION", "knowledge_chunks")
    audit_log_path: Path = Path(os.getenv("AUDIT_LOG_PATH", "./logs/audit.jsonl"))

    chunk_mode: Literal["chapter", "subsection"] = "subsection"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    reranker_model: str = "Xenova/ms-marco-MiniLM-L-6-v2"
    retrieval_candidates: int = 20
    rerank_top_k: int = 5
    min_rerank_score: float = -1.5
    min_not_found_delay_ms: float = 12.0

    llm_provider: str = "auto"
    llm_model: str = ""
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    gemini_api_key: str = ""
    google_api_key: str = ""
    ollama_base_url: str = "http://localhost:11434"

    hr_api_key: str = "hr_key"
    finance_api_key: str = "finance_key"
    general_api_key: str = "general_key"
    revoked_api_key: str = "revoked_key"
    api_keys_json: str = ""

    def resolved_llm_provider(self) -> str:
        """Determine the active LLM provider from explicit setting or available API keys."""
        provider = (self.llm_provider or "auto").strip().lower()
        if provider != "auto":
            return provider
        if self.openai_api_key:
            return "openai"
        if self.anthropic_api_key:
            return "anthropic"
        if self.gemini_api_key or self.google_api_key:
            return "gemini"
        return "local"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
