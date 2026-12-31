"""Lossless Parquet snapshots attached to the existing authorized query artifact.

The durable bytes participate in the same database transaction, checkpoint,
expiry and deletion as the artifact. Workers use a private temporary file.
JSON scalar encoding preserves heterogeneous SQL values without coercing IDs.
"""
from __future__ import annotations

import base64
import hashlib
import json

MAX_DATASET_BYTES = 16 * 1024 * 1024
MAX_DATASET_ROWS = 100_000
MAX_DATASET_CELLS = 500_000


def pack_dataset(payload: dict) -> dict:
    import pyarrow as pa
    import pyarrow.parquet as pq

    rows, columns = payload["rows"], payload["columns"]
    if len(rows) * len(columns) > MAX_DATASET_CELLS or len(set(columns)) != len(columns):
        raise ValueError("dataset projection exceeds cell limit or has duplicate columns")
    fields = {name: pa.array([json.dumps(row[j], ensure_ascii=False, allow_nan=False) for row in rows],
                             type=pa.string()) for j, name in enumerate(columns)}
    output = pa.BufferOutputStream()
    pq.write_table(pa.table(fields), output, compression="zstd", row_group_size=4096)
    raw = output.getvalue().to_pybytes()
    if len(raw) > MAX_DATASET_BYTES:
        raise ValueError("dataset storage limit exceeded")
    manifest = {"format": "parquet", "cell_encoding": "json_scalar", "row_count": len(rows),
                "byte_size": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
                "completeness": "truncated_query_output" if payload["truncated"] else "complete_query_output"}
    return {**{key: value for key, value in payload.items() if key != "rows"},
            "dataset_manifest": manifest, "parquet_data": base64.b64encode(raw).decode("ascii")}


def parquet_bytes(payload: dict) -> bytes:
    raw = base64.b64decode(payload["parquet_data"], validate=True)
    manifest = payload["dataset_manifest"]
    if (len(raw) > MAX_DATASET_BYTES or manifest["byte_size"] != len(raw) or
            manifest["sha256"] != hashlib.sha256(raw).hexdigest()):
        raise ValueError("invalid analytical dataset")
    return raw


def read_parquet(source, columns: list[str], expected_rows: int, *, offset=0, limit=None) -> list[list]:
    import pyarrow.parquet as pq

    parquet = pq.ParquetFile(source)
    if (parquet.schema_arrow.names != columns or parquet.metadata.num_rows != expected_rows or
            expected_rows > MAX_DATASET_ROWS or expected_rows * len(columns) > MAX_DATASET_CELLS):
        raise ValueError("dataset manifest differs from Parquet metadata")
    rows = []
    position = 0
    for batch in parquet.iter_batches(batch_size=4096, use_threads=False):
        end = position + batch.num_rows
        if end <= offset:
            position = end
            continue
        start = max(0, offset - position)
        count = batch.num_rows - start if limit is None else min(batch.num_rows - start, limit - len(rows))
        batch = batch.slice(start, count)
        cells = [column.to_pylist() for column in batch.columns]
        rows.extend([json.loads(value) for value in row] for row in zip(*cells))
        if limit is not None and len(rows) >= limit:
            break
        position = end
    return rows


def load_result(serialized: str, *, offset=0, limit=None) -> dict:
    """Expand only after the caller has authorized the artifact; never return its blob."""
    payload = json.loads(serialized)
    if "parquet_data" in payload:
        import pyarrow as pa

        payload["rows"] = read_parquet(pa.BufferReader(parquet_bytes(payload)), payload["columns"], payload["row_count"],
                                       offset=offset, limit=limit)
        del payload["parquet_data"]
    elif offset or limit is not None:
        payload["rows"] = payload["rows"][offset:offset + limit if limit is not None else None]
    return payload
