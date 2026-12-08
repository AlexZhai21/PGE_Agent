from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Literal

from pydantic import Field

from .contracts.common import EvidenceItem as EvidenceItem, Record


class MaterialInput(Record):
    name: str
    planned_order: date | None = None
    quantity: float | None = Field(default=None, ge=0)
    lead_weeks: float | None = Field(default=None, ge=0)
    need_by: date | None = None


class AAPassage(Record):
    section: Literal["Full project scope", "Submitted milestones", "Procurement", "Design timing constraint"]
    text: str
    evidence_id: str


class AARisk(Record):
    description: str
    likelihood: str
    mitigation: str
    evidence_id: str


class ProjectRecord(Record):
    aa_passages: list[AAPassage] = Field(default_factory=list)
    available_engineering_hours: float | None = Field(default=None, ge=0)
    affected_locations: int | None = Field(default=None, ge=0)
    circuit_structures: int | None = Field(default=None, ge=0)
    confirmed_start: date | None = None
    interface: Literal["transmission", "distribution", "distribution_fiber"] | None = None
    complexity: Literal["standard", "high", "very_high"] | None = None
    aa_risks: list[AARisk] = Field(default_factory=list)
    project_name: str = ""
    project_number: str = ""
    requestor: str = ""
    project_type: str = ""
    voltage_kv: float | None = Field(default=None, gt=0)
    structures: int | None = Field(default=None, ge=0)
    line_miles: float | None = Field(default=None, ge=0)
    terrain: str | None = None
    hftd_tier: str | None = None
    permitting: str | None = None
    outage_required: bool | None = None
    project_start: date | None = None
    in_service_date: date | None = None
    project_completion: date | None = None
    target_ifc: date | None = None
    construction_start: date | None = None
    project_manager: str | None = None
    core_team: str | None = None
    stakeholders: dict[str, bool | None] = Field(default_factory=dict)
    contracted_engineering: bool | None = None
    materials: list[MaterialInput] = Field(default_factory=list)
    proposed_milestones: dict[str, date] = Field(default_factory=dict)
    engineer_risks: list[str] = Field(default_factory=list)
    scope: str = ""

    def historical_project(self) -> ProjectRecord:
        base = self.model_dump(mode="json", include=set(ProjectRecord.model_fields))
        base["materials"] = [row.model_dump(mode="json", include=set(MaterialInput.model_fields)) for row in self.materials]
        return ProjectRecord.model_validate(base)

    def input_identity(self) -> str:
        return _legacy_project_fingerprint(self)


def fingerprint(project: ProjectRecord) -> str:
    return project.input_identity()


def _legacy_project_fingerprint(project: ProjectRecord) -> str:
    # Preserve existing adapter fingerprints when all newly introduced inputs are absent.
    data = project.model_dump(mode="json")
    for key in ("affected_locations", "circuit_structures", "confirmed_start", "interface", "complexity", "aa_risks", "aa_passages", "available_engineering_hours"):
        if data[key] is None or data[key] == []:
            del data[key]
    for material in data["materials"]:
        if material["planned_order"] is None:
            del material["planned_order"]
    raw = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


class DocumentPage(Record):
    page: int = Field(ge=1)
    text: str


class ParsedDocument(Record):
    document_id: str
    name: str
    sha256: str
    pages: list[DocumentPage]
    warnings: list[str] = Field(default_factory=list)
