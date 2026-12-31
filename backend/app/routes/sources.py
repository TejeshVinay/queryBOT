"""Authorized datasource discovery."""

import time
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.orm import Session

from app.agent.catalog import browse_catalog, synchronize_catalog
from app.agent.discoveries import search_discoveries
from app.agent.memory import SaveMemory, delete_memory, list_memories, save_memory
from app.agent.semantic import Description, Name, SemanticDraft, create_draft, import_definitions, list_entries, publish_entry
from app.auth import get_scope, require_data_owner
from app.connectors.registry import ConnectorRegistry
from app.connectors.sqlite import SQLiteConnector, sqlite_identifier
from app.contracts.errors import AppError, ErrorCode
from app.contracts.scope import RequestScope
from app.db import get_session, transaction
from app.persistence.repositories import SourceRepository

router = APIRouter(tags=["sources"])


@router.get("/sources")
def list_sources(
    scope: RequestScope = Depends(get_scope),
    session: Session = Depends(get_session),
) -> list[dict[str, str | None]]:
    sources = SourceRepository.list_authorized(
        session, workspace_id=scope.workspace_id, user_id=scope.user_id
    )
    return [
        {"id": str(source.id), "alias": source.alias,
         "display_name": source.display_name, "kind": source.kind}
        for source in sources
    ]


@router.post("/sources/{source_id}/probe")
def probe_source(source_id: UUID, request: Request, scope: RequestScope = Depends(get_scope),
                 session: Session = Depends(get_session)):
    settings = request.app.state.settings
    resolved = ConnectorRegistry(settings).resolve(scope, source_id, session)
    try:
        probe = resolved.connector.probe(time.monotonic() + settings.query_timeout_seconds)
        return {"available": probe.available, "dialect": probe.dialect}
    finally:
        resolved.connector.close()


Identifier = Annotated[str, StringConstraints(min_length=1, max_length=255)]


class ReplaceColumnPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    grant_epoch: int = Field(ge=1)
    tables: dict[Identifier, Annotated[list[Identifier], Field(min_length=1, max_length=2000)]] = Field(max_length=2000)


@router.get("/sources/{source_id}/column-policy")
def get_column_policy(source_id: UUID, scope: RequestScope = Depends(get_scope),
                      session: Session = Depends(get_session)):
    require_data_owner(scope)
    source = SourceRepository.get_authorized(session, workspace_id=scope.workspace_id,
                                             user_id=scope.user_id, source_id=source_id)
    if source is None:
        raise AppError(ErrorCode.NOT_FOUND, "source not found")
    return {"grant_epoch": source.grant_epoch, "tables": source.column_policy}


@router.get("/sources/{source_id}/catalog")
def get_catalog(source_id: UUID, request: Request, offset: int = Query(0, ge=0),
                limit: int = Query(100, ge=1, le=200), scope: RequestScope = Depends(get_scope),
                session: Session = Depends(get_session)):
    if SourceRepository.get_authorized(session, workspace_id=scope.workspace_id,
                                       user_id=scope.user_id, source_id=source_id) is None:
        raise AppError(ErrorCode.NOT_FOUND, "source not found")
    settings = request.app.state.settings
    return browse_catalog(session, ConnectorRegistry(settings), scope, source_id,
                          time.monotonic() + settings.catalog_index_timeout_seconds, offset=offset, limit=limit)


@router.post("/sources/{source_id}/catalog/refresh")
def refresh_catalog(source_id: UUID, request: Request, scope: RequestScope = Depends(get_scope),
                    session: Session = Depends(get_session)):
    require_data_owner(scope)
    settings = request.app.state.settings
    revision_id = synchronize_catalog(session, ConnectorRegistry(settings), scope, source_id,
                                      time.monotonic() + settings.catalog_index_timeout_seconds, refresh=True)
    return {"revision_id": str(revision_id)}


@router.get("/sources/{source_id}/semantics")
def source_semantics(source_id: UUID, query: str = Query("", max_length=100), drafts: bool = False,
                     scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    if SourceRepository.get_authorized(session, workspace_id=scope.workspace_id,
                                       user_id=scope.user_id, source_id=source_id) is None:
        raise AppError(ErrorCode.NOT_FOUND, "source not found")
    return list_entries(session, scope, source_id, query, drafts=drafts)


@router.get("/sources/{source_id}/discoveries")
def source_discoveries(source_id: UUID, request: Request, scope: RequestScope = Depends(get_scope),
                       session: Session = Depends(get_session)):
    if SourceRepository.get_authorized(session, workspace_id=scope.workspace_id,
                                       user_id=scope.user_id, source_id=source_id) is None:
        raise AppError(ErrorCode.NOT_FOUND, "source not found")
    settings = request.app.state.settings
    records = search_discoveries(session, scope, source_id, settings.result_ttl_seconds,
                                 limit=25, include_stale=True)
    return [{"evidence_id": item["artifact_id"], "observed_at": item["observed_at"],
             "freshness": item["freshness"], "row_count": item["row_count"],
             **{key: item["discovery"].get(key) for key in ("kind", "table", "column", "verification")}}
            for item in records]


class DictionaryTable(BaseModel):
    model_config = ConfigDict(extra="forbid")
    table: Name
    schema_name: Name | None = None
    definition: Description | None = None
    columns: dict[Name, Description] = Field(default_factory=dict)


@router.post("/sources/{source_id}/definitions")
def publish_dictionary(source_id: UUID, body: list[DictionaryTable], request: Request,
                       scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    entries = []
    for table in body:
        fields = {"table": table.table, "schema_name": table.schema_name, "provenance": "Imported business dictionary"}
        if table.definition:
            entries.append(SemanticDraft(**fields, kind="table_annotation", name=table.table, definition=table.definition))
        for column, definition in table.columns.items():
            entries.append(SemanticDraft(**fields, kind="column_annotation", name=column, column=column, definition=definition))
    if not entries:
        raise AppError(ErrorCode.INVALID_ARGS, "The dictionary contains no definitions.")
    return import_definitions(session, ConnectorRegistry(request.app.state.settings), scope, source_id,
                              entries, time.monotonic() + 300)


@router.post("/sources/{source_id}/semantics", status_code=201)
def create_semantic_entry(source_id: UUID, body: SemanticDraft, request: Request,
                          scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    settings = request.app.state.settings
    return create_draft(session, ConnectorRegistry(settings), scope, source_id, body,
                        time.monotonic() + settings.query_timeout_seconds)


@router.post("/sources/{source_id}/semantics/{entry_id}/publish")
def publish_semantic_entry(source_id: UUID, entry_id: UUID, request: Request, scope: RequestScope = Depends(get_scope),
                           session: Session = Depends(get_session)):
    return publish_entry(session, scope, source_id, entry_id, request.app.state.settings.result_ttl_seconds)


@router.get("/sources/{source_id}/notes")
def get_notes(source_id: UUID, query: str = Query("", max_length=150),
              scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    return list_memories(session, scope, source_id, query)


@router.post("/sources/{source_id}/notes", status_code=201)
def create_note(source_id: UUID, body: SaveMemory, request: Request, scope: RequestScope = Depends(get_scope),
                session: Session = Depends(get_session)):
    return save_memory(session, scope, source_id, body, ttl_seconds=request.app.state.settings.result_ttl_seconds)


@router.delete("/sources/{source_id}/notes/{note_id}", status_code=204)
def delete_note(source_id: UUID, note_id: UUID, scope: RequestScope = Depends(get_scope),
                session: Session = Depends(get_session)):
    delete_memory(session, scope, source_id, note_id)
    return Response(status_code=204)


@router.put("/sources/{source_id}/column-policy")
def replace_column_policy(source_id: UUID, body: ReplaceColumnPolicy, request: Request,
                          scope: RequestScope = Depends(get_scope),
                          session: Session = Depends(get_session)):
    require_data_owner(scope)
    settings = request.app.state.settings
    with transaction(session):
        source = SourceRepository.get_authorized(session, workspace_id=scope.workspace_id,
                                                 user_id=scope.user_id, source_id=source_id, lock=True)
        if source is None:
            raise AppError(ErrorCode.NOT_FOUND, "source not found")
        if source.grant_epoch != body.grant_epoch:
            raise AppError(ErrorCode.CONFLICT, "source grant changed")
        resolved = ConnectorRegistry(settings).resolve(scope, source_id, session, expected_grant_epoch=body.grant_epoch)
        try:
            if not isinstance(resolved.connector, SQLiteConnector):
                raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "column policy management unavailable")
            catalog = {sqlite_identifier(obj.name): obj for obj in resolved.connector.discover(
                time.monotonic() + settings.query_timeout_seconds) if obj.kind == "table"}
        finally:
            resolved.connector.close()
        policy = {}
        for name, names in body.tables.items():
            obj = catalog.get(sqlite_identifier(name))
            if obj is None or obj.name in policy:
                raise AppError(ErrorCode.INVALID_ARGS, "invalid policy table")
            columns = {sqlite_identifier(col.name): col.name for col in obj.columns}
            normalized = {sqlite_identifier(col) for col in names}
            if len(normalized) != len(names) or not normalized.issubset(columns):
                raise AppError(ErrorCode.INVALID_ARGS, "invalid policy column")
            policy[obj.name] = sorted(columns[col] for col in normalized)
        epoch = source.grant_epoch if policy == source.column_policy else SourceRepository.replace_column_policy(
            session, source, policy)
    return {"grant_epoch": epoch, "tables": policy}
