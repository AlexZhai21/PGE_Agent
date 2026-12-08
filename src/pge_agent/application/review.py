"""Engineer-facing findings derived from a saved engineering calculation."""

from ..engineering.forecast_review import material_assessment


def material_finding(row):
    summary = f"{row['name']} — required on site {row['need_by']} for construction starting {row['calculation_inputs']['construction']}."
    scenario = row.get("historical_scenario")
    dates = scenario or row
    if dates["formal_order_by"]:
        lead = (
            f"Using the historical {scenario['weeks']}-week estimate"
            if scenario
            else f"Using the {row['lead_weeks']:g}-week lead"
        )
        summary += (
            f" {lead}, the procurement start deadline is {dates['initiate_by']} "
            f"and the order-by date is {dates['formal_order_by']}."
        )
    if dates["assumed_order_date"]:
        earliest = row["calculation_inputs"]["earliest_initiation"]
        summary += (
            f" If procurement starts {earliest}, the assumed order date "
            f"is {dates['assumed_order_date']}."
        )
    elif row["actual_order_date"]:
        summary += f" The recorded order date is {row['actual_order_date']}."
    if row.get("lead_range_weeks"):
        low, high = row["lead_range_weeks"]
        summary += f" Applicable supplier quotes range from {low:g} to {high:g} weeks. The dates shown use {high:g} weeks."
    elif row.get("supplier_candidates") and row.get("lead_source"):
        summary += f" Supplier basis: {row['lead_source']}."
    arrival = row["confirmed_delivery"] or row["expected_delivery"]
    if arrival:
        basis = (
            "Verified delivery" if row["confirmed_delivery"] else "Estimated delivery"
        )
        margin = row["delivery_margin_days"]
        timing = f"{-margin} days late" if margin < 0 else "on time"
        return f"{summary} {basis} on {arrival} is {timing}."
    if scenario:
        delay = scenario["days_late"]
        timing = f"{delay} days late" if delay > 0 else "within the site deadline"
        return f"{summary} Estimated arrival is {scenario['arrival']}, {timing}. Confirm the current lead or site delivery."
    candidates = row.get("supplier_candidates", [])
    if candidates:
        options = ", ".join(f"{r['supplier']} ({r['weeks']} weeks)" for r in candidates)
        return (
            f"{summary} Confirm the supplier to calculate the order-by date: {options}."
        )
    if not dates["formal_order_by"]:
        summary += " The order-by date is undetermined until the lead time is verified."
    return f"{summary} {row['reason']}"


def material_verdict(context):
    return material_assessment(context)["summary"]


def conductor_finding(context):
    result = context["conductor"]
    if result["applicable"] is None:
        return "Conductor assessment is available if the engineer identifies conductor work."
    if not result["applicable"]:
        return "The engineer confirmed a conductor assessment is unnecessary for this scope."
    if result["selected"]:
        if result["selected"] not in result["approvable"]:
            return f"Review the previous selection of {result['selected']} against the revised inputs."
        return f"Approved conductor: {result['selected']}. Procurement uses this specification."
    if result["recommendation"]:
        return f"The workbook comparison favors {result['recommendation']}. Review the comparison before approving a change."
    entry = context["project"]["conductor"]
    if not entry["amps"] or not entry["season"]:
        return "Conductor assessment is pending. Confirm the required ampacity and rating season."
    if not result["candidates"]:
        return "Select conductor candidates to compare against the required rating."
    if all(r["eligible"] is False for r in result["candidates"]):
        return "None of the assessed conductors meets the required seasonal rating."
    if result["tied_financial_candidates"]:
        return "The conductor cost comparison is tied. Review the eligible options."
    return "Conductor selection is pending. Review the screening result and candidate comparison."


def review_message(context, previous):
    previous = previous or {}
    lines = []
    hours = context.get("hours")
    if hours and (
        hours != previous.get("hours")
        or context.get("guardrails") != previous.get("guardrails")
    ):
        count, rate = hours["affected_locations"], hours["rate"]
        basis = {
            "provisional": "provisional work type",
            "transmission": "transmission only",
            "distribution": "transmission and distribution",
            "distribution_fiber": "transmission, distribution and fiber",
        }[hours["rate_basis"]]
        lines.append(
            f"Calculated {hours['total']:g} engineering hours across {count} affected locations. "
            f"Baseline: {count} × {rate:g} hours = {hours['baseline']:g} ({basis})."
        )
        old_hours = previous.get("hours", {})
        if old_hours and old_hours["total"] != hours["total"]:
            lines.append(f"Previous total: {old_hours['total']:g} hours.")
    old_dates = {
        r["phase"]: r["latest"]
        for r in previous.get("guardrails", {}).get("milestones", [])
    }
    for row in context.get("guardrails", {}).get("milestones", []):
        old = old_dates.get(row["phase"])
        if old and old != row["latest"]:
            lines.append(
                f"{row['phase']} latest date moved from {old} to {row['latest']}."
            )
    old_materials = {m["name"]: m for m in previous.get("materials", [])}
    for row in context["materials"]:
        old = old_materials.get(row["name"])
        if row != old:
            lines.append(material_finding(row))
            if (
                old
                and old["status"] in ("blocked", "clarify")
                and row["status"] == "confirmed"
            ):
                lines.append(f"The delivery conflict for {row['name']} is resolved.")
    if not previous or material_verdict(context) != material_verdict(previous):
        lines.append(material_verdict(context))
    if not previous or conductor_finding(context) != conductor_finding(previous):
        lines.append(conductor_finding(context))
    return (
        "\n".join(lines)
        or "Saved the reviewed inputs. The engineering findings are unchanged."
    )
