# How a T-Line forecast works

One AA starts one project. The engineer confirms the requested construction date and affected location count. The deliverable is a revisioned PDF with a work plan, forecast IFC, material actions, hours, risks and assumptions. The agent can produce a conditional draft when some evidence is missing. An engineer accepts the exact PDF after resolving critical issues.

## From upload to approval

| Stage | What happens | What the engineer sees |
| --- | --- | --- |
| Read the AA | The reader extracts text, tables and direct statements by page. In an explicitly enabled synthetic session, the model can also propose facts from narrative text. Each proposed literal must match its cited lines. Scanned or unreadable pages are flagged for manual review. | Confirm construction start and affected locations. Review source pages or choose between competing facts when necessary. Optional inputs include material scope and staff counts. |
| Assess the project | The application pins a rulebook, assesses conductor options, checks procurement, requests available historical context, calculates hours and establishes design deadlines. | A controlling procurement conflict pauses the run with the affected material and dates. A conductor change requires a choice. Routine calculations stay behind the conversation. |
| Build the plan | The model proposes tasks, dependencies, role assignments, effort and staffing. The scheduler checks the proposal and returns concrete conflicts for up to three attempts. | A draft PDF, or a decision the engineer needs to make. The agent can explain the current plan in chat. Hard schedule misses remain visible even after the model exhausts its attempts. |
| Review or revise | Questions leave the forecast intact. Hosted chat proposes changes for confirmation. Review inputs also supports edits, including supplier evidence, staffing, the contractor toggle, holiday exclusions and reviewed task hours. | Applying a change produces a new revision. The previous AA evidence, calculations and PDF remain accessible. |
| Approve | The server checks the current revision, critical findings, pending changes and PDF digest. | Approve and download the same PDF. Its assumptions remain in the approved document. A later change requires a new review. |

## Engineering calculations

### Materials

For each required long-lead material, the on-site deadline is **construction start minus 30 calendar weeks**, or an earlier project-specific need-by date. Working backward from that deadline gives two actions.

1. **Place the formal order by** the on-site deadline minus the applicable lead time.
2. **Start procurement by** the formal order deadline minus the provisional two-week allowance.

The initial feasibility check compares the start-procurement deadline with the earliest procurement start. The default is the saved forecast calculation date. A later project-specific procurement start takes precedence. Negative slack is the number of calendar days the unprocured scenario misses by. During scheduling, the formal order also has to wait for the 30% field walkdown and closure of comments. The PDF shows the resulting order, projected arrival and days before the site deadline.

A dated project quote takes precedence over catalog estimates. Catalog matching checks the applicable material family, specification, supplier and strand limits. With no supplier selection, an applicable quote is identified as an assumption. If several quotes apply, the calculation shows the range and uses the longest lead for the conservative deadline. When supplier choice changes whether the material fits, the engineer is asked to resolve it. Uncovered strand ranges or unrelated components receive no guessed lead. Historical estimates are displayed separately.

An actual order uses its verified order date plus the applicable lead. A verified site commitment can establish feasibility directly. The allowance applies once to outstanding procurement. An unverified stock or reservation claim does not establish site delivery. If a confirmed delivery misses a fixed earlier need-by date, moving construction alone may leave the conflict unresolved. Feasible dated lead-time assumptions can support approval without a promised delivery date.

### Conductors

The workbook supplies the screening questions, weights, seasonal ratings, prices and structure rates. The screen evaluates the prerequisite and weighted evidence. Technical eligibility compares the required seasonal ampacity with the candidate rating. An advanced option also needs its applicable screen.

The comparison uses each candidate's reviewed wire length, catalog price, structure quantities and remaining workbook costs. An engineer can confirm the workbook geometry of three wire lengths per route mile. Normalized cost is total dollars divided by route miles, rated amps and 1,000. The system can recommend the lowest normalized-cost eligible candidate when the evidence distinguishes one. Missing costs, a tie or pending screening stay visible. The engineer can retain the current specification or approve a change. A substitution gets its own procurement record and recalculated hours and schedule. A reservation for the previous specification does not carry over.

### Engineering workload and dates

| Quantity | Calculation or rule |
| --- | --- |
| Baseline hours | Confirmed affected locations × applicable rate. The provisional rate is 12 hours per location. Confirmed T-Line only uses 10, T-Line with distribution uses 16, and T-Line with distribution and fiber uses 20. The circuit inventory is a separate count. |
| Adjusted hours | Baseline plus reviewed, scoped adjustments. An approved advanced conductor can add reviewed hours for the affected subset. Missing permitting, terrain or specialty-material policies do not create automatic stacked adders. |
| Design deadlines | Standard complexity uses 16 and 8 weeks before construction for 30% and 60% design. High complexity uses 20 and 10 weeks. Internal targets are six weeks earlier. Very-high offsets require engineering direction. |
| Task allocation | The hosted agent gives each task a relative effort and a project-specific rationale. The application first reserves engineer-reviewed hours, then distributes the remainder in proportion to the proposed weights. Rounding preserves the total. If relative effort is unsupported, the remaining allocation stays open. No fixed phase percentages are used. |
| Working duration | Role hours ÷ (headcount × allocation fraction × hours per workday), rounded up to working days. The working calendar uses weekdays and any supplied holidays. Engineering and independent QC have separate capacity. An explicit zero means no available staff. |
| Forecast IFC | Work backward from the 30% and 60% internal targets and the walkdown's applicable formal-order deadline. Respect an earlier supplied external IFC commitment. Then schedule within actual or assumed availability. The finish of final independent QC gives the forecast IFC. No current rule converts that finish into an external commitment. |
| Deadline and reserve checks | A backward pass applies design, release and procurement limits. The forward schedule reveals deadline misses and days of reserve used. The report identifies the chain of tasks controlling release. |
| Contracting | Internal hours or capacity shortfalls inform a recommendation. The engineer selects contracted engineering. The application moves the first scheduled engineering start by three calendar months plus fifteen days and applies that delay once to the engineering schedule. The requested dates and supplier commitments remain the comparison basis. |

If staffing is unknown, the model may propose staffing for a conditional schedule. The PDF identifies that assumption for the approving engineer. With no supported allocation or capacity scenario, the report shows what prevents dating IFC. Changing the available staff, allocation, count, work type or conductor recalculates the affected results.

After the agent proposes tasks and effort, the scheduler shows it the dates for staging design near the targets and for continuing work through both phases. The comparison includes the actual walkdown finish and the resulting material delivery margins. The agent chooses timing for 30% and 60% separately. It can also request a specific finish. A choice that deliberately leaves available time idle must cite the project basis. The scheduler then checks the chosen combination. Developer mode retains the comparisons, choices and reasons.

Each role works on one task at a time. Separate roles can work in parallel within a phase. The comparison keeps the same effort, staffing and project availability. Without an earlier project or staff start, it uses the first planned mobilization, which may be a walkdown needed for ordering. Reduced staffing or a late start can consume reserve or miss a deadline.

Open **Review inputs → Project and milestones → Preferred design timing** to change either phase. Timing and staffing edits keep the same task estimates so you can see the effect of that change. **Use contracted engineering?** is at the top of **Review inputs** and in the optional staffing section at intake. Selecting **Yes** applies the contracting allowance once and checks the adjusted dates. Each revision retains its original PDF.

For very-high complexity, use **Review inputs → Project-specific design deadlines** to supply the engineer’s 30% and 60% dates and their basis. On projects with a supported rule, the earlier of that rule and the supplied deadline controls.

## Report, supporting data and inspection

The register in section 7 accepts two sources. An AA entry carries its page and original statement, including any explicitly documented critical path. A calculated entry identifies its engineering check and uses the current revision’s values. After every forecast the application traces the dated dependencies controlling IFC and checks material arrival against site need, remaining design reserve, release and permit deadlines, and available staff or hour budgets. Resolving a condition removes its calculated risk from the new revision. A zero-day material margin remains visible even when the projected delivery meets the deadline.

The material result states whether the requested construction date is **infeasible under reviewed procurement inputs**, **missed under the proposed plan**, **undetermined**, or **supported** under the recorded assumptions or verified delivery. A known miss names the material, its arrival, its site deadline and the days late. The application checks again after the agent sequences the walkdown and specifications. Missing lead or ordering evidence keeps affected results open.

The [planning and report prompts](../src/pge_agent/planning/prompts.py) describe what the author may propose and what the writer may report. The [AA reader instructions](../src/pge_agent/intake_model.py) require page citations. The [forecast conversation instructions](../src/pge_agent/application/conversation.py) distinguish questions from proposed edits. In **Developer mode → Agent instructions used for this forecast**, you can inspect the saved planning and writing instructions for the revision. The forecast records when a timing edit reuses the prior work plan.

The landscape PDF fills the eight sections, field labels, milestone rows, material columns and hours categories of the supplied PG&E v2 template. Rows expand and headers repeat when content needs another page. The hosted agent proposes the plan and writes four executive-summary bullets after validation. The application populates dates, hours and supplier facts from the saved calculation. The milestone table shows the required dates, with projected design finishes and internal targets identified separately. An external IFC target can be entered under **Review inputs → Project and milestones**. The unresolved IFC buffer is displayed in its own template cell.

The hours table always includes scoping/modeling, 30% design, 60% design, 90%/IFC, construction support and closeout/as-built. It sums the proposed or engineer-reviewed task hours in each category. Post-release work needs supporting project scope or reviewed effort. It contributes to total labor and follows IFC. Closeout can have estimated hours while the construction finish is pending. A project-wide range or confidence assessment needs a recorded engineering basis. Both can be supplied under **Review inputs → Schedule, workload and risks**. Changes to the underlying scope or labor invalidate an earlier estimate. The optional workload review shows each task's proposal and rationale. An open conductor question does not authorize a labor line. The workbook screen itself has no fixed labor allowance.

The material table gives the formal order deadline and the earlier procurement initiation deadline. A current dated match, a verified delivery and a historical what-if have different statuses. For a historical FRP estimate, the lead and both illustrative deadlines are marked as a scenario in each cell. The PDF also retains the final planning caveat. Outage cost estimates with engineer-supplied scope and source appear under the assumptions when available.

The private directory `.local/references/forecast-rules/` holds the operational engineering policy, dated supplier leads and conductor catalog. Each session keeps the versions and hashes it used. The separate private provenance record maps them to the PG&E sources. Meeting notes and development instructions are outside the runtime rulebook. The Group 1 adapter accepts available, validated historical results and limitations. Absent history is explicitly reported. The forecast never substitutes synthetic historical statistics.

| Rule or output | Source used for this edition |
| --- | --- |
| Location rates, complexity deadlines, design reserve and site readiness | December 4 facilitator record and the engineering specification. The December 4 clarification places site readiness 30 weeks before construction. |
| Procurement allowance | November 13 discussion and the agreed two-week provisional pilot assumption. |
| Supplier leads and ordering gate | November 19 supplier update forwarded December 1, and December 1 direction on walkdown and comments. An applicable dated project quote can refine the forecast. |
| Contracted engineering | The November 13 discussion describes an approximate 3.5-month allowance. The calendar conversion and once-only application are implementation conventions for this pilot. |
| Conductor screen, seasonal ratings and costs | Advanced Conductor Consideration Template. The filled Tulucay/Napa workbook checks formula parity. |
| Required PDF sections | TLine Project Forecast Report Template v2. Later working engineering rules supply the calculations within that structure. |

The [local provenance register](../.local/references/forecast-rule-provenance.md) identifies the preserved source documents. Consult the [engineering policy](../.local/references/forecast-rules/engineering-policy.json), [supplier catalog](../.local/references/forecast-rules/supplier-leads.json) and [conductor reference](../.local/references/forecast-rules/conductor-catalog.json) for the installed edition. Developer mode shows the rules applied to an individual project.

Developer mode shows source evidence and the saved inputs and outputs for the calculations, planning attempts, schedule checks, report and approval. The local workflow uses ordinary Python stage functions. SQLite persists conversations, rules, revisions, original PDFs and generated PDFs. The React client displays backend results and submits decisions.

| Implementation | Responsibility |
| --- | --- |
| [Intake](../src/pge_agent/intake.py) and [model-assisted reading](../src/pge_agent/intake_model.py) | Page extraction, typed facts, evidence checks and ambiguity. |
| [Engineering](../src/pge_agent/engineering/) | Rulebook loading, conductor evaluation, materials, labor and guardrails. |
| [Group 1 boundary](../src/pge_agent/providers/group1.py) | Retrieve and validate external historical context when available. |
| [Planner and scheduler](../src/pge_agent/planning/forecast.py) | Model proposal, deterministic validation, capacity scheduling, bounded repair and report narrative. |
| [Reporting](../src/pge_agent/reporting/forecast.py) | Render a revision’s forecast to immutable PDF bytes. |
| [Application](../src/pge_agent/application/) and [HTTP entry point](../src/pge_agent/web.py) | Run the stages, handle chat and engineer decisions, persist the session and enforce current-PDF approval. |
| [Frontend](../frontend/src/) | Intake, chat, PDF review, input corrections and developer inspection. |

## Verify the behavior

Use the [README walkthrough](../README.md) for a complete hosted synthetic example. In Summit Crossing, changing 16 locations to 19 adds 36 provisional engineering hours. In North Valley, changing 42 to 45 also adds 36 hours, while the original 110-structure circuit inventory is preserved. Moving construction earlier can make an unplaced order infeasible without changing the labor total. Reducing engineering availability can delay IFC without changing material lead times.

The [test suite](../tests/) also covers table and narrative AAs, alternative scopes, scanned pages, conflicting supplier assumptions, missing data, incorrect conductor eligibility, filled-workbook parity, independent QC, scheduling changes, procurement recovery, revision conflicts and exact-PDF approval. Build the frontend before running the suite so the browser tests exercise the current application.
