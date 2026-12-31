"""Bounded, deterministic analysis of already-authorized, materialized rows.

No I/O, generated code, inference of business approval, or unseeded randomness.
Evidence row positions are zero-based and local to the supplied rows. The caller
owns sampling, source evidence, runtime isolation, redaction, and persistence.
"""

from __future__ import annotations

import math
import re
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from itertools import combinations
from operator import ge, gt, le, lt
from typing import Literal, NotRequired, TypedDict, get_args

AnalysisOperation = Literal[
    "profile", "compare", "associate", "frequent_patterns", "cluster", "sequences",
    "candidate_links", "validate_holdout",
]
ANALYSIS_OPERATIONS = get_args(AnalysisOperation)
Scalar = str | int | float | bool | None
Kind = Literal["numeric", "categorical"]


class ProfileParameters(TypedDict, total=False):
    features: list[str]
    identifier_columns: list[str]
    outcome_columns: list[str]
    relationship_columns: list[str]
    limit: int


class CompareParameters(TypedDict):
    group_column: str
    value_column: str
    group_a: Scalar
    group_b: Scalar
    kind: NotRequired[Kind]
    max_categories: NotRequired[int]


class AssociateParameters(TypedDict):
    x: str
    y: str
    kind: NotRequired[Kind]
    max_categories: NotRequired[int]


class FrequentPatternsParameters(TypedDict):
    features: list[str]
    exclude_columns: NotRequired[list[str]]
    numeric_bins: NotRequired[dict[str, list[float]]]
    min_support: NotRequired[float]
    max_size: NotRequired[int]
    max_cardinality: NotRequired[int]
    limit: NotRequired[int]


class ClusterParameters(TypedDict):
    features: list[str]
    exclude_columns: NotRequired[list[str]]
    k: NotRequired[int]
    weights: NotRequired[dict[str, float]]
    fit_limit: NotRequired[int]
    categorical_features: NotRequired[list[str]]
    temporal_features: NotRequired[list[str]]
    outcome_columns: NotRequired[list[str]]
    max_categories: NotRequired[int]


class SequenceParameters(TypedDict):
    entity_column: str
    time_column: str
    event_column: str
    session_gap_seconds: NotRequired[float]
    sequence_length: NotRequired[int]
    limit: NotRequired[int]


class ScalarCondition(TypedDict):
    column: str
    op: Literal["eq", "ne", "lt", "le", "gt", "ge"]
    value: Scalar


class RangeCondition(TypedDict):
    column: str
    op: Literal["range"]
    lower_inclusive: float | None
    upper_exclusive: float | None


Condition = ScalarCondition | RangeCondition


class CandidateLinksParameters(TypedDict):
    block_columns: list[str]
    eligibility: NotRequired[list[Condition]]
    match_columns: NotRequired[list[str]]
    conflict_columns: NotRequired[list[str]]
    numeric_tolerances: NotRequired[dict[str, float]]
    normalize_text: NotRequired[bool]
    time_column: NotRequired[str]
    max_gap_seconds: NotRequired[float]
    identifier_column: NotRequired[str]
    max_block_size: NotRequired[int]
    max_group_size: NotRequired[int]
    limit: NotRequired[int]


class ValidateHoldoutParameters(TypedDict):
    conditions: list[Condition]
    eligibility: NotRequired[list[Condition]]
    partition_column: NotRequired[str]
    development_value: NotRequired[Scalar]
    holdout_value: NotRequired[Scalar]
    time_column: NotRequired[str]
    cutoff: NotRequired[str]
    predicted_group_column: NotRequired[str]
    reviewed_group_column: NotRequired[str]


ANALYSIS_PARAMETER_TYPES = dict(zip(ANALYSIS_OPERATIONS, (
    ProfileParameters, CompareParameters, AssociateParameters, FrequentPatternsParameters,
    ClusterParameters, SequenceParameters, CandidateLinksParameters, ValidateHoldoutParameters,
), strict=True))

MAX_ROWS = 20_000
MAX_COLUMNS = 128
_MAX_CELLS = 500_000
_MAX_TEXT = 4096
_MAX_TEXT_TOTAL = 4_000_000
_MISSING = object()
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def _scalar(value):
    if value is None or type(value) is bool:
        return value
    if type(value) is int and value.bit_length() <= 1024:
        return value
    if type(value) is float:
        return value if math.isfinite(value) else None
    if type(value) is str and len(value) <= _MAX_TEXT:
        return value
    raise ValueError("cells and scalar parameters must be bounded JSON scalars")


def _number(value):
    if type(value) is str:
        value = value.strip()
        if len(value) > 64 or not _NUMBER.fullmatch(value):
            return None
    elif type(value) not in (int, float):
        return None
    try:
        result = float(value)
    except (ValueError, OverflowError):
        return None
    # Bound second moments and pairwise differences without non-JSON infinities.
    return result if abs(result) <= 1e150 else None


def _key(value, normalize=False):
    if type(value) is str:
        return "text", value.strip().casefold() if normalize else value
    if type(value) is bool:
        return "bool", value
    return ("null", None) if value is None else ("number", value)


def _timestamp(value):
    if not isinstance(value, str) or not 10 <= len(value) <= 48:
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return (parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None
                else parsed.astimezone(timezone.utc))
    except (ValueError, OverflowError):
        return None


def _ratio(num, den):
    return num / den if den else None


class _Parameters:
    def __init__(self, operation, parameters, columns):
        schema = ANALYSIS_PARAMETER_TYPES[operation]
        if (not isinstance(parameters, dict) or len(parameters) > 16
                or parameters.keys() - schema.__annotations__.keys()):
            raise ValueError("unknown or invalid parameters for operation")
        self.data = parameters
        self.columns = dict(zip(columns, range(len(columns))))

    def get(self, name, default=_MISSING):
        if name not in self.data and default is _MISSING:
            raise ValueError(f"missing parameter: {name}")
        return self.data.get(name, default)

    def index(self, name):
        if not isinstance(name, str) or len(name) > 255 or name not in self.columns:
            raise ValueError("parameter references an unknown column")
        return self.columns[name]

    def col(self, name):
        return self.index(self.get(name))

    def cols(self, name, default=_MISSING, *, low=0, high=16):
        values = self.get(name, default)
        if not isinstance(values, list) or not low <= len(values) <= high:
            raise ValueError(f"invalid column list: {name}")
        indexes = [self.index(value) for value in values]
        if len(set(indexes)) != len(indexes):
            raise ValueError(f"duplicate columns: {name}")
        return indexes

    def bounded(self, name, default, low, high, *, integer=False):
        return _bounded(self.get(name, default), name, low, high, integer=integer)

    def enum(self, name, default, *allowed):
        value = self.get(name, default)
        if not isinstance(value, str) or value not in allowed:
            raise ValueError(f"invalid choice: {name}")
        return value

    def mapping(self, name, high=12):
        values = self.get(name, {})
        if not isinstance(values, dict) or len(values) > high:
            raise ValueError(f"invalid mapping: {name}")
        return {self.index(column): value for column, value in values.items()}

    def scalar(self, name):
        value = self.get(name)
        parsed = _scalar(value)
        if value is not None and parsed is None:
            raise ValueError(f"non-finite parameter: {name}")
        return parsed


def _bounded(value, name, low, high, *, integer=False):
    if type(value) not in ((int,) if integer else (int, float)) or not low <= value <= high:
        raise ValueError(f"parameter outside allowed range: {name}")
    return value


def _quantile(ordered, q):
    pos = (len(ordered) - 1) * q
    i = int(pos)
    return ordered[i] + (ordered[min(i + 1, len(ordered) - 1)] - ordered[i]) * (pos - i)


def _numeric_summary(values):
    if not values:
        return {"count": 0}
    ordered = sorted(values)
    n = len(ordered)
    mean = math.fsum(ordered) / n
    variance = math.fsum((value - mean) ** 2 for value in ordered) / n
    q1, median, q3 = (_quantile(ordered, q) for q in (.25, .5, .75))
    iqr = q3 - q1
    return {"count": n, "min": ordered[0], "max": ordered[-1], "mean": mean,
            "median": median, "variance": variance, "stddev": math.sqrt(variance),
            "quantiles": {"p05": _quantile(ordered, .05), "p25": q1, "p50": median,
                          "p75": q3, "p95": _quantile(ordered, .95)}, "iqr": iqr,
            "outlier_count": sum(value < q1 - 1.5 * iqr or value > q3 + 1.5 * iqr for value in ordered)}


def _profile(rows, columns, p):
    features = p.cols("features", list(columns), low=1, high=MAX_COLUMNS)
    ids = set(p.cols("identifier_columns", [], high=MAX_COLUMNS))
    outcomes = set(p.cols("outcome_columns", [], high=MAX_COLUMNS))
    relationships = set(p.cols("relationship_columns", [], high=MAX_COLUMNS))
    limit = p.bounded("limit", 10, 1, 25, integer=True)
    profiles, missing = {}, Counter()
    seen_rows, duplicates, duplicate_examples = set(), 0, []
    for i, row in enumerate(rows):
        keyed = tuple(map(_key, row))
        if keyed in seen_rows:
            duplicates += 1
            if len(duplicate_examples) < limit:
                duplicate_examples.append(i)
        seen_rows.add(keyed)
        missing[tuple(j for j in features if row[j] is None)] += 1
    for j in features:
        counts = Counter(_key(row[j]) for row in rows if row[j] is not None)
        present = counts.total()
        nulls = len(rows) - present
        kinds = Counter()
        for (kind, _), count in counts.items():
            kinds[kind] += count
        record = {"non_null_count": present, "null_count": nulls, "null_rate": _ratio(nulls, len(rows)),
                  "cardinality": len(counts), "constant": len(counts) == 1, "value_kinds": dict(kinds)}
        observed = [row[j] for row in rows if row[j] is not None]
        if j in outcomes:
            role = "outcome_exclude_from_predictors"
        elif j in relationships:
            role = "relationship_identifier"
        elif j in ids or re.search(r"(?:^|[_ -])(?:id|uuid|identifier)(?:$|[_ -])", columns[j], re.I):
            role = "unique_identifier" if present and len(counts) == present else "relationship_candidate"
        elif not present or len(counts) == 1:
            role = "constant_or_missing"
        elif all(type(value) is bool for value in observed):
            role = "boolean"
        elif all(_timestamp(value) is not None for value in observed):
            role = "temporal"
        elif all(_number(value) is not None for value in observed):
            role = "numeric_candidate"
        else:
            role = "categorical"
        record.update(suggested_role=role, uniqueness_rate=_ratio(len(counts), present),
                      role_requires_objective_review=True)
        if j in ids:
            record.update(identifier_completeness=_ratio(present, len(rows)), duplicate_non_null=present - len(counts))
        else:
            numeric = [value for row in rows if (value := _number(row[j])) is not None]
            record.update(numeric=_numeric_summary(numeric), non_numeric_count=present - len(numeric),
                          singleton_categories=sum(count == 1 for count in counts.values()),
                          top_categories=[{"value": key[1], "count": count} for key, count in counts.most_common(limit)])
        profiles[columns[j]] = record
    return {"method": "column counts and Tukey IQR fences", "columns": profiles, "duplicate_rows": duplicates,
            "duplicate_example_rows": duplicate_examples,
            "missingness_patterns": [{"columns": [columns[j] for j in pattern], "count": count}
                                     for pattern, count in missing.most_common(limit)],
            "assumptions": ["Only null and non-finite cells are missing; blank strings are values.",
                            "Numeric summaries parse decimal text and use population variance."],
            "limitations": ["Outlier counts are descriptive, not data-error labels."]}


def _pearson(xs, ys):
    if len(xs) < 2 or min(xs) == max(xs) or min(ys) == max(ys):
        return None
    # Scaling by each observed range avoids overflow/underflow in squared deviations.
    def center(values):
        low, high = min(values), max(values)
        scaled = [(value - low) / (high - low) for value in values]
        mean = math.fsum(scaled) / len(scaled)
        return [value - mean for value in scaled]
    a, b = center(xs), center(ys)
    denom = math.sqrt(math.fsum(x * x for x in a) * math.fsum(y * y for y in b))
    return max(-1.0, min(1.0, math.fsum(x * y for x, y in zip(a, b)) / denom))


def _ranks(values):
    indexes = sorted(range(len(values)), key=values.__getitem__)
    ranks = [0.0] * len(values)
    start = 0
    while start < len(indexes):
        end = start + 1
        while end < len(indexes) and values[indexes[end]] == values[indexes[start]]:
            end += 1
        rank = (start + end - 1) / 2
        for i in range(start, end):
            ranks[indexes[i]] = rank
        start = end
    return ranks


def _mi(pairs):
    xs, ys, joint = Counter(), Counter(), Counter()
    for x, y in pairs:
        xs[x] += 1
        ys[y] += 1
        joint[x, y] += 1
    n = len(pairs)
    if not n:
        return None
    return max(0.0, math.fsum(count / n * math.log(count * n / (xs[x] * ys[y]))
                              for (x, y), count in joint.items()))


def _chi_square_tail(chi_square, dof):
    """Regularized upper incomplete gamma, by series or continued fraction."""
    if chi_square == 0:
        return 1.0
    a, x = dof / 2, chi_square / 2
    scale = math.exp(a * math.log(x) - x - math.lgamma(a))
    if x < a + 1:
        term = total = 1 / a
        for i in range(1, 512):
            term *= x / (a + i)
            total += term
            if term <= total * 1e-14:
                return max(0.0, min(1.0, 1 - total * scale))
    else:
        tiny = 1e-300
        b, c = x + 1 - a, 1 / tiny
        d = product = 1 / b
        for i in range(1, 512):
            term = i * (a - i)
            b += 2
            d = b + term * d
            c = b + term / c
            d = 1 / (d if abs(d) >= tiny else math.copysign(tiny, d))
            c = c if abs(c) >= tiny else math.copysign(tiny, c)
            step = d * c
            product *= step
            if abs(step - 1) <= 1e-14:
                return max(0.0, min(1.0, product * scale))
    return None


def _fisher_2x2(a, r1, c1, n):
    def log_comb(total, count):
        return math.lgamma(total + 1) - math.lgamma(count + 1) - math.lgamma(total - count + 1)

    denom = log_comb(n, r1)
    def log_probability(cell):
        return log_comb(c1, cell) + log_comb(n - c1, r1 - cell) - denom

    observed = log_probability(a)
    return min(1.0, math.fsum(math.exp(lp) for i in range(max(0, r1 + c1 - n), min(r1, c1) + 1)
                              if (lp := log_probability(i)) <= observed + 1e-9))


def _categorical(pairs, cap):
    n = len(pairs)
    x_counts, y_counts = (Counter(pair[i] for pair in pairs) for i in (0, 1))
    if max(len(x_counts), len(y_counts)) > cap:
        raise ValueError("categorical cardinality exceeds the requested cap")
    counted = Counter(pairs)
    x_values, y_values = sorted(x_counts), sorted(y_counts)
    chi_square = 0.0
    sparse = 0
    cells = []
    for x in x_values:
        for y in y_values:
            count = counted[x, y]
            expected = x_counts[x] * y_counts[y] / n
            chi_square += (count - expected) ** 2 / expected
            sparse += expected < 5
            cells.append({"x": x[1], "y": y[1], "count": count, "expected": expected,
                          "conditional_share": count / x_counts[x]})
    r, c = len(x_values), len(y_values)
    dof = (r - 1) * (c - 1) if r and c else 0
    p_value = test_method = None
    if dof and not sparse:
        test_method, p_value = "chi_square_asymptotic", _chi_square_tail(chi_square, dof)
    elif (r, c) == (2, 2):
        test_method = "fisher_exact_two_sided"
        x, y = x_values[0], y_values[0]
        p_value = _fisher_2x2(counted[x, y], x_counts[x], y_counts[y], n)
    return {"n": n, "method": "contingency table", "cells": cells, "chi_square": chi_square if dof else None,
            "degrees_of_freedom": dof, "sparse_cell_count": sparse, "p_value_method": test_method,
            "p_value": p_value, "cramers_v": min(1.0, math.sqrt(chi_square / (n * min(r - 1, c - 1)))) if dof else None,
            "mutual_information_nats": _mi(pairs),
            "assumptions": ["Inference, when reported, assumes independent observations.",
                            "P-values are unadjusted single tests; no per-category tests are performed."],
            "limitations": ["Association does not establish causation.",
                            "Sparse tables larger than 2×2 and degenerate tables have no reported p-value."]}


def _compare(rows, columns, p):
    g, v = p.col("group_column"), p.col("value_column")
    a, b = (_key(p.scalar(name)) for name in ("group_a", "group_b"))
    if g == v or a == b:
        raise ValueError("comparison requires distinct columns and cohorts")
    kind = p.enum("kind", "numeric", "numeric", "categorical")
    cap = p.bounded("max_categories", 16, 2, 32, integer=True)
    cohorts = {a: [], b: []}
    outside = invalid = 0
    for row in rows:
        group = _key(row[g])
        if group not in cohorts:
            outside += 1
            continue
        value = _number(row[v]) if kind == "numeric" else row[v]
        if value is None:
            invalid += 1
        else:
            cohorts[group].append(value)
    xs, ys = cohorts[a], cohorts[b]
    common = {"group_a": a[1], "group_b": b[1], "group_a_n": len(xs), "group_b_n": len(ys),
              "outside_cohort_rows": outside, "excluded_rows": invalid, "columns": [columns[g], columns[v]]}
    if kind == "categorical":
        pairs = [(group, _key(value)) for group, values in cohorts.items() for value in values]
        result = _categorical(pairs, cap)
        ca, cb = Counter(map(_key, xs)), Counter(map(_key, ys))
        comparisons = []
        for key in sorted(ca.keys() | cb.keys()):
            sa, sb = _ratio(ca[key], len(xs)), _ratio(cb[key], len(ys))
            comparisons.append({"value": key[1], "a_share": sa, "b_share": sb,
                                "share_difference": sa - sb if xs and ys else None,
                                "a_to_b_share_ratio": _ratio(sa, sb) if xs and ys else None})
        comparisons.sort(key=lambda item: -abs(item["share_difference"] or 0))
        result.update(common, category_comparison=comparisons,
                      total_variation=sum(abs(item["share_difference"]) for item in comparisons) / 2 if xs and ys else None)
        return result
    sa, sb = _numeric_summary(xs), _numeric_summary(ys)
    delta = distance = None
    if xs and ys:
        ordered_a, ordered_b = sorted(xs), sorted(ys)
        signed = sum(bisect_left(ordered_b, x) + bisect_right(ordered_b, x) - len(ys) for x in xs)
        delta = signed / (len(xs) * len(ys))
        distance = max(abs(bisect_right(ordered_a, x) / len(xs) - bisect_right(ordered_b, x) / len(ys))
                       for x in set(xs) | set(ys))
    return {**common, "method": "descriptive two-sample KS distance and Cliff's delta",
            "a_summary": sa, "b_summary": sb, "ks_distance": distance, "cliffs_delta": delta,
            "mean_difference": sa["mean"] - sb["mean"] if xs and ys else None,
            "assumptions": ["Cliff's delta is positive when group A tends to have larger values."],
            "limitations": ["No inferential p-value or causal claim; missing or non-numeric rows are excluded."]}


def _associate(rows, columns, p):
    x, y = p.col("x"), p.col("y")
    if x == y:
        raise ValueError("association requires two distinct columns")
    kind = p.enum("kind", "numeric", "numeric", "categorical")
    cap = p.bounded("max_categories", 16, 2, 32, integer=True)
    if kind == "categorical":
        pairs = [(_key(row[x]), _key(row[y])) for row in rows if row[x] is not None and row[y] is not None]
        result = _categorical(pairs, cap)
    else:
        pairs = [(a, b) for row in rows if (a := _number(row[x])) is not None and (b := _number(row[y])) is not None]
        xs, ys = zip(*pairs) if pairs else ((), ())

        def bins(values):
            if not values:
                return []
            ordered = sorted(values)
            cuts = sorted({_quantile(ordered, q) for q in (.2, .4, .6, .8)} - {ordered[-1]})
            return [bisect_right(cuts, value) for value in values]

        result = {"method": "Pearson, average-tie Spearman and quantile-binned mutual information", "n": len(pairs),
                  "pearson": _pearson(xs, ys), "spearman": _pearson(_ranks(xs), _ranks(ys)),
                  "mutual_information_nats": _mi(list(zip(bins(xs), bins(ys)))),
                  "assumptions": ["Complete numeric pairs; up to five marginal bins for mutual information."],
                  "limitations": ["Mutual information is a descriptive, bin-dependent estimate.",
                                  "Constant columns have undefined correlation; association is not causation."]}
    return {**result, "columns": [columns[x], columns[y]], "excluded_rows": len(rows) - len(pairs)}


def _feature_selection(p, *, high):
    features = p.cols("features", low=1, high=high)
    if set(features).intersection(p.cols("exclude_columns", [], high=MAX_COLUMNS)):
        raise ValueError("excluded columns must not appear in features")
    return features


def _frequent_patterns(rows, columns, p):
    features = _feature_selection(p, high=12)
    max_size = p.bounded("max_size", 3, 1, 4, integer=True)
    support = p.bounded("min_support", .05, .00001, 1)
    cardinality = p.bounded("max_cardinality", 24, 2, 64, integer=True)
    limit = p.bounded("limit", 20, 1, 50, integer=True)
    bins = {}
    for j, cuts in p.mapping("numeric_bins").items():
        if j not in features or not isinstance(cuts, list) or not 1 <= len(cuts) <= 15:
            raise ValueError("numeric bins require selected features and 1–15 cuts")
        parsed = [_bounded(cut, "numeric cut", -1e150, 1e150) for cut in cuts]
        if any(a >= b for a, b in zip(parsed, parsed[1:])):
            raise ValueError("numeric bin cuts must be strictly increasing")
        bins[j] = parsed
    singles, item_rows, skipped = {}, [], []
    for j in features:
        counts = Counter()
        encoded = []
        for row in rows:
            value = row[j]
            if j in bins:
                number = _number(value)
                item = (j, ("bin", bisect_right(bins[j], number))) if number is not None else None
            else:
                item = (j, _key(value)) if value is not None else None
            encoded.append(item)
            if item is not None:
                counts[item] += 1
        if len(counts) > cardinality:
            skipped.append(columns[j])
            continue
        singles.update(counts)
        item_rows.append(encoded)

    def qualifies(count):
        return count >= support * len(rows) - 1e-9

    eligible_items = {item for item, count in singles.items() if qualifies(count)}
    transactions = [tuple(item for item in row if item in eligible_items) for row in zip(*item_rows)]
    counters = Counter({(item,): singles[item] for item in eligible_items})
    work = 0
    for items in transactions:
        for size in range(2, min(max_size, len(items)) + 1):
            work += math.comb(len(items), size)
            if work > 750_000:
                raise ValueError("itemset work limit exceeded; narrow features or raise minimum support")
            counters.update(combinations(items, size))
            if len(counters) > 100_000:
                raise ValueError("distinct candidate limit exceeded; narrow features or raise minimum support")

    def condition(item):
        j, (tag, value) = item
        if tag != "bin":
            return {"column": columns[j], "value": value, "op": "eq"}
        cut = bins[j]
        return {"column": columns[j], "op": "range", "lower_inclusive": cut[value - 1] if value else None,
                "upper_exclusive": cut[value] if value < len(cut) else None}

    ranked = sorted((items for items, count in counters.items() if qualifies(count)),
                    key=lambda items: (-counters[items], -len(items), items))
    head = ranked[:limit]
    examples = [[] for _ in head]
    intersects = [0] * len(head)
    targets = [set(items) for items in head]
    if targets:
        for i, items in enumerate(transactions):
            present = set(items)
            has_first = targets[0].issubset(present)
            for j, target in enumerate(targets):
                if target.issubset(present):
                    intersects[j] += has_first
                    if len(examples[j]) < 3:
                        examples[j].append(i)
    patterns = []
    for i, items in enumerate(head):
        count = counters[items]
        rules = []
        # One-item consequent keeps rule count bounded and each rule interpretable.
        for at in reversed(range(len(items))) if len(items) > 1 else ():
            antecedent, consequent = items[:at] + items[at + 1:], items[at]
            confidence = count / counters[antecedent]
            rules.append({"antecedent": [condition(item) for item in antecedent], "consequent": condition(consequent),
                          "confidence": confidence, "lift": confidence / (singles[consequent] / len(rows))})
        overlap = None
        if i:
            overlap = intersects[i] / (counters[head[0]] + count - intersects[i])
        patterns.append({"conditions": [condition(item) for item in items], "count": count, "support": count / len(rows),
                         "coverage": count / len(rows), "rules": rules, "jaccard_with_first_pattern": overlap,
                         "example_rows": examples[i]})
    return {"method": "bounded exact row-itemset counting", "patterns": patterns, "frequent_itemset_count": len(ranked),
            "skipped_high_cardinality_columns": skipped, "combination_count": work,
            "assumptions": ["Missing cells supply no item. Support uses all input rows.",
                            "Numeric cuts are supplied explicitly and bins are left-closed, right-open."],
            "limitations": ["Patterns are exploratory, not approved grouping rules.",
                            "Use an independent holdout to evaluate stability; exclude outcome features."]}


def _distance2(a, b):
    return math.dist(a, b) ** 2


def _assign(points, centers):
    return [min(range(len(centers)), key=lambda i: _distance2(point, centers[i])) for point in points]


def _kmeans(points, k, start):
    centers = [points[start]]
    closest = [_distance2(point, centers[0]) for point in points]
    for _ in range(1, k):
        farthest = max(range(len(points)), key=closest.__getitem__)
        if closest[farthest] == 0:
            raise ValueError("fewer distinct fit points than requested clusters")
        centers.append(points[farthest])
        closest = [min(d, _distance2(point, centers[-1])) for d, point in zip(closest, points)]
    previous = None
    for step in range(1, 21):
        assignments = _assign(points, centers)
        if assignments == previous:
            return centers, step, True
        totals = [[0.0] * len(centers[0]) for _ in centers]
        counts = [0] * k
        for point, assigned in zip(points, assignments):
            counts[assigned] += 1
            for j, value in enumerate(point):
                totals[assigned][j] += value
        centers = [tuple(total / count for total in sums) if count else center
                   for sums, count, center in zip(totals, counts, centers)]
        previous = assignments
    return centers, 20, False


def _pair_count(n):
    return n * (n - 1) // 2


def _adjusted_rand(a, b):
    total = _pair_count(len(a))
    if not total:
        return None
    ra, cb, joint = (sum(_pair_count(n) for n in counts.values())
                     for counts in (Counter(a), Counter(b), Counter(zip(a, b))))
    expected = ra * cb / total
    denom = (ra + cb) / 2 - expected
    return (joint - expected) / denom if denom else 1.0


def _mixed_cluster(rows, columns, p, features, categorical, temporal, weights, k, fit_limit):
    """Fit explicit mixed features, with one-hot blocks and robust numeric scaling."""
    cap = p.bounded("max_categories", 12, 2, 24, integer=True)
    positions = [i for i, row in enumerate(rows) if any(row[j] is not None for j in features)]
    if len(positions) < k:
        raise ValueError("insufficient populated rows")
    n = min(fit_limit, len(positions))
    fit_positions = [positions[(2 * i + 1) * len(positions) // (2 * n)] for i in range(n)]
    transforms = {}
    dropped = []
    numeric_values = {}
    for j in features:
        weight = math.sqrt(weights.get(j, 1.0))
        if j in categorical:
            counts = Counter(_key(rows[i][j]) for i in fit_positions)
            if len(counts) < 2:
                dropped.append(columns[j])
                continue
            categories = [key for key, _ in counts.most_common(cap)]
            # The extra coordinate identifies rare/unseen categories without imposing an ordinal distance.
            transforms[j] = lambda i, j=j, categories=categories, weight=weight: tuple(
                weight / math.sqrt(2) if index == (categories.index(key) if key in categories else len(categories)) else 0.0
                for key in [_key(rows[i][j])] for index in range(len(categories) + 1))
            continue
        if j in temporal:
            values = [parsed.timestamp() if (parsed := _timestamp(row[j])) else None for row in rows]
        else:
            values = [_number(row[j]) for row in rows]
        if any(row[j] is not None and value is None for row, value in zip(rows, values)):
            raise ValueError("selected numeric or temporal feature contains invalid values")
        numeric_values[j] = values
        observed = sorted(values[i] for i in fit_positions if values[i] is not None)
        if not observed or observed[0] == observed[-1]:
            dropped.append(columns[j])
            continue
        low, high = observed[0], observed[-1]
        median = _quantile(observed, .5)
        scale = _quantile(observed, .75) - _quantile(observed, .25) or high - low
        transforms[j] = lambda i, values=values, low=low, high=high, median=median, scale=scale, weight=weight: (
            weight * (min(high, max(low, values[i] if values[i] is not None else median)) - median) / scale,)
    if not transforms:
        raise ValueError("no varying features in fit sample")
    positions = [i for i in positions if any(rows[i][j] is not None for j in transforms)]
    retained = set(positions)
    points = [tuple(value for transform in transforms.values() for value in transform(i)) for i in positions]
    fit = [tuple(value for transform in transforms.values() for value in transform(i)) for i in fit_positions if i in retained]
    if len(fit) < k or len(set(fit)) < k or len(fit) * len(fit[0]) * k > 300_000:
        raise ValueError("insufficient distinct fit rows or mixed clustering work limit exceeded")
    centers, iterations, converged = _kmeans(fit, k, 0)
    alternative, _, _ = _kmeans(fit, k, len(fit) // 2)
    assignments = _assign(points, centers)
    groups = [[] for _ in centers]
    for i, point, assignment in zip(positions, points, assignments):
        groups[assignment].append((_distance2(point, centers[assignment]), i))
    population = {j: Counter(_key(rows[i][j]) for i in positions) for j in categorical if j in transforms}
    result = []
    for cluster_id, members in enumerate(groups):
        profiles = {}
        for j in transforms:
            if j in categorical:
                counts = Counter(_key(rows[i][j]) for _, i in members)
                profiles[columns[j]] = {"categories": [{"value": key[1], "count": count,
                    "cluster_share": count / len(members), "population_share": population[j][key] / len(positions),
                    "lift": (count / len(members)) / (population[j][key] / len(positions))}
                    for key, count in counts.most_common(5)]}
            else:
                values = numeric_values[j]
                summary = _numeric_summary([values[i] for _, i in members if values[i] is not None])
                overall = _numeric_summary([values[i] for i in positions if values[i] is not None])
                if summary["count"]:
                    summary["mean_difference_from_population"] = summary["mean"] - overall["mean"]
                if j in temporal:
                    summary["unit"] = "UTC epoch seconds"
                profiles[columns[j]] = summary
        result.append({"cluster_id": cluster_id, "count": len(members), "coverage": len(members) / len(positions),
                       "features": profiles, "representative_rows": [i for _, i in sorted(members)[:3]]})
    return {"method": "weighted mixed-feature k-means", "clusters": result, "fit_rows": len(fit),
            "assigned_rows": len(positions), "excluded_rows": len(rows) - len(positions),
            "dropped_fit_constant_or_missing_columns": dropped, "iterations": iterations, "converged": converged,
            "restart_adjusted_rand_index": _adjusted_rand(assignments, _assign(points, alternative)),
            "assumptions": ["Explicit categorical features use bounded one-hot encoding with a rare/unseen bucket; numeric and temporal features use fit median imputation and IQR scaling."],
            "limitations": ["Feature roles and outcome exclusions require analyst verification. Initialization agreement is not holdout validation. Clusters are exploratory populations, not alert memberships."]}


def _cluster(rows, columns, p):
    features = _feature_selection(p, high=8)
    if set(features).intersection(p.cols("outcome_columns", [], high=MAX_COLUMNS)):
        raise ValueError("outcome columns must be excluded from clustering")
    if any(re.search(r"(?:^|[_ -])(?:id|uuid|identifier)(?:$|[_ -])", columns[j], re.IGNORECASE) for j in features):
        raise ValueError("raw identifier columns are not clustering features")
    k = p.bounded("k", 2, 2, 8, integer=True)
    fit_limit = p.bounded("fit_limit", 1000, k, 2000, integer=True)
    weights = {j: _bounded(value, "feature weight", .01, 100) for j, value in p.mapping("weights", high=8).items()}
    if not set(weights).issubset(features) or len(rows) < k:
        raise ValueError("clustering requires at least k rows and weights only for selected features")
    categorical = set(p.cols("categorical_features", [], high=8))
    temporal = set(p.cols("temporal_features", [], high=8))
    if categorical & temporal or not (categorical | temporal).issubset(features):
        raise ValueError("feature roles must be disjoint and selected")
    if categorical or temporal:
        return _mixed_cluster(rows, columns, p, features, categorical, temporal, weights, k, fit_limit)
    values = [tuple(_number(row[j]) for j in features) for row in rows]
    if any(row[j] is not None and number is None for row, encoded in zip(rows, values)
           for j, number in zip(features, encoded)):
        raise ValueError("cluster only supports numeric features and nulls")
    nonempty = [i for i, row in enumerate(values) if any(value is not None for value in row)]
    if len(nonempty) < k:
        raise ValueError("cluster requires at least k rows with numeric features")
    n_fit = min(fit_limit, len(nonempty))
    sample_positions = [nonempty[(2 * i + 1) * len(nonempty) // (2 * n_fit)] for i in range(n_fit)]
    transforms = []
    dropped = []
    for j, feature in enumerate(features):
        observed = sorted(values[i][j] for i in sample_positions if values[i][j] is not None)
        if not observed or observed[0] == observed[-1]:
            dropped.append(columns[feature])
            continue
        low, high = observed[0], observed[-1]
        span = high - low
        scaled = [(value - low) / span for value in observed]
        median = _quantile(scaled, .5)
        mean = math.fsum(scaled) / len(scaled)
        deviation = math.sqrt(math.fsum((value - mean) ** 2 for value in scaled) / len(scaled))
        transforms.append((j, low, high, span, median, math.sqrt(weights.get(feature, 1.0)) / deviation))
    if not transforms:
        raise ValueError("no varying numeric features in clustering fit sample")

    def transform(row):
        return tuple(((min(high, max(low, row[j])) - low) / span if row[j] is not None else median) * weight
                     for j, low, high, span, median, weight in transforms)

    # Dropping fit-constant columns can leave some rows with no analyzable information.
    retained = {i for i in nonempty if any(values[i][j] is not None for j, *_ in transforms)}
    kept = [i for i in nonempty if i in retained]
    points = [transform(values[i]) for i in kept]
    fit = [transform(values[i]) for i in sample_positions if i in retained]
    if len(fit) < k:
        raise ValueError("fewer than k fit rows have retained numeric features")
    centers, iterations, converged = _kmeans(fit, k, 0)
    alt_centers, _, alt_converged = _kmeans(fit, k, len(fit) // 2)
    assignments = _assign(points, centers)
    alt_assignments = _assign(points, alt_centers)
    groups = [[] for _ in centers]
    for i, point, assigned in zip(kept, points, assignments):
        groups[assigned].append((_distance2(point, centers[assigned]), i))
    population_means = {}
    for j, *_ in transforms:
        present = [values[i][j] for i in kept if values[i][j] is not None]
        population_means[j] = math.fsum(present) / len(present)
    result = []
    for cluster_id, members in enumerate(groups):
        profiles = {}
        for j, *_ in transforms:
            summary = _numeric_summary([values[i][j] for _, i in members if values[i][j] is not None])
            if summary["count"]:
                summary["mean_difference_from_population"] = summary["mean"] - population_means[j]
            profiles[columns[features[j]]] = summary
        result.append({"cluster_id": cluster_id, "count": len(members), "coverage": len(members) / len(kept),
                       "features": profiles, "representative_rows": [i for _, i in sorted(members)[:3]],
                       "mean_squared_distance": _ratio(math.fsum(d for d, _ in members), len(members))})
    return {"method": "numeric weighted k-means (deterministic farthest-first initialization)", "clusters": result,
            "fit_rows": len(fit), "assigned_rows": len(kept), "excluded_rows": len(rows) - len(kept),
            "dropped_fit_constant_or_missing_columns": dropped, "iterations": iterations, "converged": converged,
            "restart_adjusted_rand_index": _adjusted_rand(assignments, alt_assignments),
            "restart_converged": alt_converged,
            "assumptions": ["Fit sample is evenly spaced in supplied row order; missing values use fit medians.",
                            "Transform uses inverse fit standard deviation, clips to fit range, and applies feature weights."],
            "limitations": ["Requires intentionally selected numeric non-identifiers; no categorical/mixed encoding.",
                            "Restart agreement tests initialization sensitivity, not independent-population stability.",
                            "Clusters are exploratory, not approved groups."]}


_TIME_ASSUMPTION = "ISO-8601 timestamps are converted to UTC; timestamps without offsets are assumed UTC."


def _sequences(rows, columns, p):
    entity, time, event = (p.col(name) for name in ("entity_column", "time_column", "event_column"))
    if len({entity, time, event}) != 3:
        raise ValueError("entity, time and event must use distinct columns")
    gap = p.bounded("session_gap_seconds", 1800, 0, 31_536_000)
    size = p.bounded("sequence_length", 2, 2, 5, integer=True)
    limit = p.bounded("limit", 20, 1, 50, integer=True)
    timelines, daily = defaultdict(list), Counter()
    excluded = empty_events = 0
    for i, row in enumerate(rows):
        timestamp = _timestamp(row[time])
        if row[entity] is None or timestamp is None:
            excluded += 1
            continue
        timelines[_key(row[entity])].append((timestamp, i, row[event]))
        daily[timestamp.date()] += 1
        empty_events += row[event] is None
    sessions = ambiguous = repeat = windows = 0
    first, last = None, None
    gaps, window_counts, start_counts, examples = [], Counter(), Counter(), {}
    day_patterns, day_windows = Counter(), Counter()
    for events in timelines.values():
        events.sort()
        first = min(first, events[0][0]) if first is not None else events[0][0]
        last = max(last, events[-1][0]) if last is not None else events[-1][0]
        sessions += 1
        prev, recent = None, []
        start = 0
        while start < len(events):
            timestamp, index, value = events[start]
            end = start + 1
            while end < len(events) and events[end][0] == timestamp:
                end += 1
            if prev is not None:
                seconds = (timestamp - prev).total_seconds()
                gaps.append(seconds)
                if seconds > gap:
                    sessions += 1
                    recent.clear()
            tied = end - start
            prev, start = timestamp, end
            if tied > 1 or value is None:
                ambiguous += tied > 1
                recent.clear()
                continue
            key = _key(value)
            repeat += bool(recent and recent[-1][0] == key)
            recent.append((key, index, timestamp.date()))
            if len(recent) == size:
                pattern = tuple(item[0] for item in recent)
                day = recent[0][2]
                window_counts[pattern] += 1
                day_patterns[day, pattern] += 1
                day_windows[day] += 1
                examples.setdefault(pattern, [item[1] for item in recent])
                windows += 1
                del recent[0]
    days = sorted(daily)
    for day, pattern in day_patterns:
        start_counts[pattern] += 1
    selected_days = days[-14:]
    patterns = [{"events": [key[1] for key in pattern], "count": count, "window_share": count / windows,
                 "observed_start_days": start_counts[pattern], "example_rows": examples[pattern],
                 "daily": [{"date": day.isoformat(), "count": day_patterns[day, pattern],
                            "window_share": _ratio(day_patterns[day, pattern], day_windows[day])} for day in selected_days]}
                for pattern, count in window_counts.most_common(limit)]
    return {"method": "entity sessionization and contiguous event windows", "session_count": sessions,
            "entity_count": len(timelines), "excluded_rows": excluded, "missing_event_rows": empty_events,
            "ambiguous_timestamp_groups": ambiguous, "adjacent_repeated_events": repeat, "window_count": windows,
            "session_gap_seconds": gap, "inter_timestamp_seconds": _numeric_summary(gaps), "patterns": patterns,
            "observation_start": first.isoformat() if first is not None else None,
            "observation_end": last.isoformat() if last is not None else None,
            "daily_event_counts": [{"date": day.isoformat(), "count": daily[day],
                                    "change_from_previous_utc_day": daily[day] - daily.get(day - timedelta(days=1), 0)
                                    if first is not None and day != first.date() else None} for day in selected_days],
            "assumptions": [_TIME_ASSUMPTION, "A gap strictly above the threshold starts a new session.",
                            "Tied timestamps and missing events break sequence windows."],
            "limitations": ["Missing entity/time rows are excluded; a missing timestamp can conceal events.",
                            "Daily summaries show at most 14 observed UTC days; timing does not validate business rules."]}


def _conditions(p, name, *, required=False, forbidden=frozenset()):
    values = p.get(name, _MISSING if required else [])
    if not isinstance(values, list) or not int(required) <= len(values) <= 16:
        raise ValueError(f"invalid condition list: {name}")
    compiled = []
    operators = {"lt": lt, "le": le, "gt": gt, "ge": ge}
    for condition in values:
        if not isinstance(condition, dict) or len(condition) not in (3, 4):
            raise ValueError("invalid condition")
        j = p.index(condition.get("column"))
        if j in forbidden:
            raise ValueError("conditions cannot use partition or outcome columns")
        op = condition.get("op")
        if not isinstance(op, str):
            raise ValueError("invalid condition operator")
        if op == "range" and condition.keys() == {"column", "op", "lower_inclusive", "upper_exclusive"}:
            lo, hi = condition["lower_inclusive"], condition["upper_exclusive"]
            lo = -math.inf if lo is None else _bounded(lo, "range lower bound", -1e150, 1e150)
            hi = math.inf if hi is None else _bounded(hi, "range upper bound", -1e150, 1e150)
            if lo >= hi or (lo, hi) == (-math.inf, math.inf):
                raise ValueError("range condition requires ordered bounds and at least one bound")
            compiled.append((j, lambda value, lo=lo, hi=hi: (n := _number(value)) is not None and lo <= n < hi))
        elif condition.keys() == {"column", "op", "value"} and op in {"eq", "ne", *operators}:
            raw = condition["value"]
            value = _scalar(raw)
            if raw is not None and value is None:
                raise ValueError("condition value must be finite")
            if op == "eq":
                compiled.append((j, lambda value, key=_key(value): _key(value) == key))
            elif op == "ne":
                compiled.append((j, lambda value, key=_key(value): value is not None and _key(value) != key))
            else:
                target = _number(value)
                if target is None:
                    raise ValueError("ordered condition requires a numeric value")
                compiled.append((j, lambda value, target=target, fn=operators[op]:
                                 (n := _number(value)) is not None and fn(n, target)))
        else:
            raise ValueError("invalid condition shape or operator")
    return compiled


def _satisfies(row, conditions):
    return all(test(row[j]) for j, test in conditions)


def _candidate_links(rows, columns, p):
    block = p.cols("block_columns", low=1, high=6)
    match = p.cols("match_columns", [], high=8)
    conflict = p.cols("conflict_columns", [], high=8)
    tolerances = {j: _bounded(value, "numeric tolerance", 0, 1e150)
                  for j, value in p.mapping("numeric_tolerances", high=8).items()}
    normalize = p.get("normalize_text", False)
    if not isinstance(normalize, bool):
        raise ValueError("normalize_text must be a boolean")
    time = p.col("time_column") if "time_column" in p.data else None
    if (time is not None) != ("max_gap_seconds" in p.data):
        raise ValueError("time_column and max_gap_seconds must be supplied together")
    gap = p.bounded("max_gap_seconds", _MISSING, 0, 31_536_000) if time is not None else None
    identifier = p.col("identifier_column") if "identifier_column" in p.data else None
    if identifier is not None and identifier in {*block, *match, *conflict, *tolerances, time}:
        raise ValueError("identifier_column is a row identity, not a matching or blocking key")
    block_cap = p.bounded("max_block_size", 128, 2, 256, integer=True)
    group_cap = p.bounded("max_group_size", min(20, block_cap), 2, block_cap, integer=True)
    limit = p.bounded("limit", 100, 1, 250, integer=True)
    eligibility = _conditions(p, "eligibility")
    eligible = [i for i, row in enumerate(rows) if _satisfies(row, eligibility)]
    identities = Counter(_key(rows[i][identifier], normalize) for i in eligible
                         if identifier is not None and rows[i][identifier] is not None)
    buckets = defaultdict(list)
    excluded = Counter()
    for i in eligible:
        row = rows[i]
        if identifier is not None and row[identifier] is not None and identities[_key(row[identifier], normalize)] > 1:
            excluded["duplicate_identifiers"] += 1
            continue
        keys = tuple(_key(row[j], normalize) for j in block)
        compared = tuple(_key(row[j], normalize) for j in match)
        nums = tuple(_number(row[j]) for j in tolerances)
        stamp = _timestamp(row[time]) if time is not None else None
        if any(key == ("null", None) or key == ("text", "") for key in (*keys, *compared)):
            excluded["missing_block_or_match_key"] += 1
            continue
        if None in nums or (time is not None and stamp is None):
            excluded["invalid_numeric_or_timestamp"] += 1
            continue
        known = tuple(_key(row[j], normalize) for j in conflict)
        buckets[keys].append((i, compared, nums, stamp, known))

    def compatible(a, b):
        return (a[1] == b[1] and all(abs(x - y) <= tol for x, y, tol in zip(a[2], b[2], tolerances.values()))
                and (gap is None or abs((a[3] - b[3]).total_seconds()) <= gap)
                and all(x == y or x in unknown or y in unknown for x, y in zip(a[4], b[4])))

    unknown = {("null", None), ("text", "")}
    work = pair_count = group_count = group_members = 0
    skipped_blocks = skipped_rows = 0
    pairs, groups = [], []
    rejected = Counter()
    for bucket in buckets.values():
        if len(bucket) > block_cap:
            skipped_blocks += 1
            skipped_rows += len(bucket)
            continue
        work += _pair_count(len(bucket))
        if work > 250_000:
            raise ValueError("candidate pair work limit exceeded; choose more selective blocking columns")
        adjacency = defaultdict(set)
        for a, b in combinations(bucket, 2):
            if compatible(a, b):
                left, right = a[0], b[0]
                adjacency[left].add(right)
                adjacency[right].add(left)
                pair_count += 1
                if len(pairs) < limit:
                    pairs.append([left, right])
        seen = set()
        for root in adjacency:
            if root in seen:
                continue
            seen.add(root)
            todo, members = [root], []
            while todo:
                i = todo.pop()
                members.append(i)
                for neighbor in adjacency[i] - seen:
                    seen.add(neighbor)
                    todo.append(neighbor)
            if len(members) > group_cap:
                rejected["group_size_exceeded"] += 1
            elif any(len(adjacency[i]) != len(members) - 1 for i in members):
                rejected["incomplete_pairwise_compatibility"] += 1
            else:
                group_count += 1
                group_members += len(members)
                if len(groups) < limit:
                    groups.append(sorted(members))
    return {"method": "exact blocking with constrained pair matching and complete-component validation",
            "eligible_rows": len(eligible), "excluded_eligible_rows": dict(excluded), "blocked_pair_comparisons": work,
            "block_count": len(buckets), "oversized_blocks_skipped": skipped_blocks, "oversized_block_rows": skipped_rows,
            "pair_count": pair_count, "pairs": sorted(pairs), "pairs_truncated": len(pairs) < pair_count,
            "group_count": group_count, "groups": sorted(groups), "groups_truncated": len(groups) < group_count,
            "grouped_rows": group_members, "group_coverage": _ratio(group_members, len(eligible)),
            "rejected_components": dict(rejected), "status": "draft",
            "assumptions": ([_TIME_ASSUMPTION] if time is not None else []) +
                           ["All grouping members must be pairwise compatible; ambiguous components are rejected."],
            "limitations": ["Matching across blocks is not evaluated; skipped blocks and exclusions can hide matches.",
                            "Matching and group coverage do not measure accuracy without reviewed labels."]}


def _validate_holdout(rows, columns, p):
    partition_keys = {"partition_column", "development_value", "holdout_value"}
    time_keys = {"time_column", "cutoff"}
    if partition_keys <= p.data.keys() and not time_keys.intersection(p.data):
        split = p.col("partition_column")
        dev, check = (_key(p.scalar(name)) for name in ("development_value", "holdout_value"))
        if dev == check or any(key[0] == "null" for key in (dev, check)):
            raise ValueError("development and holdout partitions must be distinct and non-null")

        def partition(row):
            key = _key(row[split])
            return "development" if key == dev else "holdout" if key == check else None

        spec = {"kind": "partition", "column": columns[split]}
    elif time_keys <= p.data.keys() and not partition_keys.intersection(p.data):
        split, cutoff = p.col("time_column"), _timestamp(p.get("cutoff"))
        if cutoff is None:
            raise ValueError("cutoff must be an ISO-8601 timestamp")

        def partition(row):
            stamp = _timestamp(row[split])
            return None if stamp is None else "development" if stamp < cutoff else "holdout"

        spec = {"kind": "time", "column": columns[split], "holdout_start": cutoff.isoformat()}
    else:
        raise ValueError("provide exactly one complete partition or temporal split")
    scoring = {name for name in ("predicted_group_column", "reviewed_group_column") if name in p.data}
    if len(scoring) == 1:
        raise ValueError("both predicted and reviewed group columns are needed for pairwise accuracy")
    predicted = p.col("predicted_group_column") if scoring else None
    reviewed = p.col("reviewed_group_column") if scoring else None
    if scoring and len({split, predicted, reviewed}) != 3:
        raise ValueError("predicted, reviewed and partition columns must be distinct")
    forbidden = {split, predicted, reviewed}
    conditions = _conditions(p, "conditions", required=True, forbidden=forbidden)
    eligibility = _conditions(p, "eligibility", forbidden=forbidden)
    populations = {name: {"population": 0, "eligible": 0, "selected": 0, "example_rows": []}
                   for name in ("development", "holdout")}
    unmatched = reviewed_rows = 0
    predicted_labels, review_labels, labeled_pairs = Counter(), Counter(), Counter()
    for i, row in enumerate(rows):
        part = partition(row)
        if part is None:
            unmatched += 1
            continue
        counter = populations[part]
        counter["population"] += 1
        if not _satisfies(row, eligibility):
            continue
        counter["eligible"] += 1
        selected = _satisfies(row, conditions)
        if selected:
            counter["selected"] += 1
            if len(counter["example_rows"]) < 3:
                counter["example_rows"].append(i)
        if part == "holdout" and scoring and row[reviewed] is not None:
            truth = _key(row[reviewed])
            reviewed_rows += 1
            review_labels[truth] += 1
            if selected and row[predicted] is not None:
                guess = _key(row[predicted])
                predicted_labels[guess] += 1
                labeled_pairs[guess, truth] += 1
    for counter in populations.values():
        counter["coverage"] = _ratio(counter["selected"], counter["eligible"])
        counter["support"] = _ratio(counter["selected"], counter["population"])
    dev_coverage, check_coverage = (populations[which]["coverage"] for which in ("development", "holdout"))
    quality = None
    if reviewed_rows >= 2:
        predicted_pairs, true_pairs, recovered = (sum(_pair_count(n) for n in counts.values())
                                                 for counts in (predicted_labels, review_labels, labeled_pairs))
        quality = {"reviewed_rows": reviewed_rows, "predicted_pairs": predicted_pairs, "known_related_pairs": true_pairs,
                   "true_positive_pairs": recovered, "false_merge_pairs": predicted_pairs - recovered,
                   "false_split_pairs": true_pairs - recovered, "precision": _ratio(recovered, predicted_pairs),
                   "recall": _ratio(recovered, true_pairs)}
    return {"method": "frozen-condition independent partition evaluation", "split": spec, **populations,
            "unpartitioned_rows": unmatched, "condition_count": len(conditions),
            "coverage_change": check_coverage - dev_coverage if dev_coverage is not None and check_coverage is not None else None,
            "reviewed_holdout_rows": reviewed_rows, "pairwise_accuracy": quality,
            "accuracy_status": "reviewed_subset" if quality is not None else "insufficient_reviewed_ground_truth",
            "assumptions": ([_TIME_ASSUMPTION] if spec["kind"] == "time" else []) +
                           ["Caller freezes conditions before scoring and supplies disjoint, independently reviewed data.",
                            "Null reviewed labels are unreviewed; null predictions and unselected rows do not form pairs."],
            "limitations": ["Coverage is not confirmed grouping accuracy or business compatibility.",
                            "Pairwise accuracy applies only to eligible holdout rows with reviewed labels."]}


_OPERATIONS = dict(zip(ANALYSIS_OPERATIONS, (
    _profile, _compare, _associate, _frequent_patterns, _cluster, _sequences, _candidate_links, _validate_holdout,
), strict=True))


def analyze(operation: str, rows: list, columns: list[str], parameters: dict) -> dict:
    """Run one operation; invalid input or exceeded work caps raise ``ValueError``.

    Rows are positional lists/tuples of JSON scalars (non-finite floats become
    null). Column names are exact and unique. Counts describe only input rows.
    """
    if not isinstance(operation, str) or len(operation) > 32 or operation not in _OPERATIONS:
        raise ValueError("unknown analysis operation")
    if (not isinstance(columns, list) or not 1 <= len(columns) <= MAX_COLUMNS
            or any(not isinstance(col, str) or not 1 <= len(col) <= 255 for col in columns)
            or len(set(columns)) != len(columns)):
        raise ValueError("analysis columns must be nonempty, unique names within the width limit")
    row_limit = 100_000 if operation == "profile" else MAX_ROWS
    if not isinstance(rows, list) or len(rows) > row_limit or len(rows) * len(columns) > _MAX_CELLS:
        raise ValueError("analysis input exceeds row or cell limits")
    parsed = []
    text_total = 0
    p = _Parameters(operation, parameters, columns)
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) != len(columns):
            raise ValueError("analysis row width does not match columns")
        clean = tuple(map(_scalar, row))
        text_total += sum(len(value) for value in clean if type(value) is str)
        if text_total > _MAX_TEXT_TOTAL:
            raise ValueError("analysis input exceeds the text limit")
        parsed.append(clean)
    return {"operation": operation, "row_count": len(parsed), **_OPERATIONS[operation](parsed, columns, p)}
