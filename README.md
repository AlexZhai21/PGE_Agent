# T-Line Forecast

A local application for reviewing a transmission-line AA, calculating the engineering basis of a forecast, and preserving each engineer revision.

## Run locally

Use Python 3.11 or later and Node.js with npm. From the checkout:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
npm --prefix frontend ci
npm --prefix frontend run build
.\.venv\Scripts\python.exe -m pge_agent.web --port 8510
```

Open [T-Line Forecast](http://127.0.0.1:8510). Use `--port` to choose another port. The server reads a private operational rulebook from `.local/references/forecast-rules/`. On another machine, copy that directory locally and pass its path with `--references` or `PGE_RULEBOOK_DIR`. Forecasts, original PDFs, reference versions, and revisions are stored in a local SQLite database under `.local/forecast/`. Use `--data-dir` for a separate workspace.

## Forecast an example

1. Attach [Summit Crossing](tests/fixtures/summit-crossing-synthetic-aa.pdf). For the full agent run, check **This AA is synthetic. Use OpenAI to read its text and prepare this forecast**, then send.
2. Confirm **November 3, 2031** and **16 affected locations**. Under **Material scope and available staff**, review the listed RG post insulators and confirm the complete scope. You can enter staffing now or review the agent's proposed staffing in the PDF.
3. Select **Confirm and create forecast**. Open the PDF from chat. The provisional baseline is **192 engineering hours**. The agent proposes tasks, effort and staffing, compares the calculated schedules, and chooses when to complete design. The PDF shows each design finish, its internal target and its required deadline. Section 7 shows the AA or calculation behind each critical driver and risk.
4. Ask which material controls ordering, or send **Change the affected count to 19**. Apply the proposed correction. The new baseline is **228 hours**, and the previous PDF remains available in the revision picker.
5. Review the assumptions and select **Approve this PDF**, then **Download**. Approval identifies the exact bytes you reviewed. Open conditions explain any decision still required.

To try a scheduling change, open **Review inputs**. Set **Use contracted engineering?** or open **Project and milestones → Preferred design timing**. Saving recalculates the same work with the new timing or staffing and shows any resulting material miss. **Developer mode → Schedule options shown to the agent** displays the dated comparisons behind a new hosted forecast.

[North Valley](tests/fixtures/north-valley-synthetic-aa.pdf) demonstrates a different outcome. Its 42 affected locations yield 504 provisional hours. Its FRP estimate is historical and needs a current procurement basis. A new supplier promise is optional for materials with a supported, feasible lead time.

Read the [forecast workflow and calculation guide](docs/forecast-guide.md) for source rules, scheduling, the agent's role, PDF contents, revision behavior and test coverage.

## Model access and local data

The server reads `OPENAI_API_KEY` from its process environment or the Windows Credential Manager entry `PGEForecast/OpenAI`. `PGE_CHAT_MODEL` overrides the GPT-5.5 default. The hosted option is off for a new file. The app remembers the last upload choice for an identical file by its SHA-256 digest. Selecting hosted processing sends that synthetic AA's numbered page text for evidence-backed extraction. During planning and chat, the server sends selected synthetic project inputs and calculated results. Credentials, PDF files, original reference workbooks and Group 1 source records stay local.

Private projects use local extraction and deterministic calculations. An approved loopback model can supply extraction and planning via the settings in [.env.example](.env.example). Without a model, the PDF identifies its offline scenario and leaves unsupported allocations open for the engineer. Hosted API failures appear in the recorded planning attempts or the chat response. Developer mode includes the proposal, validation results and assumptions.

## Maintaining the operational rulebook

| File | Contents |
| --- | --- |
| `engineering-policy.json` | Edition, workload rates, milestone offsets, calendar, readiness and procurement allowance, working rules, provisional assumptions and unresolved decisions. |
| `supplier-leads.json` | Supplier and material applicability, strand limits, lead time, effective date and source. |
| `conductor-catalog.json` | Workbook screening criteria and weights, seasonal ampacity, conductor prices and structure rates. |

Update the relevant file and edition after engineering review. Each upload pins the three files' contents and hashes. Existing sessions reuse their original values. Developers can trace the current edition to its sources in the separate private `.local/references/forecast-rule-provenance.md`. Meeting notes, build instructions and the source ZIP are development records outside the rulebook.

## Verify

Build the frontend, install Chromium with `.\.venv\Scripts\python.exe -m playwright install chromium` or set `PGE_TEST_BROWSER` to a local Chrome executable, then run:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

The tests use isolated databases and the local operational rulebook. Only the filled-workbook parity test needs the private source archive. It compares all three candidates' totals, normalized costs, and financial preference to the filled example. Browser tests exercise North Valley and a second synthetic AA with conductor-specific evidence.

To repeat the live OpenAI browser check, set `$env:PGE_TEST_LIVE_SYNTHETIC="1"` and run `.\.venv\Scripts\python.exe -m pytest -q tests/test_live_synthetic.py`. This test uses the bundled Summit Crossing synthetic AA, applies a chat revision, approves the resulting PDF and verifies the downloaded document against the saved forecast.
