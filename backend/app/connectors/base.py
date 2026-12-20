"""Shared, provider-independent datasource contracts."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Mapping, Protocol
from uuid import UUID


class Dialect(StrEnum):
    SQLITE = "sqlite"
    DUCKDB = "duckdb"
    ORACLE = "oracle"


@dataclass(frozen=True)
class ColumnMeta:
    name: str
    canonical_name: str
    logical_type: str
    native_type: str
    nullable: bool
    ordinal: int
    comment: str | None = None
    precision: int | None = None
    scale: int | None = None


@dataclass(frozen=True)
class ForeignKeyMeta:
    columns: tuple[str, ...]
    target_object: str
    target_columns: tuple[str, ...]
    name: str | None = None
    target_schema: str | None = None


@dataclass(frozen=True)
class ObjectMeta:
    name: str
    schema: str | None
    kind: str
    columns: tuple[ColumnMeta, ...]
    primary_key: tuple[str, ...] = ()
    foreign_keys: tuple[ForeignKeyMeta, ...] = ()
    comment: str | None = None


@dataclass(frozen=True)
class QueryRequest:
    execution_id: UUID
    sql: str
    binds: Mapping[str, Any]
    deadline: float
    max_rows: int
    max_bytes: int
    fetch_rows: int = 1


@dataclass(frozen=True)
class QueryResult:
    columns: tuple[ColumnMeta, ...]
    rows: tuple[tuple[Any, ...], ...]
    saved_row_count: int
    saved_byte_count: int
    more_rows_detected: bool
    truncated: bool
    truncation_reason: str | None
    more_rows_status: str
    duration_ms: int


@dataclass(frozen=True)
class ProbeResult:
    available: bool
    dialect: Dialect


class Connector(Protocol):
    def probe(self, deadline: float) -> ProbeResult: ...
    def discover(self, deadline: float) -> tuple[ObjectMeta, ...]: ...
    def execute_readonly(self, request: QueryRequest) -> QueryResult: ...
    def cancel(self, execution_id: UUID) -> None: ...
    def close(self) -> None: ...
