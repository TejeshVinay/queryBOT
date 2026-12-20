"""Stage literal table uploads as owner-scoped, app-authored DuckDB databases."""
from __future__ import annotations

import base64
import hashlib
import os
import re
import time
from pathlib import Path
from uuid import UUID, uuid4

import duckdb
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import require_data_owner
from app.contracts.errors import AppError, ErrorCode
from app.db import get_engine, transaction
from app.persistence.models import ManagedDataset, Source, SourceGrant
from app.persistence.repositories import SourceRepository
from app.python_sandbox import PythonSandbox
from app import tabular_input

CONNECTION_REF = "managed-dataset"
_STAGED_NAME = re.compile(r"([0-9a-f]{32})\.(duckdb|pending)(?:\.wal)?")


def enabled(settings):
    return settings.is_local and bool(settings.python_sandbox_image)


def path_for(settings, source):
    directory = Path(settings.data_root).resolve() / "_managed"
    return directory / f"{source.id.hex}.duckdb"


def parse_isolated(settings, content, input_format, sheet):
    source = Path(tabular_input.__file__).read_text(encoding="utf-8")
    code = source + "\nresult = parse_table(*rows[0])\n"
    limits = [settings.xlsx_max_entries, settings.xlsx_max_entry_uncompressed_bytes,
              settings.xlsx_uncompressed_max_bytes, settings.import_max_sheets, settings.import_max_rows]
    sandbox = PythonSandbox(settings.python_sandbox_image)
    memory = settings.ingestion_worker_memory_limit.strip().lower().removesuffix("b")
    input_cap = ((settings.upload_max_bytes + 2) // 3) * 4 + 32_768
    return sandbox.analyze(code, [], [[input_format, base64.b64encode(content).decode("ascii"), sheet, limits]],
                           deadline=time.monotonic() + settings.ingestion_worker_timeout_seconds,
                           input_cap=input_cap, output_cap=settings.worker_ipc_max_bytes, memory=memory)


def store(settings, scope, *, name, content, input_format, sheet):
    require_data_owner(scope)
    if not enabled(settings):
        raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "isolated file processing is unavailable")
    if not content or len(content) > settings.upload_max_bytes:
        raise AppError(ErrorCode.QUERY_CAP, "analytical upload exceeds the file size limit", status_code=413)
    source_id = uuid4()
    source = Source(id=source_id, workspace_id=scope.workspace_id, alias=f"DATASET_{source_id.hex}",
                    created_by=scope.user_id, display_name=name, kind="duckdb", connection_ref=CONNECTION_REF)
    target = path_for(settings, source)
    scratch = target.with_suffix(".pending")
    staged = False
    try:
        with Session(get_engine(settings)) as session, transaction(session):
            lock = int.from_bytes(hashlib.blake2b(scope.workspace_id.bytes, digest_size=8, person=b"QB upload").digest(),
                                  "big", signed=True)
            if not session.scalar(select(func.pg_try_advisory_xact_lock(lock))):
                raise AppError(ErrorCode.CONFLICT, "another analytical upload is already being processed in this workspace")
            columns, rows = _verified_table(parse_isolated(settings, content, input_format, sheet), settings.import_max_rows)
            _write_duckdb(scratch, columns, rows)
            session.add(source)
            session.flush()
            session.add(SourceGrant(source_id=source_id, workspace_id=scope.workspace_id, subject_kind="user",
                                    subject_id=scope.user_id, grant_epoch=1))
            session.add(ManagedDataset(source_id=source_id, input_format=input_format, sheet=sheet, row_count=len(rows),
                                       sha256=hashlib.sha256(content).hexdigest()))
            os.replace(scratch, target)
            staged = True
    except Exception:
        if staged:
            target.unlink(missing_ok=True)
        raise
    finally:
        scratch.unlink(missing_ok=True)
    return {"id": str(source_id), "display_name": name, "row_count": len(rows), "columns": columns}


def _verified_table(table, row_limit):
    if not isinstance(table, dict) or set(table) != {"columns", "rows"}:
        raise AppError(ErrorCode.INVALID_ARGS, "worker returned an invalid table")
    columns, rows = table["columns"], table["rows"]
    if (not isinstance(columns, list) or not 1 <= len(columns) <= 128
            or any(not isinstance(col, str) or not 1 <= len(col) <= 128 or any(ord(char) < 32 for char in col)
                   for col in columns)
            or len({col.casefold() for col in columns}) != len(columns)
            or not isinstance(rows, list) or not 1 <= len(rows) <= row_limit
            or any(not isinstance(row, list) or len(row) != len(columns) or any(
                cell is not None and (not isinstance(cell, str) or len(cell) > 8192 or "\x00" in cell) for cell in row
            ) for row in rows)):
        raise AppError(ErrorCode.INVALID_ARGS, "worker returned invalid columns or cells")
    return columns, rows


def _write_duckdb(scratch, columns, rows):
    scratch.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    identifiers = ", ".join('"' + col.replace('"', '""') + '" VARCHAR' for col in columns)
    with duckdb.connect(str(scratch), config={"enable_external_access": "false", "memory_limit": "128MB", "threads": "1"}) as db:
        db.execute(f"CREATE TABLE data ({identifiers})")
        binds = ", ".join("?" for _ in columns)
        db.executemany(f"INSERT INTO data VALUES ({binds})", rows)


def list_datasets(session, scope):
    authorized = SourceRepository._authorized_query(scope.workspace_id, scope.user_id).where(
        Source.id == ManagedDataset.source_id, Source.created_by == scope.user_id).correlate(ManagedDataset).exists()
    entries = session.execute(select(ManagedDataset, Source.display_name).join(Source, Source.id == ManagedDataset.source_id)
        .where(authorized).order_by(ManagedDataset.created_at.desc()).limit(25))
    return [{"id": str(dataset.source_id), "display_name": name, "input_format": dataset.input_format,
             "sheet": dataset.sheet, "sha256": dataset.sha256, "row_count": dataset.row_count}
            for dataset, name in entries]


def delete_dataset(settings, session, scope, source_id):
    require_data_owner(scope)
    with transaction(session):
        source = session.scalar(select(Source).join(ManagedDataset, ManagedDataset.source_id == Source.id)
            .where(Source.id == source_id, Source.workspace_id == scope.workspace_id, Source.created_by == scope.user_id)
            .with_for_update(of=Source))
        if source is None:
            raise AppError(ErrorCode.NOT_FOUND, "dataset not found")
        if source.active:
            source.active = False
            source.grant_epoch += 1
        path = path_for(settings, source)
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "dataset access was revoked; retry deletion after active queries finish") from exc


def cleanup_orphans(settings, *, apply, limit):
    if not settings.is_local or not 1 <= limit <= 10_000:
        raise ValueError("local cleanup batches must contain between 1 and 10,000 files")
    root = Path(settings.data_root).resolve() / "_managed"
    if root.is_symlink() or not root.is_dir():
        return 0
    cutoff = time.time() - max(settings.import_staging_ttl_seconds, settings.ingestion_worker_timeout_seconds)
    with Session(get_engine(settings)) as session:
        active = set(session.scalars(select(ManagedDataset.source_id).join(Source, Source.id == ManagedDataset.source_id)
                   .where(Source.active.is_(True), Source.connection_ref == CONNECTION_REF)))
    eligible = []
    for path in root.iterdir():
        match = _STAGED_NAME.fullmatch(path.name)
        if match is None or path.is_symlink() or UUID(hex=match[1]) in active or not path.is_file():
            continue
        try:
            if path.stat().st_mtime < cutoff:
                eligible.append(path)
        except FileNotFoundError:
            continue
        if len(eligible) >= limit:
            break
    if apply:
        for path in eligible:
            path.unlink(missing_ok=True)
    return len(eligible)
