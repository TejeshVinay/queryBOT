from dataclasses import FrozenInstanceError
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.connectors.base import ColumnMeta
from app.connectors.errors import ConnectorError, map_oracle_error
from app.connectors.types import decode_cell, encode_cell, measure_row_bytes, normalize_identifier
from app.contracts.errors import ErrorCode


def test_column_contract_is_immutable():
    column = ColumnMeta("A", "a", "integer", "NUMBER", False, 0)
    with pytest.raises(FrozenInstanceError):
        column.name = "B"


def test_cells_preserve_numeric_and_temporal_values():
    large = 2**60
    assert decode_cell(encode_cell(large, "integer"), "integer") == large
    decimal = Decimal("1234567890.00000001")
    assert decode_cell(encode_cell(decimal, "decimal"), "decimal") == decimal
    timestamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert decode_cell(encode_cell(timestamp, "timestamptz"), "timestamptz") == timestamp
    assert measure_row_bytes(["é"]) == len('["é"]'.encode())
    assert normalize_identifier(" Account # ") == "account"


@pytest.mark.parametrize("value", [b"secret", float("nan"), object()])
def test_unsupported_cells_are_rejected(value):
    with pytest.raises(ConnectorError):
        encode_cell(value, "string")


def test_oracle_errors_do_not_expose_driver_details():
    exc = Exception("secret sql and password")
    mapped = map_oracle_error(exc)
    assert mapped.code == ErrorCode.SOURCE_UNAVAILABLE
    assert "secret" not in str(mapped)
