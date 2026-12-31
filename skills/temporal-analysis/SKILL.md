---
name: temporal-analysis
description: Investigate time trends, recurring events and ordered sequences.
---

# Purpose and activation

Investigate time trends, recurring events and ordered sequences. When timestamps, periods, trends or event transitions matter.

## Methods and tools

Inspect temporal type and range; use half-open intervals, date buckets and windows. Use discover_sequences with explicit entity and tie-breaker.

For structured dataset analysis, use analyze_dataset operation `sequences` with `entity_column`, `time_column`, `event_column` and a justified `session_gap_seconds`. Compare event intervals and repeated sequences on independently defined periods. Tied timestamps require verified tie-breakers or explicit ambiguity reporting. Use database windows for large populations.

## Common mistakes and validation

Verify timezone, missing timestamps, period coverage and deterministic ordering. Distinguish event time from processing time.

## Expected output

Report period, grain, trends, sequence definitions and evidence.
