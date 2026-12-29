"""The web routes for mono: one page with three places, plus Recently closed and Audit log.

Every write is a form POST. Plain HTML forms get a 303 redirect; the page script
asks for `Prefer: return=minimal` (204) while more writes are queued, or
`Prefer: return=representation` (200 with the updated desk fragment + toast header)
for the last write in the queue. Search uses POST /find so search words never appear
in a URL.
"""

from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.templating import Jinja2Templates
from starlette.responses import RedirectResponse, Response

from mono.core import clock, db, safe
from mono.core.safe import SafeError
from mono.tasks import line as lines
from mono.tasks import log, store, view
from mono.tasks import settings as cfg

WEB = "user:web"
SAID_WITHIN = timedelta(minutes=1)
SUBPAGES = {"closed", "log"}


def _day(value) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise SafeError("that is not a day mono can read") from exc


def _int(value, default: int = 0) -> int:
    try:
        return int(str(value))
    except (ValueError, TypeError):
        return default


def _before(value) -> int | None:
    text = str(value or "")
    return int(text) if text.isascii() and text.isdecimal() and len(text) <= 18 else None


def _safe_next(value: object) -> str:
    s = str(value or "").strip()
    if s in ("closed", "log"):
        return f"/{s}"
    return "/"


def router(home: Path, templates: Jinja2Templates) -> APIRouter:
    routes = APIRouter()
    templates.env.filters.update(
        say_long=lines.say_long,
        say_day=lines.say_day,
        say_in=lines.say_in,
        hhmm=lambda moment: f"{moment:%H:%M}",
        plural=view.plural,
        remarks=view.remarks_for,
    )
    waiting: list[tuple[datetime, str, bool]] = []  # (at, text, can_undo)

    def say(message: str, can_undo: bool = False) -> None:
        if message:
            waiting.append((clock.now(), message, can_undo))

    def said() -> list[tuple[str, bool]]:
        now = clock.now()
        fresh = [(msg, undo) for at, msg, undo in waiting if abs(now - at) <= SAID_WITHIN]
        waiting.clear()
        return fresh

    def keep_a_copy(conn) -> None:
        try:
            db.backup_if_due(home, conn)
        except Exception as exc:
            safe.record(home, "backup", exc)
            say("mono could not make its daily backup. Run `mono backup` to see why.")

    def main_context(
        conn,
        *,
        pick: date | None = None,
        span: int = 0,
        query: str = "",
        touch_day: bool = True,
    ) -> dict:
        keep_a_copy(conn)
        today = clock.today()
        if touch_day:
            store.open_day(conn, today)
        s = cfg.values(conn)
        fl = cfg.flags(conn)
        if pick == today:
            pick = None
        if pick is not None:
            raw_day = store.day_view(conn, pick, today, query)
            day_rows = {
                "open": store.rows_for(conn, raw_day["open"], today),
                "hard": store.rows_for(conn, raw_day["hard"], today),
                "done": store.rows_for(conn, raw_day["done"], today),
            }
            sections = None
            total_shown = len(day_rows["open"]) + len(day_rows["hard"]) + len(day_rows["done"])
        else:
            raw = store.places(conn, today, query)
            sections = {
                "today": store.rows_for(conn, raw["today"], today),
                "done_today": store.rows_for(conn, raw["done_today"], today),
                "week": store.rows_for(conn, raw["week"], today),
                "maybe": store.rows_for(conn, raw["maybe"], today),
                "past": store.rows_for(conn, raw["past"], today),
            }
            day_rows = None
            total_shown = sum(len(v) for v in sections.values())

        until = store.week_end(today, s["week_starts"])
        bubbles = view.bubbled_up(conn, today, query)
        cal = view.calendar_data(conn, today, span=span, pick=pick, query=query)
        messages = said()
        return {
            "today": today,
            "today_iso": today.isoformat(),
            "until": until,
            "pick": pick,
            "pick_iso": pick.isoformat() if pick else "",
            "span": span,
            "query": query,
            "sections": sections,
            "day_rows": day_rows,
            "total_shown": total_shown,
            "bubbles": bubbles,
            "cal": cal,
            "settings": s,
            "settings_spec": cfg.SETTINGS,
            "flags": fl,
            "flags_spec": cfg.FLAGS,
            "all_tags": store.all_tags(conn),
            "flash": messages,
            "redo": store.redoable(conn) is not None,
        }

    def render_main(
        request: Request,
        *,
        pick: date | None = None,
        span: int = 0,
        query: str = "",
        fragment: bool = False,
        touch_day: bool = True,
    ) -> Response:
        with db.session(home) as conn:
            ctx = main_context(conn, pick=pick, span=span, query=query, touch_day=touch_day)
            template = "_desk.html" if fragment else "page.html"
            return templates.TemplateResponse(request, template, ctx)

    def reply(request: Request, form) -> Response:
        prefer = request.headers.get("prefer", "")
        dest = _safe_next(form.get("next"))
        if "return=minimal" in prefer:
            return Response(status_code=204)
        pick_raw = form.get("pick")
        pick = None
        if pick_raw:
            try:
                pick = _day(pick_raw)
            except SafeError:
                pick = None
        span = max(-52, min(52, _int(form.get("span"), 0)))
        query = str(form.get("q", "")).strip()
        if "return=representation" in prefer:
            if dest == "/":
                resp = render_main(
                    request, pick=pick, span=span, query=query, fragment=True, touch_day=False
                )
                resp.headers["content-location"] = "/"
                return resp
            if dest == "/closed":
                resp = render_closed(request)
                resp.headers["content-location"] = "/closed"
                return resp
            resp = render_log(request, None)
            resp.headers["content-location"] = "/log"
            return resp
        if "hx-request" in request.headers:
            if dest == "/":
                resp = render_main(request, pick=pick, span=span, query=query, touch_day=False)
                resp.headers["hx-push-url"] = "/"
                return resp
            if dest == "/closed":
                resp = render_closed(request)
                resp.headers["hx-push-url"] = "/closed"
                return resp
            resp = render_log(request, None)
            resp.headers["hx-push-url"] = "/log"
            return resp
        url = dest
        if dest == "/" and (pick or span):
            params = []
            if pick:
                params.append(f"day={pick.isoformat()}")
            if span:
                params.append(f"span={span}")
            url = f"/?{'&'.join(params)}"
        return RedirectResponse(url, 303)

    def render_closed(request: Request) -> Response:
        with db.session(home) as conn:
            keep_a_copy(conn)
            today = clock.today()
            ctx = {
                "today": today,
                "rows": store.rows_for(conn, store.closed(conn, today), today),
                "flags": cfg.flags(conn),
                "flash": said(),
                "redo": store.redoable(conn) is not None,
            }
            return templates.TemplateResponse(request, "closed.html", ctx)

    def render_log(request: Request, before: int | None) -> Response:
        with db.session(home) as conn:
            keep_a_copy(conn)
            today = clock.today()
            ctx = {
                "today": today,
                "log": log.page(conn, before),
                "fold": log.FOLD,
                "flags": cfg.flags(conn),
                "flash": said(),
                "redo": store.redoable(conn) is not None,
            }
            return templates.TemplateResponse(request, "log.html", ctx)

    @routes.get("/")
    async def index(request: Request) -> Response:
        pick_raw = request.query_params.get("day")
        pick = None
        if pick_raw:
            try:
                pick = _day(pick_raw)
            except SafeError:
                pick = None
        span = max(-52, min(52, _int(request.query_params.get("span"), 0)))
        return render_main(request, pick=pick, span=span)

    @routes.post("/find")
    async def find_tasks(request: Request) -> Response:
        """Search without putting query words in a URL."""
        form = await request.form()
        query = str(form.get("q", "")).strip()
        pick_raw = form.get("pick")
        pick = None
        if pick_raw:
            try:
                pick = _day(pick_raw)
            except SafeError:
                pick = None
        span = max(-52, min(52, _int(form.get("span"), 0)))
        fragment = "return=representation" in request.headers.get("prefer", "")
        return render_main(
            request, pick=pick, span=span, query=query, fragment=fragment, touch_day=False
        )

    @routes.get("/closed")
    async def show_closed(request: Request) -> Response:
        return render_closed(request)

    @routes.get("/log")
    async def show_log(request: Request) -> Response:
        return render_log(request, _before(request.query_params.get("before")))

    @routes.post("/tasks")
    async def add(request: Request) -> Response:
        form = await request.form()
        raw = str(form.get("line", "") or form.get("text", ""))
        default_tags = tuple(t for t in str(form.get("default_tags", "")).split() if t)
        ctx_id = str(form.get("context_task_id", "")).strip() or None
        try:
            with db.session(home) as conn:
                kind, task_id, text = store.add_line(
                    conn, raw, WEB, default_tags=default_tags, context_task_id=ctx_id
                )
                task = store.get(conn, task_id)
                today = clock.today()
                until = store.week_end(today, cfg.values(conn)["week_starts"])
                if kind == "step":
                    say(f"Step added to {task.num} · {text}", can_undo=True)
                elif kind == "done":
                    say(f"Logged as done · {task.num} {text}", can_undo=True)
                elif task.parked or task.do_on is None:
                    say(f"Added to maybe · {task.num} {text}", can_undo=True)
                elif task.do_on == today:
                    say(f"Added to today · {task.num} {text}", can_undo=True)
                else:
                    extra = ", in maybe until its week comes" if task.do_on > until else ""
                    say(
                        f"Added for {lines.say_day(task.do_on, today)}{extra} · {task.num} {text}",
                        can_undo=True,
                    )
        except SafeError as exc:
            say(exc.safe())
        return reply(request, form)

    @routes.post("/tasks/{task_id}/act")
    async def act(request: Request, task_id: str) -> Response:
        form = await request.form()
        action = str(form.get("action", ""))
        try:
            with db.session(home) as conn:
                was = store.get(conn, task_id)
                today = clock.today()
                if action == "due" and form.get("when"):
                    result = store.due_text(conn, task_id, str(form.get("when", "")), WEB)
                    if result == "maybe":
                        say(f"Maybe · {was.text}", can_undo=True)
                    else:
                        d = date.fromisoformat(result)
                        until = store.week_end(today, cfg.values(conn)["week_starts"])
                        if d == today:
                            say(f"Today · {was.text}", can_undo=True)
                        else:
                            extra = ", in maybe until its week comes" if d > until else ""
                            say(
                                f"Due {lines.say_day(d, today)}{extra} · {was.text}",
                                can_undo=True,
                            )
                elif action == "done" and was.status in ("done", "dropped"):
                    store.act(conn, task_id, "reopen", WEB)
                    say(f"Reopened · {was.text}", can_undo=True)
                else:
                    following = store.act(conn, task_id, action, WEB, _day(form.get("on")))
                    if action == "done":
                        if following:
                            back_on = lines.on_day(following, today)
                            say(f"Done · {was.text}. It comes back {back_on}.", can_undo=True)
                        else:
                            say(f"Done · {was.text}", can_undo=True)
                    elif action == "drop":
                        say(f"Removed · {was.text}", can_undo=True)
                    elif action == "today":
                        label = "Still today" if store.is_up(was, today) else "Today"
                        say(f"{label} · {was.text}", can_undo=True)
                    elif action == "now":
                        say(f"Now · {was.text}", can_undo=True)
                    elif action == "park":
                        say(f"Maybe · {was.text}", can_undo=True)
                    elif action == "reopen":
                        alone = ""
                        if was.repeat and not store.get(conn, task_id).repeat:
                            alone = (
                                " Reopened without its repeat, because the next one in the "
                                "series is already open."
                            )
                        say(f"Reopened · {was.text}.{alone}", can_undo=True)
                    elif action in ("due", "pick"):
                        d = _day(form.get("on"))
                        say(
                            f"Due {lines.say_day(d, today)} · {was.text}"
                            if d
                            else f"Moved · {was.text}",
                            can_undo=True,
                        )
        except SafeError as exc:
            say(exc.safe())
        return reply(request, form)

    @routes.post("/tasks/{task_id}/edit")
    async def edit_post(request: Request, task_id: str) -> Response:
        form = await request.form()
        raw = str(form.get("line", ""))
        try:
            with db.session(home) as conn:
                was = store.get(conn, task_id)
                outcome = store.edit_line(conn, task_id, raw, WEB)
                if outcome == "dropped":
                    say(f"Removed · {was.text}", can_undo=True)
                else:
                    now_task = store.get(conn, task_id)
                    say(f"Saved · {now_task.text}", can_undo=True)
        except SafeError as exc:
            say(exc.safe())
        return reply(request, form)

    @routes.get("/tasks/{task_id}/edit")
    async def edit_form(request: Request, task_id: str) -> Response:
        with db.session(home) as conn:
            task = store.get(conn, task_id)
            if task.status == "void":
                raise store.NoSuchTask("there is no such task")
            today = clock.today()
            [row] = store.rows_for(conn, [task], today)
            back = _safe_next(request.query_params.get("next"))
            ctx = {
                "today": today,
                "task": task,
                "row": row,
                "next": request.query_params.get("next") or "",
                "back_url": back,
                "flags": cfg.flags(conn),
                "flash": said(),
            }
            return templates.TemplateResponse(request, "edit.html", ctx)

    @routes.post("/tasks/{task_id}/steps")
    async def add_step(request: Request, task_id: str) -> Response:
        form = await request.form()
        text = str(form.get("text", ""))
        try:
            with db.session(home) as conn:
                store.add_step(conn, task_id, text, WEB)
                say(f"Step added · {' '.join(text.split())}", can_undo=True)
        except SafeError as exc:
            say(exc.safe())
        return reply(request, form)

    @routes.post("/tasks/{task_id}/steps/{step_id}/toggle")
    async def toggle_step(request: Request, task_id: str, step_id: str) -> Response:
        form = await request.form()
        try:
            with db.session(home) as conn:
                was = store.get(conn, task_id)
                step = next((s for s in was.steps if s.id == step_id), None)
                done = store.toggle_step(conn, task_id, step_id, WEB)
                label = "Ticked" if done else "Unticked"
                say(f"{label} · {step.text if step else 'step'}", can_undo=True)
        except SafeError as exc:
            say(exc.safe())
        return reply(request, form)

    @routes.post("/tasks/{task_id}/steps/{step_id}/edit")
    async def edit_step(request: Request, task_id: str, step_id: str) -> Response:
        form = await request.form()
        text = str(form.get("text", ""))
        try:
            with db.session(home) as conn:
                was = store.get(conn, task_id)
                step = next((s for s in was.steps if s.id == step_id), None)
                outcome = store.edit_step(conn, task_id, step_id, text, WEB)
                if outcome == "removed":
                    say(f"Removed · {step.text if step else 'step'}", can_undo=True)
                else:
                    say(f"Saved · {' '.join(text.split())}", can_undo=True)
        except SafeError as exc:
            say(exc.safe())
        return reply(request, form)

    @routes.post("/undo")
    async def undo(request: Request) -> Response:
        form = await request.form()
        with db.session(home) as conn:
            say(store.told(conn, "undo", store.undo(conn, WEB), by_text=True))
        return reply(request, form)

    @routes.post("/redo")
    async def redo(request: Request) -> Response:
        form = await request.form()
        with db.session(home) as conn:
            say(store.told(conn, "redo", store.redo(conn, WEB), by_text=True))
        return reply(request, form)

    @routes.post("/settings")
    async def update_settings(request: Request) -> Response:
        form = await request.form()
        with db.session(home) as conn:
            if form.get("reset") == "1":
                cfg.reset_defaults(conn)
                store.drift(conn, clock.today())
                say("Settings put back to what they start with.")
            elif form.get("flag"):
                flag_key = str(form.get("flag"))
                on = str(form.get("on", "")) in ("1", "true", "on", "yes")
                updated = cfg.set_flag(conn, flag_key, on)
                if updated:
                    say(f"{updated.name}: {'on' if on else 'off'}")
            elif form.get("key"):
                key = str(form.get("key"))
                raw = _int(form.get("value"), -1)
                res = cfg.set_value(conn, key, raw)
                if res:
                    setting, clamped = res
                    store.drift(conn, clock.today())
                    if setting.choices:
                        say(f"{setting.name} {setting.choices[clamped]}.")
                    else:
                        say(f"{setting.name} {clamped} {setting.unit}.")
        return reply(request, form)

    return routes
