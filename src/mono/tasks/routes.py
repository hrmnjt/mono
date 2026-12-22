"""The pages. Every write is a form post that answers with a redirect to a page."""

from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException
from starlette.responses import RedirectResponse, Response

from mono.calendar import events
from mono.core import clock, db, safe
from mono.core.safe import SafeError
from mono.tasks import store
from mono.time import spans

WEB = "user:web"  # how the change log names this entry point
SAID_WITHIN = timedelta(minutes=1)  # a message waits this long for the page that follows
PAGES = {
    "comb": "Comb",
    "today": "Today",
    "later": "Later",
    "someday": "Someday",
    "closed": "Recently closed",
    "time": "Time",
}


def _days(count: int) -> str:
    return "1 day" if count == 1 else f"{count} days"


def _date(day: date, today: date) -> str:
    """A day as a row shows it: Thu 24 Dec, with the year when it is not this one."""
    return f"{day:%a} {day.day} {day:%b}" + ("" if day.year == today.year else f" {day.year}")


def when(row: store.Row, today: date) -> str:
    """The task's day and how far off it is, in words. A count alone does not say which day."""
    task = row.task
    if task.closed_on:
        return f"{task.status} {task.closed_on}"
    if task.parked:
        return "someday"
    if row.days is None:
        return "no day"
    if row.days == 0:
        return "today"
    away = f"{_days(row.days)} ago" if row.days > 0 else f"in {_days(-row.days)}"
    return f"{_date(task.do_on, today)} · {away}"


def deadline(row: store.Row, today: date) -> str:
    left, day = row.deadline_in, _date(row.task.deadline, today)
    if left is None:
        return f"deadline {day}"
    if left == 0:
        return "deadline today"
    return (
        f"deadline {day}, passed {_days(-left)} ago"
        if left < 0
        else f"deadline {day}, in {_days(left)}"
    )


def weekday(day: date) -> str:
    return f"{day:%A} {day.day} {day:%B}"


def since(moment: datetime, today: date) -> str:
    """When the clock began: the time of day, with the day when that is not today."""
    return f"{moment:%H:%M}" if moment.date() == today else f"{weekday(moment)} {moment:%H:%M}"


def _day(value) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise SafeError("that is not a day mono can read") from exc


def _back(value) -> int:
    """How many steps back the Time page is. Anything that is not a small number is none."""
    text = str(value or "")
    return int(text) if text.isdecimal() and len(text) <= 3 else 0


def router(home: Path, templates: Jinja2Templates) -> APIRouter:
    routes = APIRouter()
    templates.env.filters.update(
        when=when, deadline=deadline, repeats=store.repeat_phrase, duration=spans.words,
        hhmm=lambda moment: f"{moment:%H:%M}", weekday=weekday, since=since,
    )  # fmt: skip
    waiting: list[tuple[datetime, str]] = []  # messages for the next page: one user, one process

    def say(*messages: str) -> None:
        """Keep a message for the page that follows this write."""
        if any(messages):
            waiting.append((clock.now(), " ".join(message for message in messages if message)))

    def said() -> list[str]:
        """Everything waiting, in the order it happened. Nothing is kept for a later page.

        The page that follows a write loads at once. A message still waiting after a
        minute never had its page, and would only confuse the one it turned up on.
        """
        now = clock.now()
        fresh = [message for at, message in waiting if abs(now - at) <= SAID_WITHIN]
        waiting.clear()
        return fresh

    def back(form) -> Response:
        page = form.get("next") if form.get("next") in PAGES else "comb"
        return RedirectResponse(f"/{page}", 303)

    def keep_a_copy(conn) -> None:
        """The daily backup, made as a page is shown. A failure is said and stops nothing."""
        try:
            db.backup_if_due(home, conn)
        except Exception as exc:
            safe.record(home, "backup", exc)
            say("mono could not make its daily backup. Run `mono backup` to see why.")

    def context(conn, page: str, back: int = 0) -> dict:
        keep_a_copy(conn)
        today, area = clock.today(), store.area_switch(conn)
        found = store.lists(conn, today, area)
        timing, glance = page == "time", spans.glance(home, conn)
        if page == "today":  # the deadline strip, then today's tasks by area
            near = [
                t
                for name in store.LISTS
                for t in found[name]
                if store.deadline_in(t, today) is not None
            ]
            near.sort(key=lambda task: task.deadline)
            rest = [task for task in found["today"] if task not in near]
            by_area = [(a.capitalize(), [t for t in rest if t.area == a]) for a in store.AREAS]
            sections = [("Deadlines", near), *by_area]
        elif page == "closed":
            sections = [(PAGES[page], store.closed(conn, today, area))]
        elif page == "time":
            sections = []
        else:
            sections = [(PAGES[page], found[page])]
        return {
            "page": page,
            "pages": PAGES,
            "area": area or "all",
            "today": today,
            "counts": {name: len(found[name]) for name in store.LISTS},
            "sections": [
                (title, store.rows(conn, tasks, today)) for title, tasks in sections if tasks
            ],
            "flash": said(),
            "redo": store.redoable(conn) is not None,
            "clock": glance.clock,
            "timed": glance.timed,
            "time_failed": glance.failed,
            "weeks": spans.weeks(conn, today, area, back) if timing else [],
            "back": back,
            "earlier": timing and spans.earlier(conn, today, area, back),
            # What time can be added to: every open task, and the ones closed lately.
            "timeable": [
                ("Today", found["today"]),
                ("Comb", found["comb"]),
                ("Later", found["later"]),
                ("Someday", found["someday"]),
                ("Recently closed", store.closed(conn, today, area)),
            ]
            if timing
            else [],
            "calendar": events.strip(home, today) if page == "today" else None,
        }

    @routes.get("/")
    async def start() -> Response:
        """The comb whenever anything needs a decision; otherwise today."""
        with db.session(home) as conn:
            waiting = store.lists(conn, clock.today(), store.area_switch(conn))["comb"]
        return RedirectResponse("/comb" if waiting else "/today", 303)

    @routes.get("/{page}")
    async def show(request: Request, page: str) -> Response:
        if page not in PAGES:
            raise HTTPException(status_code=404)
        template = "time.html" if page == "time" else "tasks.html"
        back = _back(request.query_params.get("back")) if page == "time" else 0
        with db.session(home) as conn:
            return templates.TemplateResponse(request, template, context(conn, page, back))

    @routes.post("/tasks")
    async def add(request: Request) -> Response:
        form = await request.form()
        try:
            with db.session(home) as conn:
                text, area = str(form.get("text", "")), str(form.get("area", ""))
                today, switch = clock.today(), store.area_switch(conn)
                day = _day(form.get("on")) or today
                store.add(conn, text, area, WEB, day)
                # This answers with the Today page. Say so when the task will not be on it.
                if day > today:
                    say(f"Added for {weekday(day)}. It is in Later.")
                elif day < today:
                    say(f"Added for {weekday(day)}, which has passed. It is in the comb.")
                if switch not in (None, area):
                    say(f"It is a {area} task, and the area switch is hiding those.")
        except SafeError as exc:
            say(exc.safe())
        return RedirectResponse("/today", 303)

    @routes.post("/tasks/{task_id}/act")
    async def act(request: Request, task_id: str) -> Response:
        form = await request.form()
        try:
            with db.session(home) as conn:
                action = str(form.get("action", ""))
                if action == "start":
                    say(spans.stopped(spans.start(conn, task_id)))
                elif action == "stop":
                    # The button says what it will do. If the clock has moved on since
                    # the page was drawn, do nothing rather than the opposite.
                    kept = spans.stop(conn, task_id)
                    late = "The clock was no longer on that task, so nothing was stopped."
                    say(late if kept is None else spans.stopped(kept))
                else:
                    was = store.get(conn, task_id)
                    following = store.act(conn, task_id, action, WEB, _day(form.get("on")))
                    repeats = f"It repeats: the next one is for {following}." if following else ""
                    alone = ""
                    if action == "reopen" and was.repeat and not store.get(conn, task_id).repeat:
                        alone = (
                            "Reopened without its repeat, because the next one in the series "
                            "is already open. To put it back as it was, undo this now."
                        )
                    say(repeats, alone, spans.after(home, conn))
        except SafeError as exc:
            say(exc.safe())
        return back(form)

    @routes.post("/undo")
    async def undo(request: Request) -> Response:
        with db.session(home) as conn:
            undone = store.told(conn, "undo", store.undo(conn, WEB), by_text=True)
            say(undone, spans.after(home, conn))
        return back(await request.form())

    @routes.post("/redo")
    async def redo(request: Request) -> Response:
        """Take back the latest undo."""
        with db.session(home) as conn:
            redone = store.told(conn, "redo", store.redo(conn, WEB), by_text=True)
            say(redone, spans.after(home, conn))
        return back(await request.form())

    @routes.post("/time")
    async def add_time(request: Request) -> Response:
        """Time worked without the clock."""
        form = await request.form()
        try:
            with db.session(home) as conn:
                day = _day(form.get("day")) or clock.today()
                start, stop = str(form.get("start", "")), str(form.get("stop", ""))
                minutes = spans.add(conn, str(form.get("task", "")), day, start, stop)
                say(f"Added {spans.words(minutes)} on {weekday(day)}.")
        except SafeError as exc:
            say(exc.safe())
        return RedirectResponse("/time", 303)

    @routes.post("/time/{span_id}")
    async def span(request: Request, span_id: str) -> Response:
        """Change a span's day and times of day, or remove it."""
        if not span_id.isdecimal():
            raise HTTPException(status_code=404)
        form = await request.form()
        try:
            with db.session(home) as conn:
                if form.get("remove"):
                    spans.remove(conn, int(span_id))
                else:
                    start, stop = str(form.get("start", "")), str(form.get("stop", ""))
                    spans.change(conn, int(span_id), start, stop, _day(form.get("day")))
        except SafeError as exc:
            say(exc.safe())
        back = _back(form.get("back"))
        return RedirectResponse(f"/time?back={back}" if back else "/time", 303)

    @routes.post("/area")
    async def switch(request: Request) -> Response:
        form = await request.form()
        with db.session(home) as conn:
            store.set_area_switch(conn, str(form.get("area", "")))
        return back(form)

    def edit_page(request, conn, task_id: str, form, error: str | None = None) -> Response:
        task = store.get(conn, task_id)
        if task.status == "void":
            raise store.NoSuchTask("there is no such task")
        form = form or {
            "text": task.text, "area": task.area, "deadline": task.deadline or "",
            "repeat": store.repeat_phrase(task), "next": request.query_params.get("next"),
        }  # fmt: skip
        page = form.get("next") if form.get("next") in PAGES else "comb"
        shown = context(conn, page) | {"task": task, "form": form, "error": error}
        status = 400 if error else 200
        return templates.TemplateResponse(request, "edit.html", shown, status_code=status)

    @routes.get("/tasks/{task_id}/edit")
    async def edit_form(request: Request, task_id: str) -> Response:
        with db.session(home) as conn:
            return edit_page(request, conn, task_id, None)

    @routes.post("/tasks/{task_id}/edit")
    async def edit(request: Request, task_id: str) -> Response:
        form = await request.form()
        repeat = form.get("repeat")  # absent leaves the rule alone; empty removes it
        with db.session(home) as conn:
            try:
                store.edit(
                    conn, task_id, WEB, text=str(form.get("text", "")),
                    area=str(form.get("area", "")), deadline=_day(form.get("deadline")),
                    repeat=None if repeat is None else str(repeat),
                )  # fmt: skip
            except store.NoSuchTask:
                raise
            except SafeError as exc:  # show the form again, with what was typed
                return edit_page(request, conn, task_id, form, exc.safe())
        return back(form)

    return routes
