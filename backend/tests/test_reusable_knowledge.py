from app.agent.discoveries import observation_properties


def test_top_values_are_not_an_exhaustive_business_definition():
    result = observation_properties({'kind': 'categorical_values', 'table': 'alerts', 'column': 'status', 'limit': 2},
                                    False, [('Y', 5), ('N', 4)])
    assert result['completeness'] == 'bounded_top_values'
    assert result['scope']['table'] == 'alerts'
    assert result['scope']['column'] == 'status'


def test_join_validation_with_overlap_retains_observed_cardinality():
    result = observation_properties({'kind': 'join_validation', 'left': {'table': 'alerts'},
                                     'right': {'table': 'transactions'}}, False,
                                    [(12, 8, 11, 8, 8, 8, 7, 10, 7, 10, 3, 1)])
    assert result['observed_cardinality'] == 'many_to_one'
    assert result['scope']['right']['table'] == 'transactions'
