"""Serve the web UI (frontend/) plus a generated /config.js telling it the API port.

config.js is produced per server in memory rather than written to disk, so two
running copies never overwrite each other's settings.

Usage: python -m backend.frontend_server [--port 8080] [--api-port 5000]
(defaults come from .env)
"""

import argparse
import functools
import http.server
import json
import logging
from pathlib import Path

from .config import Settings
from .logging_config import configure_logging

logger = logging.getLogger(__name__)

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


class FrontendHandler(http.server.SimpleHTTPRequestHandler):
    api_port = 5000

    def do_GET(self):
        if self.path.split("?", 1)[0] == "/config.js":
            body = f"window.DTS_CONFIG = {json.dumps({'apiPort': self.api_port})};\n".encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def log_message(self, format, *args):
        logger.info("%s - %s", self.address_string(), format % args)


def make_server(port, api_port, host="0.0.0.0"):
    handler_class = type("Handler", (FrontendHandler,), {"api_port": api_port})
    handler = functools.partial(handler_class, directory=str(FRONTEND_DIR))
    return http.server.ThreadingHTTPServer((host, port), handler)


def main(argv=None):
    settings = Settings.from_env()
    configure_logging(settings)

    parser = argparse.ArgumentParser(description="Serve the Document-to-Speech web UI")
    parser.add_argument("--port", type=int, default=settings.frontend_port,
                        help=f"UI port (default: {settings.frontend_port})")
    parser.add_argument("--api-port", type=int, default=settings.backend_port,
                        help=f"Backend API port (default: {settings.backend_port})")
    args = parser.parse_args(argv)

    server = make_server(args.port, args.api_port, host=settings.host)
    logger.info("Serving web UI on http://%s:%s (backend API on port %s)",
                settings.host, args.port, args.api_port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
