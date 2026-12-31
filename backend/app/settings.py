"""Typed application settings.

All numeric limits are copied from the master plan's configuration baseline. They are
validated here once and read from ``Settings`` everywhere else — no layer re-declares them.

Secrets never live here: ``database_url`` is read from the environment/``.env`` and Oracle
passwords are referenced by environment-variable *name* (see ``task02``).
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, PrivateAttr, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LOCAL_ENVS = frozenset({"local", "test"})

#: Convenience default for local/test only. Production must set ``QB_DATABASE_URL``.
DEV_DATABASE_URL = (
    "postgresql+psycopg://querybot:querybot_dev_password@127.0.0.1:5432/querybot"
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="QB_",
        env_file=("../.env", ".env"),
        env_file_encoding="utf-8",
        extra="forbid",
        case_sensitive=False,
        # Validation errors must never echo a DSN/password back into operator logs.
        hide_input_in_errors=True,
    )

    # --- runtime ---
    env: Literal["local", "test", "staging", "prod"] = "local"
    database_url: str = DEV_DATABASE_URL
    log_level: str = "INFO"
    frontend_dist: str | None = None

    # Existing local configuration uses unprefixed OpenRouter variable names.
    openrouter_api_key: SecretStr | None = Field(default=None, validation_alias="OPENROUTER_API_KEY")
    openrouter_model: str | None = Field(default=None, validation_alias="OPENROUTER_MODEL")
    openrouter_embedding_model: str | None = Field(default=None, validation_alias="OPENROUTER_EMBEDDING_MODEL")
    openrouter_temperature: float = Field(default=0.0, ge=0, le=2, validation_alias="OPENROUTER_TEMPERATURE")
    openrouter_streaming: bool = Field(default=True, validation_alias="OPENROUTER_STREAMING")

    # --- identity ---
    fixture_auth_enabled: bool = True
    local_prototype: bool = False
    _oracle_sessions: dict = PrivateAttr(default_factory=dict)
    oidc_issuer: str | None = None
    oidc_audience: str | None = None
    oidc_jwks_url: str | None = None
    oidc_algorithms: list[str] = Field(default_factory=lambda: ["RS256"])

    # --- sources / workers (task02) ---
    source_config_path: str = "config/sources.yaml"
    allow_unisolated_worker: bool = False
    worker_memory_limit: str = "512MB"
    worker_threads: int = 2
    worker_cpu_seconds: int = 30
    worker_max_open_files: int = 128
    worker_max_procs: int = 8
    worker_rpc_timeout_seconds: int = 20
    worker_ipc_max_bytes: int = 16_777_216
    fixture_only_mode: bool = False
    oracle_pool_max: int = 4
    oracle_pool_wait_seconds: int = 5
    duckdb_chunk_rows: int = 1_000

    # --- ingestion (task03) ---
    staging_root: str = "data/staging"
    data_root: str = "data/sources"
    import_staging_ttl_seconds: int = 86_400
    xlsx_max_entries: int = 512
    xlsx_max_entry_uncompressed_bytes: int = 20_971_520
    preview_sample_rows: int = 20
    catalog_search_default_limit: int = 20
    catalog_search_max_limit: int = 50
    catalog_refresh_seconds: int = 300
    catalog_index_timeout_seconds: int = 120
    python_sandbox_image: str | None = None
    ingestion_worker_memory_limit: str = "512MB"
    ingestion_worker_timeout_seconds: int = 60

    # --- master-plan limits (do not invent new values) ---
    upload_max_bytes: int = 26_214_400
    xlsx_uncompressed_max_bytes: int = 104_857_600
    import_max_sheets: int = 10
    workbook_header_aliases: dict[str, str] = Field(default_factory=dict, max_length=64)
    import_max_rows: int = 100_000
    result_max_rows: int = 10_000
    result_max_bytes: int = 10_485_760
    result_ttl_seconds: int = 86_400
    grid_default_limit: int = 100
    grid_max_limit: int = 500
    source_executions_per_turn: int = 4
    sql_repair_limit: int = 1
    query_timeout_seconds: int = 15
    turn_timeout_seconds: int = 60
    active_runs_per_workspace: int = 2
    turns_per_user_per_minute: int = 12
    turns_per_workspace_per_minute: int = 60
    max_tool_calls: int = 8
    max_model_decisions: int = 6
    deep_model_decisions: int = 14
    deep_tool_calls: int = 24
    deep_source_executions: int = 12
    deep_turn_timeout_seconds: int = 180
    deep_sql_repair_limit: int = 2
    max_investigation_tokens: int = 200_000
    synthesis_time_fraction: float = Field(default=0.25, ge=0, le=0.5)
    synthesis_output_tokens: int = Field(default=6144, ge=0, le=8192)
    metadata_expansions_per_call: int = 2
    model_context_max_objects: int = 20
    model_context_max_columns: int = 200
    model_context_input_tokens: int = 24_000
    recall_prefetch_enabled: bool = False
    recall_search_attempts: int = Field(default=2, ge=1, le=4)
    recall_search_seconds: float = Field(default=2.5, gt=0, le=15)
    recall_answer_reserve_seconds: float = Field(default=10, gt=0, le=25)
    max_clarifications_per_turn: int = 1
    tool_output_max_bytes: int = 2_097_152
    tool_summary_max_bytes: int = 8_192

    @field_validator("database_url")
    @classmethod
    def _database_url_scheme(cls, value: str) -> str:
        if not value.startswith("postgresql+psycopg://"):
            raise ValueError("database_url must use the postgresql+psycopg:// scheme")
        return value

    @model_validator(mode="after")
    def _require_secure_production_config(self) -> Self:
        if self.local_prototype and (self.env not in LOCAL_ENVS or not self.fixture_auth_enabled):
            raise ValueError("The prototype requires local fixture auth")
        if self.env not in LOCAL_ENVS:
            if self.fixture_auth_enabled:
                raise ValueError("fixture_auth_enabled is allowed only when env is local or test")
            if self.allow_unisolated_worker:
                raise ValueError("allow_unisolated_worker is allowed only when env is local or test")
            for name in ("oidc_issuer", "oidc_audience", "oidc_jwks_url"):
                if not getattr(self, name):
                    raise ValueError(f"{name} is required when env is not local or test")
            if self.database_url == DEV_DATABASE_URL:
                raise ValueError(
                    "database_url must be set explicitly when env is not local or test"
                )
        return self

    @model_validator(mode="after")
    def _validate_limits(self) -> Self:
        if self.grid_default_limit > self.grid_max_limit:
            raise ValueError("grid_default_limit must not exceed grid_max_limit")
        if self.result_max_rows > self.import_max_rows:
            raise ValueError("result_max_rows must not exceed import_max_rows")
        if self.catalog_search_default_limit > self.catalog_search_max_limit:
            raise ValueError(
                "catalog_search_default_limit must not exceed catalog_search_max_limit"
            )
        if self.sql_repair_limit < 0 or self.deep_sql_repair_limit < 0:
            raise ValueError("sql_repair_limit must be >= 0")

        strictly_positive = (
            "upload_max_bytes",
            "xlsx_uncompressed_max_bytes",
            "import_max_sheets",
            "import_max_rows",
            "preview_sample_rows",
            "worker_ipc_max_bytes",
            "ingestion_worker_timeout_seconds",
            "result_max_rows",
            "result_max_bytes",
            "result_ttl_seconds",
            "grid_default_limit",
            "grid_max_limit",
            "source_executions_per_turn",
            "query_timeout_seconds",
            "turn_timeout_seconds",
            "active_runs_per_workspace",
            "turns_per_user_per_minute",
            "turns_per_workspace_per_minute",
            "max_tool_calls",
            "max_model_decisions",
            "deep_model_decisions",
            "deep_tool_calls",
            "deep_source_executions",
            "deep_turn_timeout_seconds",
            "max_investigation_tokens",
            "metadata_expansions_per_call",
            "model_context_max_objects",
            "model_context_max_columns",
            "model_context_input_tokens",
            "catalog_refresh_seconds",
            "catalog_index_timeout_seconds",
            "max_clarifications_per_turn",
            "tool_output_max_bytes",
            "tool_summary_max_bytes",
        )
        for name in strictly_positive:
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be > 0")
        return self

    @property
    def is_local(self) -> bool:
        return self.env in LOCAL_ENVS


@lru_cache
def get_settings() -> Settings:
    return Settings()
