# Architecture

The workflow is explicit application code. No autonomous agent framework is required.

```mermaid
flowchart LR
    A[AA PDF / manual input] --> B[Parse pages and suggest facts]
    B --> C[Engineer review and correction]
    C --> D[Group 1 historical adapter]
    C --> E[Group 2 forecast adapter]
    D --> E
    E --> F[Validate results and draft assessment]
    F --> G[Mockup-format report]
    G --> H[Engineer review]
    H -->|Revise inputs| C
    G --> I[SQLite run history / HTML / JSON]
```

## Modules

- `models`: versioned boundary records with JSON Schema export.
- `intake`: PDF parsing, labeled-field suggestions, evidence acceptance, correction provenance.
- `adapters`: Group 1/2 protocols, JSON adapters, unavailable adapters, template assessment writer.
- `group2_forecasting.pilot` and `pge_agent.pilot` apply the December planning rules and map results into the report contract.
- `demo` supplies static sidebar scenarios and illustrative history for the bundled North Valley PDF.
- `workflow` and `validation`: component coordination, issues, reference and numerical checks, revision comparisons.
- `storage`: SQLite runs and local document bytes. Original run results persist; only explicit review metadata changes in place.
- `reporting` and `templates`: a shared report renderer used by the UI and CLI.
- `app.py`: local Streamlit screens; no engineering calculations in UI callbacks.

## Evidence and corrections

A parsed document is identified by SHA-256 and retains page text. Extraction suggestions carry the document ID, page, original wording, normalized value, and status. They are not automatically applied. Accepting a suggestion confirms it. Manual changes supersede previous candidates and add a user-origin record with a change reason. Blank/TBD values remain missing.

Source documents are untrusted data; their text cannot call tools or change workflow instructions. HTML rendering escapes input. The prototype has no model or external-service execution path.

## Runtime behavior

Generate makes a new immutable result snapshot, with a parent run ID when revising. Component outputs must identify the exact project input fingerprint. UI refreshes recover saved runs from SQLite; widget state alone is not persistence. Group response validation failures produce visible errors and unavailable outputs. The bundled North Valley PDF is identified by content hash. It uses synthetic comparisons and recalculated pilot forecasts. Other documents require a real history provider or uploaded Group 1 response. The sidebar examples have separate static results.

Missing project inputs produce questions with an owner and affected forecast output. Supported outputs can still appear in a partial draft. Conflicting inputs and validation errors block marking the run reviewed. Review does not authorize publication.

## Future provider integration

Implement `FactExtractor.extract(document)` and `AssessmentWriter.draft(project, history, forecast)` with a chosen model provider behind the existing boundaries. Preserve source IDs and typed outputs; add provider/version metadata and enforce citations. Do not give a model responsibility for arithmetic or allow uploaded instructions to control tool use. No credential or provider setup is currently required.

## Durable forecast session

Streamlit's **Forecast session** and the `pge-agent session` commands share `SessionStore`. The existing report store remains readable. Session IDs are LangGraph thread IDs backed by `checkpoints.sqlite3`. Each engineer action uses the current revision and interrupt ID. A per-session process lock prevents concurrent execution. Every applied edit has an actor, reason where applicable, field changes, and parent revision.

| Node | Responsibility |
|---|---|
| N01 | Parse a content-addressed AA and retain page-cited candidates. |
| N02 | Route transmission-line scope and check exact confirmations. |
| N03 | Pause for construction start and affected-location confirmation. |
| N04 | Load an identity-checked Group 2 policy and pin the policy content. |
| N05 | Evaluate material timing and feasibility before history retrieval. |
| N06 | Evaluate the conductor screen through Group 2. |
| N07 | Pause for corrections limited to supported fields implicated by a blocker. |
| N08 | Retrieve and check Group 1 historical observations. |
| N09 | Request scoped engineering hours for the confirmed affected count. |
| N10 | Request Group 2 deadlines, targets and dependencies. |
| N11 | Assemble the current revision's checked planning context. |
| N12 | Propose the plan offline or through the configured model. Bound repair to two retries. |
| N13 | Request Group 2 capacity and schedule calculation. |
| N14 | Request Group 2 engineering validation for the exact proposal and schedule. |
| N15 | Compile AA and engineering risks and corrective actions. |
| N16 | Record reliability valuation availability. |
| N17 | Save content-addressed HTML, JSON and PDF where rendering is available. |
| N18 | Pause for draft feedback or acceptance tied to the exact PDF. |
| N19 | Apply one checked batch of engineer edits as a child revision. |
| N20 | Clear derived results and reroute through current-input validation. |
| N21 | Save the local acceptance record. |

`session inspect` displays the active form and record. For initial confirmation, supply a submission JSON with a new UUID in `submission_id`, the active `expected_revision` and `interrupt_id`, `actor`, `construction_start` and `affected_locations`. Include a supported `project_type` only if listed by the form. Review submissions carry `action` of `revise` or `accept`. Revisions carry a `reason` and `changes` and require explicit confirmation of revised construction start, location count, and work type. Acceptance requires `report_pdf_sha256` from the current review and an empty changes object. Run `session recover` after an interrupted execution. Use `session amend` to submit an edit against an accepted revision with the exact hash and the interrupt token `amend-<pdf hash>`.

An unresolved mandatory engineering capability keeps the draft open for revision. Group 2's current December adapter remains partial for materials and design guardrails and supplies no conductor, capacity, or final validation. The coordinator holds the forecast at a blocker or saves a partial draft with those limitations visible.
