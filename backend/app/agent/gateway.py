"""Normalized native-tool model gateway."""
from __future__ import annotations

from dataclasses import dataclass
import json
import time
from typing import Any, Protocol

import httpx

_MAX_RESPONSE_BYTES = 2_097_152


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class ModelResponse:
    content: str | None
    tool_calls: tuple[ToolCall, ...] = ()
    usage: dict[str, int] | None = None
    finish_reason: str | None = None


class ModelError(Exception):
    """Sanitized provider failure."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class ModelGateway(Protocol):
    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], *, timeout: float) -> ModelResponse: ...


class OpenRouterGateway:
    def __init__(self, api_key: str, model: str, *, temperature: float = 0, transport=None,
                 stream: bool = False, cancelled=None):
        if not api_key or not model:
            raise ValueError("model credentials and name are required")
        self._api_key = api_key
        self._model = model
        self._temperature = temperature
        self._transport = transport
        self._stream = stream
        self._cancelled = cancelled

    def complete(self, messages, tools, *, timeout):
        return self.complete_with_budget(messages, tools, timeout=timeout, max_output_tokens=4096)

    def complete_with_budget(self, messages, tools, *, timeout, max_output_tokens):
        if timeout <= 0:
            raise ModelError("timeout")
        deadline = time.monotonic() + timeout
        last_error = "transport"
        for attempt in range(2):
            if self._cancelled is not None and self._cancelled.is_set():
                raise ModelError("cancelled")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ModelError("timeout")
            try:
                return self._complete_once(messages, tools, timeout=remaining,
                                           max_output_tokens=max_output_tokens)
            except ModelError as exc:
                last_error = exc.code
                if attempt or exc.code not in {"timeout", "transport", "http_429", "http_502", "http_503", "http_504"}:
                    raise
                if deadline - time.monotonic() > 0.25:
                    time.sleep(0.25)
        raise ModelError(last_error)

    def _complete_once(self, messages, tools, *, timeout, max_output_tokens=4096):
        try:
            deadline = time.monotonic() + timeout
            url = "https://openrouter.ai/api/v1/chat/completions"
            headers = {"Authorization": f"Bearer {self._api_key}"}
            payload = {"model": self._model, "messages": messages, "tools": tools,
                       "temperature": self._temperature, "max_tokens": max_output_tokens}
            if not tools and any(message.get("tool_calls") for message in messages):
                payload["tool_choice"] = "none"
            targeted_sql = bool(tools) and {item.get("function", {}).get("name") for item in tools} <= {
                "execute_sql", "request_clarification", "analyze_dataset", "search_schema", "describe_table", "list_sources"}
            if (not tools or targeted_sql) and self._model.startswith(("google/gemini", "~google/gemini")):
                # Gemini's reasoning consumes the same completion allocation as
                # visible text. Preserve capacity for the SQL or final answer.
                payload["reasoning"] = {"effort": "low", "exclude": True}
            if self._stream:
                payload["stream"] = True
            with httpx.Client(transport=self._transport, timeout=timeout) as client:
                with client.stream("POST", url, headers=headers, json=payload) as response:
                    response.raise_for_status()
                    if self._stream and response.headers.get("content-type", "").startswith("text/event-stream"):
                        return self._read_stream(response, deadline)
                    data = json.loads(b"".join(self._chunks(response, deadline)))
            choice = data["choices"][0]
            message = choice["message"]
            finish = self._finish_reason(choice.get("finish_reason"))
            usage = self._usage(data.get("usage"))
            if finish not in (None, "stop", "tool_calls"):
                return ModelResponse(None, usage=usage, finish_reason=finish)
            calls = tuple(ToolCall(call["id"], call["function"]["name"], call["function"]["arguments"])
                          for call in message.get("tool_calls", []))
            if (len(calls) > 32 or any(not isinstance(call.id, str) or not call.id or not isinstance(call.name, str)
                                     or not call.name or not isinstance(call.arguments, str) for call in calls)
                    or len({call.id for call in calls}) != len(calls)):
                raise ModelError("invalid_tools")
            content = message.get("content")
            if content is not None and not isinstance(content, str):
                raise ModelError("invalid_response")
            return ModelResponse(content, calls, usage, finish)
        except httpx.TimeoutException as exc:
            raise ModelError("timeout") from exc
        except httpx.HTTPStatusError as exc:
            raise ModelError(f"http_{exc.response.status_code}") from exc
        except httpx.HTTPError as exc:
            raise ModelError("transport") from exc
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ModelError("invalid_response") from exc

    def _chunks(self, response, deadline):
        remaining_bytes = _MAX_RESPONSE_BYTES
        for chunk in response.iter_bytes():
            if self._cancelled is not None and self._cancelled.is_set():
                raise ModelError("cancelled")
            if time.monotonic() >= deadline:
                raise ModelError("timeout")
            remaining_bytes -= len(chunk)
            if remaining_bytes < 0:
                raise ModelError("response_too_large")
            yield chunk

    @staticmethod
    def _finish_reason(value):
        if value is None:
            return None
        return value if value in ("stop", "length", "tool_calls", "content_filter", "error") else "unknown"

    @staticmethod
    def _usage(value):
        if not isinstance(value, dict):
            return None
        usage = {key: item for key, item in value.items() if key in {"prompt_tokens", "completion_tokens", "total_tokens"}
                 and type(item) is int and item >= 0}
        details = value.get("completion_tokens_details")
        if isinstance(details, dict) and type(details.get("reasoning_tokens")) is int and details["reasoning_tokens"] >= 0:
            usage["reasoning_tokens"] = details["reasoning_tokens"]
        return usage

    def _read_stream(self, response, deadline):
        """Adapt DB-GPT's merge_streaming_tool_calls to bounded SSE input."""
        calls: dict[int, dict[str, str]] = {}
        content: list[str] = []
        usage = None
        finish = None
        buffer = b""
        done = False
        for chunk in self._chunks(response, deadline):
            buffer += chunk
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                if not line.startswith(b"data:"):
                    continue
                raw = line[5:].strip()
                if raw == b"[DONE]":
                    done = True
                    break
                event = json.loads(raw)
                if event.get("error"):
                    raise ModelError("provider_stream_error")
                if isinstance(event.get("usage"), dict):
                    usage = self._usage(event["usage"])
                for choice in event.get("choices") or []:
                    if choice.get("index", 0) != 0:
                        continue
                    if choice.get("finish_reason") is not None:
                        finish = self._finish_reason(choice["finish_reason"])
                    delta = choice.get("delta") or {}
                    if isinstance(delta.get("content"), str):
                        content.append(delta["content"])
                    for fragment in delta.get("tool_calls") or []:
                        index = fragment["index"]
                        if type(index) is not int or not 0 <= index < 32:
                            raise ModelError("invalid_tool_index")
                        entry = calls.setdefault(index, {"id": "", "name": "", "arguments": ""})
                        function = fragment.get("function") or {}
                        if fragment.get("id"):
                            entry["id"] = fragment["id"]
                        if function.get("name"):
                            entry["name"] = function["name"]
                        entry["arguments"] += function.get("arguments") or ""
            if done:
                break
        if not done:
            raise ModelError("incomplete_stream")
        if finish not in (None, "stop", "tool_calls"):
            return ModelResponse(None, usage=usage, finish_reason=finish)
        if any(not item["id"] or not item["name"] for item in calls.values()):
            raise ModelError("incomplete_stream")
        tool_calls = tuple(ToolCall(**calls[index]) for index in sorted(calls))
        if len({call.id for call in tool_calls}) != len(tool_calls):
            raise ModelError("invalid_tool_ids")
        return ModelResponse("".join(content) or None, tool_calls, usage, finish)


class ScriptedGateway:
    def __init__(self, responses: list[ModelResponse]):
        self._responses = iter(responses)
        self.requests: list[tuple[list, list]] = []

    def complete(self, messages, tools, *, timeout):
        self.requests.append((list(messages), list(tools)))
        try:
            return next(self._responses)
        except StopIteration as exc:
            raise ModelError("script_exhausted") from exc
