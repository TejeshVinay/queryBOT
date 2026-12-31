"""Resolve server-configured sources only after checking current grants."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

import yaml
from sqlalchemy.orm import Session

from app.connectors.base import Connector
from app.connectors.duckdb import DuckDBConnector
from app.connectors.duckdb_worker.runner import DuckDBJobRunner
from app.connectors.oracle import OracleConfig, OracleConnector
from app.connectors.sqlite import SQLiteConnector
from app.contracts.errors import AppError, ErrorCode
from app.contracts.scope import RequestScope
from app.managed_datasets import CONNECTION_REF, enabled as managed_enabled, path_for
from app.persistence.models import ManagedDataset, Source
from app.persistence.repositories import SourceRepository
from app.settings import Settings


@dataclass(frozen=True)
class ResolvedSource:
    source: Source
    connector: Connector
    grant_epoch: int


class ConnectorRegistry:
    def __init__(self, settings: Settings):
        self._settings = settings

    @property
    def settings(self) -> Settings:
        return self._settings

    def _aliases(self) -> dict:
        path = Path(self._settings.source_config_path)
        if not path.is_file():
            return {}
        try:
            document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            if not isinstance(document, dict) or set(document) != {"sources"} or not isinstance(document["sources"], dict):
                raise ValueError("invalid config")
            return document["sources"]
        except (OSError, ValueError, yaml.YAMLError) as exc:
            raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "datasource configuration unavailable") from exc

    def resolve(self, scope: RequestScope, source_id: UUID, session: Session, *,
                expected_grant_epoch: int | None = None) -> ResolvedSource:
        source = SourceRepository.get_authorized(session, workspace_id=scope.workspace_id,
                                                 user_id=scope.user_id, source_id=source_id)
        if source is None:
            raise AppError(ErrorCode.NOT_FOUND, "source not found")
        if expected_grant_epoch is not None and source.grant_epoch != expected_grant_epoch:
            raise AppError(ErrorCode.CONFLICT, "source grant changed")
        if source.connection_ref == CONNECTION_REF:
            if (not managed_enabled(self._settings) or source.kind != "duckdb" or source.created_by != scope.user_id
                    or session.get(ManagedDataset, source.id) is None or not path_for(self._settings, source).is_file()):
                raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "managed datasource unavailable")
            return ResolvedSource(source, self._duckdb(path_for(self._settings, source)), source.grant_epoch)
        if self._settings.local_prototype and source.connection_ref == "prototype" and source.created_by == scope.user_id:
            if source.kind == "oracle":
                connection = self._settings._oracle_sessions.get(source.id)
                if connection is None:
                    raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "Reconnect Oracle in Data Sources.")
                config, secret = connection
                connector = OracleConnector(config, environ={config.password_env: secret.get_secret_value()})
            else:
                path = self.prototype_path(source)
                if not path.is_file():
                    raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "Database file unavailable")
                connector = SQLiteConnector(path) if source.kind == "sqlite" else self._duckdb(path)
            return ResolvedSource(source, connector, source.grant_epoch)
        # External production sources are gated. Locally resolve only configured fixtures.
        config = self._aliases().get(source.connection_ref)
        if (not self._settings.is_local or not isinstance(config, dict)
                or config.get("fixture_only") is not True or config.get("kind") != source.kind):
            raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "datasource unavailable")
        if source.kind == "oracle":
            return ResolvedSource(source, self._oracle_fixture(config), source.grant_epoch)
        if source.kind not in {"sqlite", "duckdb"} or set(config) != {"kind", "database_path", "fixture_only"}:
            raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "datasource unavailable")
        raw_path = config.get("database_path")
        if not isinstance(raw_path, str) or not Path(raw_path).is_absolute():
            raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "datasource unavailable")
        path = Path(raw_path)
        if not path.is_file():
            raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "datasource unavailable")
        connector = SQLiteConnector(path) if source.kind == "sqlite" else self._duckdb(path)
        return ResolvedSource(source, connector, source.grant_epoch)

    def prototype_path(self, source):
        return Path(self._settings.data_root).resolve() / "databases" / str(source.workspace_id) / f"{source.id}.{source.kind}"

    def _duckdb(self, path):
        return DuckDBConnector(path, runner=DuckDBJobRunner(self._settings.worker_ipc_max_bytes),
                               memory_limit=self._settings.worker_memory_limit, threads=self._settings.worker_threads)

    @staticmethod
    def _oracle_fixture(config: dict) -> OracleConnector:
        fields = {key: value for key, value in config.items() if key not in {"kind", "fixture_only"}}
        schemas = fields.pop("allowed_schemas", None)
        query_enabled = fields.pop("query_enabled", False)
        if (not isinstance(schemas, list) or not 1 <= len(schemas) <= 100
                or any(not isinstance(schema, str) for schema in schemas)
                or type(query_enabled) is not bool):
            raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "datasource configuration unavailable")
        try:
            return OracleConnector(OracleConfig.from_settings(fields, allowed_schemas=tuple(schemas), query_enabled=query_enabled))
        except (ValueError, TypeError) as exc:
            raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "datasource configuration unavailable") from exc
