---
name: pattern-discovery
description: Explore repeated patterns and quantify support, coverage and exceptions.
---
# Pattern discovery

Confirm the eligible population, record grain, timezone and minimum support with
the user when a choice changes the answer. Search for business terms and check
the authorized schema. Profile selected keys for missing values and check the
record identifier for duplicates. Validate key overlap and fan-out before a join.

Use the repeated-pattern tool for exact single-table attributes. Its eligibility
requires every requested key to be populated. Its support includes every pattern
that meets the minimum, even when the displayed list is limited. Report missing
keys and complete keys below the minimum separately.

For a filtered population or joined pattern, use SQL with an explicit
denominator at the requested grain. Use timezone-qualified half-open boundaries
for calendar periods. Save the quantification query and any exception query as
evidence. Explain which conclusions depend on chosen filters or data quality.

For bounded structured computations, materialize the relevant snapshot and use analyze_dataset `frequent_patterns` with explicit `features`, `exclude_columns`, `numeric_bins`, `min_support`, `max_size` and `limit`. Interpret support, confidence, lift and overlap against the denominator. For mixed clustering, use `cluster` with intentional `features`, `categorical_features`, `temporal_features`, `outcome_columns`, and `weights`; inspect profiles and enrichment, and validate extracted conditions independently. Use `candidate_links` with evidence-backed blocking, match columns, tolerances and time windows to avoid all-pairs matching. Quantify potentially excluded true links when reference evidence exists. Each method has bounded work and input limits.

Report candidate patterns as exploratory findings. If asked to propose a rule,
restate its eligibility, key conditions, minimum size and null handling for review.
