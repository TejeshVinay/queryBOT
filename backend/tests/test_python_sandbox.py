import os
import time

import pytest

from app.contracts.errors import AppError, ErrorCode
from app.python_sandbox import PythonSandbox


def test_sandbox_has_no_unpinned_or_host_fallback():
    with pytest.raises(AppError) as failure:
        PythonSandbox("python:latest")
    assert failure.value.code == ErrorCode.SOURCE_UNAVAILABLE


@pytest.mark.skipif(not os.getenv("QB_TEST_SANDBOX_IMAGE"), reason="requires an approved pinned local Docker image")
def test_live_python_sandbox_analyzes_saved_rows_and_blocks_network(tmp_path):
    sandbox = PythonSandbox(os.environ["QB_TEST_SANDBOX_IMAGE"])
    sentinel = tmp_path / "host-only.txt"
    sentinel.write_text("test fixture", encoding="utf-8")
    code = f"""
from pathlib import Path
import socket
try:
    socket.create_connection(("192.0.2.1", 80), timeout=0.1)
except OSError:
    connection_blocked = True
else:
    connection_blocked = False
result = {{"total": sum(r[0] for r in rows), "connection_blocked": connection_blocked,
           "host_file_visible": Path({str(sentinel)!r}).exists()}}
"""
    assert sandbox.analyze(code, ["n"], [[1], [2]], deadline=time.monotonic() + 15) == {
        "total": 3, "connection_blocked": True, "host_file_visible": False,
    }
