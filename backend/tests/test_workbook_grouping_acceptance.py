"""Governed workbook execution against the five-alert supervisor fixture."""
import json
from io import BytesIO

import pytest
from httpx import ASGITransport, AsyncClient
from openpyxl import Workbook

from app.agent.gateway import ModelResponse, ScriptedGateway, ToolCall
from app.grouping import _compare_outcome
from app.main import create_app
from tests.test_supervisor_workflow import alerts, draft, headers


def workbook(fields):
    sheetbook = Workbook(write_only=True)
    sheet = sheetbook.create_sheet('Requirements')
    sheet.append(list(fields))
    sheet.append(list(fields.values()))
    output = BytesIO()
    sheetbook.save(output)
    return output.getvalue()


def test_expected_partitions_distinguish_a_regrouping_with_identical_totals():
    outcome = {'grouped': 4, 'groups': [{'members': [{'value': value} for value in group]}
                                       for group in [[2, 3], [4, 5]]]}
    fields = {'expected_groups': '2', 'expected_grouped_alerts': '4',
              'expected_alert_ids': '2,3,4,5', 'expected_alert_groups': '[[2,4],[3,5]]'}
    comparison = _compare_outcome(fields, outcome)
    assert comparison['status'] == 'mismatch'
    assert comparison['checks']['expected_alert_ids']['match']
    assert comparison['checks']['expected_alert_groups']['missing'] == [[2, 4], [3, 5]]
    assert comparison['checks']['expected_alert_groups']['extra'] == [[2, 3], [4, 5]]


@pytest.mark.asyncio
@pytest.mark.parametrize('fuzzy', [False, True], ids=['threshold', 'fuzzy'])
async def test_workbook_rule_review_and_exact_population(alerts, seed, fuzzy):
    source = f'/api/sources/{seed.source_active}'
    fields = {'Grouping ID': 'PAT', 'Natural Language Grouping Rule': 'Group qualified alerts by account and severity.',
              'Quantitative Attribute': 'amount', 'Expected Alert Groups': '[[2,3],[4,5]]',
              'Expected Grouped Alerts': 4, 'Expected Groups': 2}
    specification = {**draft(), 'timestamp_column': 'ts', 'workbook_confirmed': True,
                     'rationale': 'Use the explicit conditions from the workbook for joint triage.'}
    if fuzzy:
        fields.update({'Membership Points': '[[50,0],[150,1]]', 'Membership Threshold': 0.5})
        specification['membership'] = {'column': 'amount', 'points': [[50, 0], [150, 1]], 'threshold': 0.5}
    else:
        fields.update({'Comparison': '>=', 'Threshold': 100})
        specification['eligibility'] = [{'column': 'amount', 'comparison': 'gte', 'equals': 100}]
    async with AsyncClient(transport=ASGITransport(app=create_app(alerts)), base_url='http://test',
                           headers=headers(seed)) as client:
        imported = await client.post('/api/rule-imports', content=workbook(fields), headers={
            'Content-Type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'})
        assert imported.status_code == 201, imported.text
        response = await client.post(source + '/grouping-rules', json={**specification,
            'import_id': imported.json()['id'], 'import_position': 1})
        assert response.status_code == 201, response.text
        path = f"/api/grouping-rules/{response.json()['id']}"
        result = await client.post(path + '/validate')
        assert result.status_code == 200, result.text
        validation = result.json()['validation']
        assert validation['expected_outcome']['status'] == 'match'
        assert validation['expected_outcome']['checks']['expected_alert_groups']['match'] is True
        policy = {'expected_version': 0, 'reviewers': [str(seed.alice)], 'approvers': [str(seed.bob)]}
        assert (await client.put(source + '/grouping-review-policy', json=policy)).status_code == 200
        assert (await client.post(path + '/submit', json={'reason': 'Workbook fixture checked'})).status_code == 200
        approval = {'approved': True, 'reason': 'Independently verified membership'}
        assert (await client.post(path + '/decision', json=approval)).status_code == 403
        assert (await client.post(path + '/decision', headers=headers(seed, 'bob'), json=approval)).status_code == 200
        full = (await client.post(path + '/runs')).json()
        assert [[m['value'] for m in group['members']] for group in full['groups']] == [[2, 3], [4, 5]]
        if fuzzy:
            assert [m['membership'] for m in full['groups'][0]['members']] == [0.5, 1.0]
            assert [(row['value'], row['membership']) for row in full['unmatched_records']] == [(1, 0)]
        ranged = (await client.post(path + '/runs', json={'start': '2026-11-02T00:00:00Z',
                                                        'end': '2026-11-05T00:00:00Z'})).json()
        assert [[m['value'] for m in group['members']] for group in ranged['groups']] == [[2, 3]]
        assert [m['value'] for m in ranged['unmatched_records']] == [4]


@pytest.mark.asyncio
async def test_unconfirmed_workbook_mapping_cannot_be_submitted(alerts, seed, monkeypatch):
    source = f'/api/sources/{seed.source_active}'
    fields = {'Grouping ID': 'PAT', 'Natural Language Grouping Rule': 'Group unusually large alerts.',
              'Quantitative Attribute': 'amount', 'Comparison': '>='}
    async with AsyncClient(transport=ASGITransport(app=create_app(alerts)), base_url='http://test',
                           headers=headers(seed)) as client:
        imported = await client.post('/api/rule-imports', content=workbook(fields), headers={
            'Content-Type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'})
        assert imported.status_code == 201, imported.text
        spec = {**draft(), 'import_id': imported.json()['id'], 'import_position': 1,
                'eligibility': [{'column': 'amount', 'comparison': 'gte', 'equals': 100}], 'rationale': 'Tentative cutoff.'}
        gateway = ScriptedGateway([ModelResponse(None, (ToolCall('preview', 'propose_grouping_rule', json.dumps({
            'source_id': str(seed.source_active), 'draft': spec})),)), ModelResponse('What threshold should we use?')])
        monkeypatch.setattr('app.routes.conversations.OpenRouterGateway', lambda *args, **kwargs: gateway)
        chat = (await client.post('/api/conversations', json={'title': 'Clarify threshold'})).json()['id']
        preview = await client.post(f'/api/conversations/{chat}/turns', json={
            'message': 'Preview the imported grouping rule.', 'source_id': str(seed.source_active)})
        assert preview.status_code == 200, preview.text
        assert not any('rule_proposal' in event for event in preview.json()['events'])
        denied = await client.post(source + '/grouping-rules', json={**spec, 'workbook_confirmed': True})
        assert denied.status_code == 422 and 'clarify' in denied.text.lower()
        saved = await client.post(source + '/grouping-rules', json=spec)
        assert saved.status_code == 201, saved.text
        path = f"/api/grouping-rules/{saved.json()['id']}"
        assert (await client.post(path + '/validate')).status_code == 200
        result = await client.post(path + '/submit', json={'reason': 'Try tentative mapping'})
        assert result.status_code == 422 and 'confirm the workbook mapping' in result.text
        assert (await client.post(path + '/runs')).status_code == 409
