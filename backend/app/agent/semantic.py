"""Published business descriptions and categorical meanings scoped to live grants."""
from __future__ import annotations

import hashlib
import json
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import func, select

from app.auth import require_data_owner
from app.connectors.query_service import restrict_catalog
from app.connectors.sqlite import sqlite_identifier
from app.contracts.errors import AppError, ErrorCode
from app.db import transaction
from app.persistence.models import SemanticEntry, Source
from app.persistence.repositories import QueryArtifactRepository, SourceRepository, utcnow

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
StoredValue = Annotated[str, StringConstraints(max_length=255)]
_ANY_SCHEMA = object()


class SemanticDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["term", "table_annotation", "column_annotation", "value_mapping", "verified_discovery",
                  "verified_relationship", "exploratory_pattern"]
    name: Name
    definition: Description
    table: Name
    schema_name: Name | None = None
    column: Name | None = None
    values: dict[StoredValue, Description] = Field(default_factory=dict, max_length=50)
    synonyms: list[Name] = Field(default_factory=list, max_length=20)
    provenance: Description
    evidence_id: Annotated[UUID, Field(strict=False)] | None = None

    @model_validator(mode="after")
    def validate_target(self):
        if self.kind in {"column_annotation", "value_mapping"} and self.column is None:
            raise ValueError("this entry requires a column")
        if (self.kind == "value_mapping") != bool(self.values):
            raise ValueError("only value mapping entries require stored values")
        if self.kind == "table_annotation" and self.column is not None:
            raise ValueError("table annotations cannot target a column")
        if self.kind == "verified_discovery" and self.evidence_id is None:
            raise ValueError("a verified discovery requires saved query evidence")
        if self.kind == "verified_relationship" and (self.evidence_id is None or self.column is not None):
            raise ValueError("a verified relationship requires saved join evidence and targets a table")
        if self.kind == "exploratory_pattern" and (self.evidence_id is None or self.column is not None):
            raise ValueError("an exploratory pattern requires saved pattern evidence and targets a table")
        return self


def describe_entry(entry):
    return {"id": str(entry.id), "kind": entry.kind, "status": entry.status, "name": entry.name,
            "definition": entry.definition, "target": entry.target, "synonyms": entry.synonyms,
            "provenance": entry.provenance, "grant_epoch": entry.grant_epoch,
            "published_at": entry.published_at.isoformat() if entry.published_at else None}


def verified_join(artifact, objects, obj):
    result = json.loads(artifact.result_json)
    analysis = result.get("analysis", {})
    if analysis.get("kind") != "join_validation" or result["truncated"] or len(result["rows"]) != 1:
        raise AppError(ErrorCode.INVALID_ARGS, "use a complete join validation artifact")
    left, right = analysis["left"], analysis["right"]
    if (left["schema"], left["table"]) != (obj.schema, obj.name):
        raise AppError(ErrorCode.INVALID_ARGS, "the validation artifact must start from the selected table")
    for target in (left, right):
        observed = next((item for item in objects if (item.schema, item.name) == (target["schema"], target["table"])), None)
        if observed is None or not set(target["columns"]).issubset({col.name for col in observed.columns}):
            raise AppError(ErrorCode.STALE_CATALOG, "join evidence no longer matches available columns")
    counts = dict(zip(result["columns"], result["rows"][0], strict=True))
    if int(counts["matched_keys"]) < 1:
        raise AppError(ErrorCode.INVALID_ARGS, "join validation did not find overlapping keys")
    observed = "{}_to_{}".format(*("many" if int(counts[f"max_{side}_rows_per_matched_key"]) > 1 else "one"
                                  for side in ("left", "right")))
    return {"left_columns": left["columns"], "target_schema": right["schema"], "target_table": right["table"],
            "right_columns": right["columns"], "observed_cardinality": observed,
            "matched_keys": counts["matched_keys"], "left_non_null": counts["left_non_null"],
            "matched_left_rows": counts["matched_left_rows"], "right_non_null": counts["right_non_null"],
            "matched_right_rows": counts["matched_right_rows"], "verified_at": artifact.created_at.isoformat()}


def exploratory_pattern(artifact, obj):
    result = json.loads(artifact.result_json)
    analysis = result.get("analysis", {})
    if analysis.get("kind") != "pattern_discovery" or not result["rows"]:
        raise AppError(ErrorCode.INVALID_ARGS, "use a pattern-discovery artifact")
    if (analysis["schema"], analysis["table"]) != (obj.schema, obj.name):
        raise AppError(ErrorCode.INVALID_ARGS, "the pattern evidence must come from the selected table")
    if not set(analysis["attributes"]).issubset({column.name for column in obj.columns}):
        raise AppError(ErrorCode.STALE_CATALOG, "pattern evidence no longer matches available columns")
    population, eligible, support, qualifying = map(int, result["rows"][0][-4:])
    if not qualifying:
        raise AppError(ErrorCode.INVALID_ARGS, "pattern evidence contains no qualifying patterns")
    return {"attributes": analysis["attributes"], "period": analysis["period"], "minimum_count": analysis["minimum_count"],
            "population": population, "eligible": eligible, "support": support, "qualifying_patterns": qualifying,
            "coverage": support / eligible if eligible else None}


def list_entries(session, scope, source_id, search="", *, kind=None, table=None, schema=_ANY_SCHEMA,
                 column=None, drafts=False, limit=20):
    if drafts:
        require_data_owner(scope)
    authorized = SourceRepository._authorized_query(scope.workspace_id, scope.user_id).where(
        Source.id == SemanticEntry.source_id, Source.grant_epoch == SemanticEntry.grant_epoch,
    ).correlate(SemanticEntry).exists()
    statement = select(SemanticEntry).where(SemanticEntry.source_id == source_id,
        SemanticEntry.workspace_id == scope.workspace_id, authorized)
    if not drafts:
        statement = statement.where(SemanticEntry.status == "published")
    if kind is not None:
        statement = statement.where(SemanticEntry.kind == kind)
    if table is not None:
        statement = statement.where(SemanticEntry.target["table"].as_string() == table)
    if schema is not _ANY_SCHEMA:
        statement = statement.where(SemanticEntry.target["schema"].as_string().is_not_distinct_from(schema))
    if column is not None:
        statement = statement.where(SemanticEntry.target["column"].as_string() == column)
    text = search.strip().lower()
    if text:
        searchable = func.lower(func.concat_ws(" ", SemanticEntry.name, SemanticEntry.definition,
                                               func.array_to_string(SemanticEntry.synonyms, " ")))
        statement = statement.where(searchable.contains(text, autoescape=True))
    return [describe_entry(entry) for entry in session.scalars(
        statement.order_by(SemanticEntry.name, SemanticEntry.id).limit(limit))]


def _catalog(session, registry, scope, source_id, deadline):
    require_data_owner(scope)
    resolved = registry.resolve(scope, source_id, session)
    try:
        objects = restrict_catalog(resolved.connector.discover(deadline), resolved.source.column_policy)
    finally:
        resolved.connector.close()
    return resolved, objects


def _target(objects, draft):
    matches = [obj for obj in objects if sqlite_identifier(obj.name) == sqlite_identifier(draft.table)
               and (draft.schema_name is None or obj.schema == draft.schema_name)]
    if len(matches) != 1:
        raise AppError(ErrorCode.INVALID_ARGS, "semantic table is not available or ambiguous")
    obj = matches[0]
    column = None
    if draft.column is not None:
        column = next((item.name for item in obj.columns
                       if sqlite_identifier(item.name) == sqlite_identifier(draft.column)), None)
        if column is None:
            raise AppError(ErrorCode.INVALID_ARGS, "semantic column is not available")
    return obj, column


def create_draft(session, registry, scope, source_id, draft: SemanticDraft, deadline):
    resolved, objects = _catalog(session, registry, scope, source_id, deadline)
    obj, column = _target(objects, draft)
    with transaction(session):
        source = SourceRepository.get_authorized(session, workspace_id=scope.workspace_id,
            user_id=scope.user_id, source_id=source_id, lock=True)
        if source is None or source.grant_epoch != resolved.grant_epoch:
            raise AppError(ErrorCode.CONFLICT, "source grant changed")
        evidence = None
        relationship = None
        pattern = None
        if draft.evidence_id is not None:
            artifact = QueryArtifactRepository.get_authorized(session, workspace_id=scope.workspace_id,
                user_id=scope.user_id, artifact_id=draft.evidence_id, ttl_seconds=registry.settings.result_ttl_seconds)
            if artifact is None or artifact.source_id != source_id:
                raise AppError(ErrorCode.NOT_FOUND, "supporting evidence not found")
            evidence = {"artifact_id": str(artifact.id),
                        "result_sha256": hashlib.sha256(artifact.result_json.encode()).hexdigest(),
                        "captured_at": artifact.created_at.isoformat()}
            if draft.kind == "verified_relationship":
                relationship = verified_join(artifact, objects, obj)
            if draft.kind == "exploratory_pattern":
                pattern = exploratory_pattern(artifact, obj)
        target = {"schema": obj.schema, "table": obj.name, "column": column, "values": draft.values, "evidence": evidence}
        if relationship is not None:
            target["relationship"] = relationship
        if pattern is not None:
            target["pattern"] = pattern
        entry = SemanticEntry(workspace_id=scope.workspace_id, source_id=source_id, grant_epoch=source.grant_epoch,
            kind=draft.kind, status="draft", name=draft.name, definition=draft.definition,
            target=target,
            synonyms=draft.synonyms, provenance=draft.provenance, author_id=scope.user_id)
        session.add(entry)
        session.flush()
        return describe_entry(entry)


def publish_entry(session, scope, source_id: UUID, entry_id: UUID, ttl_seconds: int):
    require_data_owner(scope)
    with transaction(session):
        source = SourceRepository.get_authorized(session, workspace_id=scope.workspace_id,
            user_id=scope.user_id, source_id=source_id, lock=True)
        if source is None:
            raise AppError(ErrorCode.NOT_FOUND, "source not found")
        entry = session.scalar(select(SemanticEntry).where(SemanticEntry.id == entry_id,
            SemanticEntry.source_id == source_id, SemanticEntry.workspace_id == scope.workspace_id,
            SemanticEntry.grant_epoch == source.grant_epoch).with_for_update())
        if entry is None:
            raise AppError(ErrorCode.NOT_FOUND, "semantic entry not found")
        if entry.status == "draft":
            evidence = entry.target.get("evidence")
            if evidence:
                artifact = QueryArtifactRepository.get_authorized(session, workspace_id=scope.workspace_id,
                    user_id=entry.author_id, artifact_id=UUID(evidence["artifact_id"]), ttl_seconds=ttl_seconds)
                if artifact is None or hashlib.sha256(artifact.result_json.encode()).hexdigest() != evidence["result_sha256"]:
                    raise AppError(ErrorCode.CONFLICT, "evidence expired or changed; collect new evidence before publishing")
            entry.status = "published"
            entry.published_at = utcnow()
            entry.published_by = scope.user_id
        return describe_entry(entry)


def import_definitions(session, registry, scope, source_id, definitions, deadline):
    """Check every mapping against one live catalog before publishing anything."""
    resolved, objects = _catalog(session, registry, scope, source_id, deadline)
    targets = {}
    for draft in definitions:
        obj, column = _target(objects, draft)
        key = (obj.schema, obj.name, column)
        if key in targets:
            raise AppError(ErrorCode.INVALID_ARGS, "Duplicate attribute in definition file.")
        targets[key] = draft
    with transaction(session):
        source = SourceRepository.get_authorized(session, workspace_id=scope.workspace_id,
            user_id=scope.user_id, source_id=source_id, lock=True)
        if source is None or source.grant_epoch != resolved.grant_epoch:
            raise AppError(ErrorCode.CONFLICT, "Source changed during definition import.")
        prior = session.scalars(select(SemanticEntry).where(
            SemanticEntry.source_id == source_id, SemanticEntry.grant_epoch == source.grant_epoch,
            SemanticEntry.kind.in_(["column_annotation", "table_annotation"]), SemanticEntry.status == "published"))
        existing = {(item.target["schema"], item.target["table"], item.target["column"]): item.definition
                    for item in prior}
        added = 0
        for (schema, table, column), draft in targets.items():
            key = (schema, table, column)
            if key in existing:
                if existing[key] != draft.definition:
                    raise AppError(ErrorCode.CONFLICT, f"Conflicting definition for {table}.{column or ''}")
                continue
            session.add(SemanticEntry(workspace_id=scope.workspace_id, source_id=source_id,
                grant_epoch=source.grant_epoch, kind=draft.kind, status="published", name=draft.name,
                definition=draft.definition, target={"schema": schema, "table": table, "column": column,
                "values": {}, "evidence": None}, synonyms=[], provenance=draft.provenance,
                author_id=scope.user_id, published_by=scope.user_id, published_at=utcnow()))
            added += 1
    return {"published": added, "unchanged": len(targets) - added}
