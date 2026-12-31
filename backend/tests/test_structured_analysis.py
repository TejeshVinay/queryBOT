import json

import pytest

from app.structured_analysis import analyze


def test_profile_distinguishes_nulls_duplicates_and_robust_outliers():
    rows = [[1, "A"], [1, "A"], [1, "B"], [1, None], [99, "B"]]
    result = analyze("profile", rows, ["amount", "category"], {})
    assert result["duplicate_rows"] == 1
    assert result["columns"]["category"]["null_rate"] == 0.2
    assert result["columns"]["amount"]["numeric"]["outlier_count"] == 1


def test_numeric_comparison_reports_direction_and_omits_invalid_pairs():
    result = analyze("compare", [["a", 4], ["a", 5], ["a", None], ["b", 1], ["b", 2]],
                     ["group", "value"], {"group_column": "group", "value_column": "value",
                                           "group_a": "a", "group_b": "b"})
    assert result["cliffs_delta"] == 1
    assert result["ks_distance"] == 1
    assert result["excluded_rows"] == 1


def test_categorical_comparison_reports_fisher_for_small_2x2():
    result = analyze("compare", [["a", "X"], ["a", "X"], ["b", "Y"], ["b", "Y"]], ["group", "value"],
                     {"kind": "categorical", "group_column": "group", "value_column": "value",
                      "group_a": "a", "group_b": "b"})
    assert result["cramers_v"] == 1
    assert result["p_value"] == pytest.approx(1 / 3)
    assert result["category_comparison"][0]["share_difference"] == 1


def test_numeric_association_ranks_ties_and_reports_degenerate_input():
    params = {"x": "x", "y": "y"}
    result = analyze("associate", [[1, 4], [1, 4], [2, 2], [3, 1]], ["x", "y"], params)
    assert result["spearman"] == pytest.approx(-1)
    assert analyze("associate", [[1, 4], [1, 5]], ["x", "y"], params)["pearson"] is None


def test_patterns_return_support_and_rule_metrics_for_explicit_numeric_bins():
    rows = [["x", 10], ["x", 11], ["x", 0], ["y", 1]]
    result = analyze("frequent_patterns", rows, ["kind", "value"],
                     {"features": ["kind", "value"], "numeric_bins": {"value": [5]}, "min_support": 0.5})
    pair, = [pattern for pattern in result["patterns"] if len(pattern["conditions"]) == 2]
    assert pair["support"] == 0.5
    assert {round(rule["confidence"], 6) for rule in pair["rules"]} == {0.666667, 1}
    assert pair["rules"][0]["lift"] == pytest.approx(4 / 3)


def test_discovered_numeric_ranges_can_be_scored_on_a_temporal_holdout():
    source = [[0], [5], [8]]
    found = analyze("frequent_patterns", source, ["value"], {"features": ["value"], "numeric_bins": {"value": [5]}})
    result = analyze("validate_holdout", [["2026-01-01", 7], ["2026-01-02T01:00:00+01:00", 5],
                                          ["2026-01-02", 4], [None, 8]], ["time", "value"],
                     {"time_column": "time", "cutoff": "2026-01-02T00:00:00Z",
                      "conditions": found["patterns"][0]["conditions"]})
    assert result["development"]["coverage"] == 1
    assert result["holdout"]["coverage"] == 0.5
    assert result["unpartitioned_rows"] == 1
    assert result["pairwise_accuracy"] is None


def test_cluster_returns_separate_profiles_without_exposing_identifier_values():
    result = analyze("cluster", [["x", 0], ["y", 1], ["z", 10], ["w", 11]], ["id", "value"],
                     {"features": ["value"], "k": 2})
    assert sorted(group["features"]["value"]["mean"] for group in result["clusters"]) == [0.5, 10.5]
    with pytest.raises(ValueError):
        analyze("cluster", [[1], [2]], ["id"], {"features": ["id"], "k": 2})


def test_mixed_clustering_profiles_enriched_categories_and_excludes_outcomes():
    rows = [["a", 1, "approved"], ["a", 2, "rejected"], ["b", 10, "approved"], ["b", 11, "approved"]]
    columns = ["category", "amount", "review_status"]
    params = {"features": ["category", "amount"], "categorical_features": ["category"],
              "outcome_columns": ["review_status"], "k": 2}
    result = analyze("cluster", rows, columns, params)
    assert sorted(group["count"] for group in result["clusters"]) == [2, 2]
    assert all(group["features"]["category"]["categories"][0]["lift"] == 2 for group in result["clusters"])
    assert all("review_status" not in group["features"] for group in result["clusters"])
    with pytest.raises(ValueError):
        analyze("cluster", rows, columns, {**params, "features": ["review_status", "amount"]})


def test_sequences_do_not_infer_order_for_tied_events_or_span_sessions():
    rows = [["x", "2026-01-01T00:05:00Z", "B"], ["x", "2026-01-01T00:00:00Z", "A"],
            ["x", "2026-01-01T00:05:00Z", "C"], ["x", "2026-01-01T01:00:00Z", "A"],
            ["x", "2026-01-01T01:01:00Z", "B"], ["x", None, "Z"]]
    result = analyze("sequences", rows, ["entity", "time", "event"],
                     {"entity_column": "entity", "time_column": "time", "event_column": "event",
                      "session_gap_seconds": 600})
    assert result["session_count"] == 2
    assert result["ambiguous_timestamp_groups"] == 1
    assert [(p["events"], p["count"]) for p in result["patterns"]] == [(["A", "B"], 1)]


def test_candidate_links_do_not_publish_transitive_components_as_groups():
    rows = [["x", " USD ", 5], ["x", "usd", 6], ["x", "USD", 7], ["y", "usd", 6]]
    result = analyze("candidate_links", rows, ["block", "currency", "amount"],
                     {"block_columns": ["block"], "match_columns": ["currency"], "normalize_text": True,
                      "numeric_tolerances": {"amount": 1}})
    assert result["pairs"] == [[0, 1], [1, 2]]
    assert result["groups"] == []
    assert result["rejected_components"]["incomplete_pairwise_compatibility"] == 1


def test_candidate_links_skip_oversized_blocks_and_do_not_merge_transactions():
    rows = [["overflow", "same"]] * 3 + [["T1", "same"], ["T2", "same"], ["T1", "same"], ["T2", "same"]]
    result = analyze("candidate_links", rows, ["transaction", "class"],
                     {"block_columns": ["transaction"], "match_columns": ["class"], "max_block_size": 2})
    assert result["groups"] == [[3, 5], [4, 6]]
    assert result["oversized_block_rows"] == 3
    assert result["blocked_pair_comparisons"] == 2


def test_holdout_scores_only_reviewed_pairs_from_the_independent_partition():
    rows = [["train", 9, None, None], ["test", 9, "p", "t"], ["test", 9, "p", "f"],
            ["test", 9, None, "t"], ["test", 9, "p", None], ["test", 1, "q", "q"]]
    result = analyze("validate_holdout", rows, ["split", "value", "predicted", "truth"],
                     {"partition_column": "split", "development_value": "train", "holdout_value": "test",
                      "conditions": [{"column": "value", "op": "ge", "value": 5}],
                      "predicted_group_column": "predicted", "reviewed_group_column": "truth"})
    assert result["holdout"]["coverage"] == 0.8
    assert result["pairwise_accuracy"]["reviewed_rows"] == 4
    assert result["pairwise_accuracy"]["false_merge_pairs"] == 1
    assert result["pairwise_accuracy"]["false_split_pairs"] == 1


def test_rejects_unknown_columns_and_parameters_and_produces_json_safe_metrics():
    with pytest.raises(ValueError):
        analyze("associate", [], ["a"], {"x": "a", "y": "missing"})
    with pytest.raises(ValueError):
        analyze("profile", [], ["a"], {"unrecognized": True})
    json.dumps(analyze("profile", [[float("inf")], [None], [1e308]], ["a"], {}), allow_nan=False)
