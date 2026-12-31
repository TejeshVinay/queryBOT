"""Database setup for the single-user local prototype."""
import time
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.auth import get_scope, require_data_owner
from app.connectors.oracle import OracleConfig, OracleConnector
from app.connectors.registry import ConnectorRegistry
from app.connectors.sqlite import SQLiteConnector
from app.contracts.errors import AppError, ErrorCode
from app.db import get_session, transaction
from app.persistence.models import Source, SourceGrant

def _local_request(request: Request):
    if not request.client or request.client.host not in {"127.0.0.1", "::1"}:
        raise AppError(ErrorCode.FORBIDDEN, "Local database setup requires a loopback connection.")


router = APIRouter(tags=["local connections"], dependencies=[Depends(_local_request)])


@router.get("/prototype")
def prototype():
    return {"local": True}


def _source(scope, name, kind):
    require_data_owner(scope)
    if not name.strip():
        raise AppError(ErrorCode.INVALID_ARGS, "Enter a database name.")
    identity = uuid4()
    return Source(id=identity, workspace_id=scope.workspace_id, created_by=scope.user_id,
                  alias=f"db_{identity.hex}", display_name=name.strip(), kind=kind, connection_ref="prototype")


def _probe(connector):
    try:
        deadline = time.monotonic() + 60
        if not connector.probe(deadline).available or not connector.discover(deadline):
            raise AppError(ErrorCode.INVALID_ARGS, "No accessible tables or views were found.")
    finally:
        connector.close()


def _grant(session, source):
    session.add(SourceGrant(source_id=source.id, workspace_id=source.workspace_id, subject_kind="user",
                            subject_id=source.created_by, grant_epoch=source.grant_epoch))


@router.post("/connections/file", status_code=201)
async def upload_database(request: Request, kind: Literal["sqlite", "duckdb"],
                          name: str = Query(min_length=1, max_length=100),
                          scope=Depends(get_scope), session: Session = Depends(get_session)):
    source = _source(scope, name, kind)
    registry = ConnectorRegistry(request.app.state.settings)
    path = registry.prototype_path(source)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as stream:
            async for chunk in request.stream():
                await run_in_threadpool(stream.write, chunk)
        with path.open("rb") as stream:
            signature = stream.read(16)
        valid = signature == b"SQLite format 3\x00" if kind == "sqlite" else signature[8:12] == b"DUCK"
        if not valid:
            raise AppError(ErrorCode.INVALID_ARGS, "Select a valid standalone database file of the chosen type.")
        connector = SQLiteConnector(path) if kind == "sqlite" else registry._duckdb(path)
        await run_in_threadpool(_probe, connector)
        with transaction(session):
            session.add(source)
            session.flush()
            _grant(session, source)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return {"id": str(source.id)}


class OracleConnection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    host: str = Field(min_length=1, max_length=255)
    port: int = Field(default=1521, ge=1, le=65535)
    service_name: str = Field(min_length=1, max_length=255)
    protocol: Literal["tcp", "tcps"] = "tcps"
    user: str = Field(min_length=1, max_length=128)
    password: SecretStr = Field(min_length=1)
    schema_name: str | None = Field(default=None, max_length=128)


@router.post("/connections/oracle", status_code=201)
def connect_oracle(body: OracleConnection, request: Request, scope=Depends(get_scope),
                   session: Session = Depends(get_session)):
    source = _source(scope, body.name, "oracle")
    schema = (body.schema_name or body.user).upper()
    try:
        config = OracleConfig.from_settings({
            **body.model_dump(exclude={"password", "schema_name", "name"}),
            "current_schema": schema, "password_env": "QUERYBOT_SESSION_PASSWORD",
        }, allowed_schemas=(schema,), query_enabled=True)
    except ValueError:
        raise AppError(ErrorCode.INVALID_ARGS, "Check the Oracle listener and schema details.") from None
    _probe(OracleConnector(config, environ={config.password_env: body.password.get_secret_value()}))
    with transaction(session):
        prior = session.scalar(select(Source).where(
            Source.workspace_id == scope.workspace_id, Source.created_by == scope.user_id,
            Source.connection_ref == "prototype", Source.kind == "oracle", Source.display_name == body.name.strip()
        ).with_for_update())
        if prior is None:
            session.add(source)
            session.flush()
        else:
            source = prior
            source.grant_epoch += 1
        _grant(session, source)
    request.app.state.settings._oracle_sessions[source.id] = (config, body.password)
    return {"id": str(source.id)}
