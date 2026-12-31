"""Run the trusted structured-analysis dispatcher, not user-supplied code.

This resource boundary is not a security sandbox. The worker runs under the
service account and relies on the registered operations being trusted code.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import sysconfig
from collections.abc import Callable
from pathlib import Path

MAX_INPUT_BYTES = 4 * 1024 * 1024
MAX_RESULT_BYTES = 64 * 1024
MEMORY_BYTES = 768 * 1024 * 1024
CPU_SECONDS = 8
WALL_SECONDS = 12
SUPPORTED_PLATFORMS = frozenset({"linux", "win32"})


class WorkerFailure(Exception):
    """Only fixed public failure codes cross the worker boundary."""


def _json(value) -> bytes:
    return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode("ascii")


def _worker_env(scratch: str) -> dict[str, str]:
    env = {
        "HOME": scratch, "TMPDIR": scratch, "XDG_CACHE_HOME": scratch, "LC_ALL": "C",
        "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1", "OMP_NUM_THREADS": "1",
        "NUMEXPR_NUM_THREADS": "1", "BLIS_NUM_THREADS": "1",
    }
    if sys.platform == "win32":
        env.update(TEMP=scratch, TMP=scratch, USERPROFILE=scratch)
        if root := os.environ.get("SYSTEMROOT"):
            env["SYSTEMROOT"] = root
    return env


def run_worker(payload: dict, *, deadline: float, interrupted: Callable[[], str | None]) -> dict:
    if sys.platform not in SUPPORTED_PLATFORMS:
        raise WorkerFailure("worker_unavailable")
    parquet = None
    if "parquet_data" in payload:
        from app.analytical_dataset import parquet_bytes
        try:
            parquet = parquet_bytes(payload)
        except (ValueError, KeyError, TypeError) as exc:
            raise WorkerFailure("invalid_dataset") from exc
        payload = {key: value for key, value in payload.items() if key != "parquet_data"}
        payload["format"] = "parquet"
    message = _json(payload)
    if len(message) > MAX_INPUT_BYTES:
        raise WorkerFailure("input_limit")
    with tempfile.TemporaryDirectory(prefix="qb-analysis-") as scratch:
        if parquet is not None:
            Path(scratch, "dataset.parquet").write_bytes(parquet)
        with tempfile.TemporaryFile(dir=scratch) as input_file, tempfile.TemporaryFile(dir=scratch) as output_file:
            input_file.write(message)
            input_file.seek(0)
            reason = interrupted()
            if reason:
                raise WorkerFailure(reason)
            if time.monotonic() >= deadline:
                raise WorkerFailure("timeout")
            # On Windows a venv's redirector may start another interpreter;
            # supervise the real Python process so kill() reaches the worker.
            interpreter = sys._base_executable if sys.platform == "win32" else sys.executable
            with subprocess.Popen(
                [interpreter, "-I", "-S", "-B", str(Path(__file__).resolve()), str(os.getpid()), str(deadline),
                 sysconfig.get_paths()["purelib"]],
                stdin=input_file, stdout=output_file, stderr=subprocess.DEVNULL,
                cwd=scratch, env=_worker_env(scratch), close_fds=True, start_new_session=sys.platform == "linux",
            ) as child:
                try:
                    while child.poll() is None:
                        reason = interrupted()
                        if reason:
                            raise WorkerFailure(reason)
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise WorkerFailure("timeout")
                        try:
                            child.wait(timeout=min(remaining, 0.20))
                        except subprocess.TimeoutExpired:
                            pass
                    if time.monotonic() >= deadline:
                        raise WorkerFailure("timeout")
                    if child.returncode != 0:
                        raise WorkerFailure("worker_failed")
                finally:
                    if child.returncode is None:
                        if sys.platform == "linux":
                            try:
                                os.killpg(child.pid, signal.SIGKILL)
                            except ProcessLookupError:
                                pass
                        else:
                            child.kill()
            output_file.seek(0)
            raw = output_file.read(MAX_RESULT_BYTES + 1)
    if len(raw) > MAX_RESULT_BYTES:
        raise WorkerFailure("output_limit")
    try:
        message = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise WorkerFailure("worker_failed") from exc
    if isinstance(message, dict):
        if isinstance(message.get("result"), dict):
            return message["result"]
        if message.get("error") in ("invalid_arguments", "output_limit", "worker_failed"):
            raise WorkerFailure(message["error"])
    raise WorkerFailure("worker_failed")


def _set_limits(parent_pid: int) -> None:
    if sys.platform == "win32":
        _set_windows_limits(parent_pid)
        return
    import ctypes
    import resource

    # Bind the child to the supervising process even if it is abruptly stopped.
    if ctypes.CDLL(None).prctl(1, signal.SIGKILL, 0, 0, 0) != 0 or os.getppid() != parent_pid:
        raise RuntimeError("worker supervisor unavailable")
    for kind, limit in (
        (resource.RLIMIT_AS, MEMORY_BYTES),
        (resource.RLIMIT_CPU, CPU_SECONDS),
        (resource.RLIMIT_FSIZE, MAX_RESULT_BYTES),
        (resource.RLIMIT_CORE, 0),
    ):
        _, hard_limit = resource.getrlimit(kind)
        if hard_limit != resource.RLIM_INFINITY:
            limit = min(limit, hard_limit)
        resource.setrlimit(kind, (limit, limit))


def _set_windows_limits(parent_pid: int) -> None:
    import ctypes as c
    from ctypes import wintypes as w
    from threading import Thread

    class BasicLimit(c.Structure):
        _fields_ = [("process_time", c.c_int64), ("job_time", c.c_int64), ("flags", w.DWORD),
                    ("min_working_set", c.c_size_t), ("max_working_set", c.c_size_t),
                    ("active_processes", w.DWORD), ("affinity", c.c_size_t),
                    ("priority", w.DWORD), ("scheduling", w.DWORD)]

    class ExtendedLimit(c.Structure):
        _fields_ = [("basic", BasicLimit), ("io_counters", c.c_uint64 * 6), ("process_memory", c.c_size_t),
                    ("job_memory", c.c_size_t), ("peak_process_memory", c.c_size_t),
                    ("peak_job_memory", c.c_size_t)]

    kernel = c.WinDLL("kernel32", use_last_error=True)

    def api(name, restype, *argtypes):
        function = getattr(kernel, name)
        function.restype, function.argtypes = restype, argtypes
        return function

    parent = api("OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)(0x00100000, False, parent_pid)  # SYNCHRONIZE
    current = api("GetCurrentProcess", w.HANDLE)()
    job = api("CreateJobObjectW", w.HANDLE, c.c_void_p, w.LPCWSTR)(None, None)
    configure = api("SetInformationJobObject", w.BOOL, w.HANDLE, w.DWORD, c.c_void_p, w.DWORD)
    assign = api("AssignProcessToJobObject", w.BOOL, w.HANDLE, w.HANDLE)
    wait = api("WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)
    limits = ExtendedLimit()
    # PROCESS_TIME | ACTIVE_PROCESS | PROCESS_MEMORY | KILL_ON_JOB_CLOSE.
    limits.basic.flags = 0x0002 | 0x0008 | 0x0100 | 0x2000
    limits.basic.process_time = CPU_SECONDS * 10_000_000
    limits.basic.active_processes = 1
    limits.process_memory = MEMORY_BYTES
    if not parent or not job or not configure(job, 9, c.byref(limits), c.sizeof(limits)) or not assign(job, current):
        raise RuntimeError("worker resource limits unavailable")

    def watch_parent():
        wait(parent, 0xFFFFFFFF)
        os._exit(1)

    # Handles remain open until process exit; there is no trusted work if setup
    # fails. Disk use is bounded by the fixed stdin/stdout protocol on Windows.
    Thread(target=watch_parent, daemon=True).start()


def _main() -> None:
    _set_limits(int(sys.argv[1]))
    # Keep a second wall timer in the child: a stalled parent authorization
    # probe must not allow the trusted computation to run indefinitely.
    remaining = min(float(sys.argv[2]) - time.monotonic(), WALL_SECONDS)
    if remaining <= 0:
        sys.exit(124)
    if sys.platform == "linux":
        signal.setitimer(signal.ITIMER_REAL, remaining)
    else:
        from threading import Timer

        watchdog = Timer(remaining, os._exit, args=(124,))
        watchdog.daemon = True
        watchdog.start()
    # -I excludes inherited Python paths and the current directory. Add only the
    # installed application root, never anything derived from the request.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.structured_analysis import analyze

    try:
        raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        if len(raw) > MAX_INPUT_BYTES:
            raise ValueError("input limit")
        data = json.loads(raw)
        if data.get("format") == "parquet":
            # The parent supplies its installed package path and a fixed private filename.
            sys.path.append(sys.argv[3])
            from app.analytical_dataset import read_parquet
            data["rows"] = read_parquet("dataset.parquet", data["columns"], data["row_count"])
        result = analyze(data["operation"], data["rows"], data["columns"], data["parameters"])
        if not isinstance(result, dict):
            raise TypeError("invalid operation result")
        output = _json({"result": result})
        if len(output) > MAX_RESULT_BYTES:
            output = _json({"error": "output_limit"})
    except ValueError:
        output = _json({"error": "invalid_arguments"})
    except Exception:
        output = _json({"error": "worker_failed"})
    sys.stdout.buffer.write(output)


if __name__ == "__main__":
    _main()
