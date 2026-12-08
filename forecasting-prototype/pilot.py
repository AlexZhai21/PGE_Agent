"""Configurable planning policy for the transmission-line pilot."""
from datetime import timedelta
from math import ceil
from os import environ
from pathlib import Path

from .forecast import RULES_PATH, hours, load_json

RULES = load_json(RULES_PATH)
PUBLIC_SOURCE = "Public prototype defaults"
PUBLIC_REGISTER = {
    "policy_id": "public-tline-pilot",
    "version": PUBLIC_SOURCE,
    "status": "illustrative defaults",
    "scope": "Transmission-line pilot",
    "rules": {
        "construction_start": {
            "id": "confirmed-construction-start",
            "source": PUBLIC_SOURCE,
            "basis": "Use the construction start confirmed in the project record.",
            "anchor": "confirmed construction start",
        },
        "material_readiness": {
            "id": "public-material-timing",
            "source": PUBLIC_SOURCE,
            "basis": "Check site delivery against the configured advance interval and any earlier site deadline.",
            "advance_weeks": 30,
        },
        "design_deadlines": {
            "id": "public-design-offset",
            "source": PUBLIC_SOURCE,
            "basis": "Apply the configured offsets and internal reserve to the reviewed construction date.",
            "offsets_weeks": {key: RULES["design_offsets"][key] for key in ("standard", "high")},
            "internal_reserve_weeks": 6,
        },
        "engineering_hours": {
            "id": "location-hours",
            "source": PUBLIC_SOURCE,
            "basis": "Use the configured provisional rate until the engineer confirms the work type.",
            "rates_per_location": {
                "provisional": 12,
                **{key: RULES["interface_hours"][key] for key in ("transmission", "distribution", "distribution_fiber")},
            },
        },
    },
    "unresolved": ["Supplier commitments and permit timing", "Phase effort and resource availability"],
    "limitations": ["Validate rule settings against the approved project policy before using the forecast."],
}
register_path = environ.get("PGE_GROUP2_POLICY_PATH")
REGISTER = load_json(Path(register_path)) if register_path else PUBLIC_REGISTER
POLICY = REGISTER["version"]
START_RULE = REGISTER["rules"]["construction_start"]
MATERIAL_RULE = REGISTER["rules"]["material_readiness"]
DESIGN_RULE = REGISTER["rules"]["design_deadlines"]
HOURS_RULE = REGISTER["rules"]["engineering_hours"]
MATERIAL_HOUR_RATES = REGISTER.get("material_hour_rates", RULES["adder_hours"])
MATERIAL_HOURS_SOURCE = REGISTER.get("material_hours_source", PUBLIC_SOURCE)
TARGET_BUFFER = timedelta(weeks=DESIGN_RULE["internal_reserve_weeks"])
MATERIAL_ADVANCE = timedelta(weeks=MATERIAL_RULE["advance_weeks"])


def location_rates():
    return HOURS_RULE["rates_per_location"].copy()


def engineering_estimate(count, interface, material_adders):
    rates = location_rates()
    key = interface or "provisional"
    return hours({"interface": key, "engineering_hours": {"structures": count, "material_adders": material_adders}},
                 {"interface_hours": rates, "adder_hours": MATERIAL_HOUR_RATES})["interface"]


def location_estimate(count, interface):
    estimate = engineering_estimate(count, interface, {})
    return estimate["expected"], location_rates()[estimate["rate_key"]]


def design_deadlines(start, complexity):
    offsets = DESIGN_RULE["offsets_weeks"].get(complexity)
    if offsets is None:
        return {}
    return {name: start - timedelta(weeks=weeks)
            for name, weeks in zip(("30% Design Complete", "60% Design Complete"), offsets)}


def validate_milestone(name, proposed, deadline):
    if proposed > deadline:
        return (f"{name} is proposed for {proposed}, after the latest date {deadline}.",
                "Move the design milestone earlier or review the construction start with the project manager.")
    return None


def material_timing(start, material, *, actual_order=None):
    need = start - MATERIAL_ADVANCE
    if material.need_by:
        need = min(need, material.need_by)
    transit = None if material.lead_weeks is None else timedelta(days=ceil(material.lead_weeks * 7))
    latest_order = need - transit if transit is not None else None
    order = actual_order or material.planned_order
    receipt = order + transit if transit is not None and order else None
    return need, latest_order, receipt
