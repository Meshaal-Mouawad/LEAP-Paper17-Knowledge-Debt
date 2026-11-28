# Governing Knowledge Debt: Approval Timing, Cost Allocation and Shared Knowledge Reuse

Replication materials for the study by Meshaal Obaid Mouawad, Mississippi State University. [ORCID 0000-0002-1152-8324](https://orcid.org/0000-0002-1152-8324).

The simulator enumerates repair, deferral and retirement plans for synthetic scenarios. It reports the effort each unit performs and the costs assigned to each unit, using separate normalized quantities for effort and calendar time. The scientific baseline is v0.9.

## Reproduce the study outputs

Use Python 3.11 or later. From the repository root, run the following commands with fresh output directories. The simulator uses the Python standard library.

```sh
python analysis/run_scenarios.py --config analysis/scenarios.json --execute --output rerun/base
python analysis/run_scenarios.py --config analysis/P4_horizon_sensitivity_config.json --execute --output rerun/horizon
python analysis/run_scenarios.py --config analysis/P8_efficient_retirement_config.json --execute --output rerun/retirement
python verify_outputs.py
python analysis/P8_verify_retirement.py
```

| Suite | Archived reference directory | Scenarios | Factor cells | Plans across cells |
| --- | --- | ---: | ---: | ---: |
| Primary | `results/P4_run01/` | 13 | 52 | 204 |
| Continuation | `results/P4_horizon_run01/` | 4 | 16 | 944 |
| Efficient retirement | `results/P8_retirement_run01/` | 1 | 4 | 60 |

Each run generates an exhaustive results JSON, a cell summary CSV, an interaction contrast CSV, an event ledger CSV and an execution manifest. The cell summaries, contrast tables and original run manifests are included for inspection. The simulator regenerates the exhaustive results and event ledgers locally. Values such as `33/10` are exact rational numbers.

`verify_outputs.py` checks all twelve deterministic outputs against the archived SHA-256 values in `expected_outputs.sha256` and verifies the six included reference tables. The independent retirement checker reconstructs costs using exact rational arithmetic and checks the candidate plans, event reconciliation, optima and contrast bounds.

## Cite the replication materials

Mouawad, Meshaal Obaid. *Governing Knowledge Debt: Approval Timing, Cost Allocation and Shared Knowledge Reuse — Replication Materials*. Scientific baseline v0.9. See [CITATION.cff](CITATION.cff).
