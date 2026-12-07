"""Typed Streamlit inputs shared by draft review and targeted corrections."""

from datetime import date

import pandas as pd
import streamlit as st

from ..contracts.engineering_inputs import ConductorCandidate, ConductorInputs, EngineerRisk, StaffResource
from ..contracts.group2 import EngineeringMaterial


DATE_FIELDS = {"target_ifc", "need_by", "planned_order", "actual_order", "confirmed_delivery",
               "lead_as_of", "available_from", "available_until"}
NUMBER_FIELDS = {"voltage_kv", "line_miles", "available_engineering_hours", "required_ampacity",
                 "cost_per_foot", "other_cost", "quantity", "lead_weeks", "fraction_fte", "value"}
BOOL_FIELDS = {"reserved", "in_stock", "parallel_work_allowed", "independent_qc",
               "outage_required", "contracted_engineering", "idle_facility_removal"}
OPTIONS = {"complexity": ["standard", "high", "very_high"],
           "interface": ["transmission", "distribution", "distribution_fiber"]}


def scalar(field, value, key):
    label = field.replace("_", " ").capitalize()
    if field in DATE_FIELDS:
        result = st.date_input(label, date.fromisoformat(value) if value else None, key=key)
        return result.isoformat() if result else None
    if field == "project_type":
        choices = list(dict.fromkeys([value, "Transmission line", "Pole replacement", "Reconductor", "Line rebuild"]))
        return st.selectbox("Project type", choices, key=key)
    if field in OPTIONS or field in BOOL_FIELDS:
        choices = [None, *OPTIONS.get(field, [True, False])]
        return st.selectbox(label, choices, index=choices.index(value), key=key,
                            format_func=lambda v: "Unknown" if v is None else str(v))
    if field in NUMBER_FIELDS or field == "affected_locations":
        return st.number_input(label, value=value, min_value=1 if field == "affected_locations" else 0.0, key=key)
    text = st.text_input(label, value=value or "", key=key)
    return text if text or value == "" else None


def table(label, rows, columns, key):
    config = {}
    frame = pd.DataFrame(rows, columns=columns)
    for col in columns:
        if col in DATE_FIELDS or col == "date":
            frame[col] = pd.to_datetime(frame[col]).dt.date
            config[col] = st.column_config.DateColumn()
        elif col in NUMBER_FIELDS or col == "count":
            config[col] = st.column_config.NumberColumn(min_value=0, step=1 if col == "count" else None)
        elif col in BOOL_FIELDS or col == "required":
            frame[col] = frame[col].map({True: "Yes", False: "No"})
            config[col] = st.column_config.SelectboxColumn(options=["Yes", "No", "Unknown"])
        elif col == "answer":
            config[col] = st.column_config.SelectboxColumn(options=["yes", "no", "unknown", "na"])
        else:
            config[col] = st.column_config.TextColumn()
    st.write(label)
    edited = st.data_editor(frame, column_config=config, hide_index=True, num_rows="dynamic", key=key)
    cleaned = []
    for row in edited.to_dict("records"):
        item = {}
        for col, value in row.items():
            if pd.isna(value) or value == "":
                continue
            if col in BOOL_FIELDS or col == "required":
                value = {"Yes": True, "No": False, "Unknown": None}[value]
            if isinstance(value, date):
                value = value.isoformat()
            item[col] = value
        if item:
            cleaned.append(item)
    return cleaned


def mapping(label, values, field, key):
    rows = table(label, [{"name": k, field: v} for k, v in values.items()], ["name", field], key)
    if any(not row.get("name") for row in rows) or len({row["name"] for row in rows}) != len(rows):
        raise ValueError(f"Enter a unique name for each row of {label}.")
    return {row["name"]: row.get(field) for row in rows}


def conductor_field(field, value, key):
    if field == "screening_answers":
        return mapping("Screening answers", value or {}, "answer", key)
    if field != "candidates":
        return scalar(field, value, key)
    candidates = []
    for index in range(3):
        row = value[index] if value and index < len(value) else {}
        prefix = f"{key}-{index}"
        st.write(f"Conductor candidate {index + 1}")
        inputs = {col: scalar(col, row.get(col), prefix+col) for col in ("candidate_id", "cost_per_foot", "other_cost")}
        for col in ("seasonal_ampacity", "structure_modifications", "modification_unit_costs"):
            inputs[col] = mapping(col.replace("_", " ").capitalize(), row.get(col, {}), "value", prefix+col)
        if any(inputs.values()) or any(inputs[k] is not None for k in ("cost_per_foot", "other_cost")):
            candidates.append(ConductorCandidate.model_validate(inputs).model_dump(mode="json"))
    return candidates


def edit_field(field, value, key):
    if field.startswith("conductor."):
        return conductor_field(field.split(".")[1], value, key)
    if field == "conductor":
        data = {col: conductor_field(col, (value or {}).get(col), key+col)
                for col in ConductorInputs.model_fields if col != "schema_version"}
        return ConductorInputs.model_validate(data).model_dump(mode="json") if value or any(data.values()) else None
    models = {"staff_resources": StaffResource, "materials": EngineeringMaterial, "risk_register": EngineerRisk}
    if field in models:
        model = models[field]
        cols = [col for col in model.model_fields if col != "schema_version"]
        return [model.model_validate(row).model_dump(mode="json") for row in table(field.replace("_"," ").title(), value, cols, key)]
    if field == "stakeholders":
        names = ("Transmission planning", "Distribution planning", "Transmission operations", "Distribution operations",
                 "Fiber engineering", "Substation engineering")
        existing = {name.replace("_"," ").casefold() for name in value}
        defaults = {name: None for name in names if name.casefold() not in existing}
        edited = mapping("Stakeholders (report only)", {**value, **defaults}, "required", key)
        return {k: v for k, v in edited.items() if k not in defaults or v is not None}
    if field == "proposed_milestones":
        return mapping("Proposed milestone dates", value, "date", key)
    if field == "engineer_risks":
        return st.text_area("Engineer risk notes", "\n".join(value), key=key).splitlines()
    return scalar(field, value, key)
