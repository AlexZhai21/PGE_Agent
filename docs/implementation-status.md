# Group 3 implementation report

**Updated December 7, 2026. Group 3's local session workflow is implemented through draft acceptance and amendment.** The pilot runs without a model key. The production Group 1 retriever and Group 2's complete engineering provider are still needed for live acceptance.

[Detailed 21-node workflow report](forecast-workflow.md) ? [Flow diagram](forecast-workflow.svg) ? [Windows walkthrough](../examples/walk_forecast.py)

## Current system

- React and the Python CLI share a 21-node LangGraph workflow with durable SQLite confirmation, blocker, and draft review pauses. It retains inputs, rule versions, prior drafts, review events and accepted PDF hashes across restarts.
- Group 1 retrieval uses the reviewed project and typed history boundary. The synthetic North Valley AA exercises historical comparisons. The December Group 2 pilot supplies current hours, partial guardrails and partial material timing.
- The offline planner builds a task proposal and passes it to Group 2 for schedule calculation and validation when supported. An optional model adapter uses the same typed boundary. The live pilot generates a partial draft because full material, conductor, capacity and validation coverage is still pending.
- Changes to a draft or an amendment create a child revision and refresh engineering results. Earlier report artifacts and acceptances remain available. The React workspace uses the same SQLite sessions and saved reports as the CLI.


## Deliverable tracker

| # | Deliverable | Status |
|---|---|---|
| 1 | Reproducible installation and regression baseline | Complete · December 6, 2026 |
| 2 | Group 1 historical retrieval contract and sample responses | Complete · December 6, 2026 |
| 3 | Group 2 engineering contracts, adapters, and capability checks | Complete · December 6, 2026 |
| 4 | Session state, SQLite checkpoints, and guarded resume | Implemented locally |
| 5 | AA intake and mandatory engineer confirmation (N01–N03) | Implemented locally |
| 6 | Rule snapshot, material and conductor checks, blocker form (N04–N07) | Implemented locally · external coverage pending |
| 7 | Historical evidence, hours, guardrails, and context assembly (N08–N11) | Implemented locally |
| 8 | Planning, schedule calculation, validation, and repair (N12–N14) | Implemented locally · external coverage pending |
| 9 | Risks, optional reliability, saved draft, and review pause (N15–N18) | Implemented locally · external coverage pending |
| 10 | Engineer edits, recalculation, and return to review (N18–N20) | Implemented locally |
| 11 | Exact-revision acceptance, history, and UI/CLI cutover (N21) | Implemented locally · external coverage pending |
| 12 | Installed-app verification, end-to-end acceptance, and team handoff | Implemented locally · external coverage pending |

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


### 4–5. Durable session and AA confirmation · December 6, 2026

Added guarded session start, inspect, resume and recovery. A subprocess pause reopens with the same interrupt. Tests reject stale revisions, duplicate submissions and concurrent resumes. North Valley extracts 42 affected locations and 110 circuit structures separately. A synthetic substation AA exercises the scope diagnostic. Morro Bay was unavailable in this checkout.

### 6–7. Engineering gates and historical context · December 6, 2026

Pinned the engineering snapshot and as-of date. A targeted material blocker pauses before historical retrieval or planning. The test provider clears the reservation on a child revision and rechecks materials. Group 1's historical labor scope is retained independently of Group 2's baseline. Unavailable Group 1 results leave the baseline intact. The conductor call and result binding are implemented. Workbook parity needs a Group 2 adapter and a shareable workbook.

### 8–9. Planning, validation and report drafts · December 6, 2026

Added the offline proposal, optional OpenAI-compatible adapter, and a maximum of two repair attempts. Endpoint tests simulate valid output, invalid evidence, malformed output and timeouts. Findings, limitations and supported calculations feed the draft. Reliability remains unavailable while ICE inputs and an approved provider are pending. Reports are stored as content-addressed HTML, JSON, and PDF when local Chromium is available.

### 10–11. Engineer review and acceptance · December 6, 2026

The CLI inspects revisions and submits an audited batch through the same backend. Reforecasting keeps unchanged confirmations and earlier artifacts. The synthetic full-provider test verifies 504 to 672 hours, blocker resolution, persistence of a manual risk, rejection of the earlier PDF hash, exact acceptance, and an amendment that leaves the accepted bytes intact. Missing mandatory Group 2 capabilities prevent live acceptance.

### 12. Local verification and integration handoff · December 6, 2026

All 21 node IDs are registered. The application suite passed 72 tests and the standalone Group 2 suite passed 33 checks on macOS with Python 3.11.9. The North Valley walkthrough ran without a model key, revised 504 to 672 hours through the local December adapter, and produced a seven-page draft PDF. The synthetic full-provider acceptance test also ran with actual Chromium-rendered PDFs. [Architecture](architecture.md) · [Provider handoff](integration.md)

### Post-review fixes and verification, December 7, 2026

The graph validates the assembled report, preserves scoped provider evidence and calculation references, and gates acceptance on both engineering feasibility and report integrity. Hard findings route to targeted engineer correction. A transient provider exception can resume at the failed node. The structured review form supports reforecasting and comparison against the preceding saved draft. The optional model reads local configuration for synthetic sessions. Legacy fixture replay remains available through the CLI.

All 76 application and contract tests and 33 standalone Group 2 checks passed. On Windows with Python 3.11.9, the North Valley walkthrough produced two PDFs, 504 then 672 hours, and zero final report integrity errors. The local Morro Bay AA stopped at unsupported scope before the first engineering call. The [workflow report](forecast-workflow.md) records the remaining provider dependencies and test commands.

## React workspace replacement

The local web service serves the React UI and delegates uploads, confirmation, review, scoped blocker corrections, recovery, acceptance and amendment to the existing session store. My Projects discovers existing checkpoints and earlier archived assessments. Reports are retrieved as the original stored bytes. The browser suite exercises the North Valley upload and revision, manual forecasting, reopening and PDF retrieval. A test-only Group 2 provider exercises material resolution, acceptance and amendment in the browser. The installed pilot still requires complete engineering validation before acceptance. [Launch and verification](../README.md#launch-the-engineer-workspace)
