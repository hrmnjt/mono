"""The pages. Every write is a form post that answers with a redirect to a page."""

from datetime import date
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException
from starlette.responses import RedirectResponse, Response

from mono.calendar import events
from mono.core import clock, db
from mono.core.safe import SafeError
from mono.tasks import store
from mono.time import spans

WEB = "user:web"  # how the change log names this entry point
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


def when(row: store.Row) -> str:
    """How long since the task's day, in words."""
    task = row.task
    if task.closed_on:
        return f"{task.status} {task.closed_on}"
    if task.parked:
        return "someday"
    if row.days is None:
        return "no day"
    if row.days == 0:
        return "today"
    return f"{_days(row.days)} ago" if row.days > 0 else f"in {_days(-row.days)}"


def deadline(row: store.Row) -> str:
    left = row.deadline_in
    if left is None:
        return f"deadline {row.task.deadline}"
    if left < 0:
        return f"deadline passed {_days(-left)} ago"
    return "deadline today" if left == 0 else f"deadline in {_days(left)}"


def _day(value) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise SafeError("that is not a day mono can read") from exc


def router(home: Path, templates: Jinja2Templates) -> APIRouter:
    routes = APIRouter()
    templates.env.filters.update(
        when=when, deadline=deadline, repeats=store.repeat_phrase, duration=spans.words,
        hhmm=lambda moment: f"{moment:%H:%M}", weekday=lambda day: f"{day:%A} {day.day} {day:%B}",
    )  # fmt: skip
    flash: list[str] = []  # one message for the next page: one user, one process

    def say(*messages: str) -> None:
        if any(messages):
            flash.append(" ".join(message for message in messages if message))

    def back(form) -> Response:
        page = form.get("next") if form.get("next") in PAGES else "comb"
        return RedirectResponse(f"/{page}", 303)

    def context(conn, page: str) -> dict:
        today, area = clock.today(), store.area_switch(conn)
        found = store.lists(conn, today, area)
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
            "flash": flash.pop() if flash else None,
            "clock": spans.running(conn),
            "timed": spans.totals(conn),
            "weeks": spans.weeks(conn, today, area) if page == "time" else [],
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
        with db.session(home) as conn:
            return templates.TemplateResponse(request, template, context(conn, page))

    @routes.post("/tasks")
    async def add(request: Request) -> Response:
        form = await request.form()
        try:
            with db.session(home) as conn:
                text, area = str(form.get("text", "")), str(form.get("area", ""))
                store.add(conn, text, area, WEB, _day(form.get("on")))
        except SafeError as exc:
            flash.append(exc.safe())
        return RedirectResponse("/today", 303)

    @routes.post("/tasks/{task_id}/act")
    async def act(request: Request, task_id: str) -> Response:
        form = await request.form()
        try:
            with db.session(home) as conn:
                action = str(form.get("action", ""))
                if action == "clock":
                    say(spans.stopped(spans.press(conn, task_id)))
                else:
                    following = store.act(conn, task_id, action, WEB, _day(form.get("on")))
                    repeats = f"It repeats: the next one is for {following}." if following else ""
                    say(repeats, spans.stopped(spans.settle(conn)))
        except SafeError as exc:
            flash.append(exc.safe())
        return back(form)

    @routes.post("/undo")
    async def undo(request: Request) -> Response:
        with db.session(home) as conn:
            undone = store.undo(conn, WEB)
            say(
                f"Undid: {undone[0]}." if undone else "Nothing to undo.",
                spans.stopped(spans.settle(conn)),
            )
        return back(await request.form())

    @routes.post("/time/{span_id}")
    async def span(request: Request, span_id: str) -> Response:
        """Change a span's times of day, or remove it."""
        if not span_id.isdecimal():
            raise HTTPException(status_code=404)
        form = await request.form()
        try:
            with db.session(home) as conn:
                if form.get("remove"):
                    spans.remove(conn, int(span_id))
                else:
                    start, stop = str(form.get("start", "")), str(form.get("stop", ""))
                    spans.change(conn, int(span_id), start, stop)
        except SafeError as exc:
            flash.append(exc.safe())
        return RedirectResponse("/time", 303)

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
