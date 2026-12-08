# T-Line Forecast Agent — Group 3 prototype

Local project intake, evidence review, integration with Groups 1 and 2, and report generation for the Berkeley DSS project. The report follows the **Project_Report_Template_MOCKUP.pdf** in the shared **PGE-DOCUMENTATION / Project Level Data** folder.

The local pilot extracts cited facts from an Advance Authorization (AA), applies Group 2’s December 4 planning rules to reviewed transmission-line inputs, and saves a report that engineers can revise. The calculations and report writer run locally. A production Group 1 historical data provider is still needed for live comparisons.

See the [Group 3 implementation report](docs/implementation-status.md) for the current capabilities, completed deliverables, and verification results.

For a Windows walkthrough, per-node completion status, and test commands, see the [workflow report](docs/forecast-workflow.md) and [diagram](docs/forecast-workflow.svg).

## Launch the engineer workspace

From the repository root, start the React workspace with the same Python environment used for the CLI.

```powershell
.\.venv\Scripts\python.exe -m pge_agent.web
```

Open **http://127.0.0.1:8501**. On a fresh checkout, install Python 3.11+, Node.js 22.16+ and npm, then prepare the environment and build the frontend once.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
cd frontend
npm ci
npm run build
cd ..
.\.venv\Scripts\python.exe -m pge_agent.web
```

Upload an AA PDF or select **Try North Valley sample** to run the checked-in AA through the real parser. Confirm the start date and 42 affected locations to generate the 504-hour draft. Under **Edit forecast inputs**, select **Transmission and distribution**, confirm the work type, enter your name and reason, and update the forecast. Compare the resulting 672-hour draft with the earlier revision. **Download PDF** retrieves the saved report for the selected revision.

**My Projects** opens the same saved sessions as the CLI, including sessions created with the former Streamlit UI. Archived assessments are available there too. The default data directory is `.local` in the launch directory. To use a different existing store, pass `--data-dir PATH`. The earlier React prototype's browser-only examples were never backend sessions.

For frontend development, leave the Python service on port 8501 and run `npm run dev` from `frontend/`. Vite proxies API requests to that service. To run the browser suite, use `npm test` from `frontend/` after installing Playwright Chromium with `npx playwright install chromium`. On Windows with Chrome installed, set `$env:PLAYWRIGHT_CHANNEL = 'chrome'` instead. The tests use isolated stores.

## Run the Python forecast workflow

Python 3.11+ (verified with Python 3.13 on macOS):

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'
python examples/walk_forecast.py
```

For the exact dependency versions used during validation, install `requirements-tested.txt` before the editable package. This snapshot is tested on macOS/Python 3.13, not a guarantee of compatibility with every platform.

The walkthrough starts a session from the synthetic North Valley AA, confirms 42 affected locations, and revises the 504-hour draft to 672 hours. Use the printed session ID with the CLI commands below.

The local December adapter supplies partial engineering results. A live feasible acceptance requires Group 2's complete calculation and validation, including material and conductor disposition. Local acceptance records the reviewer and exact PDF hash.

The planner uses an offline proposal by default. Optional model settings are listed in [.env.example](.env.example). For synthetic sessions, settings can come from a local `.env` or the process environment. Process settings take precedence. Live sessions use the offline planner.

## Command-line examples

```sh
pge-agent session start --aa examples/north-valley-synthetic-aa.pdf
pge-agent session inspect SESSION_UUID
pge-agent session resume SESSION_UUID --submission /path/to/submission.json
pge-agent session export SESSION_UUID --revision 2 --format pdf > report.pdf
pge-agent demo --scenario complete
pge-agent demo --scenario missing
pge-agent demo --scenario conflict
pge-agent run --project examples/manual-project.json
pge-agent run --project examples/manual-project.json --aa /path/to/authorization.pdf --autofill
pge-agent schemas
pytest -q
```

Results and the SQLite database are stored under `.local/` (override with `PGE_AGENT_DATA_DIR`). Uploaded documents use content-hash filenames. `.local/`, credentials, and generated artifacts are excluded from Git. Do not add PG&E source documents or generated real-project reports to the repository.

## Ownership and integration

- **Group 1:** similar historical projects, associated hours, selection rationale, and source evidence.
- **Group 2** owns engineering estimates, guardrails, material and conductor checks, capacity scheduling, and deterministic validation.
- **Group 3** owns AA intake, plan proposals, engineer review, report assembly, and revision history.

See [integration contracts](docs/integration.md), [architecture](docs/architecture.md), and the JSON Schemas in `docs/schemas/`. The UI exports the reviewed project record and displays its fingerprint. An adapter response must match that fingerprint, preventing stale results from being treated as current.

The CLI fixture demonstrations use fixed response pairs. The North Valley session uses synthetic historical observations and the installed engineering adapter. Live sessions use the registered Group 1 retriever. The legacy path also accepts matching historical JSON.

## Report reference

- [Project Report Template Mockup](https://drive.google.com/file/d/1I6MbMMJTrPWSRw5XwNsV2O79pdxfOcFP/view)
- [Morro Bay AA intake example](https://drive.google.com/file/d/1DDOdzqVfhlARRbJuRtPqkuIUtsqvcC6_/view)

The report reproduces the mockup's section order, portrait format, blue headings/table headers, and confidentiality footer. Tables flow across pages rather than reproducing the mockup's clipped placeholders. References, component versions, open questions, and demo status are included. In a forecast session, select a **Report revision** to preview or download a PDF. Use the structured review form to correct inputs and regenerate the forecast. The PDF renderer uses a local Chrome installation or Chromium installed with `python -m playwright install chromium`.

## Current limits and unresolved rules

- PDF intake uses text extraction and conservative labeled-field patterns. Narrative understanding, general table extraction, OCR, signed-approval recognition, and live LLM extraction are not implemented. Review all suggested facts.
- The Morro Bay document is a substation automation example. It is suitable for testing extraction, not validating pole-project forecasts. In-service dates are never substituted for IFC dates.
- The December 4 pilot uses standard 30% and 60% design deadlines of 16 and 8 weeks before confirmed construction (20 and 10 for high complexity). Internal design targets precede those deadlines by six weeks. A separate IFC buffer, very-high-complexity dates, and phase-hour allocations need engineering confirmation. The original Group 2 standalone tool retains its earlier policies.
- The provisional estimate uses 12 hours per affected location. Engineer-confirmed transmission-only, transmission/distribution, and transmission/distribution/fiber work uses 10, 16, and 20 respectively. Supply-chain lead times and order dates drive the 30-week on-site check. A missed delivery flags construction readiness for review. Stakeholder impacts and confidence calibration still need engineering guidance.
- Validations establish type, reference, input-identity, arithmetic consistency, and exact excerpt location. They do not prove that an engineering recommendation is correct or that a cited passage semantically supports every claim. Human review remains necessary.
- Single-user local app; no authentication, cloud deployment, portfolio view, automatic publishing, or external communication.

## Branch workflow

All prototype code belongs on `prototype`. Push with `git push origin prototype`; do not push or merge directly to `main`.
