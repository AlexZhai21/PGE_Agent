"""Screen and financially compare options against the pinned workbook."""

COST_FIELDS = (
    "hardware",
    "conductor_removal",
    "foundation_removal",
    "construction",
    "right_of_way",
    "other",
    "contracting",
)


def evaluate(project, reference, facts=()):
    entry = project.conductor
    applicable = entry.applicable
    work_type = project.project_type.casefold()
    if applicable is None and (
        entry.options
        or entry.current_material
        or entry.amps
        or any(t in work_type for t in ("reconduct", "new line"))
    ):
        applicable = True
    answers = {}
    evidence = {}
    conflicts = []
    for question in reference["questions"]:
        key = str(question["row"])
        records = [f for f in facts if f["field"] == "conductor.answer." + key]
        values = {f["value"] for f in records}
        if len(values) == 1:
            answers[key] = records[0]["value"]
            evidence[key] = [
                {
                    "page": f["page"],
                    "quote": f["original_text"],
                    "evidence_id": f["evidence_id"],
                }
                for f in records
            ]
        elif len(values) > 1:
            conflicts.append(key)
        if key in entry.answers:
            answers[key] = entry.answers[key]
            evidence[key] = "Engineer-reviewed answer"
    if "reconduct" in work_type and "16" not in answers:
        answers["16"] = "na"
        evidence["16"] = "Workbook row 16 specifies N/A for reconductoring."
    missing = [
        str(q["row"]) for q in reference["questions"] if str(q["row"]) not in answers
    ]
    score = None
    screen = "pending"
    if not missing:
        score = sum(
            q["weight"] * {"yes": 1, "no": -1, "na": 0}[answers[str(q["row"])]]
            for q in reference["questions"]
        )
    if entry.prescreen == "yes":
        screen = "no_go"
    elif entry.prescreen == "no" and score is not None:
        screen = "go" if score > 0 else "no_go"
    if (
        entry.override
        and entry.reason.strip()
        and entry.prescreen == "no"
        and score is not None
    ):
        screen = entry.override
    if applicable is False:
        screen = "not applicable"
    catalog = reference["catalog"]
    suggestions = [
        name
        for name, row in catalog.items()
        if entry.amps and entry.season and row[entry.season] >= entry.amps
    ]
    options = []
    for option in entry.options:
        row = catalog.get(option.name)
        result = dict(
            name=option.name,
            eligible=None,
            ampacity=None,
            total=None,
            unit_cost=None,
            missing=[],
            structures_cost=None,
            conductor_cost=None,
        )
        options.append(result)
        if not row:
            result["missing"].append("Workbook conductor specification")
            continue
        result["ampacity"] = row.get(entry.season)
        if not entry.season:
            result["missing"].append("Required rating season")
        if entry.amps and entry.season:
            result["eligible"] = row[entry.season] >= entry.amps
        elif not entry.amps:
            result["missing"].append("Required seasonal ampacity")
        if not project.line_miles:
            result["missing"].append("Positive line miles")
        length = option.wire_length_ft
        if length is None and entry.workbook_geometry and project.line_miles:
            length = project.line_miles * 3 * 5280
        result["wire_length_ft"] = length
        if length is None:
            result["missing"].append(
                "Candidate wire length or confirmation of workbook three-wire geometry"
            )
        if option.structures is None:
            result["missing"].append("Candidate-specific structure quantities")
        elif any(
            reference["structures"].get(k) is None
            for k, v in option.structures.items()
            if v
        ):
            result["missing"].append("Verified structure unit rates")
        result["missing"].extend(
            k for k in COST_FIELDS if k not in (option.costs or {})
        )
        if result["missing"]:
            continue
        conductor = length * row["cost_ft"]
        structures = sum(
            v * reference["structures"][k] for k, v in option.structures.items() if v
        )
        total = conductor + structures + sum(option.costs[k] for k in COST_FIELDS)
        result.update(
            conductor_cost=conductor,
            structures_cost=structures,
            total=total,
            unit_cost=total / (project.line_miles * row[entry.season] * 1000),
        )
    eligible = [r for r in options if r["eligible"] and r["total"] is not None]
    complete = all(r["eligible"] is False or r["total"] is not None for r in options)

    def lowest(rows):
        if not rows or not complete:
            return []
        best = min(r["unit_cost"] for r in rows)
        return [r["name"] for r in rows if r["unit_cost"] == best]

    lowest_cost = lowest(eligible)
    preference = lowest_cost[0] if len(lowest_cost) == 1 else None

    def selectable(row):
        advanced = any(t in row["name"].upper().split() for t in ("ACCC", "ACCR"))
        return (
            row["eligible"] is True
            and (not advanced or screen == "go")
            and applicable is not False
        )

    choices = [r["name"] for r in eligible if selectable(r)]
    preferred_eligible = lowest([r for r in eligible if r["name"] in choices])
    recommendation = (
        preferred_eligible[0]
        if len(preferred_eligible) == 1 and screen != "pending"
        else None
    )
    return dict(
        applicable=applicable,
        screen=screen,
        score=score,
        answers=answers,
        evidence=evidence,
        missing_questions=missing,
        rating_matches=suggestions,
        candidates=options,
        conflicting_answers=conflicts,
        financial_preference=preference,
        tied_financial_candidates=lowest_cost if len(lowest_cost) > 1 else [],
        recommendation=recommendation,
        approvable=choices,
        selected=entry.selected,
        source=reference["source"],
    )
