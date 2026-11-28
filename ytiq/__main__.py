import argparse
import logging
import sys
import threading
import webbrowser


def main():
    parser = argparse.ArgumentParser(prog="ytiq")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true")
    parser.add_argument("--no-browser", action="store_true", help="don't open ytiq in your browser on start")
    commands = parser.add_subparsers(dest="command")
    mcp = commands.add_parser("mcp", help="run the MCP server over stdio, for Claude Code or Claude Desktop")
    mcp.add_argument("--hosted", action="store_true", help="read the copy of the Cloud Run database made by `ytiq pull`")
    pull = commands.add_parser("pull", help="copy the Cloud Run database here, for `ytiq mcp --hosted`")
    pull.add_argument("--replica", help="Litestream replica URL (default: gcs://$YTIQ_PROJECT-ytiq-db/ytiq.db)")
    args = parser.parse_args()

    if args.command == "mcp":
        # stdout carries the MCP protocol: logs go to stderr, nothing else is printed.
        logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
        from ytiq import mcp_server

        mcp_server.run(hosted=args.hosted)
        return

    if args.command == "pull":
        from ytiq.pull import PullError, pull, replica_url

        try:
            s = pull(replica_url(args.replica))
        except PullError as e:
            sys.exit(f"ytiq pull: {e}")
        print(f"Pulled {s['channels']} channels and {s['videos']} videos into {s['path']} "
              f"(last refreshed {s['newest_refresh'] or 'never'}).")
        return

    import uvicorn

    url = f"http://{args.host}:{args.port}"
    print(f"\n  ytiq is running at {url}  (Ctrl+C to stop)\n")
    if not args.no_browser and not args.reload:
        # Give the server a moment to bind before the browser asks for the page.
        threading.Timer(1.0, webbrowser.open, [url]).start()
    uvicorn.run("ytiq.app:app", host=args.host, port=args.port, reload=args.reload, log_level="warning")


if __name__ == "__main__":
    main()
