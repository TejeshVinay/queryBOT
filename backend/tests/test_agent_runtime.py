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


def test_quality_review_can_request_another_calculation():
    class Query(BaseModel):
        model_config = ConfigDict(extra="forbid")
        sql: str

    def execute(_scope, args, _deadline):
        return {"artifact_id": args.sql, "columns": ["revenue"], "rows": [[10]], "row_count": 1}

    registry = ToolRegistry()
    registry.register(Tool("execute_sql", "Query", Query, execute, lambda _: True, source_execution=True))
    gateway = ScriptedGateway([
        ModelResponse(None, (ToolCall("1", "execute_sql", '{"sql":"select revenue from sales"}'),)),
        ModelResponse("Revenue is 10."),
        ModelResponse("The requested total reconciliation is missing."),
        ModelResponse(None, (ToolCall("2", "execute_sql", '{"sql":"select sum(revenue) from sales"}'),)),
        ModelResponse("Revenue is 10 and reconciles to the total of 10."),
        ModelResponse("PASS"),
    ])
    result = AgentRuntime(gateway, registry, track_state=True, quality=True).run(
        scope(), [{"role": "user", "content": "Show revenue and reconcile the total."}], deadline=time.monotonic() + 5)
    assert result.status == "complete"
    assert result.state["semantic_review"] == "passed"
    assert [event.get("status") for event in result.events if event.get("name") == "semantic_review"
            and event["type"] == "tool_result"] == ["error", "success"]
    assert len(result.state["evidence_refs"]) == 2


def test_source_switch_clears_previous_investigation_scope():
    class SourceArgs(BaseModel):
        model_config = ConfigDict(extra="forbid")
        source_id: str

    registry = ToolRegistry()
    registry.register(Tool("measure", "Measure source rows", SourceArgs, lambda *_: {"rows": [[1]]}, lambda _: True))
    gateway = ScriptedGateway([ModelResponse(None, (ToolCall("1", "measure", '{"source_id":"second"}'),)),
                               ModelResponse("Measured the second source.")])
    contexts = []
    result = AgentRuntime(gateway, registry, track_state=True).run(scope(), [{"role": "user", "content": "Measure"}],
        deadline=time.monotonic() + 5, initial_state={"active_source_id": "first", "population": "prior rows",
            "prior_evidence_refs": ["old"], "prior_scope": {"grain": "prior grain"}},
        extra_context=lambda state: contexts.append(dict(state)) or [])
    assert result.state["active_source_id"] == "second"
    assert not ({"population", "prior_evidence_refs", "prior_scope"} & contexts[-1].keys())


@pytest.mark.parametrize("stream", [False, True])
def test_provider_length_final_is_not_completed(stream):
    choice = {"index": 0, "finish_reason": "length",
              "delta" if stream else "message": {"content": "Incomplete heading ("}}
    if stream:
        response = httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  text=f"data: {json.dumps({'choices': [choice]})}\n\ndata: [DONE]\n\n")
    else:
        response = httpx.Response(200, json={"choices": [choice]})
    gateway = OpenRouterGateway("test", "test", stream=stream,
                                transport=httpx.MockTransport(lambda _: response))
    result = AgentRuntime(gateway, ToolRegistry()).run(scope(), [{"role": "user", "content": "Analyze"}],
                                                       deadline=time.monotonic() + 5)
    assert result.status == "incomplete" and result.content is None


def test_empty_answer_is_not_completed():
    result = AgentRuntime(ScriptedGateway([ModelResponse("  ")]), ToolRegistry()).run(
        scope(), [], deadline=time.monotonic() + 5)
    assert result.status == "incomplete" and result.content is None


def test_weighted_source_action_does_not_exceed_remaining_budget():
    registry = ToolRegistry()
    executed = []
    registry.register(Tool("preview", "Preview population variants", Args,
                           lambda *_: executed.append(True), lambda _: True,
                           source_execution=True, source_cost=lambda args: args.value))
    gateway = ScriptedGateway([ModelResponse(None, (ToolCall("1", "preview", '{"value":2}'),)),
                               ModelResponse("No preview was executed.")])
    result = AgentRuntime(gateway, registry, max_source_executions=1).run(
        scope(), [], deadline=time.monotonic() + 5)
    assert not executed
    assert result.state["remaining"]["source_executions"] == 1
    assert any(event.get("code") == ErrorCode.QUERY_CAP for event in result.events)


def test_grouping_can_preview_when_exploration_spends_its_source_allowance():
    registry = ToolRegistry()
    actions = []
    for name in ("execute_sql", "propose_grouping_rule"):
        registry.register(Tool(name, name, Args,
                               lambda _, args, __, name=name: actions.append((name, args.value)) or {"artifact_id": "a"},
                               lambda _: True, source_execution=True))
    gateway = ScriptedGateway([
        ModelResponse(None, (ToolCall("1", "execute_sql", '{"value":1}'), ToolCall("2", "execute_sql", '{"value":2}'))),
        ModelResponse(None, (ToolCall("3", "propose_grouping_rule", '{"value":3}'),)),
        ModelResponse("Review the candidate."),
    ])
    AgentRuntime(gateway, registry, track_state=True, max_source_executions=2).run(
        scope(), [{"role": "user", "content": "Discover related alerts and propose a grouping rule."}],
        deadline=time.monotonic() + 5)
    assert actions == [("execute_sql", 1), ("propose_grouping_rule", 3)]


def test_failed_source_actions_do_not_yield_a_successful_investigation():
    registry = ToolRegistry()
    def unavailable(*_):
        raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "Unavailable")
    registry.register(Tool("measure", "Measure", Args, unavailable, lambda _: True, source_execution=True))
    gateway = ScriptedGateway([ModelResponse(None, (ToolCall("1", "measure", '{"value":1}'),)),
                               ModelResponse("The measurement is 42.")])
    result = AgentRuntime(gateway, registry).run(scope(), [], deadline=time.monotonic() + 5)
    assert result.status == "incomplete" and result.content is None


def test_failed_synthesis_checkpoints_all_spent_model_decisions():
    from copy import deepcopy

    registry = ToolRegistry()
    registry.register(Tool("measure", "Measure", Args,
                           lambda *_: {"artifact_id": "sample"}, lambda _: True))
    truncated = ModelResponse("Fragment", usage={"total_tokens": 2000}, finish_reason="length")
    gateway = ScriptedGateway([ModelResponse(None, (ToolCall("1", "measure", '{"value":1}'),)),
                               truncated, truncated])
    saves = []
    result = AgentRuntime(gateway, registry).run(scope(), [], deadline=time.monotonic() + 5,
                                                 checkpoint=lambda state: saves.append(deepcopy(state)))
    assert result.status == "incomplete"
    assert saves[-1]["decisions_used"] == 3
    assert saves[-1]["tokens_used"] >= 4000
    assert all(item.get("content") != "Fragment" for item in saves[-1]["messages"])


def test_near_token_limit_reserves_a_tool_free_summary():
    registry = ToolRegistry()
    registry.register(Tool("measure", "Measure the population " * 75, Args,
                           lambda *_: {"artifact_id": "sample", "count": 4}, lambda _: True))
    gateway = ScriptedGateway([
        ModelResponse(None, (ToolCall("measure", "measure", '{"value":1}'),), {"total_tokens": 4450}),
        ModelResponse("Measured four; remaining hypotheses were not tested."),
    ])
    result = AgentRuntime(gateway, registry, max_total_tokens=5200, synthesis_output_tokens=256).run(
        scope(), [{"role": "user", "content": "Measure"}], deadline=time.monotonic() + 5)
    assert result.status == "complete"
    assert result.state["termination_reason"] == "budget_synthesis"
    assert gateway.requests[1][1] == []


def test_invalid_tool_arguments_offer_safe_repair_and_deduplicate():
    registry = ToolRegistry()
    registry.register(Tool("measure", "Measure the population", Args, lambda *_: 4, lambda _: True))
    argument = '{"value":"private invalid data"}'
    gateway = ScriptedGateway([
        ModelResponse(None, (ToolCall("first", "measure", argument), ToolCall("repeat", "measure", argument))),
        ModelResponse("No measurement could be verified."),
    ])
    AgentRuntime(gateway, registry).run(scope(), [], deadline=time.monotonic() + 5)
    errors = [json.loads(item["content"]) for item in gateway.requests[1][0] if item["role"] == "tool"]
    assert errors[0]["details"] == [{"field": ["value"], "type": "int_type"}]
    assert "private invalid data" not in json.dumps(errors[0])
    assert errors[1]["error"] == "identical failed action; revise arguments or strategy"


def test_old_artifact_observation_compacts_before_hitting_context_limit():
    from app.agent.context import fit_context

    payload = json.dumps({"artifact_id": "saved", "row_count": 80, "rows": [["x" * 600]] * 3})
    old = {"role": "tool", "tool_call_id": "old", "content": payload}
    recent = {"role": "tool", "tool_call_id": "new", "content": payload}
    result = fit_context([{"role": "user", "content": "Analyze"},
                          {"role": "assistant", "tool_calls": [{"id": "old"}]}, old,
                          {"role": "assistant", "tool_calls": [{"id": "new"}]}, recent], [], 10000)
    assert result is not None
    fitted, _, _ = result
    assert json.loads(fitted[2]["content"])["artifact_id"] == "saved"
    assert len(fitted[2]["content"]) < len(payload)
    assert fitted[4] == recent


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
