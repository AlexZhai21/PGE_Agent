# Milestone 1 generalization audit

The saved context is the acceptance boundary for this milestone. North Valley tests one workflow. Tulucay Napa checks the filled workbook arithmetic. Neither supplies project defaults to the application.

| Area | Engineering basis and behavior |
| --- | --- |
| AA intake and scope | The engineer confirms construction start and affected locations. Circuit inventory is separate. Text tables and direct statements work locally. An optional local model can propose facts from numbered source lines. Alternative sections and conflicting values require review. A station interface can appear in a line project. A station-only work type cannot enter forecasting. |
| Procurement | The December guidance supplies construction-based readiness and the provisional initiation allowance. The dated November supplier update applies to matching components and configurations. Assemblies, supplier gaps and missing strand ranges remain unresolved. Engineer-sourced leads, committed deliveries, independent need dates and multiple materials are evaluated individually. |
| Conductor | Screening criteria, catalog ratings and unit prices come from the template workbook. The filled example supplies no candidate, mileage, cost or quantity defaults. Each candidate uses its own structure quantities, costs and reviewed priced length, or the explicitly confirmed workbook geometry. The application can evaluate more candidates than the workbook displays. Unpriced options remain visible. Selection requires a separate engineer action. |
| Hours and schedule constraints | December working rules supply provisional 12 hours per affected location, reviewed work-type rates, standard/high design offsets, and the internal reserve. Very-high offsets, phase shares and unsupported adders stay open. Project size, permit dates, contracting conditions and material revisions carry through to the saved context. |
| History | The Group 1 provider receives the project under review. Unavailable comparables remain unavailable. Supplied examples provide no substitute history or production statistics. |
| Later planning and reporting | The offline planning path still has a small fixed activity set. The planner currently identifies procurement readiness by a specific walkdown task ID. The next milestone should exercise different task graphs and verify the advanced-conductor standards review prerequisite before final QC. The eight PDF sections come from the report template. This audit does not establish project-specific planning or report quality. |

## Verification and limits

[Independent project tests](../tests/test_project_variation.py) exercise equivalent prose, row and column tables, changes to workload and dates, multiple components, supplier gaps, candidate-specific geometry, alternative scopes, unreadable pages and revision history. A local HTTP test verifies the model contract, citation checks, review and recovery from service failure.

A separate CPU smoke test used Qwen2.5-7B-Instruct locally on four synthetic PDFs. It recovered both counts and the construction date from a table. On equivalent prose it recovered both counts and omitted the date. A second narrative yielded the affected count and date and omitted circuit inventory. On a rejected alternative it returned no facts, including the stated circuit inventory. The engineer could supply missing values and save the expected workload. These observations describe those four inputs. Representative authorized AAs are still needed to measure field-level errors on real projects.

Workbook assessment currently evaluates one reviewed seasonal rating and one route length per comparison. Projects with several simultaneous design ratings or separately constructed segments need an engineer to establish the comparison basis. Image content requires manual review. Complex tables, indirect wording, and scope continuing across pages can still require correction.
