"""Command line: python -m ignou_agent <command>"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from . import __version__, log
from .config import Settings, load_settings
from .llm.client import make_client, quota_day
from .notify import get_notifier
from .service import Agent, AlreadyRunning, single_run
from .store import Store

out = logging.getLogger("ignou_agent")


def doctor(s: Settings, store: Store) -> int:
    """Check the setup and say what is missing."""
    from playwright.sync_api import sync_playwright

    rows = []
    try:
        with sync_playwright() as pw:
            pw.chromium.launch(executable_path=s.browser_path or None, channel=s.browser_channel or None).close()
        rows.append((True, "Browser works"))
    except Exception as e:
        rows.append((False, f"Browser: run `playwright install chromium` ({str(e).splitlines()[0]})"))
    rows.append((bool(s.gemini_api_key), f"Gemini key, {store.calls('gemini', quota_day())} calls used today"))
    rows.append(
        (bool(s.smtp_user and s.smtp_password and s.email_to), "Email (without it, messages are saved as files)")
    )
    rows.append((s.drive_enabled and (s.data_dir / "drive_token.json").exists(), "Google Drive (optional)"))
    rows.append((bool(s.catalogue().courses), f"{len(s.catalogue().courses)} subjects in courses.yaml"))
    for ok, text in rows:
        print(("OK      " if ok else "MISSING ") + text)
    return 0 if rows[0][0] and rows[1][0] else 1


def status(store: Store) -> int:
    for u in store.units():
        print(f"{u['id']:<18} {u['status']:<11} {'studied ' if u['studied'] else ''}{u['title']}")
        for i in store.issues(u["id"]):
            print(f"{'':<18} check: {i}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ignou_agent", description="IGNOU study agent")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor", help="check the setup")
    sub.add_parser("login", help="open the LMS and Samarth so you can sign in")
    for name, text in (("sync", "download units and read deadlines"), ("notes", "write notes")):
        c = sub.add_parser(name, help=text)
        c.add_argument("--course", action="append", type=str.upper, help="for example BEVAE-181")
    c.add_argument("--unit", default="", help="for example BEVAE-181-B1-U1")
    c.add_argument("--limit", type=int, default=0, help="stop after this many units")
    sub.add_parser("daily", help="the scheduled run: sync, updates and reminders")
    a = sub.add_parser("assignment", help="make a guide for an assignment question paper")
    a.add_argument("pdf", type=Path)
    a.add_argument("--course", required=True, type=str.upper)
    a.add_argument("--session", required=True, help='as printed on the paper, for example "January 2027"')
    sub.add_parser("dashboard", help="open the study dashboard on this computer").add_argument(
        "--port", type=int, default=8000
    )
    sub.add_parser("drive-login", help="connect Google Drive")
    sub.add_parser("status", help="list every unit")
    args = p.parse_args(argv)

    s = load_settings()
    log.setup(s.data_dir, [s.gemini_api_key, s.backup_api_key, s.smtp_password])
    store = Store(s.db_path)

    if args.cmd == "doctor":
        return doctor(s, store)
    if args.cmd == "status":
        return status(store)
    if args.cmd == "dashboard":
        import uvicorn

        from .web.app import create_app

        print(f"Open http://127.0.0.1:{args.port}")
        uvicorn.run(
            create_app(s, store, lambda: make_client(s, store)), host="127.0.0.1", port=args.port, log_level="warning"
        )
        return 0
    if args.cmd == "drive-login":
        from .drive import connect

        connect(s, interactive=True)
        print("Google Drive is connected. Set DRIVE_ENABLED=true in .env.")
        return 0

    try:
        with single_run(s.data_dir):
            return run_job(args, s, store)
    except AlreadyRunning as e:
        out.warning("%s", e)
        return 2


def run_job(args: argparse.Namespace, s: Settings, store: Store) -> int:
    from .portal.browser import LoginNeeded, Portal

    has_model = args.cmd in ("notes", "assignment")
    agent = Agent(s, store, get_notifier(s), make_client(s, store) if has_model else None)
    if args.cmd == "notes":
        result = agent.make_notes(args.course, args.unit, args.limit)
        print("Result: " + (", ".join(f"{v} {k}" for k, v in result.items()) or "nothing to do. Run `sync` first."))
        return 0
    if args.cmd == "assignment":
        from .helpers import assignment_guide

        assert agent.client
        path, match = assignment_guide(args.pdf, args.course, args.session, s, agent.cat, store, agent.client)
        print(f"Guide: {path}\nAssignment match: {match}")
        return 0
    with Portal(s) as portal:
        if args.cmd == "login":
            portal.login(f"{s.lms_url}/login/index.php")
            portal.login(f"{s.samarth_url}/site/login")
            print("Both sites are signed in. You can run `sync` now.")
            return 0
        try:
            problems = agent.daily(portal) if args.cmd == "daily" else agent.sync_units(portal, args.course)
        except LoginNeeded as e:
            print(f"{e}. Run `python -m ignou_agent login`.")
            return 3
    for x in problems:
        print(f"Problem: {x}")
    print(f"{sum(bool(u['doc']) for u in store.units())} units saved.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
