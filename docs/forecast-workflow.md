# Group 3 forecast workflow and verification

December 7, 2026 · Windows · Python 3.11.9

**An engineer can take a transmission-line AA through intake, confirmation, calculation, draft review and reforecasting today.** All 21 LangGraph nodes are registered. With the installed December pilot, the normal endpoint is a reviewable draft. With a complete synthetic Group 2 provider, the same graph can resolve a blocker, accept the exact PDF reviewed, reopen after restart and amend the accepted forecast.

The bundled North Valley AA gives a concrete baseline. It identifies **42 affected locations** on a circuit with **110 structures**. After confirmation the pilot returns **504 hours**. Confirming transmission and distribution work changes the rate from 12 to 16 hours per affected location and the estimate to **672 hours**. Both revisions remain downloadable. The new draft passes report integrity checks. Final engineering feasibility remains unknown with this adapter.

[Open the full-size flow diagram](forecast-workflow.svg)

## How the flow works

The arrows below describe actual routing. A provider exception can also suspend execution at the failed node. Recovering the session retries that saved task. An invalid or unavailable mandatory context can end in a diagnostic. Group 1 history can be unavailable without stopping a forecast.

```mermaid
flowchart TD
    start([AA PDF or manual project]) --> N01["N01 · Intake"]
    N01 --> N02{"N02 · Check scope and confirmations"}
    N02 -->|Unsupported| stop([Scope diagnostic])
    N02 -->|Needs engineer| N03["N03 · Confirm inputs"]
    N03 --> N02
    N02 -->|Confirmed| N04["N04 · Initialize rules"]
    N04 --> N05["N05 · Material feasibility"]
    N05 --> N06["N06 · Conductor assessment"]
    N06 --> N08["N08 · Historical evidence"]
    N08 --> N09["N09 · Engineering hours"]
    N09 --> N10["N10 · Schedule guardrails"]
    N10 --> N11{"N11 · Join checked results"}
    N11 -->|Ready| N12["N12 · Propose plan"]
    N12 -->|New proposal| N13["N13 · Calculate schedule"]
    N13 -->|Usable schedule| N14["N14 · Validate forecast"]
    N13 -->|Repairable| N12
    N14 -->|Repairable| N12
    N04 & N05 & N06 & N09 & N10 -->|Hard finding| N07["N07 · Engineer resolves blocker"]
    N13 & N14 -->|Hard finding| N07
    N04 & N05 & N06 & N09 & N10 & N11 -.->|Missing required context| diag([Diagnostic])
    N12 -->|Repeated proposal| N15["N15 · Compile risks"]
    N13 -->|Partial or repairs exhausted| N15
    N14 -->|Verdict or repairs exhausted| N15
    N15 --> N16["N16 · Reliability availability"]
    N16 --> N17["N17 · Check and save draft"]
    N17 --> N18{"N18 · Engineer reviews draft"}
    N18 -->|Revise or revalidate| N19["N19 · Record engineer action"]
    N07 --> N19
    N19 -->|Save blocked diagnostic| diag
    N19 -->|Recalculate| N20["N20 · Clear derived results"]
    N20 --> N02
    N18 -->|Accept eligible PDF| N21["N21 · Record exact PDF acceptance"]
    N21 --> done([Finalized locally])
```

**Three loops have different purposes.** N07 stops work on a hard finding and exposes the inputs the finding authorizes. N12 can retry a repairable proposal twice after the first attempt and stops early on an identical proposal. N18 gives the engineer control over a completed draft. A revision or explicit revalidation creates a child revision, reuses still-valid confirmations and recalculates with the pinned rules and as-of date. Initial confirmations, blocker decisions and draft reviews survive a process restart.

## Node-by-node status

“Complete” means the described Group 3 behavior runs through the session API. “Partial” identifies an implemented path with a missing production capability. Each Group 2 operation is a typed black-box call. Group 3 checks the response's operation, inputs, as-of date, upstream dependencies, calculation references and applicable rule version.

| Node | Owner and status | Inputs, behavior and output | What determines the next step |
| --- | --- | --- | --- |
| **N01 · Parse AA** | G3 · Complete for text PDFs | Saves the PDF by hash, extracts page-linked evidence, and prefills unambiguous fields. Tracks affected locations separately from circuit totals. Manual projects enter with supplied values. | N02. Extraction warnings remain visible. Scanned PDFs can require manual entry. OCR is unavailable. |
| **N02 · Validate required inputs** | G3 · Complete for pilot scope | Checks project type and the saved confirmations for the current start and affected count. | Supported and confirmed → N04. Missing confirmation or type → N03. Identified substation/MPAC scope ends before engineering. |
| **N03 · Confirm inputs** | Engineer + G3 · Complete | Displays the two values and circuit total. Requires actor, valid start, positive affected count and supported type when prompted. Stores values, reviewer, timestamp and revision. | Back to N02. Group 2 has received no calculation request at this point. |
| **N04 · Initialize rules** | G3 + G2 · Complete boundary, pilot rules available | Sends reviewed project and as-of date. Pins the returned policy snapshot. Revisions check the snapshot before using new results. | N05 on usable rules. Hard finding → N07. Missing or changed snapshot → diagnostic. |
| **N05 · Check material feasibility** | G2 · Partial pilot | Checks materials before retrieving history or planning. Pilot can calculate need-by, latest order and estimated receipt from available inputs. A late planned receipt is a warning. Supplier commitments and physical feasibility require Group 2. | N06, or N07 immediately for a hard finding. |
| **N06 · Assess conductor** | G2 · Call complete, production assessment missing | Sends reviewed screening answers, required ampacity, season and candidate inputs. Contract supports applicability, screening outcome, eligible candidates, costs and recommendation. Engineer selection is a separate input. | N08, or N07 on a hard finding. Pilot returns unavailable. An unresolved screen prevents acceptance. |
| **N07 · Resolve blocker** | Engineer + G3 · Complete for supported fields | Shows the finding and resolution options. Accepts scoped procurement, start or supported project/conductor corrections. A reason is required. Engineer may also recheck current inputs or save a blocked diagnostic. | N19 records the decision. A blocked diagnostic ends locally. Corrections and rechecks go through N20 and repeat engineering. |
| **N08 · Retrieve history** | G1 + G3 · Boundary complete, live data pending | Sends the Group 1 projection of the reviewed project and checks its fingerprint. Accepts up to three comparables with evidence, labor scopes and limitations. North Valley uses labeled synthetic history. | N09. Missing, stale or unusable history yields an unavailable result and the engineering baseline can continue. |
| **N09 · Calculate hours** | G2 · Complete for pilot baseline | Uses confirmed affected count, reviewed work type and pinned rules. Returns scoped hours with calculation IDs. Checks that Group 2 used the confirmed count. | N10, N07 on a blocker, or diagnostic on a rejected response. Unsupported ranges or phase allocations stay blank. |
| **N10 · Calculate guardrails** | G2 · Partial pilot | Uses construction start, complexity, requested dates and rules. Standard/high pilot design offsets and internal targets are available. Permit dependencies, contracting placement and very-high-complexity policy need Group 2. | N11 on a checked envelope or N07 for a hard finding. |
| **N11 · Assemble context** | G3 · Complete | Joins the current revision's checked engineering results and history. The initial implementation runs N08–N10 sequentially. Keeps historical observations, engineering estimates and engineer commitments distinct. | N12 with adequate context. Missing mandatory data ends in a diagnostic. |
| **N12 · Synthesize proposal** | G3 · Offline complete, optional model tested with mocked endpoint | Builds typed tasks, prerequisites, staffing, engineer-proposed dates and assumptions. Eligible historical phase shares require complete matching labor scope. In synthetic sessions a configured endpoint can propose a plan. The validator rejects unknown evidence, unsupported hours and changes to reviewed staffing or dates. | N13 on a new proposal. A repeated proposal stops repair and produces a limited draft. |
| **N13 · Calculate schedule** | G2 · Call complete, production scheduler missing | Sends proposal, policy, hours, guardrails, materials and conductor result together. Contract supports dated tasks, milestones, phase hours, weekly capacity and the material-order prerequisite. | Usable schedule → N14. A hard finding takes precedence even with populated schedule data. Repairable → N12 within budget. Partial result → N15. |
| **N14 · Validate forecast** | G2 + G3 · Routing complete, production verdict missing | Group 2 validates the exact proposal and schedule. Group 3 checks the response and upstream identities. A feasible verdict requires complete mandatory engineering inputs. The assembled report gets a separate integrity check at N17. | Hard finding → N07. Repairable → N12 within budget. Verdict or exhausted repairs → N15 with the resulting limitations. |
| **N15 · Compile risks** | G3 · Complete for supplied findings | Preserves AA risks and engineer-entered risks. Combines Group 2 warnings/blockers with affected items, available evidence and resolution options. Flags unresolved feasibility. | N16. Changing an engineer risk cannot remove a provider finding. |
| **N16 · Reliability enrichment** | G3 · Availability notice complete, ICE integration missing | Writes an explicit statement that reliability valuation is unavailable. No outage valuation is calculated. | Always continues to N17. |
| **N17 · Generate and validate draft** | G3 · Complete for implemented report | Builds the assessment with reviewed inputs and source evidence. Checks component fingerprints, quantitative paths against calculation IDs/values, phase sums/ranges, unresolved claims, AA excerpts and input conflicts. Saves hashed HTML, JSON and a PDF when rendering succeeds. JSON includes the component responses. | N18. Integrity errors remain visible and prevent acceptance. A missing PDF still permits review of HTML/JSON. |
| **N18 · Engineer review** | Engineer + G3 · Complete for implemented controls | Opens the saved PDF and structured inputs for scope, engineering, staffing, stakeholders, procurement, milestones, conductor and risks. Displays input diffs and compares recalculated results with the preceding saved draft, including across intermediate blocked revisions. | Revise/revalidate → N19. Accept → N21 only with current PDF hash, passing integrity and feasible engineering. |
| **N19 · Apply engineer action** | G3 · Complete | Validates field permissions, reason, actor and values. Reconfirms changed start/count/work type, records before/after values and parent revision. Preserves earlier report bytes. | N20, or terminal diagnostic when explicitly requested at N07. Stale, duplicated and concurrent submissions are rejected. |
| **N20 · Invalidate and reforecast** | G3 · Complete | Clears provider results, proposals, repair attempts, diagnostics and compiled risks. Retains source evidence, reviewed inputs, valid confirmations, policy, as-of date and earlier drafts. | N02, then each dependent calculation reruns. |
| **N21 · Finalize** | Engineer + G3 · Complete, verified with synthetic provider | Rechecks acceptance eligibility. The session backend verifies the stored PDF bytes against their digest. Records reviewer, timestamp, revision and hash. | Ends locally. An amendment names the accepted hash and creates a child revision. The accepted bytes and prior acceptance remain available. |

## What changed after review

- **Report integrity** now uses the actual Group 1 request projection and the full engineering identity. Dates, hours and material values are mapped to their originating calculations. Provider evidence is retained. Old drafts without recorded integrity checks require revalidation before acceptance.
- **Blocker handling and recovery** now prioritize hard findings even when Group 2 also returns data. The server checks allowed fields. A transient engineering exception leaves the failed node recoverable. A saved blocked diagnostic keeps the finding and the engineer's reason.
- **Planner configuration** reads the local `.env` for a synthetic session, with process settings taking precedence. Real sessions use local planning. A malformed, timed-out or unsupported model proposal falls back to the offline plan.
- **Engineer workflow** now uses the graph from the primary Streamlit and CLI entry points. The earlier-report tab opens archived reports read-only. Legacy JSON fixture replay is still available with `pge-agent replay`. Scope, staffing, milestones, conductor details, procurement and risks have structured controls.

## Run it yourself on Windows

Run the following from the repository root in PowerShell. An existing configured checkout can start at the walkthrough command.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
# If local Chrome is unavailable, install the bundled PDF renderer.
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe examples\walk_forecast.py
```

The walkthrough uses the checked-in synthetic AA and forces offline planning. It prints a new session ID, the two hour estimates, acceptance status and the artifact paths. It also checks that the original draft bytes survive recalculation. It writes under `.local` by default. Reopen its session ID in the UI, or upload `examples/north-valley-synthetic-aa.pdf` to do each step manually.

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1 --browser.gatherUsageStats false
```

For a fresh manual run, confirm the extracted start and **42** affected locations. At the draft, select **Transmission and distribution**, confirm the changed work type, enter your name and reason, then **Submit changes and reforecast**. Open **Saved reports and revision changes** to compare drafts 2 and 3. Use **Revalidate current inputs** if you need a fresh integrity check or PDF after installing Chromium.

```powershell
# Inspect the checkpoint from another terminal; paste the ID printed by the walkthrough.
$sessionId = Read-Host "Forecast session ID"
.\.venv\Scripts\pge-agent.exe session inspect $sessionId

# Full application and contract suite, with Chromium in the exact-PDF acceptance test.
$env:PGE_TEST_REAL_PDF = "1"
.\.venv\Scripts\python.exe -m pytest -q

# Run the complete synthetic acceptance and amendment scenario on its own.
.\.venv\Scripts\python.exe -m pytest -q tests/orchestration/test_sessions.py::test_two_engineer_revisions_blocker_recovery_and_exact_pdf_acceptance

# Independent Group 2 standalone suite.
Push-Location forecasting-prototype
..\.venv\Scripts\python.exe -m unittest discover -s . -p "check_*.py" -q
Pop-Location
```

## Verification and remaining handoffs

On Windows with Python 3.11.9, all **76 application and contract tests** passed with real PDF rendering enabled for the acceptance scenario. The independent Group 2 suite passed **33 checks**. The real Morro Bay AA returned `unsupported_scope` with zero drafts and no rule initialization.

The North Valley walkthrough exercised the installed pilot and local PDF renderer. The full-provider synthetic test adds a material, pauses on its missing reservation, resumes after a scoped correction, rejects the previous draft's hash, accepts the current PDF, and amends it without changing the accepted bytes. Other tests cover process restart, concurrent submissions, missing provenance, recovery after a timeout, model isolation, bounded repair, unsupported scope and the Streamlit revision form.

**Group 1** still owns live comparable selection, source records and labor-scope definitions. **Group 2** still owns supplier-backed feasibility, workbook-equivalent conductor screening, capacity/backward scheduling, complete guardrails and a final engineering verdict. **Group 3** still has optional ICE enrichment and live model endpoint verification open. A configured external provider requires a separate integration run before claiming production parity.

Implementation and reproduction sources: [graph and routing](../src/pge_agent/orchestration/graph.py), [engineer sessions](../src/pge_agent/orchestration/sessions.py), [report integrity](../src/pge_agent/orchestration/reports.py), [walkthrough source](../examples/walk_forecast.py), [session tests](../tests/orchestration/test_sessions.py), [recovery tests](../tests/orchestration/test_recovery.py), and [team handoff](integration.md).
