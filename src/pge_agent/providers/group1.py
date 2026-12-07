"""Discover historical providers and validate their responses against the reviewed input."""
from importlib.metadata import entry_points

from pydantic import BaseModel

from ..contracts.group1 import HistoricalContext, HistoryResponse, history_adapter
from ..models import ProjectRecord, fingerprint


def installed_retriever():
    providers = entry_points(group="pge_agent.historical_retrievers", name="group1")
    if len(providers) > 1:
        raise ValueError("Multiple Group 1 retrieval providers are installed.")
    return next(iter(providers)).load()() if providers else UnavailableRetriever()


class UnavailableRetriever:
    def retrieve(self, project):
        return HistoricalContext(input_fingerprint=fingerprint(project), provider_version="unavailable-1",
            status="unavailable", limitations=["Group 1 integration has not supplied comparable projects."])


class StaleHistoryError(ValueError):
    pass


def validate_history(project: ProjectRecord, response: object) -> HistoryResponse:
    if isinstance(response, BaseModel):
        response = response.model_dump(mode="json")
    if isinstance(response, (str, bytes)):
        result = history_adapter.validate_json(response)
    else:
        result = history_adapter.validate_python(response)
    if result.input_fingerprint != fingerprint(project):
        raise StaleHistoryError("Group 1 response belongs to different inputs; rerun historical retrieval.")
    if isinstance(result, HistoricalContext):
        if len(result.comparables) > 3 or (result.status == "unavailable" and result.comparables):
            raise ValueError("Invalid number of comparable projects for the response status.")
        synthetic = any(row.basis == "synthetic" for row in result.comparables) or any(
            item.origin == "synthetic" for item in result.evidence)
        if synthetic and result.status != "demo":
            raise ValueError("Synthetic historical observations require demo status.")
    return result


class JsonRetriever:
    def __init__(self, data: str):
        self.data = data

    def retrieve(self, project):
        return validate_history(project, self.data)
