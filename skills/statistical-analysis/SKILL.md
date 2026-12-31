---
name: statistical-analysis
description: Compute descriptive statistics and explore associations through SQL.
---

# Purpose and activation

Compute descriptive statistics and explore associations through SQL. When investigating variation, outliers, correlations or distributions.

## Methods and tools

Use profile_column and SQL aggregates; compute count, mean, spread and quantiles where supported. Use paired populations for correlations and compare missingness.

Use create_analytical_dataset to materialize a bounded, projected population and analyze_dataset for `compare` (`group_column`, `group_a`, `group_b`, `value_column`, `kind`) or `associate` (`x`, `y`, `kind`). Choose numeric or categorical based on verified roles and semantics. Report effect size, missing pairs, sample counts, assumptions and exact-test applicability. Avoid selecting only the strongest result from many uncorrected hypothesis tests; disclose exploratory selection and validate on a separate population. Use SQL pushdown if the population exceeds the method's worker bounds.

## Common mistakes and validation

Avoid causal interpretations of correlations, unsupported statistical functions and averaging averages. Verify population sizes and units.

## Expected output

Report method, population, statistic, assumptions and uncertainty.
