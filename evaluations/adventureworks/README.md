# AdventureWorks natural language to SQL evaluation

The snapshot contains 71 tables and 11 views. The 619 column definitions are inferred from the schema, relationships and business usage. They are working definitions for review. The CSV includes SQLite storage types. The JSON is suitable for the Business glossary importer. Import it into the matching source only.

## Run

Use the configured QueryBOT model and the local `adventureworks.sqlite` file at the repository root. From `backend`, use a fresh trace directory and run the opt-in test.

```powershell
$env:QB_EVAL_DIR = Join-Path $env:TEMP ("qb-eval-" + [guid]::NewGuid())
.venv/Scripts/python.exe -m pytest -q tests/test_live_adventureworks_eval.py -o addopts=
python ../evaluations/adventureworks/score.py $env:QB_EVAL_DIR
```

The test creates an isolated workspace, validates every column against the snapshot, publishes the dictionary, and opens a fresh conversation per question. It supplies the model with the question and the normal tool context. Reference SQL and expected results stay outside the model prompt. The evaluation uses the configured provider and can incur model charges. Use `QB_EVAL_CASES` to select comma-separated case IDs. The trace directory contains private query results and should stay local.

## Scoring

- **Primary score** is the share of cases with matching results. SQL text is retained for inspection and carries no score.
- **Result match** compares the saved output against a fresh reference execution. It checks row count, keys, values, nulls and requested order. Monetary rounding allows half a cent. The comparison rejects a truncated result.
- **Explanation** is reviewed separately against the question, the verified result and the SQL. A partial answer can contain correct SQL. A fluent answer can misstate an accurate result.
- **Extra columns** require a run-specific projection. The optional `--mapping` argument accepts JSON by case ID with a zero-based query index and column indices in reference order. For example, `{"orders":{"query":0,"columns":[0]}}`. A mapping is specific to the recorded run. Inspect fresh queries before scoring a new run.

The cases test a range of SQL operations. They are a targeted benchmark with a single snapshot. They do not establish accuracy across new databases or prove that the glossary caused an improvement.
