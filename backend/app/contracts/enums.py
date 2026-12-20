"""Shared vocabulary. Values are stored as text in PostgreSQL and validated by CHECK constraints."""

from __future__ import annotations

from enum import StrEnum


class Role(StrEnum):
    OWNER = "owner"
    MEMBER = "member"
    VIEWER = "viewer"
    DATA_OWNER = "data_owner"


class SourceKind(StrEnum):
    ORACLE = "oracle"
    DUCKDB = "duckdb"
    SQLITE = "sqlite"


class AuthKind(StrEnum):
    OIDC = "oidc"
    FIXTURE = "fixture"


class CatalogRevisionStatus(StrEnum):
    CANDIDATE = "candidate"
    PUBLISHED = "published"
    FAILED = "failed"
