---
name: data-profiling
description: Profile table and column populations, missing values, ranges and frequency distributions.
---

# Purpose and activation

Profile table and column populations, missing values, ranges and frequency distributions. When assessing unfamiliar data quality or population characteristics.

## Methods and tools

Use search_schema and describe_table to identify types. Run profile_table or profile_column for total and non-null counts, then get_column_values for top values. Use SQL conditional aggregates for subgroup profiles.

## Common mistakes and validation

Distinguish null, empty and sentinel values. Treat top-k values and previews as bounded observations. Verify denominators and types before interpreting numeric or temporal ranges.

## Expected output

Report scope, counts, missing fractions, cardinality and evidence.
