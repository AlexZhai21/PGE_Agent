# Verification and handoff

Verified locally with Python 3.11.9 on November 19, 2026. Before modifying the prototype, the original eight checks passed and the original example reproduced its saved JSON byte for byte. After the changes, **33 automated tests passed**. All six delivered reports were regenerated twice with identical output, then compared with their calculation records.

| Coverage | Checks and outcome |
|---|---|
| Existing behavior · 8 checks | Published v2 high complexity gives August 31 internal IFC, April 13 for 30% and June 22 for 60%. The two labor estimates reproduce 756 and 766.5 hours. Single procurement buffer, shared capacity, procurement recovery, contracting, unknown material, missing outage, tubular steel and cycle handling passed. |
| Scheduling · 11 checks | November internal IFC August 16, delivery April 22, unbuffered order December 3, 2026 and buffered order November 19, 2026. Tested separate shipping, missing construction anchor, fixed windows, actual orders and receipts, partial progress, zero capacity, unconfirmed staff, invalid policy offsets and dates. A missed outage window retains its driver and day gap. |
| Engineering · 8 checks | Six stakeholder statuses, fiber clearance and changed review dates, unavailable vendor, overlap and explicit award activities replacing the 106-day scenario. Verified 22 source references and the requirement for evidence before labeling hours as actuals. Tested sourced phase allocations, separate allowances and engineer-reviewed conductor inputs. |
| Review and reports · 6 checks | One changed order improves delivery and restores the v2 window. Prior dates, risks, reviewer and reasons persist. A changed issue needs a new acknowledgment. Confirming an infeasible forecast preserves its conflicts. Tested candidate and engineer risk evidence, missing inputs, stale review IDs, preservation of PM dates and reconciliation to Markdown. |

## Walkthrough outcomes

- **Both policies.** Physical design finishes August 19 in the internal-delivery scenario. This precedes the v2 internal deadline by 12 days, but misses the November internal deadline by three. Keeping the proposed 45-day pairing gives October 3 externally, three days beyond the project manager’s September 30 target.
- **Materials and construction.** Under the November policy, the design release is 145 days after the buffered order action. The planned July 12 FRP order gives a November 29 receipt, 12 days after the entered site need. The earliest conditional construction finish is December 23, eight days beyond the December 15 window.
- **Recovery.** Under v2, moving only the FRP order to May 28 gives October 15 receipt, November 18 construction start and December 15 in service. The feasibility status is unverified pending staffing, supplier, permit, outage and crew commitments.
- **Delivery choice.** Under the November policy, shifting 162 final-design hours to the illustrative vendor moves design completion from August 19 to October 15. Adding the three-workday fiber review moves it to October 20. No technical clearance outcome has been assumed.
- **Report and diagram.** The six Markdown reports agree with their JSON records on PM, required, projected and actual milestone dates, purchasing and material release/delivery dates, active risk IDs, and both hour totals. Each sample’s activity plan schedules 767 rounded design and checking hours. The diagram was visually inspected for the sources, separate date and hour calculations, risk checks and engineer feedback loop.

## Limits that affect interpretation

The historical register supplies 22 seed reference entries and zero verified actual-hour records. The project has no connected live operating tables, project-specific AA or business case, signed PM baseline, or authenticated engineer approvals. The demonstration uses illustrative inputs and attributed test reviews. A five-year daily-capacity scheduler evaluates the entered work order. An accepted review records the engineer’s decision about that run. Technical clearances, authorized vendor commitments and final policy approval remain with PG&E.

For the exact commands and inputs, see [the run guide](README.md). The unresolved decisions and proposed owners are in [the PG&E clarification list](../pge-clarifications.md).
