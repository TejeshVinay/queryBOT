import pytest
from httpx import Client

from scripts.run_local import prepare_demo
from tests.test_backend_startup import running_server
from app.main import create_app


def test_local_demo_startup_is_repeatable_and_grants_chinook(migrated_settings, tmp_path):
    settings = migrated_settings.model_copy(update={"source_config_path": str(tmp_path / "sources.yaml")})
    prepare_demo(settings)
    prepare_demo(settings)
    with running_server(create_app(settings)) as url, Client(base_url=url, trust_env=False) as client:
        assert client.get("/api/sources").status_code == 401
        headers = {"Authorization": "Bearer fixture:fixture:demo"}
        response = client.get("/api/sources", headers=headers)
        assert response.status_code == 200
        assert [source["alias"] for source in response.json()] == ["CHINOOK"]


def test_local_demo_requires_fixture_auth(migrated_settings):
    disabled = migrated_settings.model_copy(update={"fixture_auth_enabled": False})
    with pytest.raises(ValueError, match="fixture auth"):
        prepare_demo(disabled)
