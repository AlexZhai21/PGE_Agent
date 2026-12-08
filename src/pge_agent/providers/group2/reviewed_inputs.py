"""Provider-owned engineering records used with the original Group 3 requests."""
from datetime import date
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from ...contracts.common import Amount, Wire
from ...contracts.group2 import Digest


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
LocationCount = Annotated[int, Field(strict=True, ge=0)]


class MaterialHourInputs(Wire):
    frp_locations: LocationCount | None = None
    specialty_steel_locations: LocationCount | None = None
    specialty_steel_hours_per_location: Amount | None = None


class PermitRequirement(Wire):
    name: Text
    needed_for: Literal["ifc", "construction_start"]
    required_by: date | None = None
    forecast_approval: date | None = None
    confirmed_approval: date | None = None


class ConductorOptionReview(Wire):
    advanced: bool | None = None
    material_id: Text | None = None
    affected_locations: LocationCount | None = None
    hours_per_location: Amount | None = None


class ConductorReview(Wire):
    applicable: bool | None = None
    current_material_id: Text | None = None
    options: dict[Text, ConductorOptionReview] = Field(default_factory=dict)


class ReviewedInputs(Wire):
    """A source-backed record for one reviewed project and forecast date."""
    input_fingerprint: Digest
    as_of: date
    source_ref: Text
    material_hours: MaterialHourInputs = Field(default_factory=MaterialHourInputs)
    permit_requirements: tuple[PermitRequirement, ...] = ()
    conductor: ConductorReview = Field(default_factory=ConductorReview)
    phase_hours: dict[Text, Amount] = Field(default_factory=dict)
    demo: bool = False

    @classmethod
    def for_project(cls, project, *, as_of, **values):
        return cls(input_fingerprint=project.input_identity(), as_of=as_of, **values)

    @model_validator(mode="after")
    def validate_permits(self):
        names = {requirement.name.casefold() for requirement in self.permit_requirements}
        if len(names) != len(self.permit_requirements):
            raise ValueError("Each permit requirement needs a unique name within the project.")
        return self
