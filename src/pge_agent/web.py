"""Serve the local forecast application and its revision-specific artifacts."""

import argparse
import json
import mimetypes
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from pydantic import ValidationError
from .application.sessions import Conflict, Sessions
from .application.conversation import ForecastConversation

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "frontend" / "dist"


class Workspace(BaseHTTPRequestHandler):
    def reply(self, data, media="application/json", status=200, filename=None):
        if media == "application/json":
            data = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", media)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if filename:
            self.send_header(
                "Content-Disposition", f'attachment; filename="{filename}"'
            )
        self.end_headers()
        self.wfile.write(data)

    def route(self):
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        if host.split(":")[0] not in ("localhost", "127.0.0.1") or (
            origin and origin != "http://" + host
        ):
            return self.reply(
                {"error": "Use the local application address."}, status=403
            )
        url = urlsplit(self.path)
        parts = url.path.strip("/").split("/")
        query = parse_qs(url.query)
        store = self.server.store
        if parts[0] != "api":
            path = (DIST / (unquote(url.path).strip("/") or "index.html")).resolve()
            if (
                self.command != "GET"
                or not path.is_relative_to(DIST)
                or not path.is_file()
            ):
                raise KeyError(path)
            return self.reply(
                path.read_bytes(),
                mimetypes.guess_type(path)[0] or "application/octet-stream",
            )
        if self.command == "GET":
            if parts == ["api", "chat-config"]:
                return self.reply(
                    {
                        "available": bool(store.conversation),
                        "synthetic_read": store.previously_enabled_synthetic_read(
                            query["digest"][0]
                        )
                        if "digest" in query
                        else False,
                    }
                )
            if parts == ["api", "sessions"]:
                return self.reply(store.list())
            if len(parts) >= 3 and parts[1] == "sessions":
                key = parts[2]
                if len(parts) == 3:
                    return self.reply(
                        store.get(
                            key,
                            int(query["revision"][0]) if "revision" in query else None,
                        )
                    )
                if parts[3:] == ["aa"]:
                    return self.reply(store.binary(key), "application/pdf")
                if len(parts) == 5 and parts[3] == "pdf":
                    rev = int(parts[4])
                    return self.reply(
                        store.binary(key, rev),
                        "application/pdf",
                        filename=f"forecast-r{rev}.pdf"
                        if "download" in query
                        else None,
                    )
        if self.command == "POST":
            size = int(self.headers.get("Content-Length", 0))
            if not 0 <= size <= 20 * 1024 * 1024:
                return self.reply({"error": "Choose a PDF under 20 MB."}, status=413)
            raw = self.rfile.read(size)
            if (
                parts == ["api", "upload"]
                and self.headers.get_content_type() == "application/pdf"
            ):
                try:
                    return self.reply(
                        store.upload(
                            raw,
                            Path(query.get("filename", ["authorization.pdf"])[0]).name,
                            synthetic_chat=query.get("synthetic_chat") == ["1"],
                            synthetic_read=query.get("synthetic_read") == ["1"],
                        )
                    )
                except FileNotFoundError:
                    return self.reply(
                        {
                            "error": "Install the three local forecast rulebook files or set PGE_RULEBOOK_DIR."
                        },
                        status=422,
                    )
            if (
                len(parts) == 4
                and parts[1] == "sessions"
                and self.headers.get_content_type() == "application/json"
            ):
                body = json.loads(raw)
                if parts[3] == "generate":
                    return self.reply(store.generate(parts[2], body["revision"]))
                return self.reply(
                    store.advance(
                        parts[2],
                        body["revision"],
                        parts[3],
                        body.get("values", {}),
                        body.get("message", ""),
                    )
                )
        raise KeyError(url.path)

    def handle_request(self):
        try:
            self.route()
        except Conflict as exc:
            self.reply({"error": str(exc)}, status=409)
        except ValidationError as exc:
            self.reply(
                {
                    "error": " · ".join(
                        ".".join(map(str, e["loc"])) + " " + e["msg"]
                        for e in exc.errors()
                    )
                },
                status=422,
            )
        except (ValueError, TypeError) as exc:
            self.reply({"error": str(exc)}, status=422)
        except KeyError:
            self.reply(
                {"error": "Session, revision, or resource unavailable."}, status=404
            )
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            import logging

            logging.exception("Forecast operation failed")
            self.reply(
                {
                    "error": "The operation failed. Reopen the session to inspect the saved revision."
                },
                status=500,
            )

    do_GET = do_POST = handle_request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8501)
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=os.getenv("PGE_AGENT_DATA_DIR", ROOT / ".local" / "forecast"),
    )
    parser.add_argument(
        "--references",
        type=Path,
        default=os.getenv(
            "PGE_RULEBOOK_DIR",
            ROOT / ".local" / "references" / "forecast-rules",
        ),
        help="Directory containing the operational engineering policy and catalogs.",
    )
    args = parser.parse_args()
    if not (DIST / "index.html").is_file():
        parser.error("Build the React application in frontend first.")
    with ThreadingHTTPServer(("127.0.0.1", args.port), Workspace) as server:
        server.store = Sessions(
            args.data_dir,
            args.references,
            conversation=ForecastConversation.configured(),
        )
        print(f"T-Line Forecast: http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
