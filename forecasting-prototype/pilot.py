"""December 4 planning policy for the integrated T-Line pilot."""
from datetime import timedelta
from math import ceil

from .forecast import RULES_PATH, hours, load_json

POLICY = "PG&E working direction 2026-12-04"
RULES = load_json(RULES_PATH)
TARGET_BUFFER = timedelta(weeks=6)
MATERIAL_ADVANCE = timedelta(weeks=30)


def location_rates():
    return {**RULES["interface_hours"], "provisional": 12}


def location_estimate(count, interface):
    rates = location_rates()
    key = interface or "provisional"
    estimate = hours({"interface": key, "engineering_hours": {"structures": count}},
                     {**RULES, "interface_hours": rates})["interface"]
    return estimate["expected"], rates[key]


def design_deadlines(start, complexity):
    if complexity not in ("standard", "high"):
        return {}
    offsets = RULES["design_offsets"][complexity]
    return {name: start - timedelta(weeks=weeks)
            for name, weeks in zip(("30% Design Complete", "60% Design Complete"), offsets)}


def validate_milestone(name, proposed, deadline):
    if proposed > deadline:
        return (f"{name} is proposed for {proposed}, after the latest date {deadline}.",
                "Move the design milestone earlier or review the construction start with the project manager.")
    return None


def material_timing(start, material):
    need = start - MATERIAL_ADVANCE
    if material.need_by:
        need = min(need, material.need_by)
    transit = None if material.lead_weeks is None else timedelta(days=ceil(material.lead_weeks * 7))
    order = need - transit if transit is not None else None
    receipt = material.planned_order + transit if transit is not None and material.planned_order else None
    return need, order, receipt
