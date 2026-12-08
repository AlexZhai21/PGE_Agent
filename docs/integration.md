# Group 1 and 2 integration

The reviewed project and forecast contracts use schema version 1.0. Group 1 retrieval accepts historical responses in versions 1.0 and 2.0. Unknown properties are rejected. Dates use ISO `YYYY-MM-DD`. Use JSON `null` for missing measurements.

## Input identity

Use `ProjectRecord` and `fingerprint` from `pge_agent.models`:

```python
project = ProjectRecord.model_validate_json(project_json)
identity = fingerprint(project)
```

Responses must set `input_fingerprint` to that identity. It covers the normalized full project record, including stakeholder inputs, proposed milestones, and engineer risks. The UI displays this identity; input changes invalidate old responses.

## HistoricalContext (Group 1)

Group 1 owns data access, selection, weighting, and statistics. Implement `retrieve(project: ProjectRecord)`. The request contains the reviewed project JSON. Use its available scope, affected locations, work type, voltage, line miles, terrain, HFTD tier, and materials. Compute the response identity with `fingerprint(project)` above. Project edits require a fresh response. [Request schema](schemas/ProjectRecord.json) · [Example request](../examples/manual-project.json)

The default workflow discovers a zero-argument provider factory registered under the Python entry-point group `pge_agent.historical_retrievers` with the name `group1`. It calls `factory().retrieve(project)`. With no installed provider, real projects show history as unavailable. The legacy fixture replay CLI also accepts a matching Group 1 JSON file.

```toml
[project.entry-points."pge_agent.historical_retrievers"]
group1 = "your_package.provider:create_retriever"
```

### Proposed version 2 response

| Field | Meaning |
|---|---|
| Identity and coverage | Supply `schema_version: "2.0"`, input fingerprint, provider version, as-of date, and status. For a completed or partial search, identify the dataset version, selection method, and known coverage dates. |
| Comparables | Return zero to three unique projects with selection rationale, matched features, optional `similarity` from 0 to 1, labor scope, basis, and evidence IDs. Use `hours` for the declared scope. Separate design hours, observed QC hours, QC ranges, and productivity per affected location. |
| Time and phases | Observed elapsed workdays require start and finish dates. Optional non-cumulative phase shares identify labor scope, activity-code mapping, sample size, order type, and completeness. Complete shares sum to one within rounding tolerance. A QC-only distribution describes only the QC budget. |
| Statistics | Productivity uses hours per affected location. Duration uses elapsed workdays. Both carry sample size, scope, order type, method, evidence, and low/median/high values. Providers may omit unsupported statistics. |
| Evidence | Each observation references evidence supplied in the same v2 response. Use unique IDs, a source locator such as dataset/record ID, a description, and origin `historical` or `synthetic`. The saved assessment retains the locator and original observations. |
| Status | `available` permits a completed search with zero matches. `partial` includes observed results or coverage with limitations. `unavailable` supplies a reason and no observations. Synthetic evidence or comparables require `demo` and an authorized demo run. |

The installed provider can return a typed response or a mapping. JSON import uses the same boundary checks. Group 3 reads existing v1 responses and saved assessments in their original format. It does not infer missing labor scope or reclassify old measurements. The pilot uses comparisons as context and calculates engineering hours independently. [Python contract](../src/pge_agent/contracts/group1.py) · [Version 2 schema](schemas/HistoricalContextV2.json) · [Version 1 schema](schemas/HistoricalContext.json)

All three examples match the example request linked above. The available example demonstrates a completed search with no eligible matches. The demo example carries a populated QC record with explicitly invented figures. [Available](../examples/group1/available.json) · [Unavailable](../examples/group1/unavailable.json) · [Demo](../examples/group1/demo.json)

```sh
pge-agent replay --project examples/manual-project.json --history examples/group1/available.json
python -m pytest -q tests/contracts/test_group1.py
```

### How Group 3 uses the evidence

- Start with Group 2's affected-location estimate. The December pilot uses 12 hours per affected location provisionally and 10, 16, or 20 for the three confirmed interface types. The circuit-wide count does not enter that calculation.
- Compare like-for-like historical observations against this baseline and surface the sample size, evidence, recency, and reasons for similarity. The similarity score describes the retrieval result. The current agent does not treat it as a calibrated probability or apply it as an hours multiplier.
- Keep engineering, design-only, and QC-only figures separate in the forecast and report. A QC-only history can inform a scoped QC review. It cannot allocate a full engineering estimate across milestones. Only use observed elapsed workdays with both endpoints and a matching work scope.
- Groups 1 and 2 need to confirm whether productivity-log hours per pole and knowledge-base hours per structure share activity codes, denominator, work type, and accounting scope. The rate remains Group 2's current baseline while this mapping is open.

## Segmented engineering provider (Group 2)

Group 2 owns the rules, supplier data, conductor evaluation, schedule calculation, and engineering verdict. Group 3 supplies the reviewed inputs and checks the identity, shape, and calculation references of every response. The proposed segmented contract is version 2.0. The durable CLI sessions use the segmented interface. Earlier Streamlit reports and the legacy `pge-agent replay` command use the interface below. [Contract](../src/pge_agent/contracts/group2.py) · [Request definitions and response bundle schema](schemas/Group2Operations.json)

| Method | Input | Output and local December coverage |
|---|---|---|
| `initialize_rules` | Reviewed project and forecast date | Versioned register, applicable planning inputs and calculation references. |
| `check_material_feasibility` | Reviewed project and pinned rules | Required site dates, order deadlines, supplier timing and conflicts. |
| `assess_conductor` | Seasonal requirements, candidates and reviewed selection | Electrical eligibility, normalized cost, screening status and financial preference. |
| `calculate_hours` | Affected locations, reviewed work type and any Group 2 scope record | Baseline, material adjustments, phase effort and open inputs. |
| `calculate_guardrails` | Reviewed dates, complexity and any Group 2 permit or conductor record | Engineering deadlines, internal targets and task dependencies. |
| `calculate_schedule` | Hours, guardrails, materials and task proposal | Capacity-based milestone forecasts and staffing findings. |
| `validate_forecast` | Full schedule request and its response | Feasibility, gaps, deadline conflicts and corrective options. |

Register a zero-argument factory in the provider package. With no registered factory the client loads the segmented engineering provider. Individual missing methods yield typed unavailable responses; `client.supported_operations` shows which methods a provider implements.

```toml
[project.entry-points."pge_agent.engineering_providers"]
group2 = "your_package.provider:create_provider"
```

Each method accepts one request model and returns the corresponding `Result[T]` or JSON-compatible mapping. The project shape extends the existing reviewed record with staffing, conductor data, material IDs and verified procurement fields. Existing project fingerprints are preserved until engineering-specific inputs are populated. Material rows without explicit IDs use revision-local positional identifiers. Assign stable IDs for material editing across revisions. [Example request](../examples/group2/rule-request.json) · [Example replay bundle](../examples/group2/rule-response.json)

```python
from pathlib import Path
from pge_agent.contracts.group2 import EngineeringRequest, RuleRequest
from pge_agent.providers.group2 import installed_engineering

client = installed_engineering()
initial = RuleRequest.model_validate_json(Path("examples/group2/rule-request.json").read_bytes())
rules = client.call("initialize_rules", initial)
if rules.data is not None:
    reviewed = EngineeringRequest(project=initial.project, as_of=initial.as_of, rules=rules)
    materials = client.call("check_material_feasibility", reviewed)
```

Use `result_for(operation, request, provider_version, ...)` in a Python provider to construct the envelope. A cross-language provider can reproduce its request digest from the normalized request, including defaults, wrapped as `{"operation": ..., "request": ...}` and serialized as sorted-key compact JSON using the Python reference implementation. The project fingerprint, request fingerprint, as-of date, pinned rule version, and proposal fingerprint (schedule/validation) are checked on receipt. Recompute after edits. Quantitative and date fields under `data` use dotted reference paths to calculations with matching values and units. Findings carry rule IDs, severities, affected fields and resolution options. [Client and identity checks](../src/pge_agent/providers/group2/client.py)

Read `status`, `findings`, and the engineering verdict independently. A supplier-confirmed impossibility can return `infeasible` and a blocker. Missing reservation information can return `unknown` and a targeted missing-input blocker. An unsupported operation returns `unavailable`, no payload, and a limitation. Provider execution failures raise `ComponentError(kind="provider_error")`; invalid requests and malformed or stale responses have separate error kinds. Demo responses carry `demo=true` and require explicit demo mode.

```sh
pge-agent engineering initialize_rules --request examples/group2/rule-request.json
pge-agent engineering initialize_rules --request examples/group2/rule-request.json --responses examples/group2/rule-response.json
python -m pytest -q tests/contracts/test_group2.py
```

### Local provider configuration

The default register uses planning values from the public prototype. Set `PGE_GROUP2_POLICY_PATH` to a local reviewed policy JSON file to use a different register. The file follows the structure of `PUBLIC_REGISTER` in the provider policy module. Keep project policy, supplier data, and workbooks in their approved storage location. [Policy module](../forecasting-prototype/pilot.py)

The default conductor assessment uses seasonal ampacity, price and structure inputs supplied in the existing candidate request. Set `PGE_GROUP2_CONDUCTOR_REFERENCE` to a local JSON file for an approved conductor reference and screening criteria. The following example uses invented values.

```json
{
  "source": "Synthetic configuration example",
  "screening": {
    "prescreen": "technical_veto",
    "weights": {"clearance": 3, "future_capacity": 1},
    "go_above": 0
  },
  "conductors": {"Demo C ACCC": [1600, 1800, 2.05]},
  "structure_unit_costs": {"support": 1000}
}
```

Conductor reference entries contain summer ampacity, winter ampacity and cost per foot. The assessment evaluates the screening answers against the configured keys. Missing criteria leave screening pending. The synthetic comparison in the test suite demonstrates the workflow.

To use reviewed material hours, permit dates, approval scope, or explicit phase hours, the Group 2 factory can construct `DecemberPilot` with `ReviewedInputs.for_project(project, as_of=as_of, source_ref=...)` records. Supply a record for the exact reviewed project fingerprint and date. Reinitialize rules after material changes to its contents. Group 3 continues using the original request and response types. [Reviewed input types](../src/pge_agent/providers/group2/reviewed_inputs.py)

### Group 3 handoff

- Capture reviewed engineering inputs and route them to the provider records. Agree on a shared schema change before adding fields to the request.
- When the guardrails request `conductor_standards_review`, put it after 60% design and before final checking in the existing task proposal. Return revised proposals and results through the current interface.
- Display missing inputs and partial hours, then show the provider's milestone dates, findings, and corrective options in engineer review.

To exercise the synthetic paths, use the existing demo mode or run the contract and comparison tests.

```sh
python -m pytest -q tests/contracts/test_group2.py tests/test_conductor.py
```

## Legacy ForecastResult (Group 2)

Return `provider_version`, `status`, `rule_version`, hours, milestones, phase breakdown, materials, risks, resources, permits, assumptions, calculations, and supporting evidence as available. `available` can contain partial results. `unavailable` must not contain numerical/date forecasts.

Keep requested milestone dates, internal targets, and external forecasts separate. Preserve the input dates when flagging infeasibility. Explicitly name the rule version and unresolved assumptions. The integrated pilot uses the December 4 working rules for design targets and material readiness. Its design buffer is six weeks. The standalone forecasting tool retains its versioned July and November policies.

Every quantitative/date result has a `numeric_refs` entry mapping its dotted output path to a calculation ID. Example paths: `hours.total`, `hours.phases.Scoping`, `milestones.0.internal_target`, `materials.0.lead_weeks`, and `schedule_buffer_days`. Each calculation includes a description, value, units, and evidence IDs where supplied. Dates use ISO strings. These checks verify consistency, not independent engineering correctness.

Evidence IDs must be unique across the input and both component responses. Use separate prefixes, or reference an existing ID without redeclaring it. Document-origin evidence must resolve to a loaded document's exact page excerpt. Reviewed user-origin evidence can describe other supplied sources. Do not label unverified external content as user-confirmed.

## Plug-in options

1. Implement the Python `HistoricalRetriever` and `ForecastEngine` protocols.
2. Supply JSON through the application's component-response upload controls.
3. CLI: `pge-agent replay --project project.json --history history.json --forecast forecast.json`.

The synthetic examples in `examples/` provide a complete response pair. The CLI `demo` command is the explicit mode for running them. Normal real-project CLI runs reject demo component results.

## Report mapping

`ForecastResult` fields cover the mockup's schedule calculator, phase table, engineering hours, resources, materials, permits, risks, roadblocks, and next steps. Project fields supply the snapshot. `Assessment` supplies the summary and limitations. Missing sections remain visible as unavailable. The report appends source and calculation detail inside Assumptions & Caveats rather than hiding unsupported outputs.

Future model-generated summaries require additional semantic/claim validation. The current template writer uses only supplied totals and reference-backed statements.


## Real-provider integration still needed

1. **Group 1** supplies a redacted request/response pair or the registered retriever. Document ranking methodology, hours scope, recent productivity, and sample size. Confirm the work-code and denominator mapping with Group 2.
2. **Group 2** supplies the conductor screen and candidate outputs for the template and filled example, plus a matching validation response for a feasible plan and a hard blocker. Share the applicable material policy and any supplier assumptions.
3. **Group 3** tests those payloads through one AA-to-review session and reruns the same schedule after a revision. The checked rule snapshot is pinned by value. On a child revision, the provider must return the same policy snapshot in an envelope bound to the revised project. A changed policy stops the run with a diagnostic.

The pilot's 30-week material site target and the six-week internal design reserve have separate roles. The current December adapter applies its documented rules. The provider owners should resolve the earlier six-calendar-month discussion, approved IFC policy, and exact milestone task IDs before the live run.
