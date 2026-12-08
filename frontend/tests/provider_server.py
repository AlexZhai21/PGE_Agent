"""Browser-test fixture for the Group 2 handoff paths unavailable in the live pilot."""
from datetime import date
from http.server import ThreadingHTTPServer
from tempfile import TemporaryDirectory

from pge_agent.models import ProjectRecord
from pge_agent.orchestration.sessions import SessionStore
from pge_agent.providers.demo.group2 import DemoEngineeringProvider
from pge_agent.providers.group2.client import EngineeringClient
from pge_agent.web import Workspace


class ReservationFixture(DemoEngineeringProvider):
    def check_material_feasibility(self, request):
        case = "clear" if request.project.materials[0].reserved else "missing_reservation"
        return DemoEngineeringProvider(case).check_material_feasibility(request)


if __name__ == "__main__":
    with TemporaryDirectory() as root, ThreadingHTTPServer(("127.0.0.1", 4174), Workspace) as server:
        server.store = SessionStore(root, engineering=EngineeringClient(ReservationFixture(), allow_demo=True))
        project = ProjectRecord(project_name="Reservation fixture", project_type="Transmission line",
                                construction_start=date(2027, 6, 1), affected_locations=2,
                                materials=[{"name": "Conductor"}])
        server.store.start(project, as_of=date(2026, 12, 6), demo=True)
        server.serve_forever()
