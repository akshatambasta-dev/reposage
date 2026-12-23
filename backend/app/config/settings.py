"""Typed application settings loaded safely from environment variables."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_ALLOWED_EXTENSIONS: tuple[str, ...] = (
    ".py",
    ".js",
    ".jsx",
    ".cjs",
    ".mjs",
    ".ts",
    ".tsx",
    ".mts",
    ".cts",
    ".sh",
    ".md",
    ".rst",
    ".txt",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".sql",
    ".html",
    ".css",
)

DEFAULT_EXCLUDED_DIRS: tuple[str, ...] = (
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    "dist",
    "build",
    ".next",
    ".nuxt",
    "coverage",
    "htmlcov",
    "target",
    "out",
    "uploads",
    "logs",
    "qdrant_storage",
)

DEFAULT_EXCLUDED_FILE_PATTERNS: tuple[str, ...] = (
    ".env",
    ".env.*",
    "*.env",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "id_rsa*",
    "id_ed25519*",
    "*secret*",
    "*credential*",
    "*credentials*",
    "*.min.js",
    "*.min.css",
    "*.map",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "uv.lock",
    "poetry.lock",
)


class Settings(BaseSettings):
    """Centralized configuration for RepoSage."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    reposage_app_name: str = "RepoSage"
    reposage_app_version: str = "0.1.0"
    reposage_env: str = "development"
    reposage_log_level: str = "INFO"
    reposage_public_mode: bool = False

    # Rate limiting
    reposage_rate_limit_enabled: bool = True
    reposage_rate_limit_chat_per_hour: int = Field(default=30, ge=1)
    reposage_rate_limit_index_per_hour: int = Field(default=15, ge=1)

    # Storage paths
    reposage_data_dir: Path = Path("data")
    reposage_db_path: Path = Path("data/reposage.db")
    reposage_qdrant_path: str = "data/qdrant_storage"
    reposage_qdrant_url: str = ""
    reposage_qdrant_api_key: SecretStr = SecretStr("")
    reposage_database_url: str = ""  # optional Postgres DSN placeholder for future scale

    # CORS
    reposage_cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # LLM provider config
    reposage_llm_provider: str = "gemini"  # gemini | openai_compatible | mock
    gemini_api_key: SecretStr = SecretStr("")
    reposage_gemini_model: str = "gemini-4-hydrogen"
    reposage_gemini_fallback_models: str = "gemini-3.5-flash-lite,gemini-3.1-flash-lite"

    # Optional OpenAI-compatible provider (e.g., NVIDIA NIM, Ollama)
    nvidia_api_key: SecretStr = SecretStr("")
    reposage_openai_base_url: str = "https://integrate.api.nvidia.com/v1"
    reposage_openai_model: str = "meta/llama-3.1-70b-instruct"

    # Embedding provider config
    reposage_embedding_provider: str = "sentence_transformers"  # sentence_transformers | hash
    reposage_embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    reposage_gemini_embedding_model: str = "gemini-embedding-001"
    reposage_embedding_dim: int = 384

    # GitHub optional read-only token
    github_token: SecretStr = SecretStr("")

    # Parser & index schema versions
    parser_version: str = "tree-sitter-v1"
    index_schema_version: str = "schema-v1"

    # Safety & ingestion limits
    reposage_max_file_bytes: int = Field(default=524_288, ge=1024)
    reposage_max_files: int = Field(default=2000, ge=1)
    reposage_max_total_bytes: int = Field(default=52_428_800, ge=1024)
    reposage_max_chunk_lines: int = Field(default=120, ge=10)

    # Bounded agent workflow limits
    reposage_max_retries: int = Field(default=2, ge=0, le=5)
    reposage_max_tool_calls: int = Field(default=8, ge=1, le=25)
    reposage_max_context_chunks: int = Field(default=12, ge=1, le=40)
    reposage_max_context_chars: int = Field(default=24_000, ge=1000, le=120_000)
    reposage_llm_timeout_seconds: float = Field(default=45.0, ge=1.0, le=180.0)

    # File policy
    allowed_extensions: tuple[str, ...] = DEFAULT_ALLOWED_EXTENSIONS
    excluded_dirs: tuple[str, ...] = DEFAULT_EXCLUDED_DIRS
    excluded_file_patterns: tuple[str, ...] = DEFAULT_EXCLUDED_FILE_PATTERNS

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.reposage_cors_origins.split(",") if o.strip()]

    @property
    def gemini_fallback_models_list(self) -> list[str]:
        return [m.strip() for m in self.reposage_gemini_fallback_models.split(",") if m.strip()]

    @property
    def has_gemini_key(self) -> bool:
        return bool(self.gemini_api_key.get_secret_value().strip())

    @property
    def has_github_token(self) -> bool:
        return bool(self.github_token.get_secret_value().strip())

    @property
    def has_qdrant_url(self) -> bool:
        return bool(self.reposage_qdrant_url.strip())

    @property
    def has_qdrant_api_key(self) -> bool:
        return bool(self.reposage_qdrant_api_key.get_secret_value().strip())

    def safe_summary(self) -> dict[str, object]:
        """Return non-secret settings summary safe for health endpoints and logs."""
        return {
            "app_name": self.reposage_app_name,
            "version": self.reposage_app_version,
            "env": self.reposage_env,
            "public_mode": self.reposage_public_mode,
            "llm_provider": self.reposage_llm_provider,
            "llm_model": self.reposage_gemini_model
            if self.reposage_llm_provider == "gemini"
            else self.reposage_openai_model,
            "gemini_key_configured": self.has_gemini_key,
            "embedding_provider": self.reposage_embedding_provider,
            "embedding_model": self.reposage_embedding_model,
            "github_token_configured": self.has_github_token,
            "qdrant_url_configured": self.has_qdrant_url,
            "database_backend": "postgres" if self.reposage_database_url.strip() else "sqlite",
            "parser_version": self.parser_version,
            "index_schema_version": self.index_schema_version,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
