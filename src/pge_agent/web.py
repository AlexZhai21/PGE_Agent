"""Local React workspace. Serve the built UI and delegate forecast operations to SessionStore."""
import argparse
import json
import mimetypes
import sqlite3
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit
from uuid import UUID

from pydantic import ValidationError

from .models import ProjectRecord
from .orchestration.review import EDITABLE_FIELDS
from .orchestration.sessions import SessionConflict, SessionStore
from .orchestration.state import BlockerSubmission, ConfirmationSubmission, ReviewSubmission, SessionProject
from .reporting import render_report

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "frontend" / "dist"
SUBMISSIONS = {"confirm": ConfirmationSubmission, "blocker": BlockerSubmission,
               "review": ReviewSubmission, "amend": ReviewSubmission}


def project_list(store):
    # DISTINCT thread IDs includes sessions created before the web UI existed.
    ids = []
    if store.db.exists():
        with sqlite3.connect(store.db) as con:
            if con.execute("SELECT 1 FROM sqlite_master WHERE name='checkpoints'").fetchone():
                ids = con.execute("SELECT thread_id FROM checkpoints WHERE checkpoint_ns='' "
                                  "GROUP BY thread_id ORDER BY MAX(checkpoint_id) DESC").fetchall()
    projects = []
    for (sid,) in ids:
        view = store.inspect(sid)
        cp = view.checkpoint
        projects.append(dict(id=sid, name=cp.project.project_name or cp.aa_filename or "Untitled project",
                             revision=cp.revision, status=view.status))
    return {"projects": projects, "archive": store.runs.list()}


class Workspace(BaseHTTPRequestHandler):
    def reply(self, data, media="application/json", status=200, filename=None):
        if media == "application/json" and not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", media)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(data)

    def route(self):
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        if host.split(":")[0] not in {"localhost", "127.0.0.1"} or (origin and origin != "http://" + host):
            return self.reply({"error": "Use the local workspace address."}, status=403)
        url = urlsplit(self.path)
        parts = url.path.strip("/").split("/")
        store = self.server.store
        if parts[0] != "api":
            if self.command != "GET":
                return self.send_error(405)
            path = (DIST / (unquote(url.path).strip("/") or "index.html")).resolve()
            if not path.is_relative_to(DIST) or not path.is_file():
                return self.send_error(404)
            return self.reply(path.read_bytes(), mimetypes.guess_type(path)[0] or "application/octet-stream")

        if self.command == "GET":
            if parts == ["api", "projects"]:
                return self.reply(project_list(store))
            if parts == ["api", "fields"]:
                return self.reply({"schema": SessionProject.model_json_schema(), "editable": sorted(EDITABLE_FIELDS)})
            if len(parts) == 3 and parts[1] == "sessions":
                return self.reply(store.inspect(UUID(parts[2])).model_dump(mode="json"))
            if len(parts) == 4 and parts[1] == "sessions" and parts[3] == "group1":
                project = store.inspect(UUID(parts[2])).checkpoint.project.historical_project()
                return self.reply(project.model_dump(mode="json"), filename="group1-project.json")
            if len(parts) == 6 and parts[1] == "sessions" and parts[3] == "reports":
                sid, rev, ext = UUID(parts[2]), int(parts[4]), parts[5]
                media = {"json": "application/json", "pdf": "application/pdf", "html": "text/html"}[ext]
                data = store.artifact(sid, rev, ext)
                download = "download" in parse_qs(url.query)
                return self.reply(data, media, filename=f"forecast-r{rev}.{ext}" if download or ext=="html" else None)
            if len(parts) == 4 and parts[1] == "archive":
                run = store.runs.get(parts[2])
                if parts[3] == "json":
                    return self.reply(run.model_dump(mode="json"), filename="assessment.json")
                if parts[3] == "html":
                    return self.reply(render_report(run).encode(), "text/html", filename="assessment.html")
        elif self.command == "POST":
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 <= length <= 20*1024*1024:
                return self.reply({"error":"Select a file no larger than 20 MB."}, status=413)
            raw = self.rfile.read(length)
            if parts == ["api","sessions","upload"] and self.headers.get_content_type()=="application/pdf":
                name = parse_qs(url.query).get("filename", ["authorization.pdf"])[0]
                view = store.start_aa(raw, name, as_of=date.today())
            else:
                if self.headers.get_content_type() != "application/json":
                    return self.reply({"error":"Expected a JSON submission."}, status=415)
                data = json.loads(raw)
                if parts == ["api","sessions","sample"]:
                    sample = ROOT / "examples" / "north-valley-synthetic-aa.pdf"
                    view = store.start_aa(sample.read_bytes(), sample.name, as_of=date.today())
                elif parts == ["api","sessions","manual"]:
                    view = store.start(ProjectRecord.model_validate(data), as_of=date.today())
                elif len(parts)==4 and parts[1]=="sessions":
                    sid, action = UUID(parts[2]), parts[3]
                    if action == "recover":
                        view = store.recover(sid)
                    else:
                        submission = SUBMISSIONS[action].model_validate(data)
                        view = (store.amend if action=="amend" else store.resume)(sid, submission)
                else:
                    return self.send_error(404)
            return self.reply(view.model_dump(mode="json"))
        self.reply({"error":"Unknown workspace operation."}, status=404)

    def handle_request(self):
        try:
            self.route()
        except SessionConflict as exc:
            self.reply({"error":str(exc)}, status=409)
        except ValidationError as exc:
            errors = [".".join(map(str,e["loc"])) + ": " + e["msg"] for e in exc.errors()]
            self.reply({"error":"; ".join(errors)}, status=422)
        except (ValueError, TypeError) as exc:
            self.reply({"error":str(exc)}, status=400)
        except (KeyError, FileNotFoundError):
            self.reply({"error":"The requested session or report could not be found."}, status=404)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            import logging
            logging.exception("Workspace operation failed")
            self.reply({"error":"The operation could not complete. Reopen the project to check its saved state."}, status=500)

    do_GET = do_POST = handle_request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8501)
    parser.add_argument("--data-dir", type=Path)
    args = parser.parse_args()
    if not (DIST / "index.html").is_file():
        parser.error("Build the React workspace first: cd frontend, npm ci, npm run build.")
    with ThreadingHTTPServer(("127.0.0.1",args.port), Workspace) as server:
        server.store = SessionStore(args.data_dir)
        print(f"T-Line Forecast: http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
