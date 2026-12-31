"""The command line. Thin: each command calls the same functions the web app calls."""

import argparse
import os
import re
import shutil
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

from mono import demo, server
from mono.core import clock, db, report, safe
from mono.core import home as homes
from mono.core.safe import SafeError
from mono.dev import check, checkout
from mono.dev import run as dev
from mono.tasks import export, store
from mono.tasks import line as lines
from mono.tasks import settings as cfg
from mono.web import app as web

CLI = "user:cli"
CHECKS = (store.checks, web.checks)
SECTIONS = (("tasks", store.section),)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):
        # argparse quotes what was typed, and a command line can hold task text.
        # Name the argument, never its value.
        named = re.match(r"argument ([-\w/, ]+):", message)
        what = f"argument {named[1]} was not accepted" if named else "it was not understood"
        self.print_usage(sys.stderr)
        self.exit(2, f"mono: check the command line: {what}\n")


def _init(args, home: Path) -> int:
    created = homes.create(home)
    with db.session(home) as conn:
        version = db.version(conn)
    print(f"{'Created the' if created else 'Already a'} data home. Schema version {version}.")
    return 0


def _backup(args, home: Path) -> int:
    made = db.backup(homes.require(home))
    kept = len(list(made.parent.glob("mono-*.db")))
    print(f"Backed up to {homes.BACKUP_DIR}/{made.name} in the data home.")
    print(f"{kept} kept; the oldest go once there are more than {db.KEEP_BACKUPS}.")
    print("These stay on this machine. A copy elsewhere, encrypted, is yours to arrange.")
    return 0


def _doctor(args, home: Path) -> int:
    checks = report.doctor(homes.require(home), CHECKS)
    for level, message in checks:
        print(f"{level:<4} {message}")
    return 1 if any(level == "FAIL" for level, _ in checks) else 0


def _report(args, home: Path) -> int:
    print("\n".join(report.report(homes.require(home), CHECKS, SECTIONS)))
    return 0


def _run(args, home: Path) -> int:
    """Internal foreground server entrypoint invoked by launchd."""
    with db.session(homes.require(home)) as conn:
        copied = db.backup_if_due(home, conn)
    if copied:
        print(f"Made today's backup in {homes.BACKUP_DIR}/ in the data home.")
    print(f"mono is at http://{web.HOST}:{args.port}/ (Ctrl+C stops it)")
    sys.stdout.flush()
    try:
        web.server(home, args.port).run()
    except SystemExit as exc:
        raise SafeError("the server could not start; is that port already in use?") from exc
    return 0


def _demo(args, home: None) -> int:
    made = demo.build(Path(args.dir), args.seed, clock.today())
    print("An invented data home is ready. To try it:\n")
    print(f"  export MONO_HOME={made}")
    print("  mono start")
    return 0


def _update(args, home: None) -> int:
    """`mono update [--backup]`: uv installs the latest mono, and restarts it if running."""
    if not homes.installed():
        raise SafeError("`mono update` is for an installed mono. A checkout is updated with git")
    uv = shutil.which("uv")
    if uv is None:
        raise SafeError("uv was not found, and it is what installs mono")
    if args.backup:
        target_home = homes.require(homes.locate(args.home))
        made = db.backup(target_home)
        print(f"Backed up to {homes.BACKUP_DIR}/{made.name} in the data home.")
    done = subprocess.run([uv, "tool", "upgrade", "mono"], check=False)
    if done.returncode != 0:
        return done.returncode
    mono = str(server.installed_at() / "bin" / "mono")
    return subprocess.run([mono, "restart", "--if-running"], check=False).returncode


def _dev(args, home: None) -> int:
    """`mono dev` and `mono dev check`, for the checkout this is typed in."""
    words = ["dev", *([args.word] if args.word else [])]
    words += ["--port", str(args.port)] if args.port is not None else []
    here = checkout.containing(Path.cwd().resolve())
    if homes.installed() and here != checkout.ROOT:
        uv = shutil.which("uv")
        if here is None:
            raise SafeError("`mono dev` serves a checkout of mono, and this folder is not in one")
        if uv is None:
            raise SafeError("uv was not found, and it is what runs a checkout")
        os.environ.pop("MONO_HOME", None)
        os.chdir(here)
        os.execv(uv, [uv, "run", "mono", *words])
    return check.main() if args.word == "check" else dev.serve(args.port)


def _status(args, home: None) -> int:
    server.ready()
    lines_out, well = server.status(homes.locate(args.home))
    print("\n".join(lines_out))
    return 0 if well else 1


def _start(args, home: None) -> int:
    server.ready()
    target_home = homes.locate(args.home)
    if not (target_home / homes.CONFIG_FILE).is_file():
        _init(args, target_home)
    lines_out, well = server.start(target_home)
    if lines_out:
        print("\n".join(lines_out))
    return 0 if well else 1


def _restart(args, home: None) -> int:
    if args.if_running and shutil.which("launchctl") is None:
        return 0
    server.ready()
    target_home = homes.locate(args.home)
    if not args.if_running and not (target_home / homes.CONFIG_FILE).is_file():
        _init(args, target_home)
    lines_out, well = server.restart(target_home, args.if_running)
    if lines_out:
        print("\n".join(lines_out))
    return 0 if well else 1


def _stop(args, home: None) -> int:
    server.ready()
    print("\n".join(server.stop(homes.locate(args.home))))
    return 0


def _tasks_add(args, home: Path) -> int:
    raw = " ".join(args.text)
    parsed = lines.read_line(raw, clock.today())
    if not parsed.text:
        raise SafeError("a task needs some text")
    tags = list(parsed.tags)
    for t in args.tag or ():
        clean = t.strip().lstrip("#").lower()
        if clean and clean not in tags:
            tags.append(clean)
    deadline = args.deadline or args.on or parsed.deadline
    in_today = bool(args.today or parsed.in_today)
    with db.session(homes.require(home)) as conn:
        task_id = store.add(
            conn,
            parsed.text,
            CLI,
            in_today=in_today,
            deadline=deadline,
            tags=tags,
            repeat_rule=parsed.repeat,
            golden=bool(args.golden),
        )
        task = store.get(conn, task_id)
    print(f"Added #{task.num} ({task.id[:8]}).")
    return 0


def _tasks_list(args, home: Path) -> int:
    today = clock.today()
    query = f"#{args.tag.lstrip('#')}" if args.tag else ""
    with db.session(homes.require(home)) as conn:
        s = cfg.values(conn)
        found = store.places(conn, today, query)
        if args.place == "closed":
            closed = store.closed(conn, today)
            if query:
                closed = [t for t in closed if store.matches_query(t, query)]
            rows = store.rows_for(conn, closed, today)
            print(f"closed ({len(rows)})")
            for row in rows:
                print(f"  {_line(row, s['life'])}")
            return 0
        for name in [args.place] if args.place else store.PLACES:
            rows = store.rows_for(conn, found[name], today)
            print(f"{name} ({len(rows)})")
            for row in rows:
                print(f"  {_line(row, s['life'])}")
    return 0


def _line(row: store.Row, life: int) -> str:
    task, notes = row.task, []
    if task.golden:
        notes.append("golden")
    if row.age >= 2 and not store.has_arrived_deadline(task, clock.today()):
        notes.append(f"passed over {row.age}/{life}")
    if task.steps:
        done = sum(1 for st in task.steps if st.done)
        notes.append(f"{done}/{len(task.steps)} steps")
    if row.moved > 1:
        notes.append(f"moved {row.moved}x")
    if task.closed_on:
        notes.append(f"{task.status} {task.closed_on}")
    if task.tags:
        notes.append(" ".join(f"#{t}" for t in task.tags))
    when = task.deadline.isoformat() if task.deadline else ("today" if task.in_today else "maybe")
    tail = f"  [{', '.join(notes)}]" if notes else ""
    star = "★ " if task.golden else ""
    return f"#{task.num:<4} {task.id[:8]}  {when:<10}  {star}{task.text}{tail}"


def _tasks_act(args, home: Path) -> int:
    with db.session(homes.require(home)) as conn:
        task = store.find(conn, args.id)
        if args.action == "due":
            if args.maybe:
                following = store.act(conn, task.id, "park", CLI)
            elif args.when:
                store.due_text(conn, task.id, args.when, CLI)
                following = None
            else:
                on = args.to or clock.today() + timedelta(days=args.days)
                following = store.act(conn, task.id, "due", CLI, on)
        else:
            following = store.act(conn, task.id, args.action, CLI)
    repeats = f"It repeats: the next one is for {following}." if following else ""
    print(
        " ".join(filter(None, [f"#{task.num} ({task.id[:8]}): {args.where.split()[-1]}.", repeats]))
    )
    return 0


def _tasks_step(args, home: Path) -> int:
    with db.session(homes.require(home)) as conn:
        task = store.find(conn, args.id)
        store.add_step(conn, task.id, " ".join(args.text), CLI)
    print(f"#{task.num}: step added.")
    return 0


def _tasks_export(args, home: Path) -> int:
    with db.session(homes.require(home)) as conn:
        data = export.full(conn)
    made = export.save(home, data, args.out)
    where = "the file you named" if args.out else f"{homes.EXPORT_DIR}/{made.name} in the data home"
    print(f"Wrote {len(data['tasks'])} tasks and {len(data['changes'])} changes to {where}.")
    print("The file holds your tasks in full. Keep it out of repositories and shared folders.")
    return 0


def _tasks_restore(args, home: Path) -> int:
    with db.session(homes.require(home)) as conn:
        tasks, changes = export.restore(conn, export.load(args.file))
    print(f"Restored {tasks} tasks and {changes} changes. They match their change log.")
    return 0


def _tasks_undo(args, home: Path) -> int:
    with db.session(homes.require(home)) as conn:
        step = store.undo if args.verb == "undo" else store.redo
        print(store.told(conn, args.verb, step(conn, CLI), by_text=False))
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
    )
    parser.add_argument("--home", metavar="DIR", help="the data home; or set MONO_HOME")
    parser.add_argument("--debug", action="store_true", help="say where in the code an error was")
    commands = parser.add_subparsers(metavar="COMMAND", required=True)

    def command(group, name: str, run, text: str, where: str | None = None):
        sub = group.add_parser(name, help=text, description=text, parents=[shared])
        sub.set_defaults(run=run, where=where or name)
        return sub

    start = command(
        commands, "start", _start, "start mono in the background on macOS (sets up data home)"
    )
    start.set_defaults(needs_home=False)
    stop = command(commands, "stop", _stop, "stop the background mono process on macOS")
    stop.set_defaults(needs_home=False)
    restart = command(commands, "restart", _restart, "restart the background mono process on macOS")
    restart.add_argument(
        "--if-running",
        action="store_true",
        help="only restart if already running; used by `mono update`",
    )
    restart.set_defaults(needs_home=False)
    status = command(commands, "status", _status, "show whether mono is running on macOS")
    status.set_defaults(needs_home=False)

    # Internal foreground server invoked by launchd; omitted from `mono --help`.
    run_fg = commands.add_parser("_run", parents=[shared])
    run_fg.add_argument("--port", type=int, default=web.DEFAULT_PORT)
    run_fg.set_defaults(run=_run, where="_run")

    command(commands, "init", _init, "create the data home, or bring one up to date")
    made = command(commands, "demo", _demo, "write an invented data home")
    made.add_argument("dir", metavar="DIR", help="a new or empty folder outside any repository")
    made.add_argument("--seed", type=int, default=demo.SEED)
    made.set_defaults(needs_home=False)
    update = command(commands, "update", _update, "install the latest mono, and restart if running")
    update.add_argument(
        "--backup",
        action="store_true",
        help="back up the data home before upgrading",
    )
    update.set_defaults(needs_home=False)
    worked_on = command(
        commands, "dev", _dev, "in a checkout: serve it on invented data, or `check` it"
    )
    worked_on.add_argument("word", nargs="?", choices=("check",), metavar="check")
    worked_on.add_argument("--port", type=int, help="default: one of this checkout's own")
    worked_on.set_defaults(needs_home=False)
    command(commands, "backup", _backup, "copy the store into backups/ in the data home")
    command(commands, "doctor", _doctor, "check the data home; safe to paste")
    command(commands, "report", _report, "counts and shapes for debugging; safe to paste")

    tasks = commands.add_parser("tasks", help="work with tasks").add_subparsers(
        metavar="ACTION", required=True
    )

    def task(name: str, run, text: str, **defaults):
        sub = command(tasks, name, run, text, where=f"tasks {name}")
        sub.set_defaults(**defaults)
        return sub

    add = task("add", _tasks_add, "add a task to Maybe; understands >date, >today, and #tags")
    add.add_argument("text", nargs="+", metavar="TEXT")
    add.add_argument("--tag", action="append", metavar="TAG")
    add.add_argument("--today", action="store_true", help="put straight into Today")
    add.add_argument("--golden", action="store_true", help="mark as a Golden Ticket")
    add.add_argument("--on", type=date.fromisoformat, metavar="YYYY-MM-DD")
    add.add_argument("--deadline", type=date.fromisoformat, metavar="YYYY-MM-DD")

    listing = task("list", _tasks_list, "show Today and Maybe; this prints your tasks")
    listing.add_argument("--tag", metavar="TAG")
    listing.add_argument("--place", choices=(*store.PLACES, "closed"))

    for name, action, text in (
        ("done", "done", "mark a task done"),
        ("drop", "drop", "drop a task"),
        ("today", "today", "pull a task into Today, or keep it fresh"),
        ("maybe", "maybe", "send a task back to Maybe"),
        ("golden", "golden", "toggle a Golden Ticket on a task"),
        ("due", "due", "set a task's deadline (or --maybe)"),
    ):
        sub = task(name, _tasks_act, text, action=action)
        sub.add_argument("id", metavar="ID", help="a task number (e.g. 7) or UUID prefix")
        if name == "due":
            sub.add_argument("--to", type=date.fromisoformat, metavar="YYYY-MM-DD")
            sub.add_argument("--days", type=int, default=1)
            sub.add_argument("--when", metavar="WORDS", help="natural day like fri, +3, maybe")
            sub.add_argument("--maybe", action="store_true")

    step = task("step", _tasks_step, "add a step to a task")
    step.add_argument("id", metavar="ID", help="a task number or UUID prefix")
    step.add_argument("text", nargs="+", metavar="TEXT")

    task("undo", _tasks_undo, "reverse the latest decision not yet undone", verb="undo")
    task(
        "redo", _tasks_undo, "take back the latest undo, if nothing was changed since", verb="redo"
    )
    out = task("export", _tasks_export, "write every task and the change log to a file")
    out.add_argument("--out", type=Path, metavar="FILE", help="default: exports/ in the data home")
    back = task("restore", _tasks_restore, "read a mono export into a new, empty data home")
    back.add_argument("file", type=Path, metavar="FILE")

    return parser


def main(argv: list[str] | None = None) -> int:
    os.umask(0o077)
    parser = _parser()
    if not (sys.argv[1:] if argv is None else argv):
        parser.print_help()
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
