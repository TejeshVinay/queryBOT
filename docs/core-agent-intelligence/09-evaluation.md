# Analytical evaluation

- Dependencies: 08.
- Existing implementation: tests/test_live_chinook.py, test_live_alerts.py, representative fixture tests.
- Required changes: Run deterministic and live evaluations, independent SQL references, metrics.
- Acceptance and test requirements: Verify findings, recovery, memory and catalog ranking; document external limitations.
- Completion evidence: Both existing opt-in live Chinook and synthetic alert evaluations passed together (2 passed, 65.40 seconds). The active conversation API live revenue investigation passed against independent Chinook reference SQL. A subsequent direct alert run hit the previous quick limits; using the configured deep limits for this cross-table analytical scenario passed the complete two-turn check in 59.43 seconds.

## Comparative live evaluation

| Measure | Previous-budget configuration | Deep agent configuration |
| --- | ---: | ---: |
| Reference revenue/volume rows verified | 2/2 | 2/2 |
| SQL artifacts | 4 | 6 |
| Model decisions | 4 | 5 |
| Reused duplicate operations | 0 | 0 |
| Provider-reported total tokens | 31,434 | 61,565 |
| Investigation elapsed seconds | 27.92 | 42.84 |

Both evaluations use the public Chinook fixture and independently calculate top genre revenue and units. Rock has revenue 826.65 and 835 units; Latin has revenue 382.14 and 386 units. The previous-budget run uses the previous prompt/limits and legacy tool subset through the current runtime (a configuration baseline, not a byte-identical historical executable). The deep run uses the active conversation API with six SQL artifacts and correctly grounded comparisons. This sample demonstrates higher analytical workload capacity, but does not establish improved accuracy or lower costs for questions already answered within quick limits.

Provider behavior is stochastic. Live comparative findings are limited to the observed fixture, provider and test runs. Oracle production connectivity and external embedding service quality remain external validation gates.

The final deep-path repeat passed with the same independently verified two rows, 6 model decisions, 8 SQL artifacts, zero reused duplicate operations, 86,165 provider-reported tokens and 40.34 seconds. This additional observation confirms correctness on the fixture while showing that additional depth can increase token consumption.
