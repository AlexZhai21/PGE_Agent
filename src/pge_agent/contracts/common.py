from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True, allow_inf_nan=False)
    schema_version: Literal["1.0"] = "1.0"


class EvidenceItem(Record):
    evidence_id: str
    field: str
    value: str | float | int | bool | None = None
    units: str | None = None
    original_text: str
    origin: Literal["document", "user", "synthetic"]
    document_id: str | None = None
    page: int | None = Field(default=None, ge=1)
    status: Literal["proposed", "confirmed", "missing", "superseded"] = "proposed"
    reason: str | None = None


class Wire(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, frozen=True)


Amount = Annotated[float, Field(ge=0)]
