"""The command line. Thin: each command calls the same functions the web app calls."""

import argparse
import os
import re
import shutil
import sys
from datetime import date, timedelta
from pathlib import Path

from mono import demo, server
from mono.calendar import events
from mono.core import clock, db, report, safe
from mono.core import home as homes
from mono.core.safe import SafeError
from mono.tasks import export, importer, store
from mono.time import spans
from mono.web import app as web

CLI = "user:cli"  # how the change log names this entry point
CHECKS = (store.checks, importer.checks, events.checks, web.checks)
SECTIONS = (
    ("tasks", store.section),
    ("notes", importer.section),
    ("time", spans.section),
    ("calendar", events.section),
)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):
        # argparse quotes what was typed, and a command line can hold task text.
        # Name the argument, never its value.
        named = re.match(r"argument ([-\w/, ]+):", message)
        what = f"argument {named[1]} was not accepted" if named else "it was not understood"
        self.print_usage(sys.stderr)
        self.exit(2, f"mono: check the command line: {what}\n")


def _init(args, home: Path) -> int:
    settings = importer.SETTINGS.format(folder='""', extra="[]")
    settings += events.SETTINGS.format(folder='""') + web.SETTINGS.format(host='""')
    created = homes.create(home, settings)
    with db.session(home) as conn:
        version = db.version(conn)
    print(f"{'Created the' if created else 'Already a'} data home. Schema version {version}.")
    return 0


def _backup(args, home: Path) -> int:
    if args.to:
        return _copy(homes.require(home), args.to)
    made = db.backup(homes.require(home))
    kept = len(list(made.parent.glob("mono-*.db")))
    print(f"Backed up to {homes.BACKUP_DIR}/{made.name} in the data home.")
    print(f"{kept} kept; the oldest go once there are more than {db.KEEP_BACKUPS}.")
    print("These stay on this machine. A copy elsewhere, encrypted, is yours to arrange.")
    return 0


def _copy(home: Path, target: Path) -> int:
    """`mono backup --to DIR`: the store and the settings, in a folder of their own.

    The copy is whole, and its settings name no tunnel host, so it is never published.
    It is what `mono dev real` serves, for a bug that does not show on invented data.
    """
    settings = (home / homes.CONFIG_FILE).read_text(encoding="utf-8")
    made = homes.copy(target, web.without_tunnel(settings))
    with db.session(home):  # brought up to date first, as for any command
        pass
    db.copy(home, made / homes.DB_FILE)
    print("Copied the store and the settings into the folder you named.")
    print("The copy's settings name no tunnel host: it answers on this machine only.")
    print("It holds your tasks in full. Remove the folder when you are done with it.")
    return 0


def _doctor(args, home: Path) -> int:
    checks = report.doctor(homes.require(home), CHECKS)
    for level, message in checks:
        print(f"{level:<4} {message}")
    return 1 if any(level == "FAIL" for level, _ in checks) else 0


def _report(args, home: Path) -> int:
    print("\n".join(report.report(homes.require(home), CHECKS, SECTIONS)))
    return 0


def _serve(args, home: Path) -> int:
    with db.session(homes.require(home)) as conn:  # brought up to date now: a failure shows here
        copied = db.backup_if_due(home, conn)
    tunnel = web.tunnel_host(home)  # a setting that cannot be used stops it here
    if copied:
        print(f"Made today's backup in {homes.BACKUP_DIR}/ in the data home.")
    print(f"mono is at http://{web.HOST}:{args.port}/ (Ctrl+C stops it)")
    if tunnel:
        print("It also answers to the tunnel host name in config.toml.")
    sys.stdout.flush()  # into a log file, these lines would otherwise wait until it stops
    try:
        web.server(home, args.port).run()
    except SystemExit as exc:
        raise SafeError("the server could not start; is that port already in use?") from exc
    return 0


def _demo(args, home: None) -> int:
    made, notes = demo.build(Path(args.dir), args.seed, clock.today())
    print("An invented data home, notes folder and calendar are ready. To try them:\n")
    print(f"  export MONO_HOME={made}")
    print("  mono tasks import            # the dry run: read it first")
    print("  mono tasks import --apply")
    print("  mono serve")
    return 0


def _server(args, home: None) -> int:
    """`mono server`: how the services are. 0 when mono runs, and all else that is set up."""
    server.ready()
    lines, well = server.status(homes.locate(args.home))
    print("\n".join(lines))
    return 0 if well else 1


def _server_restart(args, home: None) -> int:
    """`mono server restart [NAME]`: 0 when everything it started is running."""
    if args.if_running and shutil.which("launchctl") is None:
        return 0  # nothing is kept running by launchd where there is none
    server.ready()
    home = homes.locate(args.home)
    if not args.if_running and not (home / homes.CONFIG_FILE).is_file():
        _init(args, home)
    lines, well = server.restart(home, args.name, args.if_running)
    if lines:
        print("\n".join(lines))
    return 0 if well else 1


def _server_stop(args, home: None) -> int:
    server.ready()
    print("\n".join(server.stop(homes.locate(args.home))))
    return 0


def _calendar(args, home: Path) -> int:
    folder = events.settings(homes.require(home))
    if folder is None:
        print("No calendar folder is set. Name one under [calendar] in config.toml.")
        return 0
    calendar, day = events.read(folder), args.on or clock.today()
    print(f"{day:%A} {day}")
    for event in events.on(calendar, day):
        hours = "all day" if event.all_day else f"{event.start or '…'}–{event.end or '…'}"
        print(f"  {hours:<11}  {event.text}" + (f"  ({event.where})" if event.where else ""))
    if calendar.gaps:
        print(
            f"{calendar.gaps} files, events or repeat rules could not be read in full, so "
            "something may be missing. `mono report` says where."
        )
    return 0


def _tasks_import(args, home: Path) -> int:
    with db.session(homes.require(home)) as conn:
        planned = importer.plan(conn, importer.settings(home))
        if args.apply:
            importer.apply(conn, planned)
    print("\n".join(importer.render(planned, args.apply)))
    return 0


def _tasks_add(args, home: Path) -> int:
    with db.session(homes.require(home)) as conn:
        task_id = store.add(conn, " ".join(args.text), args.area, CLI, args.on, args.deadline)
    print(f"Added {task_id[:8]}.")
    return 0


def _tasks_list(args, home: Path) -> int:
    today, area = clock.today(), None if args.area == "all" else args.area
    home = homes.require(home)
    with db.session(home) as conn:
        found = store.lists(conn, today, area) | {"closed": store.closed(conn, today, area)}
        time = spans.glance(home, conn)
        for name in [args.list] if args.list else store.LISTS:
            rows = store.rows(conn, found[name], today)
            print(f"{name} ({len(rows)})")
            for row in rows:
                print(f"  {_line(row, time.timed.get(row.task.id, 0))}")
    if time.failed:
        print(
            f"Time tracking could not be read, so no times are shown: {time.failed}",
            file=sys.stderr,
        )
    return 0


def _line(row: store.Row, minutes: int = 0) -> str:
    task, notes = row.task, []
    if minutes:
        notes.append(f"timed {spans.words(minutes)}")
    if row.moved:
        notes.append(f"moved {row.moved}x")
    if task.deadline:
        notes.append(f"deadline {task.deadline}{'!' if row.deadline_in is not None else ''}")
    if task.closed_on:
        notes.append(f"{task.status} {task.closed_on}")
    when = task.do_on.isoformat() if task.do_on else "no day"
    tail = f"  [{', '.join(notes)}]" if notes else ""
    return f"{task.id[:8]}  {task.area:<8}  {when:<10}  {task.text}{tail}"


def _tasks_act(args, home: Path) -> int:
    home = homes.require(home)
    with db.session(home) as conn:
        task = store.find(conn, args.id)
        if args.action == "pick":
            on = args.to or clock.today() + timedelta(days=args.days)
            following = store.act(conn, task.id, "pick", CLI, on)
        else:
            following = store.act(conn, task.id, args.action, CLI)
        kept = spans.after(home, conn)
    repeats = f"It repeats: the next one is for {following}." if following else ""
    print(" ".join(filter(None, [f"{task.id[:8]}: {args.where.split()[-1]}.", repeats, kept])))
    return 0


def _tasks_export(args, home: Path) -> int:
    with db.session(homes.require(home)) as conn:
        theirs = args.format == "taskwarrior"
        data = export.taskwarrior(conn) if theirs else export.full(conn)
    made = export.save(home, data, "taskwarrior" if theirs else "mono-tasks", args.out)
    where = "the file you named" if args.out else f"{homes.EXPORT_DIR}/{made.name} in the data home"
    if theirs:
        print(f"Wrote {len(data)} tasks to {where}. Taskwarrior reads it with: task import FILE")
    else:
        print(f"Wrote {len(data['tasks'])} tasks and {len(data['changes'])} changes to {where}.")
    print("The file holds your tasks in full. Keep it out of repositories and shared folders.")
    return 0


def _tasks_restore(args, home: Path) -> int:
    with db.session(homes.require(home)) as conn:
        tasks, changes = export.restore(conn, export.load(args.file))
    print(f"Restored {tasks} tasks and {changes} changes. They match their change log.")
    return 0


def _tasks_undo(args, home: Path) -> int:
    """`mono tasks undo` and `mono tasks redo`."""
    home = homes.require(home)
    with db.session(home) as conn:
        step = store.undo if args.verb == "undo" else store.redo
        said = store.told(conn, args.verb, step(conn, CLI), by_text=False)
        kept = spans.after(home, conn)
    print(" ".join(filter(None, [said, kept])))
    return 0


def _time_start(args, home: Path) -> int:
    with db.session(homes.require(home)) as conn:
        task = store.find(conn, args.id)
        kept = spans.stopped(spans.start(conn, task.id))
    print(" ".join(filter(None, [kept, f"The clock is on {task.id[:8]}."])))
    return 0


def _time_stop(args, home: Path) -> int:
    with db.session(homes.require(home)) as conn:
        kept = spans.stopped(spans.stop(conn))
    print(kept or "The clock was not running.")
    return 0


def _time_add(args, home: Path) -> int:
    with db.session(homes.require(home)) as conn:
        task = store.find(conn, args.id)
        minutes = spans.add(conn, task.id, args.on or clock.today(), args.start, args.end)
    print(f"Added {spans.words(minutes)} on {task.id[:8]}.")
    return 0


def _time_list(args, home: Path) -> int:
    with db.session(homes.require(home)) as conn:
        for week in spans.weeks(conn, clock.today(), back=max(args.back, 0)):
            parts = ", ".join(f"{a} {spans.words(m)}" for a, m in week.areas.items() if m)
            print(f"{week.title}: {spans.words(week.minutes)} ({parts})")
            for day in week.days:
                print(f"  {day.day:%a} {day.day}  {spans.words(day.minutes)}")
                for task, minutes, _ in day.tasks:
                    timed = f"{spans.words(minutes):>7}"
                    print(f"    {task.id[:8]}  {task.area:<8}  {timed}  {task.text}")
    return 0


def _parser() -> _Parser:
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument(
        "--home",
        metavar="DIR",
        default=argparse.SUPPRESS,
        help=f"the data home; or set MONO_HOME. An installed mono has a default: ~/{homes.DEFAULT}",
    )
    shared.add_argument(
        "--debug",
        action="store_true",
        default=argparse.SUPPRESS,
        help="on an error, also print where in the code it happened",
    )
    parser = _Parser(
        prog="mono",
        description="One private place for my tasks. Local only.",
        epilog="An installed mono also has `mono update` and `mono dev`, which its launcher "
        "answers. `mono update` is the installer's: it fetches main and installs it. "
        "`mono dev` is the development tool of a checkout, and serves invented data.",
    )
    parser.add_argument("--home", metavar="DIR", help="the data home; or set MONO_HOME")
    parser.add_argument("--debug", action="store_true", help="say where in the code an error was")
    commands = parser.add_subparsers(metavar="COMMAND", required=True)

    def command(group, name: str, run, text: str, where: str | None = None):
        sub = group.add_parser(name, help=text, description=text, parents=[shared])
        sub.set_defaults(run=run, where=where or name)
        return sub

    command(commands, "init", _init, "create the data home, or bring one up to date")
    made = command(commands, "demo", _demo, "write an invented data home, notes and calendar")
    made.add_argument("dir", metavar="DIR", help="a new or empty folder outside any repository")
    made.add_argument("--seed", type=int, default=demo.SEED)
    made.set_defaults(needs_home=False)
    serve = command(commands, "serve", _serve, "start the web app on 127.0.0.1")
    serve.add_argument("--port", type=int, default=web.DEFAULT_PORT)
    kept_running = command(
        commands, "server", _server, "on macOS: how mono, its tunnel and its preview are running"
    )
    kept_running.set_defaults(needs_home=False)
    services = kept_running.add_subparsers(metavar="ACTION")
    again = command(
        services,
        "restart",
        _server_restart,
        "start them at login and now, or start them again; sets up what is missing",
        "server restart",
    )
    again.add_argument(
        "name", nargs="?", choices=server.ORDER, metavar="NAME", help="only this one"
    )
    again.add_argument(
        "--if-running",
        action="store_true",
        help="only what is running now, and set nothing up: `mono update` ends with this",
    )
    command(
        services,
        "stop",
        _server_stop,
        "stop them, until a restart or the next login",
        "server stop",
    )
    kept = command(commands, "backup", _backup, "copy the store into backups/ in the data home")
    kept.add_argument(
        "--to",
        type=Path,
        metavar="DIR",
        help="instead, copy the store and the settings into DIR: a new or empty folder "
        "outside any repository. The copy's settings name no tunnel host",
    )
    command(commands, "doctor", _doctor, "check the data home; safe to paste")
    command(commands, "report", _report, "counts and shapes for debugging; safe to paste")
    shown = command(commands, "calendar", _calendar, "a day in the calendar; prints your events")
    shown.add_argument("--on", type=date.fromisoformat, metavar="YYYY-MM-DD", help="default: today")

    tasks = commands.add_parser("tasks", help="work with tasks").add_subparsers(
        metavar="ACTION", required=True
    )

    def task(name: str, run, text: str, **defaults):
        sub = command(tasks, name, run, text, where=f"tasks {name}")
        sub.set_defaults(**defaults)
        return sub

    bring = task("import", _tasks_import, "read tasks from the notes; a dry run unless --apply")
    bring.add_argument("--apply", action="store_true", help="create what the dry run listed")
    add = task("add", _tasks_add, "add a task; it is for today unless --on says otherwise")
    add.add_argument("text", nargs="+", metavar="TEXT")
    add.add_argument("--area", choices=store.AREAS, required=True)
    add.add_argument("--on", type=date.fromisoformat, metavar="YYYY-MM-DD")
    add.add_argument("--deadline", type=date.fromisoformat, metavar="YYYY-MM-DD")
    listing = task("list", _tasks_list, "show the lists; this prints your tasks")
    listing.add_argument("--area", choices=("all", *store.AREAS), default="all")
    listing.add_argument("--list", choices=(*store.LISTS, "closed"))
    for name, action, text in (
        ("done", "done", "mark a task done"),
        ("drop", "drop", "drop a task"),
        ("postpone", "pick", "move a task's day; tomorrow unless --to or --days says otherwise"),
    ):
        sub = task(name, _tasks_act, text, action=action)
        sub.add_argument("id", metavar="ID", help="a task id, or any unique start of one")
    sub.add_argument("--to", type=date.fromisoformat, metavar="YYYY-MM-DD")
    sub.add_argument("--days", type=int, default=1)
    task("undo", _tasks_undo, "reverse the latest change that has not been undone", verb="undo")
    task(
        "redo", _tasks_undo, "take back the latest undo, if nothing was changed since", verb="redo"
    )
    out = task("export", _tasks_export, "write every task and the change log to a file")
    out.add_argument("--format", choices=("mono", "taskwarrior"), default="mono")
    out.add_argument("--out", type=Path, metavar="FILE", help="default: exports/ in the data home")
    back = task("restore", _tasks_restore, "read a mono export into a new, empty data home")
    back.add_argument("file", type=Path, metavar="FILE")

    time = commands.add_parser("time", help="track time on tasks").add_subparsers(
        metavar="ACTION", required=True
    )
    start = command(time, "start", _time_start, "start the clock on a task", "time start")
    start.add_argument("id", metavar="ID", help="a task id, or any unique start of one")
    command(time, "stop", _time_stop, "stop the clock", "time stop")
    add = command(time, "add", _time_add, "add time worked without the clock", "time add")
    add.add_argument("id", metavar="ID", help="a task id, or any unique start of one")
    add.add_argument("start", metavar="START", help="a time of day, such as 09:00")
    add.add_argument("end", metavar="END", help="a time of day; earlier than START is the next day")
    add.add_argument("--on", type=date.fromisoformat, metavar="YYYY-MM-DD", help="default: today")
    listed = command(
        time, "list", _time_list, "this week and last by day; this prints your tasks", "time list"
    )
    listed.add_argument("--back", type=int, default=0, metavar="N", help="N pairs of weeks earlier")
    return parser


def main(argv: list[str] | None = None) -> int:
    os.umask(0o077)  # whatever mono creates is for its owner alone
    parser = _parser()
    if not (sys.argv[1:] if argv is None else argv):
        parser.print_help()  # `mono` alone asks what there is to type, and is no mistake
        return 0
    args = parser.parse_args(argv)
    home = None
    try:
        if getattr(args, "needs_home", True):
            home = homes.locate(args.home)
        return args.run(args, home)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        known = home if home and (home / homes.CONFIG_FILE).is_file() else None
        print(f"mono: {safe.record(known, f'cli {args.where}', exc)}", file=sys.stderr)
        if not isinstance(exc, SafeError) and known:
            print(
                "mono: the full detail is in detail.log in the data home. That file can hold "
                "your data: keep it to yourself, and paste `mono report` instead.",
                file=sys.stderr,
            )
        if args.debug:
            print("\n".join(f"  {frame}" for frame in safe.frames(exc)), file=sys.stderr)
        return 2 if isinstance(exc, SafeError) else 1
