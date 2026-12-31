"""Deterministic execution for explicitly authored fixture grouping rules."""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid4, uuid5

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError

from app.auth import require_data_owner
from app.connectors.base import Dialect, QueryRequest
from app.connectors.grouping_sql import bind_marker, grouping_dialect, numeric_guard, time_predicate, typed_projection
from app.connectors.query_service import execute_scoped_query, restrict_catalog
from app.connectors.sqlite import sqlite_identifier
from app.connectors.types import MAX_SAFE_INTEGER
from app.contracts.enums import Role
from app.contracts.errors import AppError, ErrorCode
from app.db import transaction
from app.persistence.models import (AnalysisArtifact, GroupingRun, InvestigationEvent, InvestigationRun,
                                    QueryArtifact, RuleContract, RuleImport, SemanticEntry, Source)
from app.persistence.repositories import QueryArtifactRepository, SourceRepository, utcnow

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
ParameterName = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z_][a-zA-Z0-9_]{0,31}$")]
Scalar = str | int | float | bool


def _scalar_kind(value):
    return "number" if type(value) in (int, float) else type(value)


class EligibilityCondition(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    column: Name
    equals: Scalar | None = None
    parameter: ParameterName | None = None
    comparison: Literal["eq", "ne", "lt", "lte", "gt", "gte"] = "eq"

    @model_validator(mode="after")
    def check_threshold_type(self):
        if self.parameter is not None and self.equals is not None:
            raise ValueError("choose a fixed value or a parameter")
        if self.parameter is None and self.comparison not in {"eq", "ne"} and type(self.equals) not in (int, float):
            raise ValueError("a numeric comparison requires a numeric threshold")
        if type(self.equals) is int and abs(self.equals) > MAX_SAFE_INTEGER:
            raise ValueError("integer threshold exceeds the supported precision")
        return self


class RuleParameter(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    name: ParameterName
    choices: list[Scalar] = Field(min_length=1, max_length=5)

    @model_validator(mode="after")
    def check_type(self):
        first_type = _scalar_kind(self.choices[0])
        if any(_scalar_kind(value) != first_type or (isinstance(value, str) and len(value) > 255)
               or (type(value) is int and abs(value) > MAX_SAFE_INTEGER) for value in self.choices):
            raise ValueError("parameter choices must have one scalar type and fit the value limit")
        if len(set(self.choices)) != len(self.choices):
            raise ValueError("parameter choices must be unique")
        return self


def _timestamp(value):
    if not isinstance(value, str):
        raise ValueError("timestamp must be text")
    timestamp = datetime.fromisoformat(value)
    if timestamp.tzinfo is None:
        raise ValueError("timestamp must include a timezone")
    return timestamp.astimezone(timezone.utc)


class ExecutionRange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    start: str | None = Field(default=None, max_length=64)
    end: str | None = Field(default=None, max_length=64)
    timestamp_column: Name | None = None

    @model_validator(mode="after")
    def validate_range(self):
        if self.start is None and self.end is None and self.timestamp_column is None:
            return self
        try:
            start, end = _timestamp(self.start), _timestamp(self.end)
        except (ValueError, OverflowError) as exc:
            raise ValueError("provide both start and end with a timezone") from exc
        if start.microsecond or end.microsecond or start >= end:
            raise ValueError("use whole seconds and an end strictly after the start")
        self.start, self.end = start.isoformat(), end.isoformat()
        return self


class FixedWindow(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    column: Name
    seconds: int = Field(ge=1, le=31_536_000)
    anchor: str = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def validate_anchor(self):
        try:
            _timestamp(self.anchor)
        except (ValueError, OverflowError) as exc:
            raise ValueError("anchor must be a valid timezone-qualified timestamp") from exc
        return self


class TextMatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    column: Name
    threshold_percent: int = Field(ge=1, le=100)
    linkage: Literal["connected_components"]


class SemanticMatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    vector_column: Name
    provenance: Reason
    dimensions: int = Field(ge=2, le=4096)
    threshold_percent: int = Field(ge=1, le=100)
    linkage: Literal["connected_components"]


class GroupLookup(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    relationship_id: Annotated[UUID, Field(strict=False)]
    keys: list[Name] = Field(min_length=1, max_length=8)


class NumericMembership(BaseModel):
    """Piecewise linear degree, constant outside the supplied breakpoints."""
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    column: Name
    points: list[Annotated[list[float], Field(min_length=2, max_length=2)]] = Field(min_length=2, max_length=16)
    threshold: float = Field(gt=0, le=1)

    @model_validator(mode="after")
    def check_points(self):
        if any(not 0 <= degree <= 1 for _, degree in self.points):
            raise ValueError("membership degrees must be between zero and one")
        if any(right[0] <= left[0] or not math.isfinite(right[0] - left[0])
               for left, right in zip(self.points, self.points[1:])):
            raise ValueError("membership points must have increasing, finite coordinates")
        return self

    def degree(self, value):
        if value <= self.points[0][0]:
            return self.points[0][1]
        for (x0, y0), (x1, y1) in zip(self.points, self.points[1:]):
            if value <= x1:
                return y0 + (y1 - y0) * ((value - x0) / (x1 - x0))
        return self.points[-1][1]


class DraftRule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    rule_key: Name
    description: Reason
    requirement: Reason | None = None
    rationale: Reason | None = None
    investigation_id: Annotated[UUID, Field(strict=False)] | None = None
    evidence_ids: list[Annotated[UUID, Field(strict=False)]] = Field(default_factory=list, max_length=6)
    revision_of: Annotated[UUID, Field(strict=False)] | None = None
    membership: NumericMembership | None = None
    workbook_confirmed: bool = False
    outcome_explanation: Reason | None = None
    output_fields: dict[Literal["alert_id", "group_id", "rule_version", "rule_key", "status", "reason", "membership"],
                        ParameterName] | None = None
    table: Name
    schema_name: Name | None = Field(default=None, description="Exact schema from catalog discovery; omit for an unambiguous table. Do not infer a schema from the source alias.")
    record_id: Name
    timestamp_column: Name | None = Field(default=None, description="Alert event timestamp for filtering operational runs, separate from grouping buckets.")
    keys: list[Name] = Field(max_length=8)
    eligibility: list[EligibilityCondition] = Field(max_length=10)
    null_keys: Literal["exclude", "group"]
    minimum_size: int = Field(ge=2, le=10000)
    minimum_coverage_percent: int | None = Field(default=None, ge=1, le=100)
    import_id: Annotated[UUID, Field(strict=False)] | None = None
    import_position: int | None = Field(None, ge=1, le=500)
    feedback_run_id: Annotated[UUID, Field(strict=False)] | None = None
    discovery_id: Annotated[UUID, Field(strict=False)] | None = None
    validation_artifact_id: Annotated[UUID, Field(strict=False)] | None = Field(default=None, description="Optional ID of a completed validate_holdout analysis on this source. Omit if none. SQL artifacts are not holdout analyses.")
    window: FixedWindow | None = Field(default=None, description="Fixed non-overlapping UTC buckets, not a rolling or adjacent-event gap. Omit for rules without a time window.")
    text_match: TextMatch | None = None
    semantic_match: SemanticMatch | None = None
    parameter: RuleParameter | None = None
    lookup: GroupLookup | None = None

    @model_validator(mode="after")
    def check_fields(self):
        if self.output_fields is not None and ("alert_id" not in self.output_fields or
                "group_id" not in self.output_fields or len(set(self.output_fields.values())) != len(self.output_fields)):
            raise ValueError("output mapping requires distinct names for alert ID and group ID")
        if self.membership and not self.rationale:
            raise ValueError("explain the membership function and threshold")
        if (self.import_id is None) != (self.import_position is None):
            raise ValueError("supply the workbook and its rule position together")
        if len({sqlite_identifier(key) for key in self.keys}) != len(self.keys):
            raise ValueError("grouping keys must be unique")
        if not self.keys and self.lookup is None:
            raise ValueError("at least one grouping key is required")
        if self.lookup and (len(self.keys) + len(self.lookup.keys) > 8
                            or len({sqlite_identifier(key) for key in self.lookup.keys}) != len(self.lookup.keys)):
            raise ValueError("choose up to eight distinct structured grouping keys")
        if self.text_match is not None and self.semantic_match is not None:
            raise ValueError("choose one similarity method")
        references = {condition.parameter for condition in self.eligibility if condition.parameter is not None}
        expected = {self.parameter.name} if self.parameter else set()
        if references != expected:
            raise ValueError("the declared execution parameter must match the referenced eligibility parameter")
        if self.parameter and any(condition.parameter and condition.comparison not in {"eq", "ne"} for condition in self.eligibility):
            if type(self.parameter.choices[0]) not in (int, float):
                raise ValueError("a numeric comparison requires numeric parameter choices")
        return self


class ReviewPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=0, strict=True)
    reviewers: list[UUID] = Field(min_length=1, max_length=40)
    approvers: list[UUID] = Field(min_length=1, max_length=40)
    separate_approval: bool = True

    @model_validator(mode="after")
    def unique_assignees(self):
        if len(set(self.reviewers)) != len(self.reviewers) or len(set(self.approvers)) != len(self.approvers):
            raise ValueError("review and approval assignments must be unique")
        return self


def _review_rights(scope, policy):
    owns_data = scope.has_any(Role.OWNER, Role.DATA_OWNER)
    user_id = str(scope.user_id)
    return {"draft": owns_data, "submit": owns_data or bool(policy and user_id in policy["reviewers"]),
            "review": user_id in policy["reviewers"] if policy else owns_data,
            "approve": user_id in policy["approvers"] if policy else owns_data,
            "submission_required": policy is not None}


def review_permissions(session, scope, source_id):
    source = SourceRepository.get_authorized(session, workspace_id=scope.workspace_id,
                                             user_id=scope.user_id, source_id=source_id)
    if source is None:
        raise AppError(ErrorCode.NOT_FOUND, "source not found")
    return {**_review_rights(scope, source.group_review_policy),
            "manage": scope.has_any(Role.OWNER),
            "policy": source.group_review_policy if scope.has_any(Role.OWNER) else None}


def configure_review(session, scope, source_id, settings):
    if not scope.has_any(Role.OWNER):
        raise AppError(ErrorCode.FORBIDDEN, "workspace owner required")
    with transaction(session):
        source = SourceRepository.get_authorized(session, workspace_id=scope.workspace_id, user_id=scope.user_id,
                                                 source_id=source_id, lock=True)
        if source is None:
            raise AppError(ErrorCode.NOT_FOUND, "source not found")
        current = source.group_review_policy["version"] if source.group_review_policy else 0
        if settings.expected_version != current:
            raise AppError(ErrorCode.CONFLICT, "review policy has changed")
        for user_id in set(settings.reviewers + settings.approvers):
            if SourceRepository.get_authorized(session, workspace_id=scope.workspace_id,
                                               user_id=user_id, source_id=source_id) is None:
                raise AppError(ErrorCode.INVALID_ARGS, "each assignee requires a current datasource grant")
        policy = settings.model_dump(mode="json", exclude={"expected_version"})
        source.group_review_policy = {**policy, "version": current + 1, "actor": str(scope.user_id),
                                      "time": utcnow().isoformat()}
        return {**_review_rights(scope, source.group_review_policy), "manage": True, "policy": source.group_review_policy}


def _statement(scope):
    authorized = SourceRepository._authorized_query(scope.workspace_id, scope.user_id).where(
        Source.id == RuleContract.source_id, Source.grant_epoch == RuleContract.grant_epoch,
    ).correlate(RuleContract).exists()
    return select(RuleContract).where(RuleContract.workspace_id == scope.workspace_id, authorized)


def rule_view(contract):
    return {"id": str(contract.id), "source_id": str(contract.source_id), "rule_key": contract.rule_key,
            "version": contract.version, "status": contract.status, "specification": contract.specification,
            "validation": contract.validation, "approval": contract.approval, "submission": contract.submission,
            "evidence": contract.evidence}


def list_rules(session, scope, source_id):
    return [rule_view(item) for item in session.scalars(_statement(scope).where(RuleContract.source_id == source_id)
            .order_by((RuleContract.status == "validated").desc(), RuleContract.rule_key, RuleContract.version.desc()))]


def get_rule(session, scope, contract_id, *, lock=False):
    statement = _statement(scope).where(RuleContract.id == contract_id)
    if lock:
        statement = statement.with_for_update(of=RuleContract).execution_options(populate_existing=True)
    contract = session.scalar(statement)
    if contract is None:
        raise AppError(ErrorCode.NOT_FOUND, "rule version not found")
    return contract


def _verify_source(session, scope, contract):
    source = SourceRepository.get_authorized(session, workspace_id=scope.workspace_id, user_id=scope.user_id,
                                             source_id=contract.source_id, lock=True)
    if source is None or source.grant_epoch != contract.grant_epoch:
        raise AppError(ErrorCode.CONFLICT, "source access changed during grouping")
    return source


def require_pattern_evidence(session, scope, source_id, evidence_id, ttl):
    """A scoped holdout report supplies context, not approval of edited conditions."""
    from app.analytical_jobs import RUNTIME
    statement = QueryArtifactRepository.analysis(scope.workspace_id, scope.user_id, ttl).where(
        AnalysisArtifact.id == evidence_id, AnalysisArtifact.runtime_image == RUNTIME,
        AnalysisArtifact.input_artifact_id.in_(select(QueryArtifact.id).where(QueryArtifact.source_id == source_id)))
    artifact = session.scalar(statement)
    if artifact is None:
        raise AppError(ErrorCode.NOT_FOUND, "grouping validation evidence unavailable")
    data = json.loads(artifact.output_json)
    if data.get("status") != "succeeded" or data.get("operation") != "validate_holdout":
        raise AppError(ErrorCode.INVALID_ARGS, "grouping evidence requires a completed holdout analysis")
    return data


def _review_evidence(session, scope, source_id, draft, ttl):
    """Copy bounded, owner-authorized evidence into the shared rule version."""
    evidence = {"requirement": draft.requirement, "rationale": draft.rationale, "queries": []}
    conversation = None
    if draft.investigation_id:
        run = session.scalar(select(InvestigationRun).where(
            InvestigationRun.id == draft.investigation_id, InvestigationRun.user_id == scope.user_id,
            InvestigationRun.workspace_id == scope.workspace_id, InvestigationRun.status == "complete"))
        if not run or not SourceRepository.dependencies_visible(session, workspace_id=scope.workspace_id,
                user_id=scope.user_id, source_access=run.source_access):
            raise AppError(ErrorCode.NOT_FOUND, "investigation evidence unavailable")
        terminal = session.scalar(select(InvestigationEvent).where(InvestigationEvent.run_id == run.id)
                                  .order_by(InvestigationEvent.sequence.desc()).limit(1))
        result = terminal.payload["result"]
        if not any(event.get("rule_proposal", {}).get("source_id") == str(source_id)
                   for event in result["events"]):
            raise AppError(ErrorCode.INVALID_ARGS, "investigation has no proposal for this source")
        conversation = run.conversation_id
        evidence.update(requirement=result["analytical_state"]["objective"], investigation_id=str(run.id),
                        conversation_id=str(conversation), historical_references=result.get("historical_references", []))
        # A follow-up proposal may cite the original discovery turn rather than
        # repeating its query. Keep only the linked questions, not the transcript.
        references = {str(identity) for identity in draft.evidence_ids}
        if references:
            prior = session.execute(select(InvestigationRun.id, InvestigationEvent.payload)
                .join(InvestigationEvent, InvestigationEvent.run_id == InvestigationRun.id)
                .where(InvestigationRun.conversation_id == conversation, InvestigationRun.user_id == scope.user_id,
                       InvestigationRun.workspace_id == scope.workspace_id, InvestigationRun.status == "complete",
                       InvestigationEvent.payload["type"].as_string() == "complete")
                .order_by(InvestigationRun.started_at.desc()).limit(50))
            evidence["discovery_questions"] = []
            for prior_id, payload in prior:
                original = payload["result"]
                matching = [event["artifact_id"] for event in original["events"]
                            if event.get("artifact_id") in references and event.get("source_execution")]
                if matching:
                    evidence["discovery_questions"].append({"investigation_id": str(prior_id),
                        "question": original["analytical_state"]["objective"], "artifact_ids": matching})
    for identity in dict.fromkeys(draft.evidence_ids):
        artifact = QueryArtifactRepository.get_authorized(session, workspace_id=scope.workspace_id,
            user_id=scope.user_id, artifact_id=identity, ttl_seconds=ttl)
        if artifact is None or artifact.source_id != source_id or (conversation and artifact.conversation_id != conversation):
            raise AppError(ErrorCode.NOT_FOUND, "query evidence unavailable for this rule")
        data = json.loads(artifact.result_json)
        if data.get("truncated") or "parquet_data" in data:
            raise AppError(ErrorCode.INVALID_ARGS, "use a complete, bounded SQL result for rule evidence")
        query = {"id": str(identity), "sql": artifact.sql, "binds": data.get("parameters", {}),
                 "method": data.get("analysis", {}).get("kind", "SQL"), "analysis": data.get("analysis"),
                 "columns": data["columns"], "row_count": data["row_count"], "rows": data.get("rows", [])[:5],
                 "observed_at": artifact.created_at.isoformat(), "conversation_id": str(artifact.conversation_id)}
        if len(_canonical(query).encode()) > 65536:
            raise AppError(ErrorCode.QUERY_CAP, "use a smaller evidence projection for review")
        evidence["queries"].append(query)
    return evidence


def _verify_workbook_mapping(draft, fields):
    """Explicit workbook values must survive field mapping and human confirmation."""
    attribute = fields.get("quantitative_attribute")
    if fields.get("membership_points") or fields.get("membership_threshold"):
        if not draft.membership or not fields.get("membership_points") or not fields.get("membership_threshold"):
            raise AppError(ErrorCode.INVALID_ARGS, "clarify the membership points and cutoff")
        try:
            points = json.loads(fields["membership_points"])
            threshold = float(fields["membership_threshold"])
        except ValueError as exc:
            raise AppError(ErrorCode.INVALID_ARGS, "invalid workbook membership definition") from exc
        if (points != draft.membership.model_dump(mode="json")["points"] or threshold != draft.membership.threshold
                or (attribute and sqlite_identifier(attribute) != sqlite_identifier(draft.membership.column))):
            raise AppError(ErrorCode.INVALID_ARGS, "membership differs from the workbook")
    if fields.get("threshold") or fields.get("comparison"):
        try:
            threshold = float(fields["threshold"])
            comparison = {"=": "eq", ">=": "gte", ">": "gt", "<=": "lte", "<": "lt",
                          "!=": "ne"}.get(fields["comparison"], fields["comparison"].lower())
        except (KeyError, ValueError) as exc:
            raise AppError(ErrorCode.INVALID_ARGS, "clarify the workbook comparison and threshold") from exc
        if not attribute or not any(sqlite_identifier(condition.column) == sqlite_identifier(attribute)
                and condition.comparison == comparison and type(condition.equals) in (int, float)
                and condition.equals == threshold for condition in draft.eligibility):
            raise AppError(ErrorCode.INVALID_ARGS, "numeric threshold differs from the workbook")
    if attribute and not draft.membership and not any(
            sqlite_identifier(c.column) == sqlite_identifier(attribute) for c in draft.eligibility):
        raise AppError(ErrorCode.INVALID_ARGS, "map the workbook quantitative attribute")


def _workbook_fields(session, scope, draft):
    item = session.scalar(select(RuleImport).where(RuleImport.id == draft.import_id,
        RuleImport.workspace_id == scope.workspace_id, RuleImport.user_id == scope.user_id))
    if item is None or draft.import_position > item.row_count:
        raise AppError(ErrorCode.NOT_FOUND, "workbook rule not found")
    return item.rows[draft.import_position - 1]["fields"]


def _compare_outcome(fields, outcome):
    result = {"description": fields.get("expected_grouping_outcome"), "checks": {}}
    checks = result["checks"]
    for key, actual in (("expected_groups", len(outcome["groups"])), ("expected_grouped_alerts", outcome["grouped"])):
        if key in fields:
            if not re.fullmatch(r"[0-9]{1,10}", fields[key]):
                raise AppError(ErrorCode.INVALID_ARGS, "expected counts must be non-negative integers")
            expected = int(fields[key])
            checks[key] = {"expected": expected, "actual": actual, "match": expected == actual}
    if "expected_alert_ids" in fields:
        expected = {value.strip() for value in fields["expected_alert_ids"].split(",") if value.strip()}
        actual = {str(member["value"]) for group in outcome["groups"] for member in group["members"]}
        checks["expected_alert_ids"] = {"expected": sorted(expected), "actual_count": len(actual),
                                       "missing": sorted(expected - actual), "extra": sorted(actual - expected)[:100],
                                        "match": expected == actual}
    if "expected_alert_groups" in fields:
        try:
            groups = json.loads(fields["expected_alert_groups"])
            if not isinstance(groups, list) or any(not isinstance(group, list) or not group for group in groups):
                raise ValueError
            identifiers = [value for group in groups for value in group]
            if any(type(value) not in {str, int} or value == "" for value in identifiers):
                raise ValueError
            if len(set(identifiers)) != len(identifiers):
                raise ValueError
        except (ValueError, RecursionError) as exc:
            raise AppError(ErrorCode.INVALID_ARGS, "expected alert groups must be JSON arrays of unique text or integer IDs") from exc

        def membership(group):
            return tuple(sorted(_canonical(value) for value in group))

        expected = {membership(group) for group in groups}
        actual = {membership(member["value"] for member in group["members"]) for group in outcome["groups"]}

        def display(memberships):
            return [[json.loads(value) for value in group[:20]] for group in sorted(memberships)[:20]]

        missing, extra = expected - actual, actual - expected
        checks["expected_alert_groups"] = {"expected_count": len(expected), "actual_count": len(actual),
            "missing": display(missing), "extra": display(extra),
            "differences_truncated": len(missing) > 20 or len(extra) > 20
                                     or any(len(group) > 20 for group in missing | extra),
            "match": expected == actual}
    if checks:
        result["status"] = "match" if all(check["match"] for check in checks.values()) else "mismatch"
    else:
        result["status"] = "manual_review" if result["description"] else "unspecified"
    return result


def create_rule(session, scope, source_id, draft, *, result_ttl_seconds=86400):
    require_data_owner(scope)
    with transaction(session):
        source = SourceRepository.get_authorized(session, workspace_id=scope.workspace_id,
            user_id=scope.user_id, source_id=source_id, lock=True)
        if source is None:
            raise AppError(ErrorCode.NOT_FOUND, "source not found")
        evidence = _review_evidence(session, scope, source_id, draft, result_ttl_seconds)
        if draft.revision_of:
            parent = get_rule(session, scope, draft.revision_of)
            if parent.source_id != source_id or parent.rule_key != draft.rule_key or parent.status != "revision_requested":
                raise AppError(ErrorCode.INVALID_ARGS, "revision must reference a returned version of this rule")
            evidence["revision_of"] = {"id": str(parent.id), "version": parent.version, "decision": parent.approval}
            if not draft.investigation_id and parent.evidence:
                evidence.update({key: value for key, value in parent.evidence.items()
                                 if key not in {"revision_of", "rationale"}})
        if draft.import_id is not None:
            fields = _workbook_fields(session, scope, draft)
            evidence["requirement"] = fields["natural_language_grouping_rule"]
            evidence["workbook"] = {key: fields[key] for key in (
                "grouping_id", "relevant_data_fields", "natural_language_grouping_rule", "quantitative_attribute",
                "comparison", "threshold", "membership_points", "membership_threshold", "expected_grouping_outcome",
                "expected_grouped_alerts", "expected_groups", "expected_alert_ids", "expected_alert_groups", "business_rationale")
                if key in fields}
            if draft.workbook_confirmed:
                _verify_workbook_mapping(draft, fields)
        if draft.feedback_run_id is not None:
            run, parent = get_run(session, scope, draft.feedback_run_id)
            if parent.source_id != source_id or parent.rule_key != draft.rule_key or not run.review:
                raise AppError(ErrorCode.INVALID_ARGS, "review feedback does not belong to this rule")
        if draft.discovery_id is not None:
            approved_discovery = session.scalar(select(SemanticEntry.id).where(SemanticEntry.id == draft.discovery_id,
                SemanticEntry.workspace_id == scope.workspace_id, SemanticEntry.source_id == source_id,
                SemanticEntry.grant_epoch == source.grant_epoch, SemanticEntry.status == "published",
                SemanticEntry.kind.in_(("exploratory_pattern", "verified_discovery"))))
            if approved_discovery is None:
                raise AppError(ErrorCode.NOT_FOUND, "published discovery is unavailable for this datasource")
        if draft.validation_artifact_id is not None:
            holdout = require_pattern_evidence(session, scope, source_id, draft.validation_artifact_id, result_ttl_seconds)
            evidence["holdout"] = {key: holdout.get(key) for key in ("operation", "parameters", "scope", "result")}
        version = session.scalar(select(func.max(RuleContract.version)).where(
            RuleContract.source_id == source_id, RuleContract.rule_key == draft.rule_key)) or 0
        contract = RuleContract(source_id=source_id, workspace_id=scope.workspace_id, grant_epoch=source.grant_epoch,
            rule_key=draft.rule_key, version=version + 1, status="draft", specification=draft.model_dump(mode="json"),
            created_by=scope.user_id, evidence=evidence)
        session.add(contract)
        session.flush()
        return rule_view(contract)


def _quote(name):
    return '"' + name.replace('"', '""') + '"'


def _qualified_table(obj):
    return ".".join(_quote(name) for name in (obj.schema, obj.name) if name)


def _lookup_join(session, contract, rule, catalog, base):
    entry = session.scalar(select(SemanticEntry).where(
        SemanticEntry.id == rule.lookup.relationship_id, SemanticEntry.workspace_id == contract.workspace_id,
        SemanticEntry.source_id == contract.source_id, SemanticEntry.grant_epoch == contract.grant_epoch,
        SemanticEntry.kind == "verified_relationship", SemanticEntry.status == "published",
    ))
    if entry is None or (entry.target["schema"], entry.target["table"]) != (base.schema, base.name):
        raise AppError(ErrorCode.INVALID_ARGS, "lookup requires a published relationship from the grouping table")
    edge = entry.target["relationship"]
    if not edge["observed_cardinality"].endswith("_to_one"):
        raise AppError(ErrorCode.INVALID_ARGS, "grouping lookup requires a verified single-match relationship")
    lookup = next((obj for obj in catalog if (obj.schema, obj.name) == (edge["target_schema"], edge["target_table"])
                   and obj.kind == "table"), None)
    if lookup is None:
        raise AppError(ErrorCode.STALE_CATALOG, "lookup target is unavailable")
    base_columns = {column.name: column for column in base.columns}
    lookup_columns = {column.name: column for column in lookup.columns}
    names = {sqlite_identifier(column): column for column in lookup_columns}
    try:
        left = [base_columns[name] for name in edge["left_columns"]]
        right = [lookup_columns[name] for name in edge["right_columns"]]
        fields = [lookup_columns[names[sqlite_identifier(name)]] for name in rule.lookup.keys]
    except KeyError as exc:
        raise AppError(ErrorCode.STALE_CATALOG, "lookup column is unavailable") from exc
    predicates = " AND ".join(f"b.{_quote(origin.name)} = d.{_quote(target.name)}"
                              for origin, target in zip(left, right, strict=True))
    lineage = [str(entry.id), lookup.schema, lookup.name, [(col.name, col.native_type) for col in [*left, *right, *fields]]]
    return f" LEFT JOIN {_qualified_table(lookup)} d ON {predicates}", [(f"d.{_quote(field.name)}", field) for field in fields], lineage


def _select_records(session, registry, scope, contract, rule, parameters, deadline, period=None):
    resolved = registry.resolve(scope, contract.source_id, session, expected_grant_epoch=contract.grant_epoch)
    try:
        dialect = grouping_dialect(resolved.connector)
        catalog = restrict_catalog(resolved.connector.discover(deadline), resolved.source.column_policy)
    finally:
        resolved.connector.close()
    matches = [obj for obj in catalog if obj.kind == "table"
               and sqlite_identifier(obj.name) == sqlite_identifier(rule.table)
               and (rule.schema_name is None or obj.schema == rule.schema_name)]
    if len(matches) != 1:
        raise AppError(ErrorCode.INVALID_ARGS, "grouping table is unavailable or ambiguous")
    table = matches[0]
    columns = {sqlite_identifier(column.name): column for column in table.columns}
    if len(columns) != len(table.columns):
        raise AppError(ErrorCode.INVALID_ARGS, "ambiguous case-sensitive column names")
    requested = [rule.record_id, *rule.keys, *(condition.column for condition in rule.eligibility)]
    if rule.membership:
        requested.append(rule.membership.column)
    timestamp = rule.timestamp_column
    if period and period.start:
        if timestamp and period.timestamp_column and sqlite_identifier(timestamp) != sqlite_identifier(period.timestamp_column):
            raise AppError(ErrorCode.INVALID_ARGS, "timestamp column differs from the approved mapping")
        timestamp = timestamp or period.timestamp_column
        if not timestamp:
            raise AppError(ErrorCode.INVALID_ARGS, "select the alert timestamp column")
    if rule.window is not None:
        requested.append(rule.window.column)
    if rule.text_match is not None:
        requested.append(rule.text_match.column)
    if rule.semantic_match is not None:
        requested.append(rule.semantic_match.vector_column)
    if rule.timestamp_column:
        requested.append(rule.timestamp_column)
    try:
        chosen = {name: columns[sqlite_identifier(name)] for name in requested}
        time_field = columns[sqlite_identifier(timestamp)] if timestamp else None
    except KeyError as exc:
        raise AppError(ErrorCode.INVALID_ARGS, "grouping column is not available") from exc
    structural = [table.schema, table.name, [(col.name, col.native_type, col.nullable) for col in chosen.values()]]
    projections = [(f"b.{_quote(chosen[name].name)}", chosen[name]) for name in (rule.record_id, *rule.keys)]
    join_sql = ""
    if rule.lookup is not None:
        join_sql, lookup_projections, lineage = _lookup_join(session, contract, rule, catalog, table)
        projections.extend(lookup_projections)
        structural.append(lineage)
    fingerprint = hashlib.sha256(_canonical(structural).encode()).hexdigest()
    if rule.window is not None:
        column = chosen[rule.window.column]
        projections.append((f"b.{_quote(column.name)}", column))
    if rule.text_match is not None:
        column = chosen[rule.text_match.column]
        projections.append((f"b.{_quote(column.name)}", column))
    if rule.semantic_match is not None:
        column = chosen[rule.semantic_match.vector_column]
        projections.append((f"b.{_quote(column.name)}", column))
    if rule.membership:
        column = chosen[rule.membership.column]
        if dialect != Dialect.SQLITE and column.logical_type not in {"integer", "decimal", "float"}:
            raise AppError(ErrorCode.INVALID_ARGS, "membership requires a numeric column")
        projections.append((f"b.{_quote(column.name)}", column))
    projection = typed_projection(dialect, projections)
    predicates, binds = [], {}
    if time_field and dialect != Dialect.SQLITE and time_field.logical_type != "timestamptz":
        raise AppError(ErrorCode.INVALID_ARGS, "select a timezone-aware event timestamp column")
    if period and period.start:
        field = f"b.{_quote(time_field.name)}"
        binds.update(start=period.start, end=period.end)
        predicates.append(time_predicate(dialect, field, time_field, binds))
    comparisons = {"eq": "=", "ne": "<>", "lt": "<", "lte": "<=", "gt": ">", "gte": ">="}
    for index, condition in enumerate(rule.eligibility):
        field = f"b.{_quote(chosen[condition.column].name)}"
        value = parameters[condition.parameter] if condition.parameter else condition.equals
        if value is None:
            predicates.append(f"{field} IS {'NOT ' if condition.comparison == 'ne' else ''}NULL")
        else:
            parameter = f"eq{index}"
            if condition.comparison not in {"eq", "ne"}:
                guard = numeric_guard(dialect, field, chosen[condition.column])
                if guard:
                    predicates.append(guard)
            marker = bind_marker(dialect)
            predicates.append(f"{field} {comparisons[condition.comparison]} {marker}{parameter}")
            binds[parameter] = value
    sql = f"SELECT {', '.join(projection)}, count(1) OVER () AS eligible_rows FROM {_qualified_table(table)} b{join_sql}"
    if predicates:
        sql += " WHERE " + " AND ".join(predicates)
    result = execute_scoped_query(registry, scope, session, contract.source_id, QueryRequest(uuid4(), sql, binds,
        deadline, registry.settings.import_max_rows, registry.settings.result_max_bytes),
        expected_grant_epoch=contract.grant_epoch, grouping_population=True)
    if result.truncated:
        raise AppError(ErrorCode.QUERY_CAP, "grouping input exceeds the execution budget")
    denominator = int(result.rows[0][-1]) if result.rows else 0
    if denominator != len(result.rows):
        raise AppError(ErrorCode.INTERNAL, "grouping population differs from measured coverage denominator")
    plan = {"sql": sql, "binds": binds, "schema_fingerprint": fingerprint, "eligible_count_sql": denominator}
    if period and period.start:
        plan["range"] = {"timestamp_column": time_field.name, "start": period.start, "end": period.end}
    return tuple(row[:-1] for row in result.rows), plan


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False)


def _token_set(value):
    if not isinstance(value, str):
        return set()
    if len(value) > 2_000:
        raise AppError(ErrorCode.QUERY_CAP, "text grouping values exceed 2,000 characters")
    return set(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold()))


def _vector(value, dimensions):
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > dimensions * 32:
        raise AppError(ErrorCode.INVALID_ARGS, "embedding must be supplied as a bounded JSON array")
    try:
        parsed = json.loads(value)
        if (not isinstance(parsed, list) or len(parsed) != dimensions
                or any(type(item) not in (int, float) or not math.isfinite(item) for item in parsed)):
            raise ValueError("invalid embedding")
        norm = math.hypot(*parsed)
        if not math.isfinite(norm) or norm == 0:
            raise ValueError("invalid embedding magnitude")
        return tuple(item / norm for item in parsed)
    except (ValueError, OverflowError, RecursionError) as exc:
        raise AppError(ErrorCode.INVALID_ARGS, "embedding dimensions or numeric values do not match the contract") from exc


def _word_similarity(left, right, threshold):
    overlap = len(left & right)
    union = len(left) + len(right) - overlap
    return 100 * overlap >= threshold * union


def _vector_similarity(left, right, threshold):
    cosine = math.fsum(a * b for a, b in zip(left, right, strict=True))
    floor = threshold / 100
    return cosine >= floor or math.isclose(cosine, floor, rel_tol=0.0, abs_tol=1e-12)


def _similarity_components(items, threshold, deadline, matches):
    items.sort(key=lambda item: item[0]["id"])
    parents = list(range(len(items)))
    direct_links = []

    def root(position):
        while parents[position] != position:
            parents[position] = parents[parents[position]]
            position = parents[position]
        return position

    for left, (_, left_values) in enumerate(items):
        if time.monotonic() >= deadline:
            raise AppError(ErrorCode.SQL_TIMEOUT, "grouping computation timed out")
        for right in range(left + 1, len(items)):
            right_values = items[right][1]
            if matches(left_values, right_values, threshold):
                parents[root(right)] = root(left)
                direct_links.append((left, right))
    components = defaultdict(list)
    for index, (member, _) in enumerate(items):
        components[root(index)].append((index, member))
    links_by_root = defaultdict(list)
    for left, right in direct_links:
        links_by_root[root(left)].append((left, right))
    result = []
    for index, members in components.items():
        positions = {original: position for position, (original, _) in enumerate(members)}
        result.append(([member for _, member in members],
                       [(positions[left], positions[right]) for left, right in links_by_root[index]]))
    return result


def group_records(contract_id, rule, records, *, deadline=float("inf")):
    """Compute memberships and retain the original eligible population count."""
    by_key = defaultdict(list)
    ids = set()
    unmatched = []
    anchor = _timestamp(rule.window.anchor) if rule.window else None
    window_width = timedelta(seconds=rule.window.seconds) if rule.window else None
    similarity = rule.text_match or rule.semantic_match
    for index, row in enumerate(records):
        if index % 256 == 0 and time.monotonic() >= deadline:
            raise AppError(ErrorCode.SQL_TIMEOUT, "grouping computation timed out")
        typed_id = row[:2]
        identifier = _canonical(typed_id)
        if typed_id[1] is None or identifier in ids:
            raise AppError(ErrorCode.INVALID_ARGS, "eligible records must have unique, non-null identifiers")
        ids.add(identifier)
        keys = [row[index:index + 2] for index in range(2, len(row), 2)]
        member = {"id": identifier, "value": typed_id[1]}
        if rule.membership:
            native, value = keys.pop()
            if value is None:
                unmatched.append({**member, "reason": "missing_membership_value"})
                continue
            if native.lower() in {"text", "varchar", "boolean", "blob"}:
                raise AppError(ErrorCode.INVALID_ARGS, "membership requires numeric values")
            try:
                number = float(value)
                if not math.isfinite(number):
                    raise ValueError
            except (ValueError, TypeError, OverflowError) as exc:
                raise AppError(ErrorCode.INVALID_ARGS, "invalid numeric membership value") from exc
            degree = rule.membership.degree(number)
            member.update(membership=degree, membership_value=value)
            if degree < rule.membership.threshold:
                unmatched.append({**member, "reason": "below_membership_threshold"})
                continue
        features = None
        if rule.text_match is not None:
            native, value = keys.pop()
            features = _token_set(value) if native.lower() in {"text", "varchar"} else set()
        elif rule.semantic_match is not None:
            _, value = keys.pop()
            features = _vector(value, rule.semantic_match.dimensions)
        if rule.window is not None and keys[-1][1] is not None:
            try:
                position = (_timestamp(keys[-1][1]) - anchor) // window_width
                start = anchor + position * window_width
            except (ValueError, OverflowError) as exc:
                raise AppError(ErrorCode.INVALID_ARGS, "eligible time values must include a valid timezone") from exc
            keys[-1] = ("window_utc", start.isoformat())
        if rule.null_keys == "exclude" and any(value is None for _, value in keys):
            unmatched.append({**member, "reason": "missing_key"})
            continue
        if similarity is not None and not features:
            unmatched.append({**member, "reason": "missing_text" if rule.text_match else "missing_embedding"})
            continue
        by_key[_canonical(keys)].append((member, features))
    if similarity is not None:
        pairs = sum(len(items) * (len(items) - 1) // 2 for items in by_key.values())
        if pairs > 100_000 or (rule.semantic_match and pairs * rule.semantic_match.dimensions > 5_000_000):
            raise AppError(ErrorCode.QUERY_CAP, "grouping exceeds the similarity candidate budget")
    groups = []
    grouped = 0
    for key, items in sorted(by_key.items()):
        if similarity is None:
            components = [([member for member, _ in items], None)]
        else:
            components = _similarity_components(items, similarity.threshold_percent, deadline,
                                                _word_similarity if rule.text_match else _vector_similarity)
        for members, links in components:
            if len(members) < rule.minimum_size:
                unmatched.extend({**member, "reason": "below_minimum"} for member in members)
                continue
            members.sort(key=lambda member: member["id"])
            identity = key if similarity is None else _canonical([key, [member["id"] for member in members]])
            group = {"id": str(uuid5(contract_id, identity)), "key": json.loads(key), "members": members}
            if links is not None:
                group["similarity_links"] = links
            groups.append(group)
            grouped += len(members)
    if similarity is not None:
        groups.sort(key=lambda group: group["id"])
    unmatched.sort(key=lambda member: member["id"])
    return {"eligible": len(ids), "grouped": grouped, "unmatched": len(ids) - grouped, "groups": groups,
            "unmatched_records": unmatched,
            "coverage": grouped / len(ids) if ids else None}


def _evidence(session, registry, scope, contract, rule, parameters, deadline, period=None):
    rows, plan = _select_records(session, registry, scope, contract, rule, parameters, deadline, period)
    outcome = group_records(contract.id, rule, rows, deadline=deadline)
    digest = hashlib.sha256(_canonical(sorted(_canonical(row) for row in rows)).encode()).hexdigest()
    return outcome, {**plan, "input_sha256": digest, "parameters": parameters}


def _validation_summary(outcome, plan):
    sizes = Counter(len(group["members"]) for group in outcome["groups"])
    memberships = sorted(sorted(member["id"] for member in group["members"]) for group in outcome["groups"])
    samples = [{"alert": member["value"], "keys": group["key"],
                **{key: member[key] for key in ("membership", "membership_value") if key in member}}
               for group in outcome["groups"][:5]
               for member in group["members"][:2]][:5]
    return {**plan, **{key: value for key, value in outcome.items() if key not in {"groups", "unmatched_records"}},
            "samples": samples, "unmatched_samples": outcome["unmatched_records"][:5],
            "limitations": "Coverage measures eligible records grouped. Membership accuracy requires independent labels.",
            "group_count": len(memberships), "group_size_distribution": dict(sorted(sizes.items())),
            "unmatched_reasons": dict(Counter(member["reason"] for member in outcome["unmatched_records"])),
            "membership_sha256": hashlib.sha256(_canonical(memberships).encode()).hexdigest(),
            "overlapping_memberships": 0}


def preview_draft(session, registry, scope, source_id, draft, deadline):
    """Execute an exact candidate without creating or approving a governed version."""
    require_data_owner(scope)
    source = SourceRepository.get_authorized(session, workspace_id=scope.workspace_id,
        user_id=scope.user_id, source_id=source_id)
    if source is None:
        raise AppError(ErrorCode.NOT_FOUND, "source not found")
    fields = _workbook_fields(session, scope, draft) if draft.import_id is not None else None
    if fields is not None:
        _verify_workbook_mapping(draft, fields)
    specification = draft.model_dump(mode="json")
    contract = RuleContract(id=uuid5(source_id, _canonical(specification)), source_id=source_id,
        workspace_id=scope.workspace_id, grant_epoch=source.grant_epoch, rule_key=draft.rule_key,
        version=0, status="draft", specification=specification)
    variants = [{draft.parameter.name: value} for value in draft.parameter.choices] if draft.parameter else [{}]
    results = []
    for parameters in variants:
        outcome, plan = _evidence(session, registry, scope, contract, draft, parameters, deadline)
        summary = {**_validation_summary(outcome, plan), "example_groups": [
            {"key": group["key"], "member_count": len(group["members"])} for group in outcome["groups"][:5]]}
        if fields is not None:
            summary["expected_outcome"] = _compare_outcome(fields, outcome)
        results.append(summary)
    # A concurrent policy update must finish within the preview budget.
    remaining = int((deadline - time.monotonic()) * 1000)
    if remaining <= 0:
        raise AppError(ErrorCode.SQL_TIMEOUT, "grouping preview timed out")
    session.execute(select(func.set_config("lock_timeout", f"{remaining}ms", True)))
    try:
        _verify_source(session, scope, contract)
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) != "55P03":
            raise
        raise AppError(ErrorCode.SQL_TIMEOUT, "source is busy during grouping preview") from exc
    return {"candidate_sha256": hashlib.sha256(_canonical(specification).encode()).hexdigest(),
            "variants": results, "grant_epoch": source.grant_epoch,
            "status": "previewed", "limitation": "Review and version-specific validation are required; reference membership accuracy is unknown."}


def _check_coverage(outcome, minimum):
    if minimum is not None and (not outcome["eligible"] or 100 * outcome["grouped"] < minimum * outcome["eligible"]):
        raise AppError(ErrorCode.CONFLICT, "group membership falls below the contract's minimum coverage")


def validate_rule(session, registry, scope, contract_id, deadline):
    require_data_owner(scope)
    with transaction(session):
        contract = get_rule(session, scope, contract_id, lock=True)
        if contract.status not in {"draft", "validated"}:
            raise AppError(ErrorCode.CONFLICT, "only drafts can be validated")
        if contract.submission is not None:
            raise AppError(ErrorCode.CONFLICT, "submitted evidence is immutable")
        rule = DraftRule.model_validate_json(json.dumps(contract.specification))
        variants = [{rule.parameter.name: choice} for choice in rule.parameter.choices] if rule.parameter else [{}]
        checks = []
        for parameters in variants:
            outcome, plan = _evidence(session, registry, scope, contract, rule, parameters, deadline)
            summary = _validation_summary(outcome, plan)
            workbook = (contract.evidence or {}).get("workbook")
            if workbook:
                summary["expected_outcome"] = _compare_outcome(workbook, outcome)
            checks.append(summary)
        if len({check["schema_fingerprint"] for check in checks}) > 1:
            raise AppError(ErrorCode.STALE_CATALOG, "grouping schema changed during parameter validation")
        _verify_source(session, scope, contract)
        contract.validation = {**checks[0], "variants": checks if rule.parameter else [], "validated_at": utcnow().isoformat()}
        contract.status = "validated"
        return rule_view(contract)


def _review_digest(contract):
    return hashlib.sha256(_canonical([str(contract.id), contract.version, contract.specification,
                                      contract.evidence, contract.validation]).encode()).hexdigest()


def decide_rule(session, scope, contract_id, approved, reason, *, revise=False):
    with transaction(session):
        contract = get_rule(session, scope, contract_id, lock=True)
        source = _verify_source(session, scope, contract)
        policy = source.group_review_policy
        if not _review_rights(scope, policy)["approve"]:
            raise AppError(ErrorCode.FORBIDDEN, "rule approval permission required")
        if contract.status != "validated":
            raise AppError(ErrorCode.CONFLICT, "rule version must be validated first")
        if contract.submission is None:
            raise AppError(ErrorCode.CONFLICT, "submit the validated rule for approval first")
        if contract.created_by == scope.user_id or contract.submission["actor"] == str(scope.user_id):
            raise AppError(ErrorCode.FORBIDDEN, "rule approval requires a separate actor")
        if contract.submission.get("digest") != _review_digest(contract):
            raise AppError(ErrorCode.CONFLICT, "submitted evidence changed")
        if approved:
            minimum = contract.specification.get("minimum_coverage_percent")
            for outcome in contract.validation.get("variants") or [contract.validation]:
                _check_coverage(outcome, minimum)
        contract.status = "revision_requested" if revise else "approved" if approved else "rejected"
        contract.approval = {"actor": str(scope.user_id), "reason": reason, "time": utcnow().isoformat(),
                             "action": contract.status, "digest": _review_digest(contract),
                             "policy_version": policy["version"] if policy else None}
        return rule_view(contract)


def comment_rule(session, scope, contract_id, reason):
    with transaction(session):
        contract = get_rule(session, scope, contract_id, lock=True)
        rights = _review_rights(scope, _verify_source(session, scope, contract).group_review_policy)
        if not (rights["review"] or rights["approve"]):
            raise AppError(ErrorCode.FORBIDDEN, "review permission required")
        if contract.status != "validated" or not contract.submission:
            raise AppError(ErrorCode.CONFLICT, "comments require a pending submission")
        comments = contract.submission.get("comments", [])
        if len(comments) >= 100:
            raise AppError(ErrorCode.QUERY_CAP, "review comment limit reached")
        contract.submission = {**contract.submission, "comments": [*comments, {
            "actor": str(scope.user_id), "reason": reason, "time": utcnow().isoformat()}]}
        return rule_view(contract)


def submit_rule(session, scope, contract_id, reason):
    with transaction(session):
        contract = get_rule(session, scope, contract_id, lock=True)
        source = _verify_source(session, scope, contract)
        if not _review_rights(scope, source.group_review_policy)["submit"]:
            raise AppError(ErrorCode.FORBIDDEN, "rule submission permission required")
        if contract.status != "validated" or contract.submission is not None:
            raise AppError(ErrorCode.CONFLICT, "only a validated unsubmitted rule can be submitted")
        if (contract.specification.get("investigation_id") and not contract.specification.get("import_id")
                and not (contract.evidence or {}).get("queries")):
            raise AppError(ErrorCode.INVALID_ARGS, "attach the supporting SQL evidence before submission")
        if contract.specification.get("investigation_id") and not (contract.evidence or {}).get("rationale"):
            raise AppError(ErrorCode.INVALID_ARGS, "provide a business rationale before submission")
        if contract.specification.get("import_id"):
            if not contract.specification.get("workbook_confirmed") or not (contract.evidence or {}).get("rationale"):
                raise AppError(ErrorCode.INVALID_ARGS, "confirm the workbook mapping and explain the rule before submission")
            checks = contract.validation.get("variants") or [contract.validation]
            if any(check.get("expected_outcome", {}).get("status") in {"mismatch", "manual_review"}
                   for check in checks) and not contract.specification.get("outcome_explanation"):
                raise AppError(ErrorCode.INVALID_ARGS, "explain the expected outcome comparison before submission")
        policy = source.group_review_policy
        contract.submission = {"actor": str(scope.user_id), "reason": reason, "time": utcnow().isoformat(),
                               "digest": _review_digest(contract), "comments": [],
                               "policy_version": policy["version"] if policy else None}
        return rule_view(contract)


def run_rule(session, registry, scope, contract_id, deadline, parameters=None, *, batch_id=None, period=None):
    require_data_owner(scope)
    with transaction(session):
        contract = get_rule(session, scope, contract_id, lock=True)
        if contract.status != "approved":
            raise AppError(ErrorCode.CONFLICT, "rule version must be approved first")
        if contract.approval and contract.approval.get("digest") and contract.approval["digest"] != _review_digest(contract):
            raise AppError(ErrorCode.CONFLICT, "approved evidence changed")
        rule = DraftRule.model_validate_json(json.dumps(contract.specification))
        parameters = parameters or {}
        variants = contract.validation.get("variants") or [{"parameters": {}}]
        selected = next((variant["parameters"] for variant in variants if set(variant["parameters"]) == set(parameters)
                         and all(_scalar_kind(value) == _scalar_kind(parameters[key]) and value == parameters[key]
                                 for key, value in variant["parameters"].items())), None)
        if selected is None:
            raise AppError(ErrorCode.INVALID_ARGS, "execution parameters must match a validated choice")
        if batch_id is not None:
            # An explicit reviewed parameter selects the population; the batch
            # identifier alone must never imply a source-side date filter.
            if rule.parameter is None and not (period and period.start):
                raise AppError(ErrorCode.INVALID_ARGS, "batch execution requires a validated population parameter")
            _verify_source(session, scope, contract)
            existing = session.scalar(select(GroupingRun).where(GroupingRun.contract_id == contract.id,
                                                                 GroupingRun.batch_id == batch_id))
            if existing is not None:
                if existing.original["parameters"] != selected:
                    raise AppError(ErrorCode.CONFLICT, "batch identifier already used with other parameters")
                previous = existing.original.get("range")
                if bool(previous) != bool(period and period.start) or (previous and (
                        previous["start"] != period.start or previous["end"] != period.end or
                        (period.timestamp_column and sqlite_identifier(previous["timestamp_column"]) !=
                         sqlite_identifier(period.timestamp_column)))):
                    raise AppError(ErrorCode.CONFLICT, "batch identifier already used with a different time range")
                return grouping_view(existing, contract)
        outcome, plan = _evidence(session, registry, scope, contract, rule, selected, deadline, period)
        if plan["schema_fingerprint"] != contract.validation["schema_fingerprint"]:
            raise AppError(ErrorCode.STALE_CATALOG, "grouping schema changed since validation")
        _check_coverage(outcome, rule.minimum_coverage_percent)
        _verify_source(session, scope, contract)
        run = GroupingRun(contract_id=contract.id, batch_id=batch_id, status="review",
                          original={**outcome, **plan, "rule_version": contract.version},
                          review=[], created_by=scope.user_id)
        session.add(run)
        session.flush()
        return grouping_view(run, contract)


def get_run(session, scope, run_id, *, lock=False):
    allowed = _statement(scope).where(RuleContract.id == GroupingRun.contract_id).correlate(GroupingRun).exists()
    statement = select(GroupingRun).where(GroupingRun.id == run_id, allowed)
    if lock:
        statement = statement.with_for_update(of=GroupingRun).execution_options(populate_existing=True)
    run = session.scalar(statement)
    if run is None:
        raise AppError(ErrorCode.NOT_FOUND, "grouping run not found")
    return run, get_rule(session, scope, run.contract_id)


def run_batch(session, registry, scope, source_id, batch_id, selections, deadline, period=None):
    """Execute explicitly selected approved versions atomically, reporting overlaps for review."""
    require_data_owner(scope)
    with transaction(session):
        contracts = [get_rule(session, scope, contract_id, lock=True) for contract_id in sorted(selections)]
        if any(contract.source_id != source_id or contract.status != "approved" for contract in contracts):
            raise AppError(ErrorCode.INVALID_ARGS, "batch requires approved rules for the selected source")
        identities = {(contract.specification.get("schema_name"), contract.specification["table"],
                       contract.specification["record_id"]) for contract in contracts}
        if len(identities) != 1 or len({contract.rule_key for contract in contracts}) != len(contracts):
            raise AppError(ErrorCode.INVALID_ARGS, "batch rules require one shared record identity and distinct rule keys")
        _verify_source(session, scope, contracts[0])
        prior = set(session.scalars(select(GroupingRun.contract_id).join(RuleContract).where(
            RuleContract.source_id == source_id, RuleContract.grant_epoch == contracts[0].grant_epoch,
            GroupingRun.batch_id == batch_id)))
        if prior and prior != set(selections):
            raise AppError(ErrorCode.CONFLICT, "batch identifier already used with a different rule selection")
        if not prior:
            for contract in contracts:
                latest = session.scalar(_statement(scope).where(RuleContract.source_id == source_id,
                    RuleContract.rule_key == contract.rule_key, RuleContract.status == "approved")
                    .order_by(RuleContract.version.desc()).limit(1))
                if latest is None or latest.id != contract.id:
                    raise AppError(ErrorCode.CONFLICT, "batch must use the latest approved version of each rule")
        views = [run_rule(session, registry, scope, contract.id, deadline, selections[contract.id],
                          batch_id=batch_id, period=period)
                 for contract in contracts]
        if len({view["original"].get("range", {}).get("timestamp_column") for view in views}) > 1:
            raise AppError(ErrorCode.INVALID_ARGS, "batch rules must use a shared timestamp column")
        memberships = defaultdict(list)
        eligible = set()
        for view in views:
            for member in view["original"]["unmatched_records"]:
                eligible.add(member["id"])
            for group in view["original"]["groups"]:
                for member in group["members"]:
                    eligible.add(member["id"])
                    memberships[member["id"]].append({"rule_id": view["rule"]["id"], "group_id": group["id"]})
        overlaps = [(member, candidates) for member, candidates in sorted(memberships.items()) if len(candidates) > 1]
        return {"batch_id": batch_id, "range": views[0]["original"].get("range"),
                "status": "requires_overlap_review" if overlaps else "review",
                "runs": [{"run_id": view["id"], "rule_id": view["rule"]["id"], "rule_version": view["rule"]["version"]}
                         for view in views], "eligible_in_any_rule": len(eligible),
                "unmatched_in_all_rules": len(eligible - memberships.keys()), "overlapping_memberships": len(overlaps),
                "overlap_preview": [{"member_id": member, "candidates": candidates} for member, candidates in overlaps[:100]],
                "overlap_preview_truncated": len(overlaps) > 100}


def grouping_view(run, contract):
    removals = {(event["group_id"], event["member_id"]) for event in run.review if event["action"] == "remove"}
    original_groups = [{key: value for key, value in group.items() if key != "similarity_links"}
                       for group in run.original["groups"]]
    groups = [{**group, "members": [member for member in group["members"]
                                   if (group["id"], member["id"]) not in removals]} for group in original_groups]
    grouped = sum(len(group["members"]) for group in groups)
    eligible = run.original["eligible"]
    unmatched = [*run.original.get("unmatched_records", []),
                 *({**member, "reason": "removed_in_review"}
                 for group in original_groups for member in group["members"]
                   if (group["id"], member["id"]) in removals)]
    unmatched.sort(key=lambda member: member["id"])
    return {"id": str(run.id), "batch_id": run.batch_id, "rule": rule_view(contract), "status": run.status, "audit": run.review,
            "original": {**run.original, "groups": original_groups}, "groups": groups, "eligible": eligible, "grouped": grouped,
            "unmatched": eligible - grouped, "unmatched_records": unmatched,
            "submitted": any(event["action"] == "submit" for event in run.review),
            "coverage": grouped / eligible if eligible else None}


def grouping_page(view, *, group_offset=0, group_limit=25, unmatched_offset=0, member_limit=100):
    groups = view["groups"][group_offset:group_offset + group_limit]
    group_ids = {group["id"] for group in groups}

    def sample(group):
        count = len(group["members"])
        return {**group, "members": group["members"][:member_limit], "member_count": count,
                "next_member_offset": member_limit if count > member_limit else None}

    next_group = group_offset + group_limit
    next_unmatched = unmatched_offset + member_limit
    original = view["original"]
    original_groups = [sample(group) for group in original["groups"] if group["id"] in group_ids]
    return {**view, "groups": [sample(group) for group in groups],
            "original": {**original, "groups": original_groups,
                         "unmatched_records": original.get("unmatched_records", [])[:member_limit]},
            "unmatched_records": view["unmatched_records"][unmatched_offset:next_unmatched],
            "next_group_offset": next_group if next_group < len(view["groups"]) else None,
            "next_unmatched_offset": next_unmatched if next_unmatched < len(view["unmatched_records"]) else None}


def output_records(run, contract):
    """Project the authoritative reviewed membership through the approved output mapping."""
    mapping = contract.specification.get("output_fields") or {
        key: key for key in ("alert_id", "group_id", "rule_key", "rule_version", "status", "reason", "membership")}
    view = grouping_view(run, contract)
    def project(member, group):
        values = {"alert_id": member["value"], "group_id": group, "rule_key": contract.rule_key,
                  "rule_version": contract.version, "status": "grouped" if group else "unmatched",
                  "reason": member.get("reason"), "membership": member.get("membership")}
        return {target: values[key] for key, target in mapping.items()}
    rows = [project(member, group["id"]) for group in view["groups"] for member in group["members"]]
    rows.extend(project(member, None) for member in view["unmatched_records"])
    return {"run_id": str(run.id), "rule_version": contract.version, "range": run.original.get("range"),
            "status": run.status, "fields": mapping, "rows": rows}


def group_members(run, contract, group_id, *, original, offset, limit):
    view = grouping_view(run, contract)
    groups = view["original"]["groups"] if original else view["groups"]
    group = next((item for item in groups if item["id"] == str(group_id)), None)
    if group is None:
        raise AppError(ErrorCode.NOT_FOUND, "group not found")
    stop = offset + limit
    return {"members": group["members"][offset:stop],
            "next_offset": stop if stop < len(group["members"]) else None}


def list_runs(session, scope, source_id):
    allowed = _statement(scope).where(RuleContract.id == GroupingRun.contract_id,
                                     RuleContract.source_id == source_id).correlate(GroupingRun).exists()
    return [{"id": str(run.id), "status": run.status, "created_at": run.created_at}
            for run in session.scalars(select(GroupingRun).where(allowed)
                                      .order_by(GroupingRun.created_at.desc()).limit(25))]


def _remains_connected(original, reviewed):
    if len(reviewed["members"]) < 2 or "similarity_links" not in original:
        return True
    visible = {member["id"] for member in reviewed["members"]}
    remaining = {index for index, member in enumerate(original["members"]) if member["id"] in visible}
    graph = defaultdict(list)
    for left, right in original["similarity_links"]:
        if left in remaining and right in remaining:
            graph[left].append(right)
            graph[right].append(left)
    pending = [remaining.pop()]
    while pending:
        for neighbor in graph[pending.pop()]:
            if neighbor in remaining:
                remaining.remove(neighbor)
                pending.append(neighbor)
    return not remaining


def review_run(session, scope, run_id, action, reason, group_id=None, member_id=None, expected_review_events=None):
    with transaction(session):
        run, contract = get_run(session, scope, run_id, lock=True)
        source = _verify_source(session, scope, contract)
        policy = source.group_review_policy
        capability = {"remove": "review", "submit": "submit", "approve": "approve", "reject": "approve"}[action]
        if not _review_rights(scope, policy)[capability]:
            raise AppError(ErrorCode.FORBIDDEN, "group review permission required")
        if run.status != "review":
            raise AppError(ErrorCode.CONFLICT, "grouping run already reviewed")
        if expected_review_events is not None and len(run.review) != expected_review_events:
            raise AppError(ErrorCode.CONFLICT, "group review changed; reload the current membership")
        view = grouping_view(run, contract)
        event = {"action": action, "reason": reason, "actor": str(scope.user_id), "time": utcnow().isoformat(),
                 "policy_version": policy["version"] if policy else None}
        if action == "remove":
            if view["submitted"]:
                raise AppError(ErrorCode.CONFLICT, "submitted membership is immutable")
            if not any(group["id"] == str(group_id) and any(member["id"] == member_id for member in group["members"])
                       for group in view["groups"]):
                raise AppError(ErrorCode.NOT_FOUND, "group member not found")
            event.update({"group_id": str(group_id), "member_id": member_id})
        elif action == "submit":
            if view["submitted"]:
                raise AppError(ErrorCode.CONFLICT, "grouping run already submitted")
            _verify_review_members(run, contract, view)
        else:
            if policy and not view["submitted"]:
                raise AppError(ErrorCode.CONFLICT, "submit revised groups for approval first")
            if policy and policy["separate_approval"] and (
                run.created_by == scope.user_id or any(item["actor"] == str(scope.user_id) for item in run.review)):
                raise AppError(ErrorCode.FORBIDDEN, "group approval requires a separate actor")
            if action == "approve":
                _verify_review_members(run, contract, view)
            run.status = "approved" if action == "approve" else "rejected"
        run.review = [*run.review, event]
        return grouping_view(run, contract)


def _verify_review_members(run, contract, view):
    if any(0 < len(group["members"]) < contract.specification["minimum_size"] for group in view["groups"]):
        raise AppError(ErrorCode.CONFLICT, "remaining membership does not meet the approved minimum group size")
    if any(not _remains_connected(original, reviewed)
           for original, reviewed in zip(run.original["groups"], view["groups"], strict=True)):
        raise AppError(ErrorCode.CONFLICT, "removal breaks a group's approved similarity linkage")
    _check_coverage(view, contract.specification.get("minimum_coverage_percent"))
