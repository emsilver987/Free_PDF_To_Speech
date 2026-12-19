#!/usr/bin/env python3
"""
Entry point for the Document-to-Speech backend API server

Most people should use ./start.sh, which also starts the web UI and opens it.
Settings come from .env (see backend/config.py); the flags override them.

Usage: python run.py [--host HOST] [--port PORT] [--debug]
"""

import argparse
import dataclasses
import logging

from backend.app import create_app
from backend.config import Settings

logger = logging.getLogger("run")


def main(argv=None):
    settings = Settings.from_env()

    parser = argparse.ArgumentParser(description="Document-to-Speech backend API server")
    parser.add_argument("--host", default=settings.host, help=f"Server host (default: {settings.host})")
    parser.add_argument("--port", type=int, default=settings.backend_port,
                        help=f"Server port (default: {settings.backend_port})")
    parser.add_argument("--debug", action="store_true", help="Enable Flask's interactive debugger")
    args = parser.parse_args(argv)

    app = create_app(dataclasses.replace(settings, host=args.host, backend_port=args.port))

    logger.info("Starting the backend API on %s:%s (debug=%s)", args.host, args.port, args.debug)
    logger.info("The 'Running on' addresses Flask prints are the BACKEND API, not the web UI. "
                "Health check: http://localhost:%s/api/health. ./start.sh starts the UI too.", args.port)

    # use_reloader=False: the reloader imports the app in a second process, and each
    # one starts a job worker that resumes the same unfinished jobs (duplicate work,
    # racing writes). --debug still enables the interactive debugger.
    # load_dotenv=False: config.py already read .env, and Flask would only print a
    # "pip install python-dotenv" tip.
    app.run(debug=args.debug, use_reloader=False, load_dotenv=False, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
