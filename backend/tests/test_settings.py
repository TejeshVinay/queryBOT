import pytest
from pydantic import ValidationError

from app.settings import Settings, get_settings

PLAN_LIMITS = {
    "upload_max_bytes": 26_214_400,
    "xlsx_uncompressed_max_bytes": 104_857_600,
    "import_max_sheets": 10,
    "import_max_rows": 100_000,
    "result_max_rows": 10_000,
    "result_max_bytes": 10_485_760,
    "result_ttl_seconds": 86_400,
    "grid_default_limit": 100,
    "grid_max_limit": 500,
    "source_executions_per_turn": 4,
    "sql_repair_limit": 1,
    "query_timeout_seconds": 15,
    "turn_timeout_seconds": 60,
    "active_runs_per_workspace": 2,
    "max_tool_calls": 8,
    "max_model_decisions": 6,
    "metadata_expansions_per_call": 2,
    "model_context_max_objects": 20,
    "model_context_max_columns": 200,
    "max_clarifications_per_turn": 1,
    "tool_output_max_bytes": 2_097_152,
    "tool_summary_max_bytes": 8_192,
}

OIDC = {
    "oidc_issuer": "https://issuer.example",
    "oidc_audience": "querybot",
    "oidc_jwks_url": "https://issuer.example/.well-known/jwks.json",
}


def make(**overrides) -> Settings:
    return Settings(_env_file=None, **overrides)


def test_local_defaults_load():
    settings = make()
    assert settings.env == "local"
    assert settings.fixture_auth_enabled is True
    assert settings.is_local is True


def test_openrouter_dotenv_configuration_loads_without_exposing_key(tmp_path):
    env_file = tmp_path / '.env'
    env_file.write_text('OPENROUTER_API_KEY=test-secret\nOPENROUTER_MODEL=test/model\nOPENROUTER_TEMPERATURE=0.2\n')
    settings = Settings(_env_file=env_file)
    assert settings.openrouter_model == 'test/model'
    assert settings.openrouter_temperature == 0.2
    assert settings.openrouter_api_key.get_secret_value() == 'test-secret'
    assert 'test-secret' not in repr(settings)


def test_all_plan_limits_present():
    settings = make()
    for name, expected in PLAN_LIMITS.items():
        assert getattr(settings, name) == expected, name


def test_fixture_auth_rejected_outside_local():
    with pytest.raises(ValidationError) as excinfo:
        make(env="prod", **OIDC)
    assert "fixture_auth_enabled" in str(excinfo.value)


def test_unisolated_worker_rejected_outside_local():
    with pytest.raises(ValidationError) as excinfo:
        make(env="staging", fixture_auth_enabled=False, allow_unisolated_worker=True, **OIDC)
    assert "allow_unisolated_worker" in str(excinfo.value)


def test_oidc_required_outside_local():
    with pytest.raises(ValidationError) as excinfo:
        make(env="prod", fixture_auth_enabled=False)
    assert "oidc_issuer" in str(excinfo.value)


def test_production_config_accepted_when_complete():
    settings = make(
        env="prod",
        fixture_auth_enabled=False,
        allow_unisolated_worker=False,
        database_url="postgresql+psycopg://querybot:prod_pw@db.internal/querybot",
        **OIDC,
    )
    assert settings.is_local is False


def test_production_rejects_dev_database_url():
    with pytest.raises(ValidationError) as excinfo:
        make(env="prod", fixture_auth_enabled=False, **OIDC)
    assert "database_url" in str(excinfo.value)


def test_validation_error_hides_database_url_value():
    with pytest.raises(ValidationError) as excinfo:
        make(database_url="postgresql://qb:S3CR3T-PW@db.internal/querybot")
    text = str(excinfo.value)
    assert "S3CR3T" not in text
    assert "database_url" in text


def test_grid_limits_ordered():
    with pytest.raises(ValidationError) as excinfo:
        make(grid_default_limit=600, grid_max_limit=500)
    assert "grid_default_limit" in str(excinfo.value)


def test_result_rows_cannot_exceed_import_rows():
    with pytest.raises(ValidationError) as excinfo:
        make(result_max_rows=200_000, import_max_rows=100_000)
    assert "result_max_rows" in str(excinfo.value)


def test_zero_limit_rejected():
    with pytest.raises(ValidationError) as excinfo:
        make(query_timeout_seconds=0)
    assert "query_timeout_seconds" in str(excinfo.value)


def test_negative_sql_repair_rejected():
    with pytest.raises(ValidationError) as excinfo:
        make(sql_repair_limit=-1)
    assert "sql_repair_limit" in str(excinfo.value)


def test_database_url_scheme_enforced():
    with pytest.raises(ValidationError) as excinfo:
        make(database_url="sqlite:///./local.db")
    assert "postgresql+psycopg" in str(excinfo.value)


def test_unknown_setting_rejected():
    with pytest.raises(ValidationError):
        make(not_a_real_setting=True)


def test_get_settings_is_cached():
    get_settings.cache_clear()
    assert get_settings() is get_settings()
    get_settings.cache_clear()
