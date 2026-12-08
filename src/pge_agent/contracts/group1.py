"""Historical retrieval contracts. Version 1 records remain readable verbatim."""
from datetime import date
from math import isclose
from typing import TYPE_CHECKING, Annotated, Literal, Protocol

from pydantic import Field, TypeAdapter, model_validator

from .common import EvidenceItem, Record

if TYPE_CHECKING:
    from ..models import ProjectRecord

class Comparable(Record):
    project_id: str
    hours: float | None = Field(default=None, ge=0)
    design_hours: float | None = Field(default=None, ge=0)
    qc_hours_low: float | None = Field(default=None, ge=0)
    qc_hours_high: float | None = Field(default=None, ge=0)
    productivity_hours_per_location: float | None = Field(default=None, ge=0)
    similarity: float | None = Field(default=None, ge=0, le=1)
    rationale: str
    evidence_ids: list[str] = Field(default_factory=list)
    basis: Literal["actual", "benchmark", "synthetic"]


class HistoricalContext(Record):
    input_fingerprint: str
    provider_version: str
    status: Literal["available", "unavailable", "demo"]
    comparables: list[Comparable] = Field(default_factory=list)
    evidence: list[EvidenceItem] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


Text = Annotated[str, Field(min_length=1, pattern=r"\S")]
Nonnegative = Annotated[float, Field(ge=0)]
Share = Annotated[float, Field(ge=0, le=1)]
EvidenceIds = Annotated[list[Text], Field(min_length=1)]
LaborScope = Literal["design_only", "qc_only", "design_and_qc_only", "all_engineering", "unknown"]


class HistoricalEvidence(EvidenceItem):
    schema_version: Literal["2.0"] = "2.0"
    origin: Literal["historical", "synthetic"]
    source_ref: Text
    evidence_id: Text
    original_text: Text


class Dataset(Record):
    schema_version: Literal["2.0"] = "2.0"
    version: Text
    selection_method: Text
    coverage_start: date | None = None
    coverage_end: date | None = None

    @model_validator(mode="after")
    def check_period(self):
        if self.coverage_start and self.coverage_end and self.coverage_start > self.coverage_end:
            raise ValueError("Dataset coverage dates are reversed.")
        return self


class ComparableV2(Comparable):
    schema_version: Literal["2.0"] = "2.0"
    project_id: Text
    rationale: Text
    evidence_ids: EvidenceIds
    labor_scope: LaborScope = "unknown"
    matched_features: list[Text]
    affected_locations: int | None = Field(default=None, ge=0)
    completion_year: int | None = None
    qc_hours_actual: Nonnegative | None = None
    phase_hours: dict[Text, Nonnegative] | None = None
    actual_milestones: dict[Text, date] | None = None
    observed_start: date | None = None
    observed_finish: date | None = None
    elapsed_duration_workdays: Nonnegative | None = None
    documented_risks: list[Text] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_measurements(self):
        if self.qc_hours_low is not None and self.qc_hours_high is not None and self.qc_hours_low > self.qc_hours_high:
            raise ValueError("QC-hour range is reversed.")
        if self.elapsed_duration_workdays is not None and (not self.observed_start or not self.observed_finish):
            raise ValueError("Elapsed duration needs observed start and finish dates.")
        if self.observed_start and self.observed_finish and self.observed_start > self.observed_finish:
            raise ValueError("Observed dates are reversed.")
        return self


class HistoricalStatistic(Record):
    schema_version: Literal["2.0"] = "2.0"
    labor_scope: LaborScope = "unknown"
    order_type: Text
    sample_size: int | None = Field(default=None, gt=0)
    evidence_ids: EvidenceIds
    low: Nonnegative
    median: Nonnegative
    high: Nonnegative
    method: Text

    @model_validator(mode="after")
    def check_range(self):
        if not self.low <= self.median <= self.high:
            raise ValueError("Expected low <= median <= high.")
        return self


class ProductivityStatistic(HistoricalStatistic):
    unit: Literal["hours_per_affected_location"]


class DurationStatistic(HistoricalStatistic):
    unit: Literal["elapsed_workdays"]


class PhaseDistribution(Record):
    schema_version: Literal["2.0"] = "2.0"
    labor_scope: LaborScope
    order_type: Text
    sample_size: int = Field(gt=0)
    evidence_ids: EvidenceIds
    shares: dict[Text, Share] = Field(min_length=1)
    activity_codes: dict[Text, list[Text]]
    complete: bool
    method: Text
    limitations: list[Text] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_shares(self):
        total = sum(self.shares.values())
        if self.complete and not isclose(total, 1, abs_tol=1e-6):
            raise ValueError("Complete non-cumulative phase shares must sum to one.")
        if total > 1.000001 or self.activity_codes.keys() - self.shares.keys():
            raise ValueError("Invalid phase total or activity-code mapping.")
        return self


class HistoricalContextV2(Record):
    schema_version: Literal["2.0"]
    input_fingerprint: str = Field(pattern="^[a-f0-9]{64}$")
    provider_version: Text
    status: Literal["available", "partial", "unavailable", "demo"]
    as_of: date
    dataset: Dataset | None = None
    comparables: list[ComparableV2] = Field(default_factory=list, max_length=3)
    evidence: list[HistoricalEvidence] = Field(default_factory=list)
    productivity_statistics: list[ProductivityStatistic] = Field(default_factory=list)
    duration_statistics: list[DurationStatistic] = Field(default_factory=list)
    phase_distribution: PhaseDistribution | None = None
    limitations: list[Text] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_observations(self):
        observations = [*self.comparables, *self.productivity_statistics, *self.duration_statistics]
        if self.phase_distribution:
            observations.append(self.phase_distribution)
        if self.status == "unavailable" and observations:
            raise ValueError("Unavailable history contains observations.")
        if self.status != "unavailable" and self.dataset is None:
            raise ValueError("Supply the dataset version and selection method.")
        if self.status in ("unavailable", "partial") and not self.limitations:
            raise ValueError("Describe the missing history or coverage.")
        ids = {item.evidence_id for item in self.evidence}
        if len(ids) != len(self.evidence) or len({row.project_id for row in self.comparables}) != len(self.comparables):
            raise ValueError("Duplicate historical evidence or project ID.")
        for observation in observations:
            if set(observation.evidence_ids) - ids:
                raise ValueError("Unresolved Group 1 evidence reference.")
        if self.status != "demo" and (any(item.origin == "synthetic" for item in self.evidence)
                                      or any(row.basis == "synthetic" for row in self.comparables)):
            raise ValueError("Synthetic history requires demo status.")
        return self


HistoryResponse = HistoricalContext | HistoricalContextV2
history_adapter = TypeAdapter(HistoryResponse)


class HistoricalRetriever(Protocol):
    def retrieve(self, project: "ProjectRecord") -> HistoryResponse: ...
