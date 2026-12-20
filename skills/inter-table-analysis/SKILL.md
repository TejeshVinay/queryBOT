---
name: inter-table-analysis
description: Investigate relationships, join cardinality and cross-table measures.
---

# Purpose and activation

Investigate relationships, join cardinality and cross-table measures. When the objective spans tables or requires enrichment.

## Methods and tools

Use get_relationships, find_join_path, validate_join and validate_grain; compare unmatched key counts and fan-out. Aggregate at the correct grain before joining.

## Common mistakes and validation

Avoid assuming names imply relationships. Verify duplicate keys, nulls, many-to-many fan-out and left-join filters.

## Expected output

Report keys, observed cardinality, unmatched counts and evidence.
