import json
import time
from uuid import uuid4

import httpx
import pytest
from pydantic import BaseModel, ConfigDict

from app.agent.database_tools import ClarificationArguments
from app.agent.gateway import ModelError, ModelResponse, OpenRouterGateway, ScriptedGateway, ToolCall
from app.agent.runtime import AgentRuntime, Tool, ToolRegistry
from app.contracts.enums import AuthKind, Role
from app.contracts.errors import AppError, ErrorCode
from app.contracts.scope import RequestScope


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: int


def scope():
    return RequestScope(user_id=uuid4(), workspace_id=uuid4(), roles=frozenset({Role.MEMBER}), auth_kind=AuthKind.FIXTURE)


def test_multiple_calls_observations_and_followup_decision():
    seen = []
    registry = ToolRegistry()
    registry.register(Tool("double", "Double an integer", Args,
                           lambda _scope, args, _deadline: seen.append(args.value) or {"result": args.value * 2},
                           lambda _scope: True))
    gateway = ScriptedGateway([ModelResponse(None, (ToolCall("1", "double", '{"value":2}'),
                                                    ToolCall("2", "double", '{"value":3}'))),
                               ModelResponse("The values are 4 and 6.")])
    result = AgentRuntime(gateway, registry).run(scope(), [{"role": "user", "content": "Calculate"}], deadline=time.monotonic()+5)
    assert result.status == "complete" and seen == [2, 3]
    assert [json.loads(m["content"])["result"] for m in gateway.requests[1][0] if m["role"] == "tool"] == [4, 6]


def test_completed_action_checkpoint_recovers_partial_batch_and_skips_duplicates():
    registry = ToolRegistry()
    seen = []
    saved = []
    registry.register(Tool("execute_sql", "Query", Args,
        lambda _s, args, _d: seen.append(args.value) or {"actual": args.value}, lambda _: True, source_execution=True))
    gateway = ScriptedGateway([ModelResponse(None, (ToolCall("one", "execute_sql", '{"value":1}'),
                                                    ToolCall("two", "execute_sql", '{"value":2}')))])
    class Interrupted(Exception):
        pass
    def checkpoint(state):
        saved.append(json.loads(json.dumps(state)))
        raise Interrupted()
    with pytest.raises(Interrupted):
        AgentRuntime(gateway, registry).run(scope(), [{"role": "user", "content": "Investigate"}],
            deadline=time.monotonic() + 5, checkpoint=checkpoint)
    assert seen == [1] and saved[0]["unfinished_actions"] == ["execute_sql"]
    resumed = ScriptedGateway([ModelResponse(None, (ToolCall("repeat", "execute_sql", '{"value":1}'),
        ToolCall("new", "execute_sql", '{"value":2}'))), ModelResponse("Both observations verified.")])
    result = AgentRuntime(resumed, registry).run(scope(), [], deadline=time.monotonic() + 5, resume=saved[0])
    assert result.status == "complete" and seen == [1, 2]
    assert any(event["type"] == "tool_reused" for event in result.events)
    assert len([call for message in resumed.requests[0][0] for call in message.get("tool_calls", [])]) == 1


def test_invalid_and_unauthorized_tools_cannot_execute():
    calls = []
    registry = ToolRegistry()
    registry.register(Tool("secret", "restricted", Args, lambda *_: calls.append(1), lambda _: False))
    registry.register(Tool("allowed", "allowed", Args, lambda *_: calls.append(2), lambda _: True))
    gateway = ScriptedGateway([ModelResponse(None, (ToolCall("1", "secret", '{"value":1}'),
                                                    ToolCall("2", "allowed", '{"value":1,"extra":2}'))),
                               ModelResponse("Done")])
    result = AgentRuntime(gateway, registry).run(scope(), [], deadline=time.monotonic()+5)
    assert result.status == "complete" and not calls
    assert "secret" not in str(gateway.requests[0][1])


def test_budget_stops_before_tool_execution():
    registry = ToolRegistry()
    calls = []
    registry.register(Tool("x", "x", Args, lambda *_: calls.append(1), lambda _: True))
    gateway = ScriptedGateway([ModelResponse(None, (ToolCall("1", "x", '{"value":1}'), ToolCall("2", "x", '{"value":2}')))])
    result = AgentRuntime(gateway, registry, max_tool_calls=1).run(scope(), [], deadline=time.monotonic()+5)
    assert result.status == "budget_exceeded" and not calls


def test_clarification_ends_turn_before_a_parallel_source_execution():
    seen = []
    registry = ToolRegistry()
    registry.register(Tool("request_clarification", "Ask one question.", ClarificationArguments,
                           lambda _scope, args, _deadline: args.question, lambda _scope: True))
    registry.register(Tool("execute_sql", "Query", Args, lambda *_: seen.append(True), lambda _scope: True))
    gateway = ScriptedGateway([ModelResponse(None, (
        ToolCall("1", "execute_sql", '{"value":2}'),
        ToolCall("2", "request_clarification", '{"question":"Which calendar defines the reporting period?"}'),
    ))])
    result = AgentRuntime(gateway, registry).run(scope(), [{"role": "user", "content": "Compare both periods."}],
                                                 deadline=time.monotonic() + 5)
    assert result.status == "complete" and not seen
    assert result.content == "Which calendar defines the reporting period?"
    assert result.events[-1] == {"type": "clarification_requested"}


def test_sql_syntax_repair_respects_turn_limit():
    query_attempts = []
    registry = ToolRegistry()

    def invalid(_scope, args, _deadline):
        query_attempts.append(args.value)
        raise AppError(ErrorCode.SQL_SYNTAX, "query syntax failed")

    registry.register(Tool("execute_sql", "Query", Args, invalid, lambda _scope: True, source_execution=True))
    gateway = ScriptedGateway([*(ModelResponse(None, (ToolCall(str(index), "execute_sql", json.dumps({"value": index})),))
        for index in (1, 2, 3)), ModelResponse("I could not verify the result.")])
    result = AgentRuntime(gateway, registry, max_sql_repairs=1).run(scope(), [{"role": "user", "content": "Query"}],
                                                                  deadline=time.monotonic() + 5)
    assert result.status == "complete" and query_attempts == [1, 2]
    observations = [json.loads(message["content"]) for message in result.messages if message["role"] == "tool"]
    assert observations[-1] == {"error": "SQL repair limit reached"}


def test_openrouter_native_response_is_normalized():
    def handler(request):
        assert request.headers["Authorization"] == "Bearer key"
        return httpx.Response(200, json={"choices": [{"message": {"content": None, "tool_calls": [
            {"id": "call-1", "function": {"name": "x", "arguments": "{}"}}]}}], "usage": {"total_tokens": 7}})
    gateway = OpenRouterGateway("key", "model", transport=httpx.MockTransport(handler))
    response = gateway.complete([], [], timeout=1)
    assert response.tool_calls[0].name == "x" and response.usage == {"total_tokens": 7}


def test_openrouter_budgets_non_streamed_input_and_rejects_malformed_tools():
    def oversized(_request):
        return httpx.Response(200, content=b" " * 2_097_153)

    with pytest.raises(ModelError, match="response_too_large"):
        OpenRouterGateway("key", "model", transport=httpx.MockTransport(oversized)).complete([], [], timeout=1)

    def malformed(_request):
        return httpx.Response(200, json={"choices": [{"message": {"tool_calls": [
            {"id": "first", "function": {"name": "lookup", "arguments": {"unwrapped": 1}}}]}}]})

    with pytest.raises(ModelError, match="invalid_tools"):
        OpenRouterGateway("key", "model", transport=httpx.MockTransport(malformed)).complete([], [], timeout=1)


def test_openrouter_retries_transient_provider_error():
    attempts = []
    def handler(request):
        attempts.append(1)
        if len(attempts) == 1:
            return httpx.Response(503)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})
    gateway = OpenRouterGateway("key", "model", transport=httpx.MockTransport(handler))
    assert gateway.complete([], [], timeout=3).content == "ok"
    assert len(attempts) == 2


def test_context_drops_entire_older_tool_round_and_preserves_current_instructions():
    gateway = ScriptedGateway([ModelResponse("Ready")])
    messages = [
        {"role": "system", "content": "Use verified evidence."},
        {"role": "user", "content": "Old question"},
        {"role": "assistant", "tool_calls": [{"id": "old"}]},
        {"role": "tool", "tool_call_id": "old", "content": "界" * 300},
        {"role": "user", "content": "New question"},
    ]
    runtime = AgentRuntime(gateway, ToolRegistry(), max_input_tokens=100)
    result = runtime.run(scope(), messages, deadline=time.monotonic() + 5)
    assert result.status == "complete"
    assert gateway.requests[0][0] == [messages[0], messages[-1]]
    assert result.events[0] == {"type": "context_compacted", "omitted_messages": 3}


def test_compacted_context_preserves_evidence_reference_within_budget():
    gateway = ScriptedGateway([ModelResponse("Ready")])
    messages = [{"role": "system", "content": "Verify evidence with tools."},
                {"role": "user", "content": "Earlier question"},
                {"role": "assistant", "content": "界" * 1500},
                {"role": "user", "content": "Continue from my earlier results"}]
    result = AgentRuntime(gateway, ToolRegistry(), max_input_tokens=1000).run(scope(), messages,
        deadline=time.monotonic() + 5, evidence_refs=[{"artifact_id": "verified-reference"}])
    sent = gateway.requests[0][0]
    assert sent[0] == messages[0] and sent[-1] == messages[-1]
    assert sent[1]["role"] == "assistant" and "verified-reference" in sent[1]["content"]
    assert result.events[0]["omitted_messages"] == 2


def test_current_investigation_context_compacts_observations_with_evidence():
    from app.agent.context import fit_context
    messages = [{"role": "system", "content": "Use evidence"}, {"role": "user", "content": "Compare results"}]
    for index in range(3):
        messages.extend([{"role": "assistant", "tool_calls": [{"id": str(index)}]},
            {"role": "tool", "tool_call_id": str(index), "content": json.dumps({
                "artifact_id": f"evidence-{index}", "row_count": 1, "rows": [["x" * 3000]]})}])
    packed = fit_context(messages, [], 500)
    assert packed is not None
    context, omitted, _ = packed
    assert omitted > 0 and messages[1] in context and "evidence-2" in str(context)
    calls = [call["id"] for message in context for call in message.get("tool_calls", [])]
    assert calls == [message["tool_call_id"] for message in context if message["role"] == "tool"]


def test_openrouter_reconstructs_interleaved_streamed_tool_calls():
    events = [
        {"choices": [{"delta": {"tool_calls": [
            {"index": 1, "id": "second", "function": {"name": "count", "arguments": '{"value":'}},
            {"index": 0, "id": "first", "function": {"name": "describe", "arguments": '{"table":'}},
        ]}}]},
        {"choices": [{"delta": {"tool_calls": [
            {"index": 0, "function": {"arguments": '"artists"}'}},
            {"index": 1, "function": {"arguments": '2}'}},
        ]}}]},
        {"choices": [], "usage": {"total_tokens": 21}},
    ]
    body = "".join(f"data: {json.dumps(event)}\r\n\r\n" for event in events) + "data: [DONE]\r\n\r\n"

    def handler(request):
        assert json.loads(request.content)["stream"] is True
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=body)

    gateway = OpenRouterGateway("key", "model", stream=True, transport=httpx.MockTransport(handler))
    response = gateway.complete([], [], timeout=1)
    assert [(call.name, json.loads(call.arguments)) for call in response.tool_calls] == [
        ("describe", {"table": "artists"}), ("count", {"value": 2}),
    ]
    assert response.usage == {"total_tokens": 21}


def test_budget_exhaustion_withholds_tools_and_allows_final_synthesis():
    calls = []
    registry = ToolRegistry()
    registry.register(Tool("x", "x", Args, lambda _s, a, _d: calls.append(a.value) or {"v": a.value}, lambda _: True))
    gateway = ScriptedGateway([
        ModelResponse(None, (ToolCall("1", "x", '{"value":1}'),)),
        ModelResponse("Synthesized from verified result 1."),
    ])
    result = AgentRuntime(gateway, registry, max_tool_calls=1).run(
        scope(), [{"role": "system", "content": "Base prompt."}, {"role": "user", "content": "Go"}],
        deadline=time.monotonic() + 5,
    )
    assert result.status == "complete" and calls == [1]
    assert result.content == "Synthesized from verified result 1."
    assert gateway.requests[1][1] == []
    assert "Tool call budget reached" in gateway.requests[1][0][0]["content"]


def test_source_execution_limit_withholds_source_tools_without_aborting():
    calls = []
    registry = ToolRegistry()
    registry.register(Tool("meta", "meta", Args, lambda _s, a, _d: {"m": a.value}, lambda _: True))
    registry.register(Tool("sql", "sql", Args, lambda _s, a, _d: calls.append(a.value) or {"r": a.value},
                           lambda _: True, source_execution=True))
    gateway = ScriptedGateway([
        ModelResponse(None, (ToolCall("1", "sql", '{"value":1}'), ToolCall("2", "sql", '{"value":2}'))),
        ModelResponse("Final answer from query 1."),
    ])
    result = AgentRuntime(gateway, registry, max_source_executions=1).run(
        scope(), [{"role": "user", "content": "Go"}], deadline=time.monotonic() + 5,
    )
    assert result.status == "complete" and calls == [1]
    observations = [json.loads(m["content"]) for m in result.messages if m["role"] == "tool"]
    assert observations == [{"r": 1}, {"error": "source execution limit reached"}]
    offered_names = [tool["function"]["name"] for tool in gateway.requests[1][1]]
    assert offered_names == ["meta"]
