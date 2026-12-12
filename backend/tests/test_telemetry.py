import json
import logging

from app.telemetry import JsonFormatter, log_event, request_id_var


def _record(msg: str = "hello", log_fields: dict | None = None) -> logging.LogRecord:
    record = logging.LogRecord("querybot", logging.INFO, __file__, 1, msg, None, None)
    if log_fields:
        record.fields = log_fields  # type: ignore[attr-defined]
    return record


def test_formatter_emits_single_line_json_with_request_id():
    token = request_id_var.set("abc12345")
    try:
        line = JsonFormatter().format(_record())
    finally:
        request_id_var.reset(token)
    assert "\n" not in line
    payload = json.loads(line)
    assert payload["request_id"] == "abc12345"
    assert payload["msg"] == "hello"
    assert payload["level"] == "INFO"


def test_formatter_merges_safe_fields():
    payload = json.loads(
        JsonFormatter().format(_record(log_fields={"event": "x", "user_id": "u1"}))
    )
    assert payload["event"] == "x"
    assert payload["user_id"] == "u1"


def test_log_event_drops_sensitive_fields():
    captured: list[logging.LogRecord] = []

    class Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            captured.append(record)

    logger = logging.getLogger("querybot")
    handler = Capture()
    previous_level, previous_propagate = logger.level, logger.propagate
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    try:
        log_event(
            "test.event",
            user_id="u1",
            password="hunter2",
            sql="select * from secrets",
            rows=[[1]],
            dsn="postgresql://u:p@h/db",
        )
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)
        logger.propagate = previous_propagate

    assert captured, "log_event produced no record"
    fields = captured[-1].fields
    assert fields["user_id"] == "u1"
    assert fields["redacted_fields"] == ["dsn", "password", "rows", "sql"]
    assert "password" not in fields
    assert "hunter2" not in json.dumps(fields)
