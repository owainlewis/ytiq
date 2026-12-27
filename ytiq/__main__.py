import argparse
import getpass
import sys
import threading
import webbrowser


def add_user(email: str) -> None:
    from ytiq import auth, db

    password = getpass.getpass(f"Password for {email}: ")
    if getpass.getpass("Again: ") != password:
        sys.exit("ytiq user add: the passwords don't match.")
    conn = db.connect()
    db.init(conn)
    try:
        auth.set_user(conn, email, password)
    except ValueError as e:
        sys.exit(f"ytiq user add: {e}")
    finally:
        conn.close()
    print(f"Saved the account for {email}. Sign in at the ytiq web app.")


def main():
    parser = argparse.ArgumentParser(prog="ytiq")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true")
    parser.add_argument("--no-browser", action="store_true", help="don't open ytiq in your browser on start")
    commands = parser.add_subparsers(dest="command")
    user = commands.add_parser("user", help="manage sign-in accounts")
    user_commands = user.add_subparsers(dest="user_command", required=True)
    add = user_commands.add_parser("add", help="create an account, or set its password if it exists")
    add.add_argument("email")
    retention = commands.add_parser("retention", help="audit expired metadata and unapproved analytics")
    retention.add_argument("--db", required=True, help="explicit database path")
    retention.add_argument("--apply", action="store_true", help="scrub data; dry run by default")
    args = parser.parse_args()

    if args.command == "retention":
        import json
        from pathlib import Path
        from ytiq.retention import run
        print(json.dumps(run(Path(args.db), args.apply), indent=2))
        return

    if args.command == "user":
        add_user(args.email)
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
