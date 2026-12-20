"""Lossless, bounded JSON cell representations."""
from __future__ import annotations

import json
import math
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.contracts.errors import ErrorCode
from app.connectors.errors import ConnectorError

MAX_SAFE_INTEGER = 9_007_199_254_740_991


def normalize_identifier(name: str, ordinal: int = 0) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", name.strip().lower()).strip("_") or f"col_{ordinal}"


def encode_cell(value: Any, logical_type: str) -> Any:
    if isinstance(value, (bytes, bytearray, memoryview)):
        raise ConnectorError(ErrorCode.INVALID_ARGS, "binary/LOB column value is not supported")
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, int):
        return str(value) if abs(value) > MAX_SAFE_INTEGER else value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, float) and math.isfinite(value):
        return value
    raise ConnectorError(ErrorCode.INVALID_ARGS, "column value is not supported")


def decode_cell(raw: Any, logical_type: str) -> Any:
    if raw is None:
        return None
    if logical_type == "integer":
        return int(raw)
    if logical_type == "decimal":
        return Decimal(raw)
    if logical_type == "date":
        return date.fromisoformat(raw)
    if logical_type in ("timestamp", "timestamptz"):
        return datetime.fromisoformat(raw)
    return raw


def measure_row_bytes(row: Any) -> int:
    return len(json.dumps(row, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8"))
