"""Serve the local, read-only research dashboard on 127.0.0.1.

Usage: python scripts/dashboard.py [--port 8790] [--runs runs]
Then open http://127.0.0.1:8790/ . The page refreshes itself (10 s while a pilot runs, 30 s otherwise).
"""

import argparse
import errno
import json
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from solana_quant.dashboard import Dashboard

PAGE = Path(__file__).with_name("dashboard.html")


def _handler(dashboard: Dashboard) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            url = urlsplit(self.path)
            try:
                if url.path == "/":
                    self._send(PAGE.read_bytes(), "text/html; charset=utf-8")
                elif url.path == "/api/runs":
                    self._json({"runs": dashboard.run_names()})
                elif url.path == "/api/state":
                    name = parse_qs(url.query).get("run", [""])[0]
                    self._json(dashboard.state(name))
                else:
                    self.send_error(HTTPStatus.NOT_FOUND)
            except KeyError:
                self.send_error(HTTPStatus.NOT_FOUND, "unknown run")

        def _json(self, value: object) -> None:
            self._send(json.dumps(value).encode(), "application/json")

        def _send(self, body: bytes, kind: str) -> None:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:
            pass

    return Handler


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Local read-only research dashboard")
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--runs", type=Path, default=REPO / "runs")
    parser.add_argument("--orchestrator", type=Path, default=REPO.parents[1] / "agent-orchestrator/bin/orchestrator")
    args = parser.parse_args(argv)
    dashboard = Dashboard(args.runs, repo=REPO, orchestrator=args.orchestrator)
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), _handler(dashboard))
    except OSError as error:
        if error.errno != errno.EADDRINUSE:
            raise
        sys.exit(f"port {args.port} is in use: the dashboard may already be running at "
                 f"http://127.0.0.1:{args.port}/ ; otherwise pass --port with a free port")
    print(f"dashboard: http://127.0.0.1:{args.port}/  (Ctrl-C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
