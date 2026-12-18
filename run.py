#!/usr/bin/env python3
"""
Entry point for the Document-to-Speech backend API server

Most people should use ./start.sh, which also starts the web UI and opens it.

Usage: python run.py [--host HOST] [--port PORT] [--debug]
"""

import sys
import argparse
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).parent / "backend"))

from app import app


def main():
    parser = argparse.ArgumentParser(description="Document-to-Speech backend API server")
    parser.add_argument("--host", default="0.0.0.0", help="Server host (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=5000, help="Server port (default: 5000)")
    parser.add_argument("--debug", action="store_true", help="Run in debug mode")
    
    args = parser.parse_args()
    
    print("🎵 Document-to-Speech backend API")
    print(f"📡 Starting on {args.host}:{args.port}")
    if args.debug:
        print("🐛 Debug mode enabled")
    print()
    print("ℹ️  The 'Running on' addresses Flask prints below are the BACKEND API,")
    print(f"   not the web UI. Opening one shows the API's health status. Health: http://localhost:{args.port}/api/health")
    print("   The web UI is served separately (./start.sh starts both).")
    print()
    
    # use_reloader=False: the reloader imports app.py in a second process, and each
    # import starts a job worker that resumes the same unfinished jobs (duplicate work,
    # racing writes). --debug still enables the interactive debugger.
    app.run(debug=args.debug, use_reloader=False, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
