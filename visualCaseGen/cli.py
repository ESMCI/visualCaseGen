"""Command-line interface for visualCaseGen (the ``vcg`` command)."""

import argparse
import sys
import threading
import time
import webbrowser


def main():
    parser = argparse.ArgumentParser(prog="vcg", description="visualCaseGen tools.")
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser(
        "explore", help="Start the interactive case explorer in a browser."
    )
    p.add_argument("--port", type=int, default=8765, help="Port (default: 8765).")
    p.add_argument("--no-browser", action="store_true", help="Don't open the browser.")
    p.add_argument(
        "--cesmroot",
        default=None,
        metavar="PATH",
        help="Path to a CESM checkout (default: auto-detect).",
    )

    args = parser.parse_args()
    if args.command == "explore":
        _explore(args)
    else:
        parser.print_help()
        sys.exit(1)


def _explore(args):
    if args.cesmroot:
        import os

        os.environ["VCG_CESMROOT"] = args.cesmroot

    try:
        import uvicorn
    except ImportError:
        print(
            "Install visualCaseGen[server] to use 'vcg explore':\n"
            "  pip install 'visualCaseGen[server]'",
            file=sys.stderr,
        )
        sys.exit(1)

    if not args.no_browser:
        url = f"http://localhost:{args.port}/docs"

        def _open():
            time.sleep(2.0)
            webbrowser.open(url)

        threading.Thread(target=_open, daemon=True).start()

    uvicorn.run(
        "visualCaseGen.server:app", host="localhost", port=args.port, log_level="info"
    )
