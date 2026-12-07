# Group 3 implementation report

**Updated December 6, 2026. Three of 12 deliverables complete.** Both team boundaries are implemented. The existing pilot consumes Group 1 history, and the seven Group 2 operations can be exercised through Python or the CLI. Durable sessions and guarded resume are next.

## Current system

- Streamlit and the CLI use the synchronous `pge_agent.workflow.generate` flow. An engineer can extract cited AA facts, review inputs, generate a report, and save a child revision in SQLite. Reforecasting currently requires the engineer to generate again after editing.
- Group 1 history can arrive through a registered provider or JSON import in either contract version. Version 2 preserves the dataset, sources, labor scope, phase mix, and observed durations. The repository contains no production historical retriever. The integrated Group 2 December pilot calculates supported engineering hours, design targets, and material timing.
- The segmented Group 2 client checks provider responses against the exact project, request, as-of date, pinned rules, and planning proposal. The local adapter exposes four operations. Scripted demo cases exercise all seven. Streamlit continues to use the synchronous forecast until the graph cutover.
- The planned backend will add value-bound confirmation of construction start and affected locations, durable pauses at blockers, model-assisted proposal and repair, and the engineer edit → reforecast → review loop. Those capabilities are pending.

## Deliverable tracker

| # | Deliverable | Status |
|---|---|---|
| 1 | Reproducible installation and regression baseline | Complete · December 6, 2026 |
| 2 | Group 1 historical retrieval contract and sample responses | Complete · December 6, 2026 |
| 3 | Group 2 engineering contracts, adapters, and capability checks | Complete · December 6, 2026 |
| 4 | Session state, SQLite checkpoints, and guarded resume | Pending |
| 5 | AA intake and mandatory engineer confirmation (N01–N03) | Pending |
| 6 | Rule snapshot, material and conductor checks, blocker form (N04–N07) | Pending |
| 7 | Historical evidence, hours, guardrails, and context assembly (N08–N11) | Pending |
| 8 | Planning, schedule calculation, validation, and repair (N12–N14) | Pending |
| 9 | Risks, optional reliability, saved draft, and review pause (N15–N18) | Pending |
| 10 | Engineer edits, recalculation, and return to review (N18–N20) | Pending |
| 11 | Exact-revision acceptance, history, and UI/CLI cutover (N21) | Pending |
| 12 | Installed-app verification, end-to-end acceptance, and team handoff | Pending |

## Completion log

### 1. Reproducible installation and regression baseline · December 6, 2026

**Starting point.** Branch `prototype`, base commit `96a5692`, Windows x64, Python 3.11.9. The existing editable installation resolved `pge_agent` but could not find `group2_forecasting`. Importing the workflow failed during application test collection.

**Changes.** Refreshed the workspace editable installation. Setuptools now discovers regular `pge_agent` subpackages under `src` and explicitly maps `group2_forecasting` to the existing `forecasting-prototype` directory. Future Python subpackages with an `__init__.py` enter the distribution through discovery. New non-Python assets such as planner prompts will need package-data entries. [Packaging configuration](../pyproject.toml) · [Package discovery](../setup.py)

| Verification | Observed result |
|---|---|
| Workspace editable installation | Both packages and the workflow imported from outside the checkout with Python isolated mode enabled. |
| Application regression suite | 23 passed, including Streamlit save/reopen, evidence, validation, pilot forecasts, and report revisions. |
| Standalone Group 2 suite | 33 passed across schedule, forecast, engineering, and review checks. |
| Fresh non-editable installation | All 23 application tests passed again from outside the checkout, with pytest’s source-path injection disabled. The CLI loaded, the installed report template and PDF editor asset were present, and the installed pilot calculated 504 provisional hours for 42 affected locations. |
| Dependency consistency | `pip check` reported no broken requirements in either environment. |

**Repeat the workspace checks** from the repository root in PowerShell.

```powershell
.\.venv\Scripts\python.exe -m pip install -e '.[test]'
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m unittest discover -s forecasting-prototype -p 'check_*.py'
```

For the clean-install cross-check, create a fresh virtual environment, install `'.[test]'` from the repository without `-e`, then switch to a directory outside the checkout. Use that environment’s Python to run `-I -m pytest -q -o 'pythonpath=' --import-mode=importlib <absolute-path-to-tests>`.

**Report upkeep.** After completing each deliverable, update the current-system summary and tracker, then append a dated entry with the implementation, checks run, results, and any remaining limitations. Keep earlier entries as the baseline for subsequent work.

### 2. Group 1 historical retrieval contract · December 6, 2026

**Delivered.** Added the proposed version 2 Python contract and JSON Schema, connected both provider and JSON paths, preserved v1 reads, and supplied three example responses for the existing manual project input. The report displays labor scope and source locators. Group 1 retains ownership of its real dataset and matching implementation. [Team handoff](integration.md#historicalcontext-group-1) · [Contract tests](../tests/contracts/test_group1.py)

**Verified.** All 37 application and contract tests passed (23 baseline plus 14 new cases), as did all 33 standalone Group 2 checks. Both available and unavailable JSON examples completed through the CLI with zero validation errors. A wheel import check exercised the new modules and parsed an example. Tests also covered a registered provider, stale inputs, evidence references, demo isolation, and SQLite round trips for both versions.

**Integration status.** The populated example uses synthetic QC observations. A live Group 1 handoff still requires its provider or a matching data export. Phase, productivity, and duration observations are available in the saved assessment for the later planning nodes.

### 3. Group 2 engineering contract · December 6, 2026

**Delivered.** Added typed requests and responses for rule initialization, material feasibility, conductor assessment, hours, schedule guardrails, schedule calculation, and validation. Providers can implement a registered Python factory or supply an operation-keyed JSON bundle. The checked client rejects stale upstream results, mismatched calculations, unsupported feasibility claims, and synthetic responses in normal mode. The handoff includes a schema, runnable request/response pair, CLI command, and synthetic clear, blocked, and missing-reservation scenarios. [Team handoff](integration.md#segmented-engineering-provider-group-2) · [Contract tests](../tests/contracts/test_group2.py)

**Pilot coverage.** The December adapter supplies its supported rule snapshot and hours, partial guardrails, and material timing. A planned late receipt produces a warning and physical feasibility stays unknown. The real conductor assessment, capacity schedule, final engineering validation, and current supplier commitments still depend on Group 2. Legacy forecast JSON remains on its existing path.

**Verified.** All 57 application and contract tests passed, including 20 new Group 2 cases. All 33 standalone Group 2 checks passed. A separate package installation exercised the CLI against the local December adapter, JSON replay, and explicit demo mode. The published response bundle passed JSON Schema validation and the workspace dependency check passed.
