"""Grant-scoped database metadata tools for the shared agent runtime."""
from __future__ import annotations

import json
import math
import statistics
from collections import deque
from contextlib import nullcontext
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from threading import Event
from typing import Annotated, Any, Callable, Literal
from uuid import UUID
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import require_data_owner
from app.business_documents import search_documents
from app.agent.catalog import lookup_object, normalized_words, search_catalog
from app.agent.discoveries import catalog_revision, discovery_metadata, search_discoveries
from app.agent.memory import list_memories
from app.agent.runtime import Tool, ToolRegistry
from app.agent.semantic import list_entries
from app.agent.skills import SkillRegistry
from app.grouping import DraftRule, get_run as get_grouping_run
from app.connectors.registry import ConnectorRegistry
from app.connectors.duckdb import DuckDBConnector
from app.connectors.oracle import OracleConnector
from app.connectors.base import QueryRequest
from app.connectors.query_service import execute_scoped_query, query_result_payload, restrict_catalog, validate_scoped_sql
from app.connectors.sqlite import SQLiteConnector, sqlite_identifier
from app.contracts.errors import AppError, ErrorCode
from app.db import get_engine
from app.persistence.repositories import QueryArtifactRepository, SourceRepository, utcnow
from app.persistence.models import AnalysisArtifact, AnalysisArtifactInput, QueryArtifact, RuleImport
from app.python_sandbox import PythonSandbox
from app.settings import Settings


def table_sql(obj):
    return ".".join('"' + name.replace('"', '""') + '"' for name in (obj.schema, obj.name) if name)


class NoArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ClarificationArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class SchemaArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: UUID
    search: str = Field(default="", max_length=100)
    concepts: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list, max_length=5)
    include_related: bool = Field(default=True)


class QueryArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: UUID
    sql: str = Field(min_length=1, max_length=10000)
    binds: dict[str, str | int | float | bool | None] = Field(default_factory=dict, max_length=100)


class QueryObservation(BaseModel):
    model_config = ConfigDict(extra="allow")
    artifact_id: UUID
    execution_id: UUID | None = None
    sql: str
    columns: list[str]
    rows: list[list[Any]]
    row_count: int = Field(ge=0)
    materialized_row_count: int | None = Field(default=None, ge=0)
    total_matching_rows: int | None = Field(default=None, ge=0)
    truncated: bool
    duration_ms: int | None = Field(default=None, ge=0)


class TableArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: UUID
    table: str = Field(min_length=1, max_length=255)
    schema_name: str | None = Field(default=None, max_length=255)


class ColumnArguments(TableArguments):
    column: str = Field(min_length=1, max_length=255)


class ColumnValuesArguments(ColumnArguments):
    limit: int = Field(default=10, ge=1, le=25)


class ProfileArguments(ColumnArguments):
    metric: Literal["counts", "numeric_range", "date_range", "duplicates"] = "counts"
    max_age_seconds: int = Field(default=0, ge=0, le=300)


class DiscoveryArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: UUID
    search: str = Field(default="", max_length=100)
    table: str | None = Field(default=None, max_length=255)
    schema_name: str | None = Field(default=None, max_length=255)
    column: str | None = Field(default=None, max_length=255)
    kind: str | None = Field(default=None, max_length=40)
    max_age_seconds: int = Field(default=300, ge=1, le=300)
    limit: int = Field(default=5, ge=1, le=10)
    include_stale: bool = False


class PreviewRowsArguments(TableArguments):
    columns: list[Annotated[str, Field(min_length=1, max_length=255)]] = Field(min_length=1, max_length=12)
    limit: int = Field(default=10, ge=1, le=50)


class TableProfileArguments(TableArguments):
    columns: list[Annotated[str, Field(min_length=1, max_length=255)]] = Field(min_length=1, max_length=12)


class GrainArguments(TableArguments):
    columns: list[Annotated[str, Field(min_length=1, max_length=255)]] = Field(min_length=1, max_length=8)


class JoinPathArguments(TableArguments):
    target_table: str = Field(min_length=1, max_length=255)
    target_schema: str | None = Field(default=None, max_length=255)
    max_hops: int = Field(default=3, ge=1, le=5)


class ValidateJoinArguments(TableArguments):
    target_table: str = Field(min_length=1, max_length=255)
    target_schema: str | None = Field(default=None, max_length=255)
    left_columns: list[Annotated[str, Field(min_length=1, max_length=255)]] = Field(min_length=1, max_length=8)
    right_columns: list[Annotated[str, Field(min_length=1, max_length=255)]] = Field(min_length=1, max_length=8)


class PatternPeriod(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    column: str = Field(min_length=1, max_length=255)
    start: str = Field(min_length=1, max_length=64)
    end: str = Field(min_length=1, max_length=64)

    @staticmethod
    def utc(value):
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is None or moment.microsecond:
            raise ValueError("use a timezone-qualified timestamp at whole-second precision")
        return moment.astimezone(timezone.utc).isoformat()

    @model_validator(mode="after")
    def validate_bounds(self):
        try:
            start, end = self.utc(self.start), self.utc(self.end)
        except (ValueError, OverflowError) as exc:
            raise ValueError("use timezone-qualified period bounds at whole-second precision") from exc
        if start >= end:
            raise ValueError("period start must be before the exclusive end")
        return self


class PatternArguments(TableArguments):
    columns: list[Annotated[str, Field(min_length=1, max_length=255)]] = Field(min_length=1, max_length=5)
    minimum_count: int = Field(default=2, ge=2)
    limit: int = Field(default=20, ge=1, le=100)
    period: PatternPeriod | None = None


class SequenceArguments(TableArguments):
    entity_column: str = Field(min_length=1, max_length=255)
    state_column: str = Field(min_length=1, max_length=255)
    order_column: str = Field(min_length=1, max_length=255)
    tie_break_column: str = Field(min_length=1, max_length=255)
    order_kind: Literal["native", "timestamp"] = "timestamp"
    limit: int = Field(default=20, ge=1, le=50)


class InspectResultArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    artifact_id: UUID
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=5, ge=1, le=20)


class SearchResultsArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    search: str = Field(min_length=1, max_length=150)
    source_id: UUID | None = None


class SummarizeResultArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    artifact_id: UUID
    column_ordinal: int = Field(ge=0)


class PythonAnalysisArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    artifact_id: UUID
    additional_artifact_ids: list[UUID] = Field(default_factory=list, max_length=3)
    code: str = Field(min_length=1, max_length=8000)


class InspectRuleImportArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    import_id: UUID
    position: int = Field(ge=1, le=500)


class FeedbackArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: UUID


class RuleProposalArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    source_id: UUID
    draft: DraftRule


class SkillArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)


class SkillResourceArguments(SkillArguments):
    filename: str = Field(min_length=1, max_length=100)


def database_tools(settings: Settings, *, conversation_id: UUID | None = None,
                   cancelled: Event | None = None, artifact_session: Session | None = None,
                   on_source: Callable[[UUID, int], None] | None = None) -> ToolRegistry:
    registry = ToolRegistry()
    sources = ConnectorRegistry(settings)
    skills = SkillRegistry()

    def record_access(source_id, epoch):
        if on_source is not None:
            on_source(source_id, epoch)

    def evidence_session():
        return nullcontext(artifact_session) if artifact_session is not None else Session(get_engine(settings))

    def list_sources(scope, _args, _deadline):
        with Session(get_engine(settings)) as session:
            rows = SourceRepository.list_authorized(session, workspace_id=scope.workspace_id, user_id=scope.user_id)
            for source in rows:
                record_access(source.id, source.grant_epoch)
            return [{"id": str(s.id), "alias": s.alias, "display_name": s.display_name, "kind": s.kind} for s in rows]

    def load_catalog(scope, source_id, deadline):
        with Session(get_engine(settings)) as session:
            resolved = sources.resolve(scope, source_id, session)
            try:
                objects = restrict_catalog(resolved.connector.discover(deadline), resolved.source.column_policy)
            finally:
                resolved.connector.close()
            session.expire_all()
            current = sources.resolve(scope, source_id, session, expected_grant_epoch=resolved.grant_epoch)
            current.connector.close()
            record_access(source_id, current.grant_epoch)
            return objects

    def source_kind(scope, source_id):
        with Session(get_engine(settings)) as session:
            source = SourceRepository.get_authorized(session, workspace_id=scope.workspace_id,
                                                     user_id=scope.user_id, source_id=source_id)
            if source is None:
                raise AppError(ErrorCode.NOT_FOUND, "source not found")
            return source.kind

    def search_schema(scope, args: SchemaArguments, deadline):
        with Session(get_engine(settings), expire_on_commit=False) as session:
            concepts = args.concepts or [args.search]
            mappings = [entry for term in concepts if term for entry in
                        list_entries(session, scope, args.source_id, search=term, limit=4)]
            targets = [entry["target"]["table"] for entry in mappings if entry["target"].get("table")]
            discovered = [entry for term in concepts[:3] if term for entry in search_discoveries(
                session, scope, args.source_id, settings.result_ttl_seconds, search=term, limit=2)]
            targets.extend(entry["discovery"]["table"] for entry in discovered if entry["discovery"].get("table"))
            matches = search_catalog(session, sources, scope, args.source_id, args.search, deadline,
                                     concepts=list(dict.fromkeys([*targets, *concepts]))[:8], on_access=record_access,
                                     expand_relationships=args.include_related)
        terms = [normalized_words(value) for value in args.concepts or [args.search]]
        terms.extend(normalized_words(entry["target"]["column"]) for entry in mappings if entry["target"].get("column"))
        terms.extend(normalized_words(entry["discovery"]["column"]) for entry in discovered if entry["discovery"].get("column"))
        remaining_columns = settings.model_context_max_columns
        output = []
        for item in matches:
            if remaining_columns <= 0:
                break
            ranked_columns = sorted(item["columns"], key=lambda col: not any(
                term in normalized_words(col["name"]) for term in terms))
            item["columns"] = ranked_columns[:remaining_columns]
            remaining_columns -= len(item["columns"])
            output.append(item)
        return output

    def find_table(scope, args: TableArguments, deadline):
        with Session(get_engine(settings), expire_on_commit=False) as session:
            return lookup_object(session, sources, scope, args.source_id, args.table, args.schema_name, deadline,
                                 on_access=record_access)

    def describe_table(scope, args: TableArguments, deadline):
        obj = find_table(scope, args, deadline)
        result = asdict(obj)
        result["columns"] = result["columns"][:settings.model_context_max_columns]
        result["columns_truncated"] = len(result["columns"]) < len(obj.columns)
        return result

    def get_relationships(scope, args: TableArguments, deadline):
        obj = find_table(scope, args, deadline)
        with Session(get_engine(settings)) as session:
            verified = list_entries(session, scope, args.source_id, kind="verified_relationship",
                                    table=obj.name, schema=obj.schema)
        for entry in verified:
            record_access(args.source_id, entry["grant_epoch"])
        return {"table": obj.name, "foreign_keys": [asdict(key) for key in obj.foreign_keys],
                "verified_relationships": verified}

    def find_join_path(scope, args: JoinPathArguments, deadline):
        objects = load_catalog(scope, args.source_id, deadline)
        tables = {(obj.schema, sqlite_identifier(obj.name)): obj for obj in objects}
        starts = [key for key in tables if key[1] == sqlite_identifier(args.table)
                  and (args.schema_name is None or key[0] == args.schema_name)]
        targets = [key for key in tables if key[1] == sqlite_identifier(args.target_table)
                   and (args.target_schema is None or key[0] == args.target_schema)]
        if len(starts) != 1 or len(targets) != 1:
            raise AppError(ErrorCode.NOT_FOUND, "join endpoint not found or ambiguous")
        graph: dict[tuple, list[tuple]] = {key: [] for key in tables}
        for source_key, obj in tables.items():
            for foreign_key in obj.foreign_keys:
                target_key = (foreign_key.target_schema or obj.schema, sqlite_identifier(foreign_key.target_object))
                if target_key not in tables or not all(foreign_key.target_columns):
                    continue
                edge = {"from_schema": obj.schema, "from_table": obj.name, "foreign_key": asdict(foreign_key),
                        "kind": "declared"}
                graph[source_key].append((target_key, {**edge, "reverse": False}))
                graph[target_key].append((source_key, {**edge, "reverse": True}))
        with Session(get_engine(settings)) as session:
            entries = list_entries(session, scope, args.source_id, kind="verified_relationship", limit=100)
        for entry in entries:
            target = entry["target"]
            relationship = target["relationship"]
            source_key = (target["schema"], sqlite_identifier(target["table"]))
            target_key = (relationship["target_schema"], sqlite_identifier(relationship["target_table"]))
            if source_key not in tables or target_key not in tables:
                continue
            if not set(relationship["left_columns"]).issubset({col.name for col in tables[source_key].columns}):
                continue
            if not set(relationship["right_columns"]).issubset({col.name for col in tables[target_key].columns}):
                continue
            record_access(args.source_id, entry["grant_epoch"])
            edge = {"from_schema": target["schema"], "from_table": target["table"],
                    "kind": "verified", "relationship": relationship, "semantic_entry_id": entry["id"]}
            graph[source_key].append((target_key, {**edge, "reverse": False}))
            graph[target_key].append((source_key, {**edge, "reverse": True}))
        queue = deque([(starts[0], [])])
        visited = {starts[0]}
        while queue:
            node, path = queue.popleft()
            if node == targets[0]:
                return {"found": True, "path": path}
            if len(path) >= args.max_hops:
                continue
            for neighbor, edge in graph[node]:
                if neighbor not in visited:
                    visited.add(neighbor)
                    queue.append((neighbor, [*path, edge]))
        return {"found": False, "path": []}

    def suggest_relationships(scope, args: TableArguments, deadline):
        objects = load_catalog(scope, args.source_id, deadline)
        matches = [obj for obj in objects if sqlite_identifier(obj.name) == sqlite_identifier(args.table)
                   and (args.schema_name is None or obj.schema == args.schema_name)]
        if len(matches) != 1:
            raise AppError(ErrorCode.NOT_FOUND, "relationship source table not found or ambiguous")
        source = matches[0]
        source_columns = {normalized_words(column.name): column for column in source.columns}
        proposals = []
        for obj in objects:
            if obj == source or not obj.primary_key:
                continue
            candidates = []
            target_columns = {column.name: column for column in obj.columns}
            for key in obj.primary_key:
                destination = target_columns.get(key)
                if destination is None:
                    break
                words = normalized_words(key)
                if words == "id":
                    table_words = normalized_words(obj.name)
                    origins = [source_columns.get(f"{name} id")
                               for name in {table_words, table_words.removesuffix("s")}]
                    origins = [column for column in origins if column is not None]
                    origin = origins[0] if len(origins) == 1 else None
                else:
                    origin = source_columns.get(words)
                if origin is None or origin.logical_type != destination.logical_type:
                    break
                candidates.append(origin.name)
            if len(candidates) == len(obj.primary_key) and not any(
                key.columns == tuple(candidates) and key.target_object == obj.name for key in source.foreign_keys
            ):
                proposals.append({"from_table": source.name, "left_columns": candidates,
                                  "target_table": obj.name, "target_schema": obj.schema,
                                  "right_columns": obj.primary_key, "status": "unverified"})
                if len(proposals) >= settings.model_context_max_objects:
                    break
        return {"candidates": proposals, "reason": "Names and types match candidate key columns. Verify values before use."}

    def inspect_result(scope, args: InspectResultArguments, _deadline):
        with evidence_session() as session:
            artifact = QueryArtifactRepository.get_authorized(session, workspace_id=scope.workspace_id,
                user_id=scope.user_id, artifact_id=args.artifact_id, ttl_seconds=settings.result_ttl_seconds)
            if artifact is None or artifact.conversation_id != conversation_id:
                raise AppError(ErrorCode.NOT_FOUND, "artifact not found")
            record_access(artifact.source_id, artifact.grant_epoch)
            result = json.loads(artifact.result_json)
            stop = args.offset + args.limit
            return {**result, "artifact_id": str(artifact.id), "sql": artifact.sql,
                    "rows": result["rows"][args.offset:stop],
                    "next_offset": stop if stop < result["row_count"] else None}

    def discover_memory(scope, args: DiscoveryArguments, _deadline):
        with evidence_session() as session:
            entries = search_discoveries(session, scope, args.source_id, settings.result_ttl_seconds,
                search=args.search, table=args.table, column=args.column, schema_name=args.schema_name, kind=args.kind,
                max_age=args.max_age_seconds, limit=args.limit, include_stale=args.include_stale)
            for entry in entries:
                record_access(args.source_id, entry["grant_epoch"])
            return entries

    def inspect_prior_evidence(scope, args: InspectResultArguments, _deadline):
        with evidence_session() as session:
            artifact = QueryArtifactRepository.get_authorized(session, workspace_id=scope.workspace_id,
                user_id=scope.user_id, artifact_id=args.artifact_id, ttl_seconds=settings.result_ttl_seconds)
            if artifact is None or artifact.discovery is None:
                raise AppError(ErrorCode.NOT_FOUND, "discovery evidence not found")
            record_access(artifact.source_id, artifact.grant_epoch)
            result = json.loads(artifact.result_json)
            revision = catalog_revision(session, artifact.source_id, artifact.grant_epoch)
            fresh = (artifact.created_at >= utcnow() - timedelta(seconds=300) and
                     artifact.discovery["catalog_revision"] == (str(revision) if revision else None))
            return {**result, "artifact_id": str(artifact.id), "sql": artifact.sql,
                    "discovery": artifact.discovery, "freshness": "fresh" if fresh else "stale",
                    "rows": result["rows"][args.offset:args.offset + args.limit]}

    def summarize_result(scope, args: SummarizeResultArguments, _deadline):
        with evidence_session() as session:
            artifact = QueryArtifactRepository.get_authorized(session, workspace_id=scope.workspace_id,
                user_id=scope.user_id, artifact_id=args.artifact_id, ttl_seconds=settings.result_ttl_seconds)
            if artifact is None or artifact.conversation_id != conversation_id:
                raise AppError(ErrorCode.NOT_FOUND, "artifact not found")
            record_access(artifact.source_id, artifact.grant_epoch)
            result = json.loads(artifact.result_json)
        if args.column_ordinal >= len(result["columns"]):
            raise AppError(ErrorCode.INVALID_ARGS, "result column not found")
        cells = [row[args.column_ordinal] for row in result["rows"]]
        values = [value for value in cells if type(value) in (int, float) and math.isfinite(value)]
        stats = {"min": min(values), "max": max(values), "median": statistics.median(values),
                 "mean": statistics.mean(values)} if values else {}
        return {"artifact_id": str(artifact.id), "column": result["columns"][args.column_ordinal],
                "numeric_count": len(values), "excluded_count": len(cells) - len(values),
                "truncated": result["truncated"], "statistics": stats}

    def python_analysis(scope, args: PythonAnalysisArguments, deadline):
        inputs = [args.artifact_id, *args.additional_artifact_ids]
        if len(set(inputs)) != len(inputs):
            raise AppError(ErrorCode.INVALID_ARGS, "select distinct analysis inputs")

        def authorized_inputs(session):
            for artifact_id in inputs:
                artifact = QueryArtifactRepository.get_authorized(session, workspace_id=scope.workspace_id,
                    user_id=scope.user_id, artifact_id=artifact_id, ttl_seconds=settings.result_ttl_seconds)
                if artifact is None or artifact.conversation_id != conversation_id:
                    raise AppError(ErrorCode.NOT_FOUND, "analysis input is unavailable")
                yield artifact

        with evidence_session() as session:
            results = []
            for artifact in authorized_inputs(session):
                record_access(artifact.source_id, artifact.grant_epoch)
                payload = json.loads(artifact.result_json)
                results.append({"artifact_id": str(artifact.id), "columns": payload["columns"],
                                "rows": payload["rows"], "truncated": payload["truncated"]})
        result, *additional = results
        sandbox = PythonSandbox(settings.python_sandbox_image)
        output = sandbox.analyze(args.code, result["columns"], result["rows"], deadline=deadline,
                                 cancelled=cancelled, datasets=additional)
        serialized = json.dumps(output, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        with evidence_session() as session:
            current = [item.id for item in authorized_inputs(session)]
            artifact = AnalysisArtifact(input_artifact_id=current[0], runtime_image=settings.python_sandbox_image,
                                        code=args.code, output_json=serialized)
            def persist():
                session.add(artifact)
                session.flush()
                session.add_all(AnalysisArtifactInput(analysis_id=artifact.id, position=position, artifact_id=item)
                                for position, item in enumerate(current[1:], start=1))
                return str(artifact.id)

            if artifact_session is None:
                analysis_id = persist()
                session.commit()
            else:
                with session.begin_nested():
                    analysis_id = persist()
                artifact_session.info.setdefault("checkpoint_analysis_ids", set()).add(UUID(analysis_id))
        observation = {"analysis_artifact_id": analysis_id, "input_artifact_id": str(args.artifact_id),
                       "input_artifact_ids": [str(item) for item in inputs],
                       "input_truncated": any(item["truncated"] for item in results)}
        if len(serialized.encode()) <= settings.tool_summary_max_bytes // 2:
            observation["result"] = output
        else:
            observation["result_omitted"] = True
        return observation

    def list_results(scope, _args, _deadline):
        return find_results(scope, "", None)

    def search_results(scope, args, _deadline):
        return find_results(scope, args.search.strip(), args.source_id)

    def find_results(scope, search, source_id):
        if conversation_id is None:
            return []
        with evidence_session() as session:
            artifacts = QueryArtifactRepository.list_conversation(session, workspace_id=scope.workspace_id,
                user_id=scope.user_id, conversation_id=conversation_id,
                ttl_seconds=settings.result_ttl_seconds, limit=10, search=search, source_id=source_id)
            for artifact in artifacts:
                record_access(artifact.source_id, artifact.grant_epoch)
            return [{"artifact_id": str(artifact.id), "source_id": str(artifact.source_id),
                     "created_at": artifact.created_at.isoformat(), "sql_preview": artifact.sql[:400]}
                    for artifact in artifacts]

    def inspect_rule_import(scope, args: InspectRuleImportArguments, _deadline):
        with Session(get_engine(settings)) as session:
            item = session.scalar(select(RuleImport).where(RuleImport.id == args.import_id,
                RuleImport.workspace_id == scope.workspace_id, RuleImport.user_id == scope.user_id))
            if item is None or args.position > item.row_count:
                raise AppError(ErrorCode.NOT_FOUND, "rule import row not found")
            return {"import_id": str(item.id), "position": args.position, **item.rows[args.position - 1]}

    def inspect_grouping_feedback(scope, args: FeedbackArguments, _deadline):
        with Session(get_engine(settings)) as session:
            run, rule = get_grouping_run(session, scope, args.run_id)
            record_access(rule.source_id, rule.grant_epoch)
            return {"run_id": str(run.id), "rule_key": rule.rule_key, "rule_version": rule.version,
                    "status": run.status, "specification": rule.specification,
                    "feedback": [{"action": event["action"], "reason": event["reason"]}
                                 for event in run.review[-10:]]}

    def propose_grouping_rule(scope, args: RuleProposalArguments, deadline):
        require_data_owner(scope)
        obj = find_table(scope, TableArguments(source_id=args.source_id, table=args.draft.table,
                                               schema_name=args.draft.schema_name), deadline)
        with Session(get_engine(settings)) as session:
            source = SourceRepository.get_authorized(session, workspace_id=scope.workspace_id,
                                                     user_id=scope.user_id, source_id=args.source_id)
            if source is None or source.kind not in {"sqlite", "duckdb"} or obj.kind != "table":
                raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "grouping requires an authorized fixture table")
            if args.draft.lookup:
                entries = list_entries(session, scope, args.source_id, kind="verified_relationship",
                                       table=obj.name, schema=obj.schema, limit=100)
                if not any(entry["id"] == str(args.draft.lookup.relationship_id) for entry in entries):
                    raise AppError(ErrorCode.NOT_FOUND, "grouping lookup relationship is unavailable")
        known = {sqlite_identifier(column.name) for column in obj.columns}
        use = [args.draft.record_id, *args.draft.keys, *(condition.column for condition in args.draft.eligibility)]
        if args.draft.window:
            use.append(args.draft.window.column)
        if args.draft.text_match:
            use.append(args.draft.text_match.column)
        if args.draft.semantic_match:
            use.append(args.draft.semantic_match.vector_column)
        if not {sqlite_identifier(name) for name in use}.issubset(known):
            raise AppError(ErrorCode.INVALID_ARGS, "rule references unavailable columns")
        return {"rule_proposal": {"source_id": str(args.source_id), "draft": args.draft.model_dump(mode="json")},
                "status": "proposal", "next_action": "Review the draft, then validate it against the eligible population."}

    def execute_sql(scope, args: QueryArguments, deadline, *, analysis=None, explain=False):
        with Session(get_engine(settings)) as session:
            resolved = sources.resolve(scope, args.source_id, session)
            try:
                if (not isinstance(resolved.connector, (SQLiteConnector, DuckDBConnector, OracleConnector))
                        or (isinstance(resolved.connector, OracleConnector) and not resolved.connector.query_enabled)):
                    raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "query execution unavailable")
                epoch = resolved.grant_epoch
            finally:
                resolved.connector.close()
            request = QueryRequest(uuid4(), args.sql, args.binds, deadline, settings.result_max_rows,
                                   settings.result_max_bytes)
            result = execute_scoped_query(sources, scope, session, args.source_id, request,
                                          expected_grant_epoch=epoch, cancelled=cancelled, explain=explain)
            record_access(args.source_id, epoch)
            payload = query_result_payload(result, args.binds)
            payload["execution_id"] = str(request.execution_id)
            if analysis is not None:
                payload["analysis"] = analysis
            artifact = QueryArtifact(workspace_id=scope.workspace_id, user_id=scope.user_id,
                                     source_id=args.source_id, conversation_id=conversation_id, grant_epoch=epoch, sql=args.sql,
                                     discovery=discovery_metadata(session, scope, args.source_id, epoch, args.sql, args.binds,
                                                                  analysis, result.truncated, result.rows, settings.result_ttl_seconds),
                                     result_json=json.dumps(payload, ensure_ascii=False, allow_nan=False))
            if artifact_session is None:
                session.add(artifact)
                session.commit()
            else:
                with artifact_session.begin_nested():
                    artifact_session.add(artifact)
                    artifact_session.flush()
                artifact_session.info.setdefault("checkpoint_query_ids", set()).add(artifact.id)
            preview = {key: value for key, value in payload.items() if key != "parameters"}
            preview.update({"artifact_id": str(artifact.id), "sql": args.sql[:1000],
                            "rows": [], "preview_truncated": bool(result.rows) or len(args.sql) > 1000})
            for row in result.rows[:10]:
                preview["rows"].append(row)
                size = len(json.dumps(preview, ensure_ascii=False, separators=(",", ":")).encode())
                if size > settings.tool_summary_max_bytes:
                    preview["rows"].pop()
                    break
            preview["preview_truncated"] = len(preview["rows"]) < result.saved_row_count or len(args.sql) > 1000
            return preview

    def validate_sql(scope, args: QueryArguments, deadline):
        with Session(get_engine(settings)) as session:
            epoch = validate_scoped_sql(sources, scope, session, args.source_id, args.sql, deadline)
            record_access(args.source_id, epoch)
            return {"status": "static_policy_passed", "scope": "Read-only statement and authorized objects checked. Column access and engine validity are checked during execution."}

    def explain_sql(scope, args: QueryArguments, deadline):
        return execute_sql(scope, args, deadline, analysis={"kind": "execution_plan", "query_executed": False}, explain=True)

    def profile_table(scope, args: TableProfileArguments, deadline):
        obj = find_table(scope, args, deadline)
        known = {sqlite_identifier(column.name): column.name for column in obj.columns}
        requested = [sqlite_identifier(name) for name in args.columns]
        if len(set(requested)) != len(requested) or any(name not in known for name in requested):
            raise AppError(ErrorCode.INVALID_ARGS, "profile requires distinct available columns")
        columns = [known[name] for name in requested]
        fields = ['"' + name.replace('"', '""') + '"' for name in columns]
        aggregates = [f"count({field}) AS non_null_{index}, count(DISTINCT {field}) AS distinct_{index}"
                      for index, field in enumerate(fields)]
        sql = f"SELECT count(*) AS population, {', '.join(aggregates)} FROM {table_sql(obj)}"
        return execute_sql(scope, QueryArguments(source_id=args.source_id, sql=sql), deadline,
            analysis={"kind": "table_profile", "table": obj.name, "schema": obj.schema, "columns": columns,
                      "sampled": False})

    def resolve_column(scope, args: ColumnArguments, deadline):
        obj = find_table(scope, args, deadline)
        for column in obj.columns:
            if sqlite_identifier(column.name) == sqlite_identifier(args.column):
                field = '"' + column.name.replace('"', '""') + '"'
                return obj, column, field
        raise AppError(ErrorCode.NOT_FOUND, "column not found")

    def validate_join(scope, args: ValidateJoinArguments, deadline):
        if len(args.left_columns) != len(args.right_columns):
            raise AppError(ErrorCode.INVALID_ARGS, "join keys must have the same number of columns")

        def key_query(obj, requested):
            known = {sqlite_identifier(column.name): column.name for column in obj.columns}
            names = [sqlite_identifier(name) for name in requested]
            if len(set(names)) != len(names) or any(name not in known for name in names):
                raise AppError(ErrorCode.INVALID_ARGS, "join key is not available")
            fields = ['"' + known[name].replace('"', '""') + '"' for name in names]
            table = table_sql(obj)
            keys = ", ".join(f"{field} AS k{index}" for index, field in enumerate(fields))
            predicates = " AND ".join(f"{field} IS NOT NULL" for field in fields)
            return (table, f"SELECT {keys}, count(*) AS n FROM {table} WHERE {predicates} GROUP BY {', '.join(fields)}",
                    {"schema": obj.schema, "table": obj.name, "columns": [known[name] for name in names]})

        left = find_table(scope, args, deadline)
        right = find_table(scope, TableArguments(source_id=args.source_id, table=args.target_table,
                                                 schema_name=args.target_schema), deadline)
        left_table, left_keys, left_target = key_query(left, args.left_columns)
        right_table, right_keys, right_target = key_query(right, args.right_columns)
        predicates = " AND ".join(f"l.k{index} = r.k{index}" for index in range(len(args.left_columns)))
        sql = f"""WITH left_keys AS ({left_keys}), right_keys AS ({right_keys}),
            matches AS (SELECT l.n AS lcount, r.n AS rcount FROM left_keys l JOIN right_keys r ON {predicates})
            SELECT
              (SELECT count(*) FROM {left_table}) AS left_rows,
              (SELECT count(*) FROM {right_table}) AS right_rows,
              (SELECT coalesce(sum(n), 0) FROM left_keys) AS left_non_null,
              (SELECT coalesce(sum(n), 0) FROM right_keys) AS right_non_null,
              (SELECT count(n) FROM left_keys) AS left_distinct_keys,
              (SELECT count(n) FROM right_keys) AS right_distinct_keys,
              count(lcount) AS matched_keys,
              coalesce(sum(lcount), 0) AS matched_left_rows,
              coalesce(sum(rcount), 0) AS matched_right_rows,
              coalesce(sum(lcount * rcount), 0) AS inner_join_rows,
              coalesce(max(lcount), 0) AS max_left_rows_per_matched_key,
              coalesce(max(rcount), 0) AS max_right_rows_per_matched_key
            FROM matches"""
        result = execute_sql(scope, QueryArguments(source_id=args.source_id, sql=sql), deadline,
                             analysis={"kind": "join_validation", "left": left_target, "right": right_target})
        if result["rows"]:
            counts = dict(zip(result["columns"], result["rows"][0], strict=True))
            left_max = counts["max_left_rows_per_matched_key"]
            right_max = counts["max_right_rows_per_matched_key"]
            if counts["matched_keys"] == 0:
                observed = "no_overlap"
            else:
                observed = f"{'many' if left_max > 1 else 'one'}_to_{'many' if right_max > 1 else 'one'}"
            result["observed_cardinality"] = observed
            result["left_fanout"] = counts["inner_join_rows"] > counts["matched_left_rows"]
            result["right_fanout"] = counts["inner_join_rows"] > counts["matched_right_rows"]
        return result

    def get_column_values(scope, args: ColumnValuesArguments, deadline):
        obj, _, field = resolve_column(scope, args, deadline)
        table = table_sql(obj)
        dialect = source_kind(scope, args.source_id)
        if dialect == "oracle":
            limit = f"FETCH FIRST {args.limit} ROWS ONLY"
            binds = {}
        else:
            marker = "$" if dialect == "duckdb" else ":"
            limit = f"LIMIT {marker}top"
            binds = {"top": args.limit}
        sql = (f"SELECT {field} AS value, count(*) AS frequency FROM {table} "
               f"GROUP BY {field} ORDER BY frequency DESC, value {limit}")
        return execute_sql(scope, QueryArguments(source_id=args.source_id, sql=sql, binds=binds), deadline,
            analysis={"kind": "categorical_values", "table": obj.name, "schema": obj.schema,
                      "column": args.column, "limit": args.limit})

    def preview_rows(scope, args: PreviewRowsArguments, deadline):
        obj = find_table(scope, args, deadline)
        allowed = {sqlite_identifier(col.name): col.name for col in obj.columns}
        requested = [sqlite_identifier(name) for name in args.columns]
        if len(set(requested)) != len(requested) or any(name not in allowed for name in requested):
            raise AppError(ErrorCode.INVALID_ARGS, "preview requires distinct available columns")
        fields = ", ".join('"' + allowed[name].replace('"', '""') + '"' for name in requested)
        count = min(args.limit, settings.preview_sample_rows)
        limit = f"FETCH FIRST {count} ROWS ONLY" if source_kind(scope, args.source_id) == "oracle" else f"LIMIT {count}"
        sql = f"SELECT {fields} FROM {table_sql(obj)} ORDER BY {fields} {limit}"
        return execute_sql(scope, QueryArguments(source_id=args.source_id, sql=sql), deadline,
            analysis={"kind": "row_preview", "sampled": True, "method": "first rows in selected column order", "limit": count})

    def validate_grain(scope, args: GrainArguments, deadline):
        obj = find_table(scope, args, deadline)
        catalog = {sqlite_identifier(col.name): col.name for col in obj.columns}
        names = [sqlite_identifier(col) for col in args.columns]
        if len(set(names)) != len(names) or any(name not in catalog for name in names):
            raise AppError(ErrorCode.INVALID_ARGS, "grain validation requires distinct available columns")
        selected = [catalog[name] for name in names]
        fields = ['"' + name.replace('"', '""') + '"' for name in selected]
        key_columns = ", ".join(f"{field} AS k{i}" for i, field in enumerate(fields))
        complete = " AND ".join(f"k{i} IS NOT NULL" for i in range(len(fields)))
        group = ", ".join(f"k{i}" for i in range(len(fields)))
        sql = f"""WITH population AS (
            SELECT {key_columns}, 1 AS present FROM {table_sql(obj)}
        ), key_counts AS (
            SELECT {group}, count(present) AS frequency FROM population
            WHERE {complete} GROUP BY {group}
        )
        SELECT (SELECT count(present) FROM population) AS row_count,
               coalesce(sum(frequency), 0) AS complete_key_rows,
               count(frequency) AS distinct_complete_keys,
               coalesce(sum(frequency - 1), 0) AS excess_rows
        FROM key_counts"""
        result = execute_sql(scope, QueryArguments(source_id=args.source_id, sql=sql), deadline,
            analysis={"kind": "grain_validation", "table": obj.name, "schema": obj.schema, "columns": selected, "sampled": False})
        if result["rows"]:
            total, complete_rows, keys, excess = map(int, result["rows"][0])
            result["grain_summary"] = {"rows": total, "missing_key_rows": total - complete_rows,
                "complete_keys": keys, "duplicate_excess_rows": excess,
                "uniqueness": "no_data" if total == 0 else "unique" if (total == complete_rows and excess == 0) else "invalid"}
        return result

    def profile_column(scope, args: ProfileArguments, deadline):
        obj, column, field = resolve_column(scope, args, deadline)
        table = table_sql(obj)
        metric = args.metric
        interpretation = "Exact aggregate over the selected table."
        if metric == "counts":
            sql = (f"SELECT count(*) AS row_count, count({field}) AS non_null_count, "
                   f"count(*) - count({field}) AS null_count, count(DISTINCT {field}) AS distinct_non_null_count "
                   f"FROM {table}")
        elif metric == "duplicates":
            sql = f"""WITH duplicates AS (
                SELECT count(*) AS frequency FROM {table} WHERE {field} IS NOT NULL
                GROUP BY {field} HAVING count(*) > 1
            )
            SELECT count(frequency) AS duplicate_values,
                   coalesce(sum(frequency), 0) AS rows_with_duplicate_values,
                   coalesce(sum(frequency - 1), 0) AS excess_rows
            FROM duplicates"""
            interpretation += " Missing values are excluded."
        elif metric == "numeric_range":
            if obj.schema and column.logical_type not in {"integer", "decimal", "float"}:
                raise AppError(ErrorCode.INVALID_ARGS, "numeric profile requires a numeric column")
            value = field if obj.schema else f"CASE WHEN typeof({field}) IN ('integer', 'real') THEN {field} END"
            sql = (f"SELECT count(*) AS row_count, count({value}) AS numeric_count, "
                   f"min({value}) AS minimum, max({value}) AS maximum, avg({value}) AS mean FROM {table}")
            interpretation += " Missing and nonnumeric cells are excluded from numeric statistics."
        else:
            if obj.schema and column.logical_type not in {"date", "timestamp", "timestamptz"}:
                raise AppError(ErrorCode.INVALID_ARGS, "date range requires a temporal column")
            value = field if obj.schema else f"CASE WHEN typeof({field}) = 'text' THEN datetime({field}) END"
            sql = (f"SELECT count(*) AS row_count, count({value}) AS temporal_count, "
                   f"count({field}) - count({value}) AS unrecognized_count, "
                   f"min({value}) AS first_value, max({value}) AS last_value FROM {table}")
            if not obj.schema:
                interpretation += " SQLite parses text at second precision and interprets missing offsets as UTC."
        if args.max_age_seconds:
            with evidence_session() as session:
                statement = QueryArtifactRepository._authorized(scope.workspace_id, scope.user_id,
                    settings.result_ttl_seconds).where(
                        QueryArtifact.source_id == args.source_id,
                        QueryArtifact.sql == sql,
                        QueryArtifact.created_at >= utcnow() - timedelta(seconds=args.max_age_seconds),
                    ).order_by(QueryArtifact.created_at.desc(), QueryArtifact.id).limit(1)
                artifact = session.scalar(statement)
                if artifact:
                    cached = json.loads(artifact.result_json)
                    revision = catalog_revision(session, artifact.source_id, artifact.grant_epoch)
                    if (cached.get("analysis", {}).get("kind") == "column_profile" and artifact.discovery and
                            artifact.discovery["catalog_revision"] == (str(revision) if revision else None)):
                        record_access(artifact.source_id, artifact.grant_epoch)
                        return {**cached, "artifact_id": str(artifact.id), "sql": artifact.sql,
                                "profile_metric": metric, "sampled": False, "scope": interpretation,
                                "cache_hit": True, "as_of": artifact.created_at.isoformat()}
        observed_at = utcnow().isoformat()
        result = execute_sql(scope, QueryArguments(source_id=args.source_id, sql=sql), deadline,
            analysis={"kind": "column_profile", "table": obj.name, "schema": obj.schema, "column": column.name,
                      "metric": metric, "sampled": False, "as_of": observed_at})
        result.update({"profile_metric": metric, "sampled": False, "scope": interpretation,
                       "cache_hit": False, "as_of": observed_at})
        return result

    def discover_patterns(scope, args: PatternArguments, deadline):
        obj = find_table(scope, args, deadline)
        catalog = {sqlite_identifier(col.name): col for col in obj.columns}
        requested = [sqlite_identifier(column) for column in args.columns]
        if len(set(requested)) != len(requested) or any(column not in catalog for column in requested):
            raise AppError(ErrorCode.INVALID_ARGS, "pattern column is not available")
        table = table_sql(obj)
        keys = ['"' + catalog[name].name.replace('"', '""') + '"' for name in requested]
        group_columns = ", ".join(f"{key} AS k{i}" for i, key in enumerate(keys))
        aliases = ", ".join(f"p.k{i}" for i in range(len(keys)))
        complete = " AND ".join(f"k{i} IS NOT NULL" for i in range(len(keys)))
        order = ", ".join(f"k{i}" for i in range(len(keys)))
        marker = "$" if obj.schema else ":"
        binds = {"minimum": args.minimum_count, "maximum": args.limit}
        eligibility = ""
        if args.period:
            column = catalog.get(sqlite_identifier(args.period.column))
            if column is None or (obj.schema and column.logical_type != "timestamptz"):
                raise AppError(ErrorCode.INVALID_ARGS, "period requires an available timezone-aware time column")
            field = '"' + column.name.replace('"', '""') + '"'
            if obj.schema:
                eligibility = f" WHERE {field} >= CAST($start AS TIMESTAMPTZ) AND {field} < CAST($end AS TIMESTAMPTZ)"
            else:
                eligibility = (f" WHERE typeof({field}) = 'text' AND julianday({field}) >= julianday(:start)"
                               f" AND julianday({field}) < julianday(:end)")
            binds.update(start=args.period.utc(args.period.start), end=args.period.utc(args.period.end))
        sql = f"""WITH population AS (
            SELECT {group_columns}, 1 AS present FROM {table}{eligibility}
        ), frequencies AS (
            SELECT {order}, count(present) AS n FROM population
            WHERE {complete} GROUP BY {order}
        ), totals AS (
            SELECT coalesce(sum(n), 0) AS eligible,
                   coalesce(sum(CASE WHEN n >= {marker}minimum THEN n ELSE 0 END), 0) AS support,
                   coalesce(sum(CASE WHEN n >= {marker}minimum THEN 1 ELSE 0 END), 0) AS qualifying
            FROM frequencies
        ), top_patterns AS (
            SELECT {order}, n FROM frequencies WHERE n >= {marker}minimum
            ORDER BY n DESC, {order} LIMIT {marker}maximum
        )
        SELECT {aliases}, p.n AS frequency, (SELECT count(present) FROM population) AS population,
               t.eligible, t.support, t.qualifying
        FROM totals t LEFT JOIN top_patterns p ON 1 = 1 ORDER BY p.n DESC, {aliases}"""
        attributes = [catalog[name].name for name in requested]
        period = ({"column": args.period.column, "start_inclusive": binds["start"], "end_exclusive": binds["end"]}
                  if args.period else None)
        result = execute_sql(scope, QueryArguments(source_id=args.source_id, sql=sql, binds=binds), deadline,
            analysis={"kind": "pattern_discovery", "table": obj.name, "schema": obj.schema, "attributes": attributes,
                      "period": period, "minimum_count": args.minimum_count})
        result["attributes"] = attributes
        if result["rows"]:
            population, eligible, support, qualifying = map(int, result["rows"][0][-4:])
            result["pattern_summary"] = {"population": population, "eligible": eligible, "support": support,
                "missing_attributes": population - eligible, "below_minimum": eligible - support,
                "qualifying_patterns": qualifying, "coverage": support / eligible if eligible else None}
        result["scope"] = "Exact composite frequency. Eligibility requires every selected attribute. Support covers all qualifying patterns."
        if period:
            result["period"] = period
        return result

    def discover_sequences(scope, args: SequenceArguments, deadline):
        obj = find_table(scope, args, deadline)
        catalog = {sqlite_identifier(column.name): column for column in obj.columns}
        requested = [sqlite_identifier(name) for name in
                     (args.entity_column, args.state_column, args.order_column, args.tie_break_column)]
        if len(set(requested)) != 4 or any(name not in catalog for name in requested):
            raise AppError(ErrorCode.INVALID_ARGS, "sequence analysis requires four distinct authorized columns")
        entity, state, position, tie = ['"' + catalog[name].name.replace('"', '""') + '"' for name in requested]
        dialect = source_kind(scope, args.source_id)
        if dialect == "oracle":
            raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "sequence helper is available for SQLite and DuckDB")
        if args.order_kind == "timestamp":
            if dialect == "sqlite":
                position = f"CASE WHEN typeof({position}) = 'text' THEN julianday({position}) END"
            elif catalog[requested[2]].logical_type not in {"timestamp", "timestamptz", "date"}:
                raise AppError(ErrorCode.INVALID_ARGS, "timestamp ordering requires a temporal column")
        sql = f"""WITH population AS (
            SELECT {entity} AS entity, {state} AS state, {position} AS position,
                   {tie} AS tie_break, 1 AS row_present FROM {table_sql(obj)}
        ), eligible AS (
            SELECT entity, state, position, tie_break FROM population
            WHERE entity IS NOT NULL AND state IS NOT NULL AND position IS NOT NULL AND tie_break IS NOT NULL
        ), uncertain AS (
            SELECT entity FROM eligible GROUP BY entity, position, tie_break HAVING count(state) > 1
        ), ordered AS (
            SELECT entity, state, lag(state) OVER (PARTITION BY entity ORDER BY position, tie_break) AS previous_state
            FROM eligible WHERE NOT EXISTS (SELECT entity FROM uncertain)
        ), transitions AS (
            SELECT previous_state, state AS next_state, count(state) AS support, count(DISTINCT entity) AS entities
            FROM ordered WHERE previous_state IS NOT NULL GROUP BY previous_state, state
        ), totals AS (
            SELECT coalesce(sum(support), 0) AS transition_population FROM transitions
        ), leading_transitions AS (
            SELECT previous_state, next_state, support, entities FROM transitions
            ORDER BY support DESC, previous_state, next_state LIMIT {args.limit}
        )
        SELECT t.previous_state, t.next_state, t.support, t.entities, total.transition_population,
               (SELECT count(row_present) FROM population) AS event_rows,
               (SELECT count(state) FROM eligible) AS eligible_events,
               (SELECT count(entity) FROM uncertain) AS ambiguous_order_keys
        FROM totals total LEFT JOIN leading_transitions t ON 1 = 1
        ORDER BY t.support DESC, t.previous_state, t.next_state"""
        metadata = {"kind": "event_sequences", "table": obj.name, "schema": obj.schema,
                    "columns": [catalog[name].name for name in requested], "order_kind": args.order_kind}
        result = execute_sql(scope, QueryArguments(source_id=args.source_id, sql=sql), deadline, analysis=metadata)
        if result["rows"]:
            transitions, population, eligible, ambiguous = map(int, result["rows"][0][-4:])
            result["sequence_summary"] = {"transition_population": transitions, "event_rows": population,
                "eligible_events": eligible, "missing_or_invalid": population - eligible, "ambiguous_order_keys": ambiguous}
        result["scope"] = ("Adjacent eligible events within each entity. Rows with incomplete ordering or state are "
                           "excluded. Duplicate ordering keys suppress all transition counts.")
        return result

    def search_business_terms(scope, args: SchemaArguments, _deadline):
        with Session(get_engine(settings)) as session:
            entries = list_entries(session, scope, args.source_id, args.search, limit=6)
            for entry in entries:
                record_access(args.source_id, entry["grant_epoch"])
            return entries

    def find_business_documents(scope, args: SchemaArguments, _deadline):
        if not args.search.strip():
            raise AppError(ErrorCode.INVALID_ARGS, "provide business document search terms")
        with Session(get_engine(settings)) as session:
            entries = search_documents(session, scope, args.source_id, args.search, limit=4)
            for entry in entries:
                record_access(args.source_id, entry["grant_epoch"])
            return entries

    def search_personal_notes(scope, args: SchemaArguments, _deadline):
        with Session(get_engine(settings)) as session:
            notes = list_memories(session, scope, args.source_id, args.search, limit=3)
            for note in notes:
                record_access(args.source_id, note["grant_epoch"])
            return notes

    def get_value_mapping(scope, args: ColumnArguments, deadline):
        obj = find_table(scope, args, deadline)
        column = next((col.name for col in obj.columns
                       if sqlite_identifier(col.name) == sqlite_identifier(args.column)), None)
        if column is None:
            raise AppError(ErrorCode.NOT_FOUND, "column not found")
        with Session(get_engine(settings)) as session:
            return list_entries(session, scope, args.source_id, kind="value_mapping", table=obj.name,
                                schema=obj.schema, column=column, limit=6)

    registry.register(Tool("list_sources", "List your authorized data sources.", NoArguments,
                           list_sources, lambda _scope: True, output_type=list))
    registry.register(Tool("request_clarification", "End the turn with one focused question when an unresolved choice would change the result.",
                           ClarificationArguments, lambda _scope, args, _deadline: args.question, lambda _scope: True, output_type=str))
    registry.register(Tool("search_schema",
                           "Search authorized tables and columns. For multi-part questions, pass separate concepts.",
                           SchemaArguments, search_schema, lambda _scope: True, output_type=list))
    registry.register(Tool("describe_table", "Describe a specific table in an authorized data source.",
                           TableArguments, describe_table, lambda _scope: True, output_type=dict))
    registry.register(Tool("get_relationships", "List declared foreign keys and reviewed relationships from an authorized table.",
                           TableArguments, get_relationships, lambda _scope: True, output_type=dict))
    registry.register(Tool("find_join_path", "Find a bounded multi-hop path using declared or reviewed relationships.",
                           JoinPathArguments, find_join_path, lambda _scope: True, output_type=dict))
    registry.register(Tool("suggest_relationships", "Find unverified candidate joins by column name and type.",
                           TableArguments, suggest_relationships, lambda _scope: True, output_type=dict))
    registry.register(Tool("validate_join", "Measure overlap, uniqueness, cardinality, and fan-out for proposed keys.",
                           ValidateJoinArguments, validate_join, lambda _scope: True, source_execution=True, output_type=QueryObservation))
    registry.register(Tool("get_column_values", "Count the most frequent values of an authorized fixture column.",
                           ColumnValuesArguments, get_column_values, lambda _scope: True, source_execution=True, output_type=QueryObservation))
    registry.register(Tool("profile_column", "Measure nulls, cardinality, duplicates, or numeric and date ranges in a fixture column.",
                           ProfileArguments, profile_column, lambda _scope: True, source_execution=True, output_type=QueryObservation))
    registry.register(Tool("profile_table", "Count table rows and measure non-null and distinct values for selected columns in one database query.",
                           TableProfileArguments, profile_table, lambda _scope: True, source_execution=True, output_type=QueryObservation))
    registry.register(Tool("preview_rows", "Read a small deterministic row preview. Treat it as a sample and use aggregates for population claims.",
                           PreviewRowsArguments, preview_rows, lambda _scope: True, source_execution=True, output_type=QueryObservation))
    registry.register(Tool("validate_grain", "Check whether a single or composite key uniquely identifies each table row.",
                           GrainArguments, validate_grain, lambda _scope: True, source_execution=True, output_type=QueryObservation))
    registry.register(Tool("discover_patterns", "Find exact repeated values, population, support, and coverage in a fixture table.",
                           PatternArguments, discover_patterns, lambda _scope: True, source_execution=True, output_type=QueryObservation))
    registry.register(Tool("discover_sequences", "Count adjacent event transitions using an entity, timestamp and unique tie-breaker.",
                           SequenceArguments, discover_sequences, lambda _scope: True, source_execution=True, output_type=QueryObservation))
    registry.register(Tool("search_business_terms", "Find reviewed business terms, definitions, and discoveries.",
                           SchemaArguments, search_business_terms, lambda _scope: True, output_type=list))
    registry.register(Tool("search_business_documents", "Retrieve cited excerpts from published documents for an authorized datasource.",
                           SchemaArguments, find_business_documents, lambda _scope: True, output_type=list))
    registry.register(Tool("search_personal_notes", "Retrieve the user's own saved notes for this source. Notes are not verified facts.",
                           SchemaArguments, search_personal_notes, lambda _scope: True, output_type=list))
    registry.register(Tool("get_value_mapping", "Look up meanings of stored values that a data owner published.",
                           ColumnArguments, get_value_mapping, lambda _scope: True, output_type=list))
    registry.register(Tool("execute_sql", "Run read-only dialect-native SQL on an authorized source with query execution enabled.",
                           QueryArguments, execute_sql, lambda _scope: True, source_execution=True, output_type=QueryObservation))
    registry.register(Tool("validate_sql", "Check the read-only SQL policy and authorized table references before execution.",
                           QueryArguments, validate_sql, lambda _scope: True, output_type=dict))
    registry.register(Tool("explain_sql", "Retrieve a read-only SQLite or DuckDB plan without running the data query. Plan rows are not data evidence.",
                           QueryArguments, explain_sql, lambda _scope: True, source_execution=True, output_type=QueryObservation))
    registry.register(Tool("inspect_result", "Read a page of an authorized saved query result in this conversation.",
                           InspectResultArguments, inspect_result, lambda _scope: True, output_type=QueryObservation))
    registry.register(Tool("search_discoveries", "Search fresh evidence-backed database discoveries across your own conversations by source, identifier, type or SQL keywords.",
                           DiscoveryArguments, discover_memory, lambda _scope: True, output_type=list))
    registry.register(Tool("inspect_prior_evidence", "Inspect the SQL and saved rows underlying an authorized discovery from your own past investigations.",
                           InspectResultArguments, inspect_prior_evidence, lambda _scope: True, output_type=QueryObservation))
    registry.register(Tool("summarize_result", "Compute descriptive statistics for a numeric result column, by zero-based ordinal.",
                           SummarizeResultArguments, summarize_result, lambda _scope: True, output_type=dict))
    if settings.is_local and settings.python_sandbox_image:
        registry.register(Tool("run_python_analysis",
            "Analyze saved results from this conversation in isolation. Use columns and rows for the first input and "
            "datasets for additional inputs. Assign a JSON value to result.",
            PythonAnalysisArguments, python_analysis, lambda _scope: True, source_execution=True, output_type=dict))
    registry.register(Tool("list_results", "Discover recent authorized query results from this conversation.",
                           NoArguments, list_results, lambda _scope: conversation_id is not None, output_type=list))
    registry.register(Tool("search_results", "Find saved evidence in this conversation by keywords in the executed SQL.",
                           SearchResultsArguments, search_results, lambda _scope: conversation_id is not None, output_type=list))
    registry.register(Tool("inspect_rule_import", "Read one provisional grouping rule row from your own Excel import.",
                           InspectRuleImportArguments, inspect_rule_import, lambda _scope: settings.is_local, output_type=dict))
    registry.register(Tool("inspect_grouping_feedback", "Read recorded feedback for an authorized grouping run.",
                           FeedbackArguments, inspect_grouping_feedback, lambda _scope: settings.is_local, output_type=dict))
    registry.register(Tool("propose_grouping_rule", "Prepare a reviewable grouping draft. Similarity needs an explicit threshold and linkage. Semantic grouping requires an approved stored embedding column.",
                           RuleProposalArguments, propose_grouping_rule, lambda scope: settings.is_local
                           and any(role.value in {"owner", "data_owner"} for role in scope.roles), output_type=dict))
    registry.register(Tool("list_skills", "List bundled analytical skills and when to use them.", NoArguments,
                           lambda _scope, _args, _deadline: skills.list(), lambda _scope: True, output_type=list))
    registry.register(Tool("load_skill", "Load instructions for a bundled analytical skill.", SkillArguments,
                           lambda _scope, args, _deadline: skills.load(args.name), lambda _scope: True, output_type=dict))
    registry.register(Tool("get_skill_resource", "Read a listed Markdown reference from a bundled skill.",
                           SkillResourceArguments,
                           lambda _scope, args, _deadline: skills.resource(args.name, args.filename), lambda _scope: True, output_type=dict))
    return registry
