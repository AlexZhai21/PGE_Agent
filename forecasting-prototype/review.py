"""Reproducible run records and engineer review of planning evidence."""
from copy import deepcopy
from datetime import date
import hashlib
import json
from pathlib import Path
import re


CATEGORY_PATH = Path(__file__).with_name("risk_categories.json")
PROTECTED = {"name", "project_info", "submitted_milestones", "target_ifc", "target_in_service", "construction_start", "policy"}
LEVEL_PRIORITY = {"blocking": 0, "review": 1, "warning": 2}


def digest(value):
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, default=date.isoformat, allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def settings():
    return json.loads(CATEGORY_PATH.read_text(encoding="utf-8"))


def text_field(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} requires nonempty text")
    return value.strip()


def calculated_category(risk, project):
    key = (risk["code"] + " " + risk["target"]).lower()
    if any(word in key for word in ("material", "shipping", "delivery", "order", "receipt", "supplier", "procurement", "frp", "acsr", "tsp")):
        return "material_lead_time"
    if "outage" in key:
        return "outage_clearances"
    permit_keys = {p["id"] for p in project.get("permits") or []}
    if risk["target"] in permit_keys or any(word in key for word in ("permit", "county_approval")):
        return "permitting"
    if any(word in key for word in ("contract", "vendor", "resource", "capacity", "stakeholder", "fiber", "engineering_hour")):
        return "engineering_resources"
    return "schedule_coordination"


def affected_milestone(target, report, project):
    if target in report["milestones"]:
        return target
    for item in project.get("materials") or []:
        if target in (item["id"], "delivery:" + item["id"]):
            return item.get("needed_for", "in_service")
    for permit in project.get("permits") or []:
        if target == permit["id"]:
            return permit.get("needed_for", "ifc")
    graph = report["activity_forecast"]
    milestones = []
    for key, milestone in report["milestones"].items():
        stack = [milestone.get("task")]
        seen = set()
        while stack:
            node = stack.pop()
            if node == target:
                milestones.append(key)
                break
            if node in graph and node not in seen:
                seen.add(node)
                stack.extend(graph[node].get("depends_on", []))
    return ", ".join(milestones) or "Engineer to identify"


def evidence_for(risk, report):
    target = risk["target"]
    if target in report["materials"]:
        row = report["materials"][target]
        fields = ("need_by", "buffered_order_by", "release_ready", "modeled_order", "forecast_receipt", "entered_site_need_by")
    elif target in report["milestones"]:
        row = report["milestones"][target]
        fields = ("submitted", "required", "forecast_or_actual")
    elif target in report["activity_forecast"]:
        row = report["activity_forecast"][target]
        fields = ("start", "finish", "latest_dated_prerequisites", "undated_prerequisites")
    else:
        row, fields = {}, ()
    details = []
    for key in fields:
        value = row.get(key)
        if value:
            printable = ", ".join(value) if isinstance(value, list) else str(value)
            details.append(f"{key.replace('_', ' ')} {printable}")
    constraints = risk.get("controlling_constraints")
    if constraints:
        details.append("controlled by " + ", ".join(constraints))
    return f"{target} — " + ("; ".join(details) if details else risk["message"])


def add_candidate(project, config):
    rows = []
    for passage in project.get("assessment_evidence") or []:
        source = text_field(passage.get("source"), "Assessment source")
        excerpt = text_field(passage.get("text"), "Assessment excerpt")
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", excerpt):
            for category, category_config in config["categories"].items():
                if any(term.casefold() in sentence.casefold() for term in category_config["terms"]):
                    rows.append({"id": "candidate-" + digest([source, sentence, category])[:12],
                                 "category": category, "origin": "AA / business case candidate",
                                 "evidence": source + " — " + sentence, "message": "Check whether this passage identifies an active risk.",
                                 "action": "Verify the passage, applicability, owner and effect with the project engineer.",
                                 "affected_milestone": passage.get("affected_milestone", "Engineer to identify"),
                                 "impact": "Pending engineering review"})
    return rows


def annotate_risks(report, project, config):
    rows = []
    for risk in report["risks"]:
        row = dict(risk)
        category = row.get("category") or calculated_category(row, project)
        if category not in config["categories"]:
            category = calculated_category(row, project)
        row.update(category=category, origin=row.get("origin", "Calculated check"),
                   affected_milestone=row.get("affected_milestone") or affected_milestone(row["target"], report, project))
        row["id"] = "calc:" + row["code"] + ":" + row["target"]
        row["evidence"] = row.get("evidence") or evidence_for(row, report)
        row["impact"] = row.get("impact") or (f'{row["calendar_days"]} calendar days' if row.get("calendar_days") is not None
                                              else row["message"])
        rows.append(row)
    supplied = project.get("engineer_risks") or []
    if len({r["id"] for r in supplied}) != len(supplied):
        raise ValueError("Engineer-entered risks must have unique IDs")
    for item in [*add_candidate(project, config), *supplied]:
        item = dict(item)
        category = item["category"]
        if category not in config["categories"]:
            raise ValueError(f"Unknown risk category {category}")
        manual = "origin" not in item or item["origin"] != "AA / business case candidate"
        raw_id = text_field(item.get("id"), "Risk ID")
        rows.append({"id": ("engineer:" if manual else "") + raw_id,
                     "category": category, "origin": "Project engineer" if manual else item["origin"],
                     "evidence": text_field(item.get("evidence"), "Risk evidence"),
                     "message": text_field(item.get("message"), "Risk description"), "level": "review",
                     "code": "engineer_entry" if manual else "assessment_candidate",
                     "target": item.get("affected_milestone") or "Engineer to identify",
                     "affected_milestone": item.get("affected_milestone") or "Engineer to identify",
                     "impact": item.get("impact") or "Pending engineering review",
                     "calendar_days": item.get("calendar_days"), "owner": item.get("owner"),
                     "action": text_field(item.get("action"), "Risk mitigation"), "likelihood": item.get("likelihood")})
    result = {}
    for row in rows:
        row["owner"] = row.get("owner") or config["categories"][row["category"]]["owner"]
        row["review_status"] = "pending"
        scale = config.get("likelihood_scale", [])
        if row.get("likelihood") and row["likelihood"] not in scale:
            raise ValueError("Risk likelihood must match the configured approved scale")
        row["likelihood"] = row.get("likelihood") or "Pending"
        identifier = row["id"]
        if identifier in result and result[identifier] != row:
            if identifier.startswith("calc:"):
                row["id"] += ":" + digest(row["message"])[:8]
            else:
                raise ValueError(f"Conflicting risk records for {identifier}")
        result[row["id"]] = row
    return sorted(result.values(), key=lambda row: (LEVEL_PRIORITY[row["level"]], -(row["calendar_days"] or 0), row["id"]))


def new_record(project, rules, report):
    config = settings()
    report["risks"] = annotate_risks(report, project, config)
    levels = {r["level"] for r in report["risks"]}
    report["status"] = ("infeasible_as_entered" if "blocking" in levels else "unverified" if "review" in levels
                        else "at_risk" if levels else "feasible_under_entered_assumptions")
    report.update(input_snapshot=deepcopy(project), original_submission=deepcopy(project),
                  project_info=deepcopy(project.get("project_info") or {}), revision_history=[],
                  risk_configuration=config["status"])
    report["run_id"] = "NVF-" + digest([project, rules, report])[:14]
    report["review"] = {"status": "awaiting engineer review", "reviewer": None, "reason": None, "reviewed_on": None,
                        "acknowledged_risks": [], "acknowledgment_required": conflicts(report)}
    return report


def conflicts(report):
    return [r["id"] for r in report["risks"] if r["level"] == "blocking" and r["review_status"] != "acknowledged"]


def replace_path(project, path, value):
    if not isinstance(path, list) or not path or not all(isinstance(p, str) and p for p in path):
        raise ValueError("Revision paths must be lists of field names and row IDs")
    if path[0] in PROTECTED or path[0] == "engineer_risks":
        raise ValueError(f"{path[0]} is an original submission or separately recorded field")
    node = project
    for part in path[:-1]:
        if isinstance(node, list):
            matches = [row for row in node if isinstance(row, dict) and (row.get("id") == part or row.get("name") == part)]
            if len(matches) != 1:
                raise ValueError(f"Expected one editable row named {part}")
            node = matches[0]
        else:
            node = node[part]
    if not isinstance(node, dict):
        raise ValueError("A revision must target a named field")
    key = path[-1]
    old = deepcopy(node.get(key))
    node[key] = deepcopy(value)
    return {"path": path, "before": old, "after": value}


def fingerprint(row):
    return digest({k: v for k, v in row.items() if k != "review_status"})


def apply_revision(original, prior, edit, recalculate):
    reviewer = text_field(edit.get("reviewer"), "Revision reviewer")
    reason = text_field(edit.get("reason"), "Revision reason")
    reviewed_on = date.fromisoformat(edit["reviewed_on"])
    if reviewed_on < date.fromisoformat(prior["review"]["reviewed_on"] or original["as_of"]):
        raise ValueError("Review date precedes the forecast or its previous review")
    if edit.get("base_run_id", prior["run_id"]) != prior["run_id"]:
        raise ValueError("Revision refers to a different base run")
    decision = edit.get("decision", "revised")
    if decision not in {"revised", "reviewed", "confirmed"}:
        raise ValueError("Decision must be revised, reviewed or confirmed")
    working = deepcopy(prior["input_snapshot"])
    changes = [replace_path(working, c["path"], c["value"]) for c in edit.get("changes", [])]
    additions = deepcopy(edit.get("add_risks", []))
    for risk in additions:
        if "origin" in risk:
            raise ValueError("Engineer-entered risk origin is set by the review record")
    if additions:
        working.setdefault("engineer_risks", []).extend(additions)
    report = recalculate(working)
    old = {row["id"]: row for row in prior["risks"]}
    current = {row["id"]: row for row in report["risks"]}
    acknowledged = set(edit.get("acknowledge_risks", []))
    if unknown := acknowledged - current.keys():
        raise ValueError("Acknowledgment references inactive risks: " + ", ".join(sorted(unknown)))
    for key, row in current.items():
        previous = old.get(key)
        if key in acknowledged or (previous and previous["review_status"] == "acknowledged" and fingerprint(previous) == fingerprint(row)):
            row["review_status"] = "acknowledged"
    required = conflicts(report)
    if decision == "confirmed" and required:
        raise ValueError("Acknowledge active blocking risks before confirming the reviewed forecast: " + ", ".join(required))
    report["run_id"] = "NVF-" + digest([prior["run_id"], report["run_id"], edit])[:14]
    report["original_submission"] = deepcopy(original)
    report["review"] = {"status": decision, "reviewer": reviewer, "reason": reason, "reviewed_on": reviewed_on.isoformat(),
                        "acknowledged_risks": [k for k, r in current.items() if r["review_status"] == "acknowledged"],
                        "acknowledgment_required": required}
    event = {"prior_run_id": prior["run_id"], "run_id": report["run_id"], "reviewer": reviewer, "reason": reason,
             "reviewed_on": reviewed_on.isoformat(), "decision": decision, "changes": changes,
             "acknowledged_risks": sorted(acknowledged), "added_risks": ["engineer:" + r["id"] for r in additions],
             "resolved_risks": sorted(old.keys() - current.keys()), "prior_status": prior["status"], "status": report["status"],
             "prior_issues": deepcopy(prior["risks"]), "prior_milestones": deepcopy(prior["milestones"]),
             "prior_review": deepcopy(prior["review"])}
    report["revision_history"] = [*prior["revision_history"], event]
    return report
