"""Rebuild the supplied example records, reports and comparison using the public CLI."""
from pathlib import Path
import subprocess
import sys

from forecast import load_json


ROOT = Path(__file__).resolve().parent
EXAMPLES = ROOT / "examples"
RESULTS = ROOT / "results"


def run_case(name, project_name, revisions=()):
    record = RESULTS / (name + ".json")
    command = [sys.executable, "-B", str(ROOT / "forecast.py"), str(EXAMPLES / project_name)]
    for revision in revisions:
        command += ["--revision", str(EXAMPLES / revision)]
    command += ["--output", str(record), "--report", str(RESULTS / (name + ".md"))]
    subprocess.run(command, check=True)
    return load_json(record)


def dates(row):
    material = row["materials"]["frp"]
    milestones = row["milestones"]
    return [row["external_ifc"], row["buffered_ifc"], milestones["design30"]["required"], milestones["design60"]["required"],
            material["entered_site_need_by"], material["need_by"], material["unbuffered_order_by"], material["buffered_order_by"],
            material["release_ready"], milestones["ifc"]["forecast_or_actual"], row["external_ifc_forecast"]]


def comparison(base, meeting, recovery, vendor, fiber, review):
    labels = ["Submitted external IFC", "Internal IFC deadline", "30% design due", "60% design due", "Entered site need-by",
              "Delivery date used for ordering", "Last order date before buffer", "Buffered order action", "Forecast design release for ordering",
              "Forecast physical design completion", "External planning date under selected convention"]
    rows = ["| " + " | ".join(entries) + " |" for entries in zip(labels, dates(base), dates(meeting))]
    m = meeting["materials"]["frp"]
    frp, early = base["materials"]["frp"], recovery["materials"]["frp"]
    window = base["window_conflicts"]["construction"]
    table = ["| Scenario | Design / checking / vendor hours scheduled | Physical IFC | Paired external planning date |",
             "|---|---|---|---|"]
    for label, row in [("Internal", meeting), ("Contract final design", vendor), ("Contract final design and add fiber review", fiber)]:
        pool = row["scheduled_hours_by_pool"]
        table.append(f'| {label} | {pool.get("design",0):g} / {pool.get("checking",0):g} / {pool.get("vendor",0):g} | {row["milestones"]["ifc"]["forecast_or_actual"]} | {row["external_ifc_forecast"]} |')
    return "\n".join(["# North Valley scenario comparison", "",
        "The project manager’s external Issued for Construction (IFC) target is September 30, 2027. Both scenarios use the same illustrative project, material-release dependencies and staff. Only the scheduling policy changes between the first two runs.", "",
        "| Control or result | Published v2 | November 13 working direction |", "|---|---|---|", *rows, "",
        "The v2 external planning date shows when the physical package could first be available. The November scenario adds 45 calendar days to the internal forecast to show the paired external planning date. An actual external transmittal has yet to be recorded.", "",
        f"**The ordering constraint precedes design.** The November order action falls {m['release_days_after_action']} days before the forecast release on {m['release_ready']}. Even an order placed on release day gives an earliest receipt of {m['earliest_delivery_from_release']} against the advance delivery target of {m['policy_delivery_target']}. Engineering and procurement need to decide whether an earlier package can release the material.", "",
        f"**The crew window is too short under the submitted plan.** An order on {frp['modeled_order']} gives expected pole delivery on {frp['forecast_receipt']}. The crew could start {window['earliest_start']} and finish {window['earliest_finish_without_window']} if the window were extended, {window['gap_days']} calendar days after it closes. Until a change is entered, the achievable in-service date within the existing window is blank.", "",
        f"**One-input recovery under v2.** The engineer first acknowledges the conflicts. Changing only the pole order to {early['modeled_order']} moves forecast delivery to {early['forecast_receipt']}, construction start to {recovery['milestones']['construction_start']['forecast_or_actual']}, and in-service to {recovery['milestones']['in_service']['forecast_or_actual']}. Status is **{recovery['status']}**. The original submission and earlier findings remain in the run history. Supplier, permit, crew, outage and resource commitments still need confirmation. The recovery demonstrates the v2 case only.", "",
        "### Capacity and fiber sensitivity under the November policy", "", *table, "",
        f"The vendor scenario assigns final design to a six-hour-per-workday vendor pool available August 25, 2027. The provisional award date is {vendor['contracting_review']['ready_date']}. Internal scoping and other independent work can proceed during acquisition. The last row adds three entered workdays for fiber review between final design and checking. Technical clearance and pole-replacement decisions remain with the engineer.", "",
        "### Files for the walkthrough", "",
        "- [Published v2 report](v2.md) and [calculation record](v2.json)",
        "- [November working-policy report](meeting.md) and [calculation record](meeting.json)",
        "- [Acknowledged submission and one-input recovery](recovery.md) and [revision history](recovery.json)",
        "- [Contractor scenario](contracted.md) and [contractor plus fiber scenario](contracted-fiber.md)",
        "- [Example of a fictional business-case excerpt and an engineer-added risk](review.md) and [run record](review.json)", "",
        f"The risk workflow example contains {sum(r['code']=='assessment_candidate' for r in review['risks'])} source-passage candidates and {sum(r['code']=='engineer_entry' for r in review['risks'])} engineer-added risk. No actual North Valley business case or signed review was provided.", ""])


def main():
    RESULTS.mkdir(exist_ok=True)
    base = run_case("v2", "north-valley-v2.json")
    meeting = run_case("meeting", "north-valley-meeting.json")
    recovery = run_case("recovery", "north-valley-v2.json", ["acknowledge-v2.json", "recover-order.json"])
    vendor = run_case("contracted", "north-valley-contracted.json")
    fiber = run_case("contracted-fiber", "north-valley-contracted-fiber.json")
    review = run_case("review", "north-valley-v2.json", ["candidate-excerpt.json", "add-field-risk.json"])
    (RESULTS / "comparison.md").write_text(comparison(base, meeting, recovery, vendor, fiber, review), encoding="utf-8")
    print("Rebuilt six North Valley reports and calculation records, plus results/comparison.md.")


if __name__ == "__main__":
    main()
