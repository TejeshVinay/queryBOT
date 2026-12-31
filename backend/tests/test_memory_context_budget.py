import time

from app.agent.gateway import ModelResponse, ScriptedGateway
from app.agent.runtime import AgentRuntime, ToolRegistry
from app.contracts.enums import AuthKind, Role
from app.contracts.scope import RequestScope
from uuid import uuid4


def test_large_optional_memory_does_not_displace_current_objective():
    scope = RequestScope(user_id=uuid4(), workspace_id=uuid4(), roles=frozenset({Role.OWNER}), auth_kind=AuthKind.FIXTURE)
    provider = ScriptedGateway([ModelResponse('Ready')])
    runtime = AgentRuntime(provider, ToolRegistry(), track_state=True, max_input_tokens=650)
    result = runtime.run(scope, [{'role': 'system', 'content': 'Analyze only authorized data.'},
                                 {'role': 'user', 'content': 'Count the alerts.'}],
                         deadline=time.monotonic() + 3, initial_state={'filters': ['Region A']},
                         extra_context=lambda _: [{'definition': 'x' * 4000}])
    assert result.status == 'complete'
    messages, _ = provider.requests[0]
    assert any(message['content'] == 'Count the alerts.' for message in messages)
    assert any('Region A' in message['content'] for message in messages)
    assert not any('x' * 100 in message['content'] for message in messages)
