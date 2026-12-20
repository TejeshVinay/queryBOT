"""Run artifact analysis in a resource-bounded local Docker container."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from uuid import uuid4

from app.contracts.errors import AppError, ErrorCode

_PINNED = re.compile(r"(?:[a-zA-Z0-9][a-zA-Z0-9_./:-]*@)?sha256:[0-9a-f]{64}")
_MAX_INPUT = 2_097_152
_MAX_OUTPUT = 262_144
_WORKER = """
import json, sys, contextlib, os
with open(os.devnull, "w") as sink:
    max_bytes = int(sys.argv[1])
    payload = sys.stdin.buffer.read(max_bytes + 1)
    if len(payload) > max_bytes:
        raise ValueError("sandbox input limit exceeded")
    request = json.loads(payload)
    namespace = {"columns": request["columns"], "rows": request["rows"], "datasets": request["datasets"]}
    try:
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            exec(compile(request["code"], "<analysis>", "exec"), namespace)
        print(json.dumps({"ok": True, "result": namespace["result"]}, allow_nan=False))
    except BaseException:
        print('{"ok":false}')
"""
_PROBE = """
import os, socket
assert os.getuid() != 0
assert not os.path.exists('/var/run/docker.sock')
assert set(os.listdir('/sys/class/net')) == {'lo'}
assert os.statvfs('/').f_flag & os.ST_RDONLY
result = True
"""


class PythonSandbox:
    def __init__(self, image: str):
        executable = shutil.which("docker")
        socket_path = Path("/var/run/docker.sock")
        if os.name != "posix" or executable is None or not socket_path.is_socket() or not _PINNED.fullmatch(image):
            raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "isolated Python runtime unavailable")
        self._docker = [executable, "--host", f"unix://{socket_path}"]
        self._image = image
        self._env = {"PATH": os.defpath, "DOCKER_CONFIG": "/nonexistent"}

    def _command(self, name, input_cap, memory):
        return self._docker + [
            "run", "--rm", "--interactive", "--pull=never", "--name", name,
            "--network=none", "--ipc=none", "--read-only", "--user=65532:65532",
            "--cap-drop=ALL", "--security-opt=no-new-privileges", f"--memory={memory}",
            f"--memory-swap={memory}", "--pids-limit=32", "--cpus=1", "--log-driver=none",
            "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=16m",
            "--entrypoint=/usr/local/bin/python", self._image, "-I", "-c", _WORKER, str(input_cap),
        ]

    def analyze(self, code, columns, rows, *, deadline, cancelled=None, input_cap=_MAX_INPUT,
                output_cap=_MAX_OUTPUT, memory="128m", datasets=None):
        if not re.fullmatch(r"[1-9][0-9]{0,3}[mg]", memory) or input_cap < 1 or output_cap < 1:
            raise AppError(ErrorCode.INVALID_ARGS, "sandbox resource limits are invalid")
        if self._execute(_PROBE, [], [], deadline=deadline, cancelled=cancelled,
                         input_cap=_MAX_INPUT, output_cap=_MAX_OUTPUT, memory=memory, datasets=[]) is not True:
            raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "Python sandbox isolation check failed")
        return self._execute(code, columns, rows, deadline=deadline, cancelled=cancelled,
                             input_cap=input_cap, output_cap=output_cap, memory=memory, datasets=datasets or [])

    def _execute(self, code, columns, rows, *, deadline, cancelled, input_cap, output_cap, memory, datasets):
        request = json.dumps({"code": code, "columns": columns, "rows": rows, "datasets": datasets},
                             ensure_ascii=False, allow_nan=False).encode()
        if len(request) > input_cap:
            raise AppError(ErrorCode.QUERY_CAP, "Python input limit exceeded")
        if time.monotonic() >= deadline:
            raise AppError(ErrorCode.SQL_TIMEOUT, "Python execution timed out")
        name = f"querybot-python-{uuid4().hex}"
        with tempfile.TemporaryFile() as input_file:
            input_file.write(request)
            input_file.seek(0)
            try:
                process = subprocess.Popen(self._command(name, input_cap, memory), stdin=input_file, stdout=subprocess.PIPE,
                                           stderr=subprocess.DEVNULL, env=self._env)
            except OSError as exc:
                raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "Python sandbox unavailable") from exc
            output = bytearray()
            overflow = threading.Event()

            def read_output():
                while chunk := process.stdout.read(16_384):
                    if len(output) + len(chunk) > output_cap:
                        overflow.set()
                        return
                    output.extend(chunk)

            reader = threading.Thread(target=read_output, daemon=True)
            reader.start()
            try:
                while process.poll() is None or reader.is_alive():
                    if overflow.is_set():
                        raise AppError(ErrorCode.QUERY_CAP, "Python output limit exceeded")
                    if cancelled is not None and cancelled.is_set():
                        raise AppError(ErrorCode.CANCELLED, "Python analysis cancelled")
                    if time.monotonic() >= deadline:
                        raise AppError(ErrorCode.SQL_TIMEOUT, "Python execution timed out")
                    reader.join(timeout=0.05)
                    if not reader.is_alive() and process.poll() is None:
                        time.sleep(0.02)
                if overflow.is_set():
                    raise AppError(ErrorCode.QUERY_CAP, "Python output limit exceeded")
                if process.returncode:
                    raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "Python container failed")
                try:
                    result = json.loads(output)
                    if result["ok"] is not True:
                        raise ValueError("failed analysis")
                    return result["result"]
                except (ValueError, KeyError, TypeError) as exc:
                    raise AppError(ErrorCode.INVALID_ARGS, "Python analysis did not return a JSON result") from exc
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
                    try:
                        subprocess.run(self._docker + ["container", "rm", "-f", "-v", name], env=self._env,
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, timeout=5, check=False)
                    except (OSError, subprocess.TimeoutExpired) as exc:
                        raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "Python sandbox cleanup unavailable") from exc
                reader.join()
                process.stdout.close()
