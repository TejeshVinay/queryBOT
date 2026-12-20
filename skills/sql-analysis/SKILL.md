---
name: sql-analysis
description: Formulate and validate read-only SQL for counts, rankings and comparisons.
---
# SQL analysis

Use physical table and column names from the catalog. Bind user-provided scalar
filters. Check for nulls and duplicate rows before choosing a denominator.
For rankings, choose an explicit metric and sort order. Verify that grouping
columns match the requested grain and show the SQL and its result.

Use column profiles for exact null, duplicate, numerical and temporal checks.
Use grain validation for a composite record key before counting distinct
entities or assuming one row per entity.
Use a row preview to inspect values. Preview rows are a deterministic sample
from the selected sort order and should only support statements about those rows.
Report the population, recognized values and any values excluded by the
profile. Use join validation to measure unmatched keys and fan-out. State a
coverage denominator explicitly and preserve the supporting query artifact.

Load `checks.md` for checks on time windows and joins.
