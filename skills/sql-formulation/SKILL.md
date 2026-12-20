---
name: sql-formulation
description: Generate efficient dialect-native read-only analytical SQL.
---

# Purpose and activation

Generate efficient dialect-native read-only analytical SQL. When an analytical request requires database queries.

## Methods and tools

Use schema discovery, known identifiers and appropriate dialect. Build CTEs, conditional aggregates and windows. Use binds for user values; validate SQL before execution where useful.

## Common mistakes and validation

Avoid unrestricted SELECT *, cartesian joins and ambiguous names. Account for NULL semantics, date boundaries and integer division.

## Expected output

Return SQL, population, result artifact and truncation status.
