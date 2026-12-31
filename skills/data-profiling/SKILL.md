---
name: data-profiling
description: Profile table and column populations, missing values, ranges and frequency distributions.
---

# Purpose and activation

Profile table and column populations, missing values, ranges and frequency distributions. When assessing unfamiliar data quality or population characteristics.

## Methods and tools

Use search_schema and describe_table to identify types. Run profile_table or profile_column for total and non-null counts, then get_column_values for top values. Use SQL conditional aggregates for subgroup profiles.

For a projected analytical snapshot, call create_analytical_dataset with the SQL, population, grain and sampling description. Then use analyze_dataset with operation `profile` and parameters `features`, `identifier_columns`, `relationship_columns`, and `outcome_columns` as applicable. Assess suggested roles using the objective, verified joins, uniqueness, cardinality, timestamps and missingness. Numeric-looking identifiers are relationship keys, not distance measures. Exclude post-review features from predictive discovery. Treat the manifest's completeness as query-output completeness; validate the intended population separately.

## Common mistakes and validation

Distinguish null, empty and sentinel values. Treat top-k values and previews as bounded observations. Verify denominators and types before interpreting numeric or temporal ranges.

## Expected output

Report scope, counts, missing fractions, cardinality and evidence.
