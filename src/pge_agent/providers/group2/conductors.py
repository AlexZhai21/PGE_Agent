"""Apply reviewed screening criteria and compare conductor alternatives."""
from dataclasses import dataclass
from decimal import Decimal
from os import environ
from pathlib import Path

from pydantic import Field

from group2_forecasting.forecast import load_json
from group2_forecasting.pilot import MATERIAL_HOUR_RATES

from ...contracts.common import Wire
from ...contracts.engineering_inputs import ConductorCandidate
from ...contracts.group2 import CandidateAssessment, ConductorAssessment
from .reviewed_inputs import ConductorReview


class ScreeningPolicy(Wire):
    prescreen: str
    weights: dict[str, int] = Field(min_length=1)
    go_above: int = 0


reference_path = environ.get("PGE_GROUP2_CONDUCTOR_REFERENCE")
REFERENCE = {
    "source": "Reviewed conductor inputs",
    "conductors": {},
    "structure_unit_costs": {},
} | (load_json(Path(reference_path)) if reference_path else {})
SCREENING = ScreeningPolicy.model_validate(REFERENCE["screening"]) if "screening" in REFERENCE else None
HOURS_ADDER = "advanced_conductor"
REVIEW_TASK = "conductor_standards_review"
LOW_RATE, HIGH_RATE = MATERIAL_HOUR_RATES[HOURS_ADDER]
CONDUCTOR_CATALOG = {name.casefold(): values for name, values in REFERENCE["conductors"].items()}
ANSWER_POINTS = {"yes": 1, "no": -1, "na": 0}
NO_REVIEW = ConductorReview()



@dataclass(frozen=True)
class Evaluation:
    data: ConductorAssessment
    selected: ConductorCandidate | None = None
    selection_issue: str | None = None
    selected_advanced: bool = False


def is_advanced(candidate, review):
    kinds = set(candidate.candidate_id.upper().split())
    if kinds & {"ACCC", "ACCR"}:
        return True
    if kinds & {"AAC", "ACSR", "ACSS"}:
        return False
    reviewed = review.options.get(candidate.candidate_id.strip())
    return reviewed.advanced if reviewed else None


def reviewed_hour_scope(evaluation, project, review):
    """Validate the approved option's quantity and planning rate."""
    if not evaluation.selected_advanced:
        return None, None
    scope = review.options.get(evaluation.selected.candidate_id.strip())
    count, rate = (scope.affected_locations, scope.hours_per_location) if scope else (None, None)
    if count is None or project.affected_locations is None or count > project.affected_locations:
        return None, "Confirm the affected locations for the selected conductor within the project's reviewed scope."
    if count == 0:
        return {"structures": 0}, None
    if rate is None or not LOW_RATE <= rate <= HIGH_RATE:
        return None, f"Review the {LOW_RATE:g}–{HIGH_RATE:g} hours-per-location allowance for the selected conductor."
    return {"structures": count, "expected_rate": rate}, None


def screen_answers(answers):
    policy = SCREENING
    if policy is None:
        return "pending", None, ["Load the reviewed conductor screening criteria for this project."]
    prescreen = answers.get(policy.prescreen)
    missing = [key for key in policy.weights if answers.get(key) not in ANSWER_POINTS]
    score = None if missing else sum(weight * ANSWER_POINTS[answers[key]] for key, weight in policy.weights.items())
    if prescreen == "yes":
        return "no_go", score, []
    if prescreen != "no":
        missing.insert(0, policy.prescreen)
    if missing:
        return "pending", score, missing
    return ("go" if score > policy.go_above else "no_go"), score, []


def option_cost(candidate, miles, price):
    if miles is None or miles <= 0 or price is None or candidate.other_cost is None:
        return None
    rates = REFERENCE["structure_unit_costs"] | candidate.modification_unit_costs
    if any(count and key not in rates for key, count in candidate.structure_modifications.items()):
        return None
    conductor = Decimal(str(miles)) * 3 * 5280 * Decimal(str(price))
    structures = sum(count * Decimal(str(rates[key])) for key, count in candidate.structure_modifications.items() if count)
    return conductor, structures, conductor + structures + Decimal(str(candidate.other_cost))


def compare_candidate(candidate, miles, season, required):
    source = CONDUCTOR_CATALOG.get(candidate.candidate_id.strip().casefold())
    ratings = dict(zip(("summer", "winter"), source[:2])) if source else {}
    ratings.update({name.strip().casefold(): value for name, value in candidate.seasonal_ampacity.items()})
    ampacity = ratings.get(season)
    price = candidate.cost_per_foot if candidate.cost_per_foot is not None else source[2] if source else None
    costs = option_cost(candidate, miles, price)
    eligible = None if ampacity is None or required is None else ampacity >= required
    cost, normalized = None, None
    notes = []
    if eligible is None:
        notes.append("Confirm the seasonal ampacity and project requirement.")
    elif not eligible:
        notes.append(f"{ampacity:g} A is below the {required:g} A requirement.")
    else:
        notes.append(f"{ampacity:g} A meets the {required:g} A requirement.")
    if costs is None:
        notes.append("Confirm line length, conductor and structure rates, and remaining project costs.")
    else:
        conductor, structures, cost = costs
        notes.append(f"Conductor material ${conductor:,.2f} and structure work ${structures:,.2f}.")
        if ampacity:
            normalized = cost / Decimal(str(miles)) / Decimal(str(ampacity)) / 1000
    return CandidateAssessment(candidate_id=candidate.candidate_id, eligible=eligible, seasonal_ampacity=ampacity,
                               total_cost=cost, normalized_cost=normalized, rationale=" ".join(notes))


def selection_problem(candidate, comparison, screen, advanced):
    if candidate is None:
        return "Choose a conductor from the assessed candidates."
    if comparison.eligible is not True:
        return "Confirm the selected conductor meets the requested seasonal ampacity."
    if advanced is None:
        return "Identify the selected conductor as advanced or conventional."
    if advanced and screen != "go":
        return "Resolve the advanced conductor screening before applying this selection."
    return None


def assess(project, review=NO_REVIEW):
    inputs = project.conductor
    project_type = project.project_type.casefold()
    if review.applicable is False:
        issue = "Clear the conductor choice or confirm that the assessment applies." if inputs and inputs.selected_candidate_id else None
        return Evaluation(ConductorAssessment(applicable=False, screen="not_applicable"), selection_issue=issue)
    if inputs is None:
        applicable = True if review.applicable or any(term in project_type for term in ("reconductor", "new line")) else None
        return Evaluation(ConductorAssessment(applicable=applicable, screen="pending",
                          missing_inputs=["Confirm conductor assessment applicability and provide the reviewed inputs."]))

    screen, score, missing = screen_answers(inputs.screening_answers)
    season = (inputs.season or "").strip().casefold()
    if season not in {"summer", "winter"}:
        missing.append("Select summer or winter for the required rating.")
        season = ""
    if inputs.required_ampacity is None:
        missing.append("Enter the ampacity requirement in amps for the selected season.")
    ids = [candidate.candidate_id for candidate in inputs.candidates]
    if not ids or any(not name.strip() for name in ids) or len({name.strip().casefold() for name in ids}) != len(ids):
        missing.append("Enter distinct conductor candidates with a specification for each.")
        data = ConductorAssessment(applicable=True, screen=screen, score=score, missing_inputs=missing)
        return Evaluation(data, selection_issue="Confirm valid conductor candidates before selecting one."
                          if inputs.selected_candidate_id else None)

    options = [compare_candidate(candidate, project.line_miles, season, inputs.required_ampacity)
               for candidate in inputs.candidates]
    can_compare = all(row.eligible is not None and (row.eligible is False or row.normalized_cost is not None)
                      for row in options)
    if not can_compare:
        missing.append("Confirm candidate ratings and cost inputs for the complete financial comparison.")
    # Resolve ties in favor of the last submitted option.
    preferred = min((row for row, candidate in reversed(list(zip(options, inputs.candidates)))
                     if row.eligible and row.normalized_cost is not None
                     and (screen != "no_go" or is_advanced(candidate, review) is False)),
                    key=lambda row: row.normalized_cost, default=None) if can_compare else None
    selected, issue, implications, advanced = None, None, [], None
    if inputs.selected_candidate_id:
        choice = next((candidate for candidate in inputs.candidates if candidate.candidate_id == inputs.selected_candidate_id), None)
        comparison = next((row for row in options if row.candidate_id == inputs.selected_candidate_id), None)
        advanced = is_advanced(choice, review) if choice else None
        issue = selection_problem(choice, comparison, screen, advanced)
        if issue is None:
            selected = choice
            implications.append(f"Engineer-reviewed selection is {selected.candidate_id}.")
            if advanced:
                implications.append("Include the additional engineering and standards review before final design checking.")
    elif preferred:
        implications.append("Review the financial preference and record an engineer selection to update the forecast.")
    if preferred is None and can_compare:
        implications.append("Review the project requirements and candidate set before recommending an option.")
    data = ConductorAssessment(applicable=True, screen=screen, score=score, candidates=options,
        recommended_candidate=preferred.candidate_id if preferred else None, missing_inputs=missing,
        procurement_implications=implications)
    return Evaluation(data, selected, issue, selected_advanced=bool(selected and advanced))


def ready_for_forecast(assessment, selected_id):
    if assessment.applicable is False and assessment.screen == "not_applicable":
        return selected_id is None
    return assessment.applicable is True and assessment.screen in {"go", "no_go"} and any(
        row.candidate_id == selected_id and row.eligible is True for row in assessment.candidates
    )


def active_materials(project, evaluation, review=NO_REVIEW):
    """Use candidate-specific procurement records without carrying commitments to another specification."""
    inputs = project.conductor
    rows = list(enumerate(project.materials))
    if inputs is None or review.applicable is False:
        return rows, evaluation.selection_issue
    specifications = {index: (item.specification or "").strip().casefold() for index, item in rows}
    candidate_specs = {candidate.candidate_id.strip().casefold() for candidate in inputs.candidates if candidate.candidate_id.strip()}
    linked_ids = {option.material_id for name, option in review.options.items()
                  if name.casefold() in candidate_specs and option.material_id}
    alternatives = {index for index, item in rows
                    if specifications[index] in candidate_specs or item.material_id in linked_ids}
    current = next((index for index, item in rows if review.current_material_id and
                    item.material_id == review.current_material_id), None)
    active = current
    issues = evaluation.selection_issue
    if evaluation.selected:
        name = evaluation.selected.candidate_id.strip()
        option = review.options.get(name)
        selected_id = option.material_id if option else None
        matches = [index for index, item in rows if specifications[index] == name.casefold()
                   and (selected_id is None or item.material_id == selected_id)]
        active = matches[0] if len(matches) == 1 else None
        if current is not None:
            alternatives.add(current)
        if active is None:
            issues = f"Link {name} to one matching reviewed material specification and supplier record."
    elif current is None and (review.current_material_id or len(alternatives) > 1):
        issues = issues or "Link the current conductor to a reviewed material record or confirm an eligible choice."
    elif current is None:
        return rows, issues
    return [(index, item) for index, item in rows if index not in alternatives or index == active], issues
