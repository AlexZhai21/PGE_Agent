"""Optional OpenAI-compatible proposal generation with a deterministic fallback."""

import json
import os
from graphlib import TopologicalSorter
from hashlib import sha256
from importlib.resources import files
from pathlib import Path
from dotenv import dotenv_values
from urllib.request import Request, urlopen

from ..contracts.planning import PlanningProposal, ProposedTask


def supported_distribution(checkpoint):
    history = checkpoint.results.historical
    distribution = getattr(history, "phase_distribution", None)
    hours = checkpoint.results.hours
    if (distribution and distribution.complete and distribution.labor_scope == "all_engineering"
            and hours and hours.data and hours.data.labor_scope == distribution.labor_scope):
        return distribution
    return None


def offline_proposal(checkpoint):
    stages = (
        ("scope", "Scoping and field walkdown"),
        ("design_30", "30% design"),
        ("design_60", "60% design and estimate"),
        ("final_review", "Final design and QC"),
        ("ifc", "IFC release"),
    )
    distribution = supported_distribution(checkpoint)
    return PlanningProposal(
        evidence_ids=distribution.evidence_ids if distribution else [],
        phase_shares=distribution.shares if distribution else None,
        tasks=[
            ProposedTask(task_id=task_id, phase=label, prerequisites=[stages[index - 1][0]] if index else [])
            for index, (task_id, label) in enumerate(stages)
        ],
        rationale=(
            "Start with scoping and a field walkdown, refine design and the estimate, "
            "then complete quality review before IFC. Group 2 supplies engineering hours and deadlines."
        ),
        staffing=checkpoint.project.staff_resources,
        proposed_dates=checkpoint.project.proposed_milestones,
        assumptions=["Sequential task order is a planning assumption. Phase allocation requires scoped supporting data."],
    )


def evidence_ids(checkpoint):
    ids = {item.evidence_id for item in checkpoint.evidence}
    for field in ("rules", "material", "conductor", "historical", "hours", "guardrails"):
        result = getattr(checkpoint.results, field)
        if result:
            ids.update(item.evidence_id for item in result.evidence)
    return ids


def check_proposal(checkpoint, proposal):
    dependencies = {task.task_id: task.prerequisites for task in proposal.tasks}
    if not dependencies or len(dependencies) != len(proposal.tasks) or "" in dependencies:
        raise ValueError("The proposal requires unique nonempty task IDs.")
    if any(set(parents) - dependencies.keys() for parents in dependencies.values()):
        raise ValueError("A prerequisite does not reference a proposed task.")
    tuple(TopologicalSorter(dependencies).static_order())
    if set(proposal.evidence_ids) - evidence_ids(checkpoint):
        raise ValueError("The proposal includes unsupported evidence.")
    if proposal.proposed_dates != checkpoint.project.proposed_milestones:
        raise ValueError("The proposal must preserve engineer-entered milestone dates.")
    if proposal.staffing != checkpoint.project.staff_resources:
        raise ValueError("The proposal must preserve reviewed staffing inputs.")
    if proposal.phase_hours is not None:
        raise ValueError("Engineering calculations supply phase hours.")
    if proposal.phase_shares is not None:
        distribution = supported_distribution(checkpoint)
        if distribution is None or proposal.phase_shares != distribution.shares:
            raise ValueError("Phase shares require a complete matching historical labor scope.")


def propose(checkpoint, *, repair=False):
    prompt = files(__package__).joinpath("repair.md" if repair else "propose.md").read_text(encoding="utf-8")
    version = sha256(prompt.encode()).hexdigest()
    config = {**dotenv_values(Path.cwd() / ".env", interpolate=False), **os.environ} if checkpoint.demo else {}
    model = config.get("PGE_PLANNER_MODEL")
    endpoint = config.get("PGE_PLANNER_URL")
    key = config.get("PGE_PLANNER_API_KEY")
    if model and endpoint and key:
        # Only the explicit planner configuration enables a network request.
        reviewed = checkpoint.project.model_dump(
            mode="json",
            include={
                "project_type", "voltage_kv", "line_miles", "affected_locations",
                "complexity", "interface", "target_ifc", "construction_start", "proposed_milestones", "staff_resources",
            },
        )
        prior = checkpoint.results.validation or checkpoint.results.schedule
        context = {
            "schema": PlanningProposal.model_json_schema(),
            "project": reviewed,
            "evidence_ids": sorted(evidence_ids(checkpoint)),
            "phase_shares": offline_proposal(checkpoint).phase_shares,
            "historical": [
                item.model_dump(
                    mode="json",
                    include={"labor_scope", "similarity", "design_hours", "qc_hours_actual",
                             "qc_hours_low", "qc_hours_high", "productivity_hours_per_location", "evidence_ids"},
                )
                for item in checkpoint.results.historical.comparables
            ],
            "engineering_hours": checkpoint.results.hours.data.model_dump(mode="json"),
            "guardrails": checkpoint.results.guardrails.model_dump(mode="json", include={"data"}),
            "draft": checkpoint.proposal.model_dump(mode="json") if repair else None,
            "material_constraints": checkpoint.results.material.model_dump(mode="json", include={"data"}),
            "conductor_screen": (
                checkpoint.results.conductor.data.screen
                if checkpoint.results.conductor and checkpoint.results.conductor.data else None
            ),
            "findings": [
                finding.model_dump(mode="json", exclude={"observed", "expected"})
                for finding in prior.findings
            ] if repair and prior else [],
        }
        body = {
            "model": model,
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": json.dumps(context)},
            ],
            "response_format": {"type": "json_object"},
        }
        try:
            request = Request(
                endpoint, data=json.dumps(body).encode(),
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            )
            with urlopen(request, timeout=15) as response:
                returned = json.loads(response.read(1024 * 1024))["choices"][0]["message"]["content"]
            proposal = PlanningProposal.model_validate_json(returned)
            check_proposal(checkpoint, proposal)
            return proposal, model, version, False
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            checkpoint.diagnostics.append("The configured planner could not supply a valid proposal. Using the offline proposal.")
    return offline_proposal(checkpoint), "offline", version, True
