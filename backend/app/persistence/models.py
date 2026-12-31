"""SQLAlchemy models for migration M1 (identity and sources).

Layout decision: ORM models live in ``app/persistence`` (ADR-0002). ``app/models`` is reserved
for the model gateway.

Rules reflected in this schema:
* A source belongs to exactly one workspace.
* A grant can only reference a source in the *same* workspace — enforced with a composite
  foreign key, not application code.
* ``connection_ref`` is a server-side alias key, never a DSN or password.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger, Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.dialects.postgresql import ARRAY

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

ROLE_VALUES = ("owner", "member", "viewer", "data_owner")
SOURCE_KIND_VALUES = ("oracle", "duckdb", "sqlite")
GRANT_SUBJECT_KINDS = ("user", "workspace")


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, primary_key=True, default=uuid.uuid4)


class Workspace(Base):
    __tablename__ = "workspaces"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class User(Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("issuer", "subject"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    issuer: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[str | None] = mapped_column(Text, nullable=True)
    display_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Membership(Base):
    __tablename__ = "memberships"
    memory_settings: Mapped[dict] = mapped_column(JSON, nullable=False, server_default="{}")
    memory_revision: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id"),
        CheckConstraint("role IN ('owner', 'member', 'viewer', 'data_owner')", name="role"),
        Index("ix_memberships_user_id", "user_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Source(Base):
    __tablename__ = "sources"
    __table_args__ = (
        UniqueConstraint("workspace_id", "alias"),
        # Referenced by the composite grant FK below: makes cross-workspace grants impossible.
        UniqueConstraint("id", "workspace_id"),
        CheckConstraint("kind IN ('oracle', 'duckdb', 'sqlite')", name="kind"),
        CheckConstraint("grant_epoch >= 1", name="grant_epoch"),
        Index("ix_sources_workspace_id", "workspace_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    alias: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    grant_epoch: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    # Server-side alias key only. A DSN or password here is a defect.
    connection_ref: Mapped[str] = mapped_column(Text, nullable=False)
    # NULL preserves full-catalog access for existing trusted fixtures.
    # An empty object explicitly denies all tables and columns.
    column_policy: Mapped[dict[str, list[str]] | None] = mapped_column(JSON(none_as_null=True))
    group_review_policy: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class SourceGrant(Base):
    __tablename__ = "source_grants"
    __table_args__ = (
        ForeignKeyConstraint(
            ["source_id", "workspace_id"],
            ["sources.id", "sources.workspace_id"],
            ondelete="CASCADE",
            name="fk_source_grants_source_workspace",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "subject_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            ondelete="CASCADE",
            name="fk_source_grants_membership",
        ),
        ForeignKeyConstraint(["subject_id"], ["users.id"], ondelete="CASCADE",
                             name="fk_source_grants_subject_id_users"),
        UniqueConstraint("source_id", "subject_kind", "subject_id", "grant_epoch"),
        CheckConstraint("subject_kind IN ('user', 'workspace')", name="subject_kind"),
        CheckConstraint("(subject_kind = 'workspace' AND subject_id IS NULL) OR "
                        "(subject_kind = 'user' AND subject_id IS NOT NULL)", name="subject_pair"),
        CheckConstraint("grant_epoch >= 1", name="grant_epoch"),
        Index("uq_source_grants_workspace_epoch", "source_id", "grant_epoch", unique=True,
              postgresql_where=text("subject_kind = 'workspace'")),
        Index("ix_source_grants_workspace_id", "workspace_id"),
        Index("ix_source_grants_source_id", "source_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    subject_kind: Mapped[str] = mapped_column(Text, nullable=False)
    subject_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    grant_epoch: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Conversation(Base):
    __tablename__ = "conversations"
    memory_settings: Mapped[dict] = mapped_column(JSON, nullable=False, server_default="{}")
    __table_args__ = (
        ForeignKeyConstraint(["workspace_id", "user_id"], ["memberships.workspace_id", "memberships.user_id"],
                             name="fk_conversations_membership", ondelete="CASCADE"),
        UniqueConstraint("id", "workspace_id", "user_id"),
        Index("ix_conversations_workspace_user", "workspace_id", "user_id"),
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ManagedDataset(Base):
    __tablename__ = "managed_datasets"
    __table_args__ = (
        CheckConstraint("input_format IN ('csv', 'xlsx')", name="input_format"),
        CheckConstraint("row_count >= 1", name="row_count"),
    )
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True)
    input_format: Mapped[str] = mapped_column(Text, nullable=False)
    sheet: Mapped[str | None] = mapped_column(Text, nullable=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ConversationMessage(Base):
    __tablename__ = "conversation_messages"
    __table_args__ = (
        UniqueConstraint("conversation_id", "sequence"),
        CheckConstraint("sequence >= 0", name="sequence"),
        CheckConstraint("role IN ('user', 'assistant', 'tool')", name="role"),
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    memory_command: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    content: Mapped[str] = mapped_column(Text, nullable=False)
    source_access: Mapped[list[dict] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    historical_citations: Mapped[list[dict] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class MemoryFact(Base):
    __tablename__ = "memory_facts"

    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    bucket: Mapped[str] = mapped_column(Text, nullable=False)
    key: Mapped[str] = mapped_column(Text, nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False)
    source_message_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("conversation_messages.id", ondelete="CASCADE"))
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("memory_facts.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class QueryArtifact(Base):
    __tablename__ = "query_artifacts"
    __table_args__ = (
        ForeignKeyConstraint(["workspace_id", "user_id"], ["memberships.workspace_id", "memberships.user_id"],
                             name="fk_query_artifacts_membership", ondelete="CASCADE"),
        ForeignKeyConstraint(["source_id", "workspace_id"], ["sources.id", "sources.workspace_id"],
                             name="fk_query_artifacts_source_workspace", ondelete="CASCADE"),
        ForeignKeyConstraint(["conversation_id", "workspace_id", "user_id"],
                             ["conversations.id", "conversations.workspace_id", "conversations.user_id"],
                             name="fk_query_artifacts_conversation_owner", ondelete="CASCADE"),
        Index("ix_query_artifacts_owner", "workspace_id", "user_id"),
        Index("ix_query_artifacts_created_at", "created_at"),
        Index("ix_query_artifacts_discovery", "workspace_id", "user_id", "source_id", "created_at",
              postgresql_where=text("discovery IS NOT NULL")),
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    grant_epoch: Mapped[int] = mapped_column(Integer, nullable=False)
    sql: Mapped[str] = mapped_column(Text, nullable=False)
    result_json: Mapped[str] = mapped_column(Text, nullable=False)
    discovery: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AnalysisArtifact(Base):
    __tablename__ = "analysis_artifacts"
    __table_args__ = (Index("ix_analysis_artifacts_input", "input_artifact_id"),)
    id: Mapped[uuid.UUID] = _uuid_pk()
    input_artifact_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("query_artifacts.id", ondelete="CASCADE"), nullable=False)
    runtime_image: Mapped[str] = mapped_column(Text, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    output_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AnalysisArtifactInput(Base):
    __tablename__ = "analysis_artifact_inputs"
    __table_args__ = (Index("ix_analysis_artifact_inputs_evidence", "artifact_id"),)
    analysis_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("analysis_artifacts.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    artifact_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("query_artifacts.id", ondelete="SET NULL"))


class SavedReport(Base):
    __tablename__ = "saved_reports"
    __table_args__ = (
        ForeignKeyConstraint(["workspace_id", "user_id"], ["memberships.workspace_id", "memberships.user_id"],
                             ondelete="CASCADE", name="fk_saved_reports_membership"),
        ForeignKeyConstraint(["source_id", "workspace_id"], ["sources.id", "sources.workspace_id"],
                             ondelete="CASCADE", name="fk_saved_reports_source_workspace"),
        Index("ix_saved_reports_owner", "workspace_id", "user_id", "created_at"),
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    grant_epoch: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    sql: Mapped[str] = mapped_column(Text, nullable=False)
    binds: Mapped[dict] = mapped_column(JSON, nullable=False)
    latest_artifact_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("query_artifacts.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ReportDashboard(Base):
    __tablename__ = "report_dashboards"
    __table_args__ = (
        ForeignKeyConstraint(["workspace_id", "user_id"], ["memberships.workspace_id", "memberships.user_id"],
                             ondelete="CASCADE", name="fk_report_dashboards_membership"),
        Index("ix_report_dashboards_owner", "workspace_id", "user_id", "created_at"),
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    report_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class InvestigationRun(Base):
    __tablename__ = "investigation_runs"
    __table_args__ = (
        ForeignKeyConstraint(["conversation_id", "workspace_id", "user_id"],
                             ["conversations.id", "conversations.workspace_id", "conversations.user_id"],
                             name="fk_investigation_runs_conversation_owner", ondelete="CASCADE"),
        CheckConstraint("status IN ('running', 'complete', 'partial', 'failed', 'cancelled')", name="status"),
        Index("ix_investigation_runs_workspace_status", "workspace_id", "status"),
        Index("ix_investigation_runs_workspace_started_at", "workspace_id", "started_at"),
        Index("ix_investigation_runs_conversation_started", "conversation_id", "started_at"),
        Index("ix_investigation_runs_pending_retention", "started_at",
              postgresql_where=text("request_payload IS NOT NULL")),
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    outcome_code: Mapped[str | None] = mapped_column(Text)
    source_access: Mapped[list[dict] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    request_payload: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    checkpoint: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)


class InvestigationEvent(Base):
    __tablename__ = "investigation_events"
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("investigation_runs.id", ondelete="CASCADE"), primary_key=True)
    sequence: Mapped[int] = mapped_column(Integer, primary_key=True)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)


class CatalogRevision(Base):
    __tablename__ = "catalog_revisions"
    __table_args__ = (
        ForeignKeyConstraint(["source_id", "workspace_id"], ["sources.id", "sources.workspace_id"],
                             name="fk_catalog_revisions_source_workspace", ondelete="CASCADE"),
        Index("ix_catalog_revisions_source_epoch", "source_id", "grant_epoch", "checked_at"),
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    grant_epoch: Mapped[int] = mapped_column(Integer, nullable=False)
    fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    embedding_model: Mapped[str | None] = mapped_column(Text, nullable=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CatalogObject(Base):
    __tablename__ = "catalog_objects"
    __table_args__ = (UniqueConstraint("revision_id", "id", name="uq_catalog_objects_revision_object"),)
    id: Mapped[uuid.UUID] = _uuid_pk()
    revision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("catalog_revisions.id", ondelete="CASCADE"), index=True, nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)


class CatalogEdge(Base):
    __tablename__ = "catalog_edges"
    __table_args__ = (
        ForeignKeyConstraint(["revision_id", "left_id"], ["catalog_objects.revision_id", "catalog_objects.id"],
                             ondelete="CASCADE", name="fk_catalog_edges_left"),
        ForeignKeyConstraint(["revision_id", "right_id"], ["catalog_objects.revision_id", "catalog_objects.id"],
                             ondelete="CASCADE", name="fk_catalog_edges_right"),
        Index("ix_catalog_edges_target", "revision_id", "right_id"),
    )
    revision_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    left_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    right_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)


class CatalogDocument(Base):
    __tablename__ = "catalog_documents"
    __table_args__ = (
        CheckConstraint("kind IN ('table', 'column')", name="kind"),
        Index("ix_catalog_documents_kind_identifier", "kind", "identifier"),
        Index("ix_catalog_documents_search", text("to_tsvector('simple'::regconfig, search_text)"),
              postgresql_using="gin"),
        Index("ix_catalog_documents_trigrams", "trigrams", postgresql_using="gin"),
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    object_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("catalog_objects.id", ondelete="CASCADE"), index=True, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    identifier: Mapped[str] = mapped_column(Text, nullable=False)
    search_text: Mapped[str] = mapped_column(Text, nullable=False)
    trigrams: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(ARRAY(Float), nullable=True)


class SemanticEntry(Base):
    __tablename__ = "semantic_entries"
    __table_args__ = (
        ForeignKeyConstraint(["source_id", "workspace_id"], ["sources.id", "sources.workspace_id"],
                             name="fk_semantic_entries_source_workspace", ondelete="CASCADE"),
        CheckConstraint("status IN ('draft', 'published')", name="status"),
        Index("ix_semantic_entries_source_epoch_status", "source_id", "grant_epoch", "status"),
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    grant_epoch: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    definition: Mapped[str] = mapped_column(Text, nullable=False)
    target: Mapped[dict] = mapped_column(JSON, nullable=False)
    synonyms: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    provenance: Mapped[str] = mapped_column(Text, nullable=False)
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    published_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BusinessDocument(Base):
    __tablename__ = "business_documents"
    __table_args__ = (
        ForeignKeyConstraint(["source_id", "workspace_id"], ["sources.id", "sources.workspace_id"],
                             ondelete="CASCADE", name="fk_business_documents_source_workspace"),
        CheckConstraint("status IN ('draft', 'published', 'retired')", name="status"),
        Index("ix_business_documents_source_epoch", "source_id", "grant_epoch", "status"),
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    grant_epoch: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    provenance: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    published_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BusinessDocumentPart(Base):
    __tablename__ = "business_document_parts"
    __table_args__ = (Index("ix_business_document_parts_search",
        text("to_tsvector('english'::regconfig, search_text)"), postgresql_using="gin"),)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("business_documents.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    search_text: Mapped[str] = mapped_column(Text, nullable=False)


class RuleImport(Base):
    __tablename__ = "rule_imports"
    __table_args__ = (
        ForeignKeyConstraint(["workspace_id", "user_id"], ["memberships.workspace_id", "memberships.user_id"],
                             name="fk_rule_imports_membership", ondelete="CASCADE"),
        UniqueConstraint("workspace_id", "user_id", "sha256"),
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    rows: Mapped[list[dict]] = mapped_column(JSON, nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class RuleContract(Base):
    __tablename__ = "rule_contracts"
    __table_args__ = (
        ForeignKeyConstraint(["source_id", "workspace_id"], ["sources.id", "sources.workspace_id"],
                             name="fk_rule_contracts_source_workspace", ondelete="CASCADE"),
        UniqueConstraint("source_id", "rule_key", "version"),
        CheckConstraint("status IN ('draft', 'validated', 'approved', 'rejected', 'revision_requested')", name="status"),
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    grant_epoch: Mapped[int] = mapped_column(Integer, nullable=False)
    rule_key: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    specification: Mapped[dict] = mapped_column(JSON, nullable=False)
    evidence: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    validation: Mapped[dict | None] = mapped_column(JSON)
    approval: Mapped[dict | None] = mapped_column(JSON)
    submission: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class GroupingRun(Base):
    __tablename__ = "grouping_runs"
    __table_args__ = (
        CheckConstraint("status IN ('review', 'approved', 'rejected')", name="status"),
        UniqueConstraint("contract_id", "batch_id", name="uq_grouping_run_contract_batch"),
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    contract_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rule_contracts.id", ondelete="CASCADE"), index=True)
    batch_id: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    original: Mapped[dict] = mapped_column(JSON, nullable=False)
    review: Mapped[list[dict]] = mapped_column(JSON, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class PersonalMemory(Base):
    __tablename__ = "personal_memories"
    __table_args__ = (
        ForeignKeyConstraint(["workspace_id", "user_id"], ["memberships.workspace_id", "memberships.user_id"],
                             name="fk_personal_memories_membership", ondelete="CASCADE"),
        ForeignKeyConstraint(["source_id", "workspace_id"], ["sources.id", "sources.workspace_id"],
                             name="fk_personal_memories_source_workspace", ondelete="CASCADE"),
        Index("ix_personal_memories_owner_source", "workspace_id", "user_id", "source_id", "grant_epoch"),
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    grant_epoch: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    artifact_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("query_artifacts.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
