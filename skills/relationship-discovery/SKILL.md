---
name: relationship-discovery
description: Investigate declared relationships and validate the grain of a join.
---
# Relationship discovery

Start with declared foreign keys. Preserve all columns of a composite key in
order. Label inferred joins as hypotheses. Check key uniqueness and unmatched
rows, then compare the resulting grain before using the join in an analysis.
