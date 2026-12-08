from datetime import date, timedelta
from math import ceil
import re

from .conductor import evaluate


def material_name(value):
    return " ".join(re.sub(r"[-‐‑–]", " ", value.casefold()).split())


def identifies_supplier(material, supplier):
    supplied = material_name(f"{material.name} {material.specification}")
    return bool(re.search(r"\b" + re.escape(supplier.casefold()) + r"\b", supplied))


def matching_leads(material, catalog, conductor_catalog=()):
    description = material_name(material.specification or material.name)
    supplied = material_name(f"{material.name} {material.specification}")
    named_suppliers = {
        row["supplier"].casefold()
        for row in catalog
        if identifies_supplier(material, row["supplier"])
    }
    for name in named_suppliers:
        description = re.sub(r"\b" + re.escape(name) + r"\b", " ", description).strip(
            " :-"
        )
    counts = {int(n) for n in re.findall(r"\b(\d+)\s*strands?\b", supplied)}
    if material.strands is not None:
        counts.add(material.strands)
    if len(counts) > 1:
        return (
            [],
            "Conflicting strand counts. Confirm the strand count before choosing a supplier lead.",
        )
    if len(named_suppliers) > 1:
        return (
            [],
            "The description names multiple suppliers. Confirm which supplier applies.",
        )
    strands = next(iter(counts), None)
    if strands is not None:
        description = re.sub(r"\b\d+\s*strands?\b", "", description).strip(" ,()")
    description = " ".join(description.split())
    catalog_wire = description in {material_name(key) for key in conductor_catalog}
    plain_wire = re.fullmatch(
        r"(?:\d+(?:[./]\d+)?\s+(?:kcmil\s+)?)?(?:aac|acsr|acss)(?: conductor)?",
        description,
    )
    wire_families = (
        set(re.findall(r"\b(?:acss|acsr|aac)\b", description))
        if catalog_wire or plain_wire
        else set()
    )
    matches = []
    missing = "No current catalog entry matches the material details. Confirm the specification or supply a dated quote."
    if material.supplier.strip():
        missing = f"No applicable catalog quote from {material.supplier.strip()} matches these material details."
    for row in catalog:
        if named_suppliers and row["supplier"].casefold() not in named_suppliers:
            continue
        if (
            material.supplier.strip()
            and row["supplier"].casefold() != material.supplier.strip().casefold()
        ):
            continue
        kind = row["specification"]
        if kind == "ACSR/AAC":
            if wire_families not in ({"acsr"}, {"aac"}):
                continue
            if strands is None:
                missing = "The ACSR/AAC supplier lead depends on the strand count. Confirm the count or provide a dated quote."
                continue
            if (
                not (row["min_strands"] or 0)
                <= strands
                <= (row["max_strands"] or float("inf"))
            ):
                missing = f"The supplier catalog has no applicable ACSR/AAC range for {strands} strands. Obtain a dated quote."
                continue
        elif kind == "ACSS":
            if wire_families != {"acss"}:
                continue
        elif kind == "unreserved structure":
            if material.status not in ("unknown", "not ordered") or not re.fullmatch(
                r"(?:unreserved )?(?:structures?|tsp|ldsp|steel poles?)", description
            ):
                continue
        else:
            canonical = material_name(kind)
            normalized = re.sub(r"\bswitches\b", "switch", description)
            if not re.fullmatch(re.escape(canonical) + r"s?", normalized):
                continue
        matches.append(row)
    return matches, missing if not matches else None


def lead_for(material, matches):
    if (
        material.lead_weeks is not None
        and material.lead_source.strip()
        and material.lead_as_of
    ):
        return (
            material.lead_weeks,
            material.lead_source,
            material.lead_as_of.isoformat(),
        )
    if matches:
        # Use the longest applicable quote for an unselected supplier scenario.
        row = max(matches, key=lambda r: r["weeks"])
        basis = f"{row['supplier']} · {row['source']}"
        if not material.supplier.strip() and not identifies_supplier(
            material, row["supplier"]
        ):
            basis += " (supplier assumption)"
        if row["specification"] == "unreserved structure":
            basis += " (unreserved structure scenario)"
        return row["weeks"], basis, row["as_of"]
    return None, None, None


def material_timing(item, start, as_of, rules):
    advance = timedelta(weeks=rules["readiness_weeks"])
    allowance = timedelta(weeks=rules["allowance_weeks"])
    need = min(start - advance, item.need_by or date.max)
    matches, missing_match = matching_leads(
        item, rules["catalog"], rules["conductor"]["catalog"]
    )
    weeks, source, dated = lead_for(item, matches)
    transit = timedelta(days=ceil(weeks * 7)) if weeks is not None else None
    formal = need - transit if transit is not None else None
    initiate = formal - allowance if formal else None
    earliest = max(as_of, item.earliest_initiation or as_of)
    earliest_order = earliest + allowance
    slack = (initiate - earliest).days if initiate else None
    delivery = estimated = assumed_order = None
    committed = bool(item.commitment.strip())
    status = "unknown"
    reason = missing_match or "Confirm procurement status or site delivery."
    if item.delivery and committed:
        delivery = item.delivery
        status = "confirmed" if delivery <= need else "blocked"
        reason = "Site delivery confirmed by " + item.commitment
    elif item.status == "in stock" and committed:
        reason = "Stock identified. Confirm quantity and delivery to this site."
    elif (
        item.status == "ordered"
        and item.order_date
        and committed
        and transit is not None
    ):
        estimated = item.order_date + transit
        status = "conditional" if estimated <= need else "clarify"
        reason = "Actual order plus lead time. Confirm the site delivery date."
    elif item.status == "ordered":
        reason = (
            "Verify the actual order date, elapsed lead to site, or committed delivery."
        )
    elif transit is not None:
        assumed_order = earliest_order
        estimated = assumed_order + transit
        if slack < 0:
            applicable_lead = (
                item.lead_weeks is not None
                and item.lead_source.strip()
                and item.lead_as_of
                or item.supplier.strip()
                or any(identifies_supplier(item, row["supplier"]) for row in matches)
            )
            status = (
                "blocked"
                if item.status == "not ordered" and committed and applicable_lead
                else "clarify"
            )
        else:
            status = "conditional"
        reason = (
            "Projected order misses the deadline. Review existing procurement or revise construction."
            if slack < 0
            else f"Initiate procurement by {initiate} and place the order by {formal}."
        )
    arrival = delivery or estimated
    lead_candidates = (
        matches if not item.supplier.strip() and item.lead_weeks is None else []
    )
    lead_range = None
    if lead_candidates:
        shortest = min(row["weeks"] for row in lead_candidates)
        if shortest != weeks:
            lead_range = [shortest, weeks]
            if (
                assumed_order
                and assumed_order + timedelta(days=ceil(shortest * 7))
                <= need
                < estimated
            ):
                status = "clarify"
                reason = "Supplier selection changes feasibility. Confirm the applicable supplier or a project-specific lead."
    scenario = None
    if weeks is None and delivery is None:
        description = " ".join(
            (item.specification or item.name).lower().replace("-", " ").split()
        )
        for row in rules.get("historical_leads", []):
            if material_name(description) not in {
                material_name(name) for name in row["material_names"]
            }:
                continue
            if item.status not in ("unknown", "not ordered"):
                break
            historical_lead = timedelta(days=ceil(row["weeks"] * 7))
            scenario_arrival = earliest_order + historical_lead
            scenario = dict(
                weeks=row["weeks"],
                source=row["source"],
                initiate_by=(need - historical_lead - allowance).isoformat(),
                formal_order_by=(need - historical_lead).isoformat(),
                assumed_order_date=earliest_order.isoformat(),
                arrival=scenario_arrival.isoformat(),
                days_late=(scenario_arrival - need).days,
            )
            reason = f"The catalog has a historical {row['weeks']:g}-week estimate only. Verify the current lead with the supplier."
            break
    fixed = bool(arrival and item.need_by and arrival > item.need_by)
    if delivery or item.status in ("ordered", "in stock"):
        slack = None
    return dict(
        name=item.name,
        supplier=item.supplier,
        specification=item.specification,
        procurement=item.status,
        evidence=item.commitment,
        lead_weeks=weeks,
        supplier_candidates=lead_candidates,
        lead_range_weeks=lead_range,
        historical_scenario=scenario,
        delivery_margin_days=(need - arrival).days if arrival else None,
        lead_source=source,
        procurement_basis=(
            "verified delivery"
            if delivery
            else "actual order"
            if item.status == "ordered"
            else "verify stock"
            if item.status == "in stock"
            else "unprocured scenario"
        ),
        calculation_inputs=dict(
            construction=start.isoformat(),
            readiness_days=advance.days,
            explicit_need_by=item.need_by.isoformat() if item.need_by else None,
            elapsed_lead_days=transit.days if transit is not None else None,
            provisional_allowance_days=allowance.days,
            earliest_initiation=earliest.isoformat(),
        ),
        calculation="Site need is the earlier of the explicit need and construction minus readiness. "
        "Formal deadline is site need minus lead. Initiation deadline is formal deadline minus the pilot allowance.",
        lead_as_of=dated,
        need_by=need.isoformat(),
        formal_order_by=formal.isoformat() if formal else None,
        assumed_order_date=assumed_order.isoformat() if assumed_order else None,
        actual_order_date=item.order_date.isoformat()
        if item.status == "ordered" and item.order_date and committed
        else None,
        initiate_by=initiate.isoformat() if initiate else None,
        slack_days=slack,
        expected_delivery=estimated.isoformat() if estimated else None,
        confirmed_delivery=delivery.isoformat() if delivery else None,
        earliest_construction=(arrival + advance).isoformat()
        if arrival and not fixed
        else None,
        fixed_need_conflict=fixed,
        status=status,
        reason=reason,
    )


def contracting_condition(rules):
    months = rules.get("contracting_lead_months")
    if months is None:
        return "Contracted engineering selected. This rule edition has no pinned contracting duration. Draft task dates use the internal baseline."
    return f"Contracted engineering adds approximately {months:g} months once to the engineering timeline."


def calculate(project, as_of, rules, retrieve_history, evidence, revision):
    allowance = project.conductor.allowance
    limits = rules["advanced_review_hours_per_location"]
    if (
        allowance
        and allowance.locations
        and not limits["min"] <= allowance.hours_per_location <= limits["max"]
    ):
        raise ValueError(
            f"Use a reviewed advanced conductor rate within {limits['min']}–{limits['max']} h/location."
        )
    start = project.confirmed_start
    conductor = evaluate(project, rules["conductor"], evidence)
    materials = [
        material_timing(item, start, as_of, rules) for item in project.materials
    ]
    blockers = [
        m["name"] + " — " + m["reason"]
        for m in materials
        if m["status"] in ("blocked", "clarify")
    ]
    days = [m["earliest_construction"] for m in materials if m["earliest_construction"]]
    partial = dict(
        revision=revision,
        as_of=as_of.isoformat(),
        project=project.model_dump(mode="json"),
        evidence=evidence,
        rules=rules,
        conductor=conductor,
        materials=materials,
        known_material_lower_bound=max(days, default=None),
        controlling_earliest=max(days)
        if days and len(days) == len(materials) and project.material_scope_confirmed
        else None,
        blockers=blockers,
        applied_rules=[
            {
                "source": "supplier-leads.json or dated project quote",
                "material": m["name"],
                "lead_source": m["lead_source"],
                "lead_as_of": m["lead_as_of"],
                "inputs": m["calculation_inputs"],
                "calculation": m["calculation"],
                "formal_order_by": m["formal_order_by"],
                "status": m["status"],
            }
            for m in materials
        ],
        unknowns=[
            m["name"] + " — " + m["reason"]
            for m in materials
            if m["status"] == "unknown"
        ],
    )
    if blockers:
        return partial
    history = retrieve_history(project)
    complexity = project.complexity or "standard"
    offsets = rules["offsets"].get(complexity, [])
    milestones = []
    for index, phase in enumerate(("30%", "60%")):
        reviewed = project.reviewed_design_deadlines.get(phase)
        standard = (
            start - timedelta(weeks=offsets[index]) if index < len(offsets) else None
        )
        if not (standard or reviewed):
            continue
        latest = min(d for d in (standard, reviewed) if d)
        basis = (
            f"Reviewed project deadline. {project.design_deadline_basis}."
            if reviewed == latest
            else f"Construction minus {offsets[index]} weeks."
        )
        milestones.append(
            dict(
                phase=phase + " design",
                latest=latest.isoformat(),
                target=(latest - timedelta(weeks=rules["reserve_weeks"])).isoformat(),
                basis=f"{basis} Internal target {rules['reserve_weeks']} weeks earlier.",
            )
        )
    rate_key = (
        project.interface
        if project.interface_confirmed and project.interface
        else "provisional"
    )
    rate = rules["rates"][rate_key]
    baseline = project.affected_locations * rate
    adjustments = dict(project.hour_adjustments)
    advanced_review = bool(
        project.conductor.selected
        and set(project.conductor.selected.upper().split()) & {"ACCC", "ACCR"}
    )
    if allowance:
        adjustments["advanced conductor review"] = (
            allowance.locations * allowance.hours_per_location
        )
    total = baseline + sum(adjustments.values())
    reviewed_range = project.workload_range
    if (
        reviewed_range
        and reviewed_range.low is not None
        and not reviewed_range.low <= total <= reviewed_range.high
    ):
        raise ValueError(
            f"The reviewed project range must contain the expected total of {total:g} hours."
        )
    unknowns = partial["unknowns"]
    if advanced_review and allowance is None:
        unknowns.append("Review advanced-conductor hours for the applicable locations.")
    if not project.material_scope_confirmed:
        unknowns.append("Confirm the complete long-lead material scope.")
    if conductor["applicable"] and not (
        project.conductor.current_material or project.conductor.selected
    ):
        unknowns.append("Identify the baseline conductor for material feasibility.")
    if len(milestones) < 2:
        unknowns.append(
            "Very-high complexity milestone offsets require engineering direction."
        )
    if project.contracted_engineering and not rules.get("contracting_lead_months"):
        unknowns.append(contracting_condition(rules))
    if (
        project.permitting
        and project.permitting.lower() != "none"
        and not project.permitting_deadline
    ):
        unknowns.append("Confirm the applicable permit deadline.")
    partial["applied_rules"].extend(
        [
            {
                "source": "engineering-policy.json / rates",
                "work_type": rate_key,
                "rate": rate,
                "affected_locations": project.affected_locations,
                "baseline_hours": baseline,
            },
            {
                "source": "engineering-policy.json / offsets and reserve_weeks",
                "complexity": complexity,
                "milestones": milestones,
                "offsets_supported": bool(offsets),
            },
        ]
    )
    if conductor["applicable"]:
        partial["applied_rules"].append(
            {
                "source": "conductor-catalog.json",
                "screen": conductor["screen"],
                "score": conductor["score"],
                "financial_preference": conductor["financial_preference"],
            }
        )
    if project.contracted_engineering:
        partial["applied_rules"].append(
            {
                "source": "engineering-policy.json / contracting_lead_months",
                "allowance_months": rules.get("contracting_lead_months"),
            }
        )
    return partial | dict(
        history=history,
        hours=dict(
            affected_locations=project.affected_locations,
            rate=rate,
            rate_basis=rate_key,
            baseline=baseline,
            adjustments=adjustments,
            basis=project.adjustment_basis,
            conductor_allowance=allowance.model_dump() if allowance else None,
            total=total,
            source="Session workload rules",
        ),
        guardrails=dict(
            complexity=complexity,
            provisional=project.complexity is None,
            milestones=milestones,
            external_ifc=project.target_ifc.isoformat() if project.target_ifc else None,
            permit_deadline=project.permitting_deadline.isoformat()
            if project.permitting_deadline
            else None,
            formal_order_prerequisite="30% walkdown and comments complete",
            standards_review_before_final_qc=advanced_review,
            source="Session scheduling rules",
        ),
    )
