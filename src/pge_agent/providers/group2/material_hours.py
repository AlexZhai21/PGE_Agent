"""Resolve the documented material allowances against reviewed project scope."""
import re

from group2_forecasting.pilot import MATERIAL_HOUR_RATES

from ...contracts.group2 import Finding


OPERATION = "calculate_hours"
RULE_ID = "material-engineering-hours"
EVIDENCE_ID = f"group2:{OPERATION}:{RULE_ID}"
MATERIAL_NAMES = {
    "frp": "FRP poles",
    "specialty_steel": "TSP, LDSP, and other specialty steel",
    "advanced_conductor": "Advanced conductor review",
}
MATERIAL_PATTERNS = {
    "frp": re.compile(r"\b(?:frp|fiberglass|fibreglass|fib(?:er|re) reinforced polymer)\b"),
    "specialty_steel": re.compile(r"\b(?:tsp|ldsp|(?:specialty|tubular|light duty) steel)\b"),
}


def open_input(kind, field, message):
    return Finding(id=f"material-hours:{kind}", rule_id=RULE_ID, kind="missing_required",
                   severity="warning", message=message, affected_fields=[field],
                   evidence_ids=[EVIDENCE_ID])


def reviewed_adjustments(project, active_materials, scope):
    # Procurement descriptions prompt review. Procurement quantities may include
    # spares or other units and cannot establish an affected location count.
    descriptions = [re.sub(r"[^a-z0-9]+", " ", f"{item.name} {item.specification or ''}".casefold())
                    for _, item in active_materials]
    applied, findings = {}, []
    for kind, pattern in MATERIAL_PATTERNS.items():
        name = MATERIAL_NAMES[kind]
        count_field = f"{kind}_locations"
        count = getattr(scope, count_field, None)
        reviewed_rate = scope.specialty_steel_hours_per_location if scope and kind == "specialty_steel" else None
        if count is None and reviewed_rate is None and not any(pattern.search(row) for row in descriptions):
            continue
        if count is None or count > project.affected_locations:
            findings.append(open_input(kind, "affected_locations",
                f"Confirm the affected location count for {name} within the reviewed project scope. "
                "Enter zero if the allowance does not apply."))
            continue
        low, high = MATERIAL_HOUR_RATES[kind]
        rate = low if low == high else reviewed_rate
        if count and (rate is None or not low <= rate <= high):
            findings.append(open_input(kind, "affected_locations",
                f"Review a {low:g}–{high:g} hour allowance per specialty steel location. "
                f"The {count} affected locations give a planning range of {count * low:g}–{count * high:g} added hours."))
            continue
        applied[kind] = {"structures": count, "expected_rate": rate if count else None}
    return applied, findings
