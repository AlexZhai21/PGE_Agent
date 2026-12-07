"""Validate operations, responses, and the identity of every upstream dependency."""
import json
from datetime import date
from importlib.metadata import entry_points
from math import isclose

from pydantic import BaseModel, ValidationError

from ...contracts.group2 import (OPERATIONS, EngineeringRequest, Operation, RuleRequest,
                                 ScheduleRequest, ValidationRequest, digest)


class ComponentError(Exception):
    def __init__(self, operation, kind, message):
        self.operation = operation
        self.kind = kind
        super().__init__(message)


def identity(operation, request):
    return dict(operation=operation, input_fingerprint=request.project.input_identity(),
                request_fingerprint=digest({"operation": operation, "request": request.model_dump(mode="json")}),
                as_of=request.as_of, proposal_fingerprint=digest(request.proposal) if isinstance(request, ScheduleRequest) else None)


def result_for(operation, request, provider_version, **fields):
    if isinstance(request, EngineeringRequest):
        fields.setdefault("rule_version", request.rules.rule_version)
    return OPERATIONS[operation][1](**identity(operation, request), provider_version=provider_version, **fields)


def quantities(value, path=""):
    """Walk the output payload only. Dates are represented as ISO strings in calculations."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield from quantities(item, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from quantities(item, f"{path}.{index}")
    elif isinstance(value, date):
        yield path, value.isoformat()
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        yield path, value


def check_result(operation, request, result, allow_demo):
    if any(getattr(result, key) != expected for key, expected in identity(operation, request).items()):
        raise ValueError(f"{operation} result belongs to a different operation, project, date, or proposal.")
    if any(e.origin == "synthetic" for e in result.evidence) and not result.demo:
        raise ValueError("Synthetic evidence requires a labeled demo result.")
    if result.demo and not allow_demo:
        raise ValueError("Synthetic engineering results require demo mode.")
    if operation == "initialize_rules" and result.data and result.rule_version != result.data.version:
        raise ValueError("Rule snapshot version mismatch.")
    if isinstance(request, EngineeringRequest) and result.rule_version != request.rules.rule_version:
        raise ValueError("Engineering result used a different rule version.")
    calculations = {c.calculation_id: c for c in result.calculations}
    evidence = {e.evidence_id for e in result.evidence}
    if len(calculations) != len(result.calculations) or len(evidence) != len(result.evidence):
        raise ValueError("Duplicate engineering calculation or evidence ID.")
    for item in [*result.findings, *result.calculations]:
        if set(item.evidence_ids) - evidence:
            raise ValueError("Unresolved engineering evidence reference.")
    for finding in result.findings:
        if set(finding.calculation_ids) - calculations.keys():
            raise ValueError("Unresolved engineering calculation in finding.")
    values = dict(quantities(result.data.model_dump())) if result.data is not None else {}
    if values.keys() != result.numeric_refs.keys():
        raise ValueError("Calculation paths do not match the quantitative output.")
    for path, value in values.items():
        calc = calculations.get(result.numeric_refs[path])
        if calc is None:
            raise ValueError(f"Missing calculation for {path}.")
        same = calc.value == value
        if isinstance(calc.value, (int, float)) and isinstance(value, (int, float)):
            same = isclose(calc.value, value, abs_tol=1e-8)
        if not same:
            raise ValueError(f"Calculation value mismatch for {path}.")


def as_request(cls, source):
    return cls.model_validate({name: getattr(source, name) for name in cls.model_fields})


def check_dependencies(request, allow_demo):
    if isinstance(request, EngineeringRequest):
        check_result("initialize_rules", as_request(RuleRequest, request), request.rules, allow_demo)
        if request.rules.data is None:
            raise ValueError("A usable pinned rule snapshot is required.")
    if isinstance(request, ScheduleRequest):
        original = as_request(EngineeringRequest, request)
        for operation, result in (("calculate_hours", request.hours), ("calculate_guardrails", request.guardrails),
                                  ("check_material_feasibility", request.materials)):
            check_result(operation, original, result, allow_demo)
        if request.conductor is not None:
            check_result("assess_conductor", original, request.conductor, allow_demo)
    if isinstance(request, ValidationRequest):
        check_result("calculate_schedule", as_request(ScheduleRequest, request), request.schedule, allow_demo)


class EngineeringClient:
    def __init__(self, provider, *, allow_demo=False):
        self.provider = provider
        self.allow_demo = allow_demo

    @property
    def supported_operations(self):
        return tuple(name for name in OPERATIONS if callable(getattr(self.provider, name, None)))

    def call(self, operation: Operation, request):
        if operation not in OPERATIONS:
            raise ComponentError(operation, "invalid_request", "Unknown engineering operation.")
        request_type, result_type = OPERATIONS[operation]
        try:
            raw = request.model_dump(mode="json") if isinstance(request, BaseModel) else request
            request = request_type.model_validate(raw)
            check_dependencies(request, self.allow_demo)
            if getattr(self.provider, "demo", False) and not self.allow_demo:
                raise ValueError("The scripted engineering provider requires explicit demo mode.")
        except (ValueError, TypeError) as exc:
            raise ComponentError(operation, "invalid_request", str(exc)) from exc
        method = getattr(self.provider, operation, None)
        if method is None:
            return result_for(operation, request, getattr(self.provider, "version", "unavailable"),
                              status="unavailable", demo=getattr(self.provider, "demo", False) or
                              (isinstance(request, EngineeringRequest) and request.rules.demo),
                              limitations=[f"The provider does not implement {operation}."])
        try:
            response = method(request.model_copy(deep=True))
        except ValidationError as exc:
            raise ComponentError(operation, "invalid_response", str(exc)) from exc
        except Exception as exc:
            raise ComponentError(operation, "provider_error", f"{operation} failed ({type(exc).__name__}).") from exc
        try:
            raw = response.model_dump(mode="json") if isinstance(response, BaseModel) else response
            result = result_type.model_validate(raw)
            check_result(operation, request, result, self.allow_demo)
            upstream = [getattr(request, key) for key in ("rules", "hours", "guardrails", "materials", "conductor", "schedule")
                        if getattr(request, key, None) is not None]
            if (getattr(self.provider, "demo", False) or any(item.demo for item in upstream)) and not result.demo:
                raise ValueError("Synthetic provenance must be retained.")
            if isinstance(request, ValidationRequest) and result.data and result.data.feasibility == "feasible":
                for prior in (request.hours, request.guardrails, request.materials, request.schedule):
                    if prior.status != "available" or any(f.severity == "blocker" for f in prior.findings):
                        raise ValueError("A mandatory engineering input is incomplete or blocked.")
                if request.materials.data.feasibility != "feasible":
                    raise ValueError("Material feasibility remains unresolved.")
                if any(f.severity == "blocker" for prior in upstream for f in prior.findings):
                    raise ValueError("A prior engineering operation has an unresolved blocker.")
            return result
        except (ValueError, TypeError) as exc:
            raise ComponentError(operation, "invalid_response", str(exc)) from exc


class JsonEngineeringProvider:
    """Operation-keyed, previously computed responses. Never rewrite their identities."""
    version = "segmented-json"

    def __init__(self, data: str):
        responses = json.loads(data)
        if not isinstance(responses, dict) or responses.keys() - OPERATIONS.keys():
            raise ValueError("Expected a JSON object keyed by segmented engineering operation.")
        self.responses = responses

    def __getattr__(self, operation):
        if operation not in self.responses:
            raise AttributeError(operation)
        return lambda request: self.responses[operation]


def installed_engineering():
    from .pilot import DecemberPilot
    providers = entry_points(group="pge_agent.engineering_providers", name="group2")
    if len(providers) > 1:
        raise ValueError("Multiple Group 2 engineering providers are installed.")
    return EngineeringClient(next(iter(providers)).load()() if providers else DecemberPilot())
