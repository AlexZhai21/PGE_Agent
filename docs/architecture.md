# Architecture

The primary Streamlit and CLI workflows run the same 21-node LangGraph application. The [workflow report](forecast-workflow.md) contains its routing diagram, per-node inputs and outputs, status and executable walkthrough.

## Where the code lives

| Responsibility | Implementation |
| --- | --- |
| Graph topology, intake, scope routing, initial confirmation | [graph.py](../src/pge_agent/orchestration/graph.py) |
| Checkpoints, concurrency, resume, artifact access, amendments | [sessions.py](../src/pge_agent/orchestration/sessions.py), [state.py](../src/pge_agent/orchestration/state.py) |
| Group 1 and 2 adapters, black-box request validation | [providers](../src/pge_agent/providers), [context.py](../src/pge_agent/orchestration/context.py) |
| Offline/model proposals and bounded engineering repair | [planner.py](../src/pge_agent/planning/planner.py), [scheduling.py](../src/pge_agent/orchestration/scheduling.py) |
| Engineer blocker correction, draft edits and acceptance | [blockers.py](../src/pge_agent/orchestration/blockers.py), [review.py](../src/pge_agent/orchestration/review.py) |
| Streamlit views and typed controls | [ui.py](../src/pge_agent/orchestration/ui.py), [forms.py](../src/pge_agent/orchestration/forms.py) |
| Draft assembly, source checks and PDF | [reports.py](../src/pge_agent/orchestration/reports.py), [validation.py](../src/pge_agent/validation.py), [pdf_review.py](../src/pge_agent/pdf_review.py) |

## Durable forecast session

Streamlit's **Forecast session** and the `pge-agent session` commands share `SessionStore`. The existing report store remains readable. Session IDs are LangGraph thread IDs backed by `checkpoints.sqlite3`. Each engineer action uses the current revision and interrupt ID. A per-session process lock prevents concurrent execution. Every applied edit has an actor, reason where applicable, field changes, and parent revision.

`session inspect` displays the active form and record. For initial confirmation, supply a submission JSON with a new UUID in `submission_id`, the active `expected_revision` and `interrupt_id`, `actor`, `construction_start` and `affected_locations`. Include a supported `project_type` only if listed by the form. Review submissions carry `action` of `revise` or `accept`. Revisions carry a `reason` and `changes` and require explicit confirmation of revised construction start, location count, and work type. Acceptance requires `report_pdf_sha256` from the current review and an empty changes object. Run `session recover` after an interrupted execution. Use `session amend` to submit an edit against an accepted revision with the exact hash and the interrupt token `amend-<pdf hash>`.

An unresolved mandatory engineering capability keeps the draft open for revision. Group 2's current December adapter remains partial for materials and design guardrails and supplies no conductor, capacity, or final validation. The coordinator holds the forecast at a blocker or saves a partial draft with those limitations visible.
