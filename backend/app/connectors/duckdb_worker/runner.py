"""Run a single worker with deadlines, output bounds and explicit cancellation."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from uuid import UUID

from app.connectors.errors import ConnectorError
from app.contracts.errors import ErrorCode


def _terminate(process: subprocess.Popen) -> None:
    try:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
    except ProcessLookupError:
        pass


class DuckDBJobRunner:
    def __init__(self, max_output_bytes: int = 16_777_216):
        self._max_output_bytes = max_output_bytes
        self._lock = threading.Lock()
        self._active: dict[UUID, subprocess.Popen] = {}
        self._cancelled: set[UUID] = set()

    def cancel(self, execution_id: UUID) -> None:
        with self._lock:
            process = self._active.get(execution_id)
            if process:
                self._cancelled.add(execution_id)
                _terminate(process)

    def cancel_all(self) -> None:
        with self._lock:
            for execution_id, process in self._active.items():
                self._cancelled.add(execution_id)
                _terminate(process)

    def run(self, execution_id: UUID, request: dict, deadline: float, *, cancelled=None) -> dict:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ConnectorError(ErrorCode.SQL_TIMEOUT, "query timed out")
        if cancelled is not None and cancelled.is_set():
            raise ConnectorError(ErrorCode.CANCELLED, "query cancelled")
        worker = Path(__file__).with_name("worker.py")
        with tempfile.TemporaryDirectory(prefix="qb-duckdb-") as scratch, tempfile.TemporaryFile(dir=scratch) as input_file:
            try:
                payload = json.dumps({**request, "scratch": scratch}, separators=(",", ":"), allow_nan=False).encode("utf-8")
            except (TypeError, ValueError) as exc:
                raise ConnectorError(ErrorCode.INVALID_ARGS, "invalid worker request") from exc
            if len(payload) >= 1_048_576:
                raise ConnectorError(ErrorCode.INVALID_ARGS, "request too large")
            input_file.write(payload + b"\n")
            input_file.seek(0)
            env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ}
            env.update({"TMP": scratch, "TEMP": scratch, "TMPDIR": scratch, "PYTHONUTF8": "1"})
            process = subprocess.Popen([sys.executable, "-I", str(worker)], stdin=input_file,
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                                       start_new_session=os.name == "posix")
            with self._lock:
                if execution_id in self._active:
                    _terminate(process)
                    process.wait()
                    if process.stdout:
                        process.stdout.close()
                    raise ConnectorError(ErrorCode.CONFLICT, "execution already active")
                self._active[execution_id] = process
            output = bytearray()
            overflow = threading.Event()

            def read_output():
                assert process.stdout is not None
                while chunk := process.stdout.read(65536):
                    if len(output) + len(chunk) > self._max_output_bytes:
                        overflow.set()
                        _terminate(process)
                        return
                    output.extend(chunk)

            reader = threading.Thread(target=read_output, daemon=True)
            reader.start()
            try:
                while process.poll() is None:
                    if cancelled is not None and cancelled.is_set():
                        raise ConnectorError(ErrorCode.CANCELLED, "query cancelled")
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise ConnectorError(ErrorCode.SQL_TIMEOUT, "query timed out")
                    try:
                        process.wait(timeout=min(remaining, 0.15))
                    except subprocess.TimeoutExpired:
                        continue
                reader.join(timeout=max(0, deadline - time.monotonic()))
                if reader.is_alive():
                    _terminate(process)
                    raise ConnectorError(ErrorCode.SQL_TIMEOUT, "query timed out")
                with self._lock:
                    interrupted = execution_id in self._cancelled
                if interrupted or (cancelled is not None and cancelled.is_set()):
                    raise ConnectorError(ErrorCode.CANCELLED, "query cancelled")
                if overflow.is_set():
                    raise ConnectorError(ErrorCode.QUERY_CAP, "worker output limit exceeded")
                try:
                    result = json.loads(output)
                except (ValueError, UnicodeDecodeError) as exc:
                    raise ConnectorError(ErrorCode.SOURCE_UNAVAILABLE, "datasource operation failed") from exc
                if not result.get("ok"):
                    try:
                        code = ErrorCode(result.get("code"))
                    except (ValueError, TypeError):
                        code = ErrorCode.SOURCE_UNAVAILABLE
                    raise ConnectorError(code, "datasource operation failed")
                return result
            finally:
                if process.poll() is None:
                    _terminate(process)
                    process.wait()
                reader.join()
                if process.stdout:
                    process.stdout.close()
                with self._lock:
                    self._active.pop(execution_id, None)
                    self._cancelled.discard(execution_id)
