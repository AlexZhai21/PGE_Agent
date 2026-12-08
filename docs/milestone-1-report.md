# Milestone 1 completion report

This report records the original Milestone 1 delivery. The current application continues automatically from confirmation to a draft PDF. See the [current operating guide](forecast-guide.md).


**Verified December 8, 2026.** Milestone 1 delivers a local, revisable engineering basis for a transmission-line forecast. Its output is the exact saved context a planning agent can consume. A successful revision has status `context`. The engineer can inspect it, revise it, or explicitly continue to planning. A material conflict produces a saved partial context with status `blocked`.

## Run the acceptance test

1. Open [the running application](http://127.0.0.1:8510/). Choose **New forecast**, click the paperclip, attach [the synthetic North Valley AA](../tests/fixtures/north-valley-synthetic-aa.pdf), and click **Send**. This test works without an API key. In the Windows file chooser, you can paste `C:\Users\alexz\Desktop\PGE_Agent\tests\fixtures\north-valley-synthetic-aa.pdf`.
2. In revision 1, inspect the page evidence. Confirm **November 18, 2027** and **42 affected locations**. The AA also lists **110 total circuit structures**. Click **Confirm and calculate**.
3. In revision 2, look for **Saved forecast context** and **504 hours**. Expand **Engineering basis and deadlines** and compare the values below.
4. Send `Change affected locations to 45` in chat. Revision 3 should show **540 hours**. Reopen revision 2 in the revision picker and refresh. It should still show **504 hours** and the original dates.
5. Turn on **Developer mode**. Open **AA evidence**, **Engineering hours**, **Revision changes**, and **Exact saved planner input**. Reopen revision 1 for the original **AA intake** event. Seeing the saved context completes this test. **Continue to planning** starts the next workflow.

| North Valley checkpoint | Verified result |
| --- | --- |
| Engineering effort | 42 × provisional 12 h/location = 504 h. Revising only the count to 45 adds 36 h. |
| 30% design | Latest July 29, 2027. Internal target June 17, 2027. |
| 60% design | Latest September 23, 2027. Internal target August 12, 2027. |
| External IFC | September 30, 2027, from the AA. |
| FRP poles | Required on site April 22, 2027. Under the historical 20-week scenario, procurement must start by November 19, 2026 and the order must be placed by December 3. Starting December 8 puts the assumed order on December 22 and arrival on May 11, 2027, 19 days late. A verified site delivery supersedes the scenario. |

### Engineering review in chat

After confirmation, chat reports the material feasibility verdict, missing conductor scope or assessment result, and supported workload. **Engineering basis and deadlines** shows the saved lead, dates, workload arithmetic and assumptions. **Show conductor comparison** exposes rating and cost results when the assessment applies. Engineer approval changes the active specification.

Use **Refine the workload** for a work type applying to all affected locations. **Update procurement** accepts a verified delivery date and source or a matching supplier when a specification is recognized. Each correction recalculates against the session's pinned rules and saves a new revision. Sparse AAs can yield provisional hours and design deadlines while material feasibility remains open. The saved material verdict covers reviewed procurement only.

If the server has stopped, run these commands in PowerShell using this checkout's existing environment and frontend build. [Fresh setup and model configuration](../README.md)

```powershell
Set-Location 'C:\Users\alexz\Desktop\PGE_Agent'
.\.venv\Scripts\python.exe -m pge_agent.web --port 8510
```

## Workflow and node mapping

**LangGraph usage: none in the active application.** Python calls orchestrate the stages. SQLite holds the state needed to pause for engineer input and resume on a new revision. The N-numbers below identify requirements in `START_HERE.md`. Developer mode displays the stage names in the second column.

| Specification | Saved stage | Behavior |
| --- | --- | --- |
| N01 | AA intake | Reads the local PDF, preserves the original bytes and digest, and records candidate facts, source pages, quotes, conflicts and readability warnings. |
| N02–03 | Engineer review | Requires a construction start, a positive affected count and supported or engineer-confirmed line scope. The engineer can correct suggestions and choose additional cited facts. |
| N04 | Reference register | Loads the local rule register, dated supplier snapshot, calendar assumptions and workbook catalog. Records the reference snapshot and digests for reuse on revisions. Intake already uses the workbook to recognize specifications. |
| N06 | Conductor assessment | Checks applicability, screening answers and required seasonal rating. Compares eligible candidates when costs and quantities support it. Records evidence, missing inputs, financial preference, recommendation and engineer selection separately. |
| N05 | Material feasibility | Evaluates each active specification after conductor assessment. Computes site need, formal order and initiation deadlines, slack and the material-driven earliest construction date when supported. |
| N07 | Procurement clarification | On a verified or actionable conditional conflict, saves the calculations and pauses before history, hours and schedule guardrails. An engineer can revise dates or procurement evidence and recalculate. |
| N08 | Historical comparison | Sends the reviewed project to the Group 1 adapter. Validates that results match the input, limits comparables to three, and records unavailable coverage or rejected results. Group 1 retrieval remains externally supplied. |
| N09 | Engineering hours | Calculates baseline hours from the confirmed count and applicable rate. Separately records reviewed adjustments, applicable locations and engineering basis. |
| N10 | Schedule guardrails | Calculates latest and internal target dates. Records external IFC, applicable permit and contracting conditions, the walkdown requirement for ordering and advanced-conductor review before final QC. |
| N11 | Planning context saved | Saves the project, evidence, rules, conductor and procurement findings, history, hours, scheduling constraints, unknowns and engineer review for that revision. Developer mode reads that same stored payload. |

## How each component works

### Upload and evidence extraction · N01

The paperclip attaches a PDF. **Send** posts its bytes and filename to the local server. The parser checks the file type, size and page count, then reads the text page by page while preserving column layout where possible. It computes a SHA-256 digest to identify the source document. A scanned page can still appear in the original AA. The reader flags it for manual review when it cannot recover readable text.

The offline extractor recognizes labeled values, simple narrative statements and text tables. For a table, it pairs recognized headers with cells in the corresponding positions and checks that the values parse. Each candidate fact carries its field, value, page, original quotation and evidence ID. Thus “42 affected locations” and “110 total circuit structures” become separate facts. Competing values for the same scalar field cause a warning. Recognized alternative sections are held for review. Inspect **AA evidence** for the quotes or **AA intake** in revision 1 for the extraction method and warnings. [PDF and evidence reader](../src/pge_agent/intake.py) · [Local HTTP entry point](../src/pge_agent/web.py)

### Optional local model reader · N01

When configured, the application sends one page of numbered text at a time to a model running on the local machine. The model proposes an allowed field, a literal value, and the first and last supporting line numbers. The application reconstructs the passage from the PDF text, checks that it contains the literal, parses the value and checks the cited units for mileage and voltage. Invalid proposals are discarded and counted. If the service fails, the application shows a warning and retains the direct reader and manual review.

A citation establishes where a value appeared. The engineer still decides whether it describes the current project. A single uncontested model reading can prefill the construction date or affected count for confirmation. Additional model suggestions enter the project when the engineer selects them. The model's role in this milestone ends at reading evidence. Python calculates the engineering results. [Local model reader](../src/pge_agent/intake_model.py)

### Confirmation and project record · N02–03

Revision 1 opens with status `confirmation`. The engineer sees the two required fields, any separate circuit inventory, and links back to the original AA. The form submits the displayed date and count along with selected evidence IDs. The server merges those choices into a typed project record and verifies a positive count, a valid date and transmission-line scope. Ambiguous scope requires engineer confirmation. An explicitly station-only project type fails the scope check.

The project record holds the values used for calculation. The evidence list preserves what the document said. If the engineer changes 42 to 45, the original quotation still says 42 and the revision records 45 as the reviewed value. **Engineer review** shows what the engineer submitted. [Project and evidence records](../src/pge_agent/models.py) · [Engineering input validation](../src/pge_agent/engineering/inputs.py) · [Session workflow](../src/pge_agent/application/sessions.py)

### Engineering reference register · N04

At upload, the loader reads three operational JSON files from the private local `forecast-rules/` directory. `engineering-policy.json` contains rates, offsets, calendar assumptions and the rule register. `supplier-leads.json` contains dated supplier records with specification and strand applicability. `conductor-catalog.json` contains the workbook-derived screening questions, weights, conductor ratings, prices and structure rates.

The session pins the values, file digests and calculation date for later revisions. **Reference register** shows the operational edition. The source ZIP and maintainer provenance record stay outside the runtime rulebook. Older sessions reuse their pinned engineering values when recalculated. [Reference loader](../src/pge_agent/engineering/references.py)

### Conductor screening, comparison and approval · N06

The conductor reader looks for a specified baseline, proposed candidates, the required seasonal rating, and evidence relevant to workbook questions. It links an unambiguous baseline to a material record and keeps candidate options separate. For a screening question, matching source answers provide a proposed answer and a page citation. Conflicting answers remain open until reviewed. [Conductor evidence reader](../src/pge_agent/engineering/conductor_intake.py)

The evaluator gives each completed answer the workbook weight multiplied by +1 for yes, −1 for no, or 0 for explicit N/A. A pre-screen exclusion returns **No Go**. With a clear pre-screen and complete answers, a positive score produces **Go**. Missing answers keep the score pending. The engineer can record an override with a reason after completing the screen.

For each candidate, the evaluator compares the catalog summer or winter ampacity to the required amps. It multiplies the reviewed priced length by the catalog price per foot, adds candidate-specific structure quantities times their unit rates, and adds the remaining workbook costs. Confirming workbook geometry allows a priced length of route miles × 3 × 5,280 feet. To rank candidates, it divides total dollars by route miles × seasonal catalog amps × 1,000, giving millions of dollars per mile per kA. Missing costs keep the comparison open. A tie is reported. Advanced ACCC or ACCR candidates also require a Go screen for approval.

**Conductor assessment** shows the calculation, missing inputs and recommendation. In **Review inputs**, approving a specification installs the replacement material record and recalculates feasibility and workload. For example, the browser test approves an advanced option with three applicable locations at two reviewed hours each. The revision adds six hours and evaluates the replacement using its own supplier and delivery evidence. [Candidate evaluation](../src/pge_agent/engineering/conductor.py) · [Approval controls](../frontend/src/ReviewInputs.tsx)

### Supplier matching and material feasibility · N05

For each active material, the calculator first looks for a project-specific lead time with a source and verification date. Otherwise it looks up the supplier and specification in the session's dated catalog. Applicability matters. For example, Southwire ACSR/AAC has entries for up to 19 strands and for 30 or more. A 24-strand specification leaves the lead unknown. The North Valley fixture names FRP poles but supplies insufficient procurement details to calculate an ordering deadline.

For material still to be procured, the calculation works backward and then checks whether the dates are achievable:

1. **Site need** is the earlier of an explicit need-by date and construction start minus 30 calendar weeks.
2. **Formal order deadline** is site need minus elapsed supplier lead. **Initiation deadline** is the formal deadline minus the provisional two-week allowance.
3. **Slack** is the initiation deadline minus the earliest possible initiation date, using the later of the session's calculation date and a supplied availability date. Negative slack means this procurement scenario misses the target.
4. **Earliest estimated arrival** is earliest initiation plus the allowance and elapsed lead. Adding the readiness period gives a material-driven earliest construction date when the arrival satisfies any fixed earlier need. An overall controlling date requires reviewed material scope and a usable bound for every material.

A documented actual order uses order date plus lead. A verified on-site delivery is compared directly to site need. A reservation or stock statement alone still needs site-delivery evidence. Open **Material feasibility** to inspect each specification, source, inputs, deadlines, dates and reason. [Supplier matching and timing](../src/pge_agent/engineering/calculations.py)

### Procurement interruption and recovery · N07

The material result determines the next step. A verified late delivery or a verified unprocured impossibility produces `blocked` on the material. A possible missed deadline that additional procurement evidence could resolve produces `clarify`. Either outcome saves a blocked session revision with the conductor results, material calculations and reasons. The stage trace ends at **Procurement clarification**. An unknown lead on its own allows a partial forecast context with an explicit unknown.

The engineer can enter a verified delivery or revise the construction date. The session reruns the calculations against the edited record. If an independent fixed need-by date still fails, moving construction alone leaves the conflict open. The revision picker preserves the original conflict and the evidence used to resolve it. [Calculation branches](../src/pge_agent/engineering/calculations.py) · [Interrupt and revision handling](../src/pge_agent/application/sessions.py)

### Historical comparison · N08

Once procurement permits the workflow to continue, the application converts the reviewed project to the Group 1 request format. The adapter discovers the installed provider and checks its response against a fingerprint of those inputs. It validates the response structure and comparable count. A stale response, provider failure or missing installation yields an unavailable result with limitations. Demo history is excluded from the forecasting workflow.

**Historical comparison** shows what project was sent and what evidence came back. Those results travel with the context. The engineering-hours calculation uses the current reviewed location rate even when history is available. [Group 1 adapter](../src/pge_agent/providers/group1.py) · [Response contract](../src/pge_agent/contracts/group1.py)

### Engineering hours and milestone dates · N09–10

**Engineering hours** multiplies the confirmed affected count by the applicable rate. Until the engineer confirms the work type, the provisional rate is 12 hours per location. Confirmed rates are 10 for transmission only, 16 for transmission and distribution, and 20 for transmission, distribution and fiber. The calculator adds reviewed adjustments and any approved conductor allowance for the applicable locations. It saves the count, rate, basis, baseline, adjustments and total. For North Valley, changing only the count adds (45 − 42) × 12 = 36 hours. The construction date stays the same.

**Schedule guardrails** works backward from the confirmed construction start. For standard complexity it subtracts 16 weeks for the latest 30% design date and eight weeks for the latest 60% date. High complexity uses 20 and ten weeks. It subtracts another six weeks from each latest date to obtain the internal target. For North Valley, November 18 minus 16 weeks gives July 29, then six weeks earlier gives June 17. The external IFC date is carried separately. Very-high complexity leaves milestone offsets open. The context also records permit timing and dependencies such as walkdown and comment closure before formal ordering, and standards review before final QC after an advanced-conductor selection. [Workload and guardrail calculations](../src/pge_agent/engineering/calculations.py)

### Orchestration, storage and planning handoff · N11

The session service coordinates the stages with ordinary Python calls. A confirmation or edit supplies a session ID and the revision the engineer saw. The service validates the change, loads the saved references, runs the applicable calculations, and builds the next revision. The SQLite `sessions` row holds the original PDF, source facts, rules, calculation date and latest revision number. A `revisions` row holds the project, context, messages, changes and stage events for that revision. Updating the latest number and inserting the revision happen in one transaction. If another edit wins first, the app asks the engineer to reopen the current revision.

On success, **Planning context saved** identifies the new revision. **Exact saved planner input** displays the stored project, evidence, engineering results, history, review decisions and remaining unknowns. **Continue to planning** is a separate action on the current saved context that invokes the later planner and report builder. This is the handoff between compiling the engineering basis and authoring the forecast. [Session service](../src/pge_agent/application/sessions.py)

### Browser, chat edits and Developer mode

The React workspace uploads the AA, sends engineer actions with the displayed revision number, and renders the session returned by the local server. The chat editor recognizes a small set of explicit single changes, including affected count, construction date and complexity. An ambiguous message prompts clarification. **Review inputs** sends structured edits for materials, conductors, staffing and other project fields. Both routes use the same validation and revision service. [Workspace](../frontend/src/main.tsx) · [Chat edit parser](../src/pge_agent/application/edits.py) · [Structured editor](../frontend/src/ReviewInputs.tsx)

**Saved forecast context** presents the hours, dates and open conditions from the selected revision. **Developer mode** expands the inputs and outputs recorded for each executed stage and links source quotes to pages in the original PDF. Switching revisions reloads the saved payload, so an engineer can inspect a past decision even after a later correction. [Context summary](../frontend/src/ContextReview.tsx) · [Revision inspector](../frontend/src/Inspector.tsx)

### Contracting handoff to Milestone 2

Milestone 1 asks one project-level question: **Use contracted engineering?** Selecting Yes records the rulebook's approximate 3.5-month elapsed allowance. The working-hours estimate is calculated from the same engineering scope. Draft task dates currently show the internal baseline while the exact calendar conversion remains open.

Milestone 2 should compare required hours with the internal hours available to this project by role and milestone window. If the internal team cannot meet the deadline, show the shortfall and suggest contracting for engineer review.

The November 13 guidance includes scope and RFP preparation, vendor proposals and contract acquisition in the allowance. Once a calendar convention is agreed for the product, the scheduler should apply that shift once to the project's internal forecast when the engineer chooses Yes. Keep the original requested dates visible for comparison.

**Milestone 2 acceptance case.** Forecast one project with No, then choose Yes. Verify one contracting shift to the forecast dates, the same engineering hours, and the same original commitments. Switching back to No must restore the internal forecast.

## File inventory

Paths are relative to the repository root. The table covers the functional Milestone 1 implementation, its integration points and its verification files.

| Files | Responsibility |
| --- | --- |
| `src/pge_agent/web.py` | Loopback HTTP server, compiled frontend, upload and revision APIs, access to the original AA and saved sessions. |
| `src/pge_agent/application/sessions.py`, `application/edits.py` under the same package | Workflow order, confirmation and approval gates, recalculation, event creation, SQLite persistence and supported chat edits. |
| `src/pge_agent/intake.py`, `intake_model.py`, `models.py`, `contracts/common.py` | PDF text and tables, cited model proposals, project and evidence records, validation and identity. |
| `src/pge_agent/engineering/references.py`, `inputs.py` | Loads the reviewed reference edition and workbook data. Defines material, conductor and engineer-reviewed project inputs. |
| `src/pge_agent/engineering/conductor_intake.py`, `conductor.py` | Extracts supported conductor facts, applies the workbook screen and evaluates candidates. |
| `src/pge_agent/engineering/calculations.py` | Supplier matching, material timing and interrupts, supported workload and milestone calculations, consolidated context. |
| `src/pge_agent/contracts/group1.py`, `providers/group1.py` | Group 1 interface, provider discovery, validation and unavailable-history behavior. Published contract examples and schemas live in `examples/group1/` and `docs/schemas/`. |
| `frontend/src/main.tsx`, `ContextReview.tsx`, `ReviewInputs.tsx`, `Inspector.tsx` | Conversation and intake, saved context, engineering edits and approvals, stage evidence and revision inspection. |
| `frontend/src/forecast.ts`, `style.css`, `frontend/index.html`, `package.json`, `package-lock.json`, `tsconfig.json`, `vite.config.ts` under `frontend/` | Frontend requests, presentation, React/TypeScript dependencies and production build. |
| `pyproject.toml`, `.env.example`, `README.md` | Backend dependencies, optional local settings and run instructions. |
| `tests/fixtures/north-valley-synthetic-aa.pdf`, `tests/conftest.py` | Manual test AA and discovery of the private archive for tests. |
| `tests/test_browser.py`, `tests/test_conductor_workflow.py` | Browser coverage of upload, confirmation, source selection, revisions, procurement interruption, conductor selection, approvals and recalculation. The browser suite also exercises the later PDF path. |
| `tests/test_project_variation.py`, `tests/test_forecast.py`, `tests/contracts/test_group1.py` | Independent synthetic layouts and projects, calculations, workbook parity, local model protocol, missing or conflicting evidence, concurrent revisions and Group 1 contracts. |
| `docs/milestone-1-audit.md` | Generalization findings, live-model observations and remaining coverage gaps. |

**Local artifacts.** The runtime rulebook lives in `.local/references/forecast-rules/`. The private design archive remains available separately for maintenance and workbook parity checks. The default application database is `.local/forecast/forecasts.sqlite3`. The pre-cleanup working tree, local artifacts and Git history bundle are preserved in `C:\Users\alexz\Desktop\PGE_Agent_recovery_20261208_013348`. The working tree retires the old forecasting prototype, orchestration graph, duplicate Group 2 wrappers and superseded workflow documentation and tests.

## Verification and remaining limits

The repository suite returned **27 passed** on December 8, 2026, including browser tests. A separate temporary session reproduced the North Valley checkpoints above without writing test runs into the live workspace. To repeat the suite from the repository root, run `.\.venv\Scripts\python.exe -m pytest -q`.

Independent synthetic cases check equivalent prose and tables, a small crossing and a 315-location refurbishment, multiple materials, revised requirements, unknown suppliers, unreadable pages and discarded alternatives. The filled Tulucay Napa workbook checks the totals and normalized costs of all three candidates and the financial preference. It is a validation workbook. The North Valley PDF is the upload fixture.

Real-AA extraction accuracy remains unmeasured. In a four-PDF local model check, the reader recovered both counts and the construction date from a table and missed the date in equivalent prose. OCR is deferred. Historical coverage depends on Group 1. The incomplete guardrails workbook and unresolved engineering policies limit which dates and allowances can be calculated. [Generalization audit](milestone-1-audit.md)

The repository also contains `src/pge_agent/planning/forecast.py` and `src/pge_agent/reporting/forecast.py`, reachable through **Continue to planning**. They implement a separate planning and forecast-PDF path. Milestone 1 acceptance covers the quality and inspectability of the inputs handed to that path. Project-specific task allocation, planning quality and final report acceptance belong to later milestones.
