"""Importing tasks from the notes: read-only, a dry run first, never the same line twice.

The notes folder is outside mono's boundary. This module opens files there for
reading and does nothing else to them. `docs/tasks-design.md` records how a
line is recognised again and what happens when it changes after import.
"""

import hashlib
import json
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from mono.core.home import in_git_work_tree, read_config
from mono.core.safe import SafeError, mask
from mono.tasks import repeat, store

SETTINGS = """
[notes]
# The folder your notes are in. mono reads it and never writes to it.
folder = {folder}
# Daily notes named YYYYMMDD.md are read from this folder inside it.
daily = "daily"
# Other files to read, by their path inside the notes folder.
extra = {extra}

[import]
# Which tags mean which area.
work = ["work"]
personal = ["personal"]
# The tag on repeating tasks, which carry no area tag, and the area they get.
repeating = "recurring"
repeating_area = "personal"
"""

DAILY = re.compile(r"\d{8}\.md")
CHECKBOX = re.compile(r"^[\s>]*(?:[-*+]|\d+[.)])\s+\[(.)\]\s+(.*)$")
FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
TAG = re.compile(r"(?<!\S)#((?=[\w/-]*[^\W\d])[\w/-]+)")
CLOSED_ON = re.compile(r"\s*[✅❌]\ufe0f?\s*\d{4}-\d{2}-\d{2}")
LINK = re.compile(r"\[\[|\]\(|\w://")
WORD = re.compile(r"\w+")
LEFT_OVER = re.compile(r"[📅📆🗓⏳⌛🛫➕✅❌🔁]")
DATES = {"📅": "day", "📆": "day", "🗓": "day", "⏳": "scheduled", "⌛": "scheduled",
         "🛫": "start", "➕": "created", "✅": "done date", "❌": "cancelled date"}  # fmt: skip
# Obsidian Tasks reads a line backwards from its end, and so does this: fields,
# tags and block links are peeled off until something else is reached.
TAIL = (
    ("date", re.compile(r"\s*([📅📆🗓⏳⌛🛫➕✅❌])\ufe0f?\s*(\d{4}-\d{2}-\d{2})$")),
    ("repeat", re.compile(r"\s*🔁\ufe0f?\s*([A-Za-z0-9, !]+)$")),
    ("priority", re.compile(r"\s*[🔺⏫🔼🔽⏬]\ufe0f?$")),
    ("id or dependency", re.compile(r"\s*[🆔⛔🏁]\ufe0f?\s*[\w-]+(?:\s*,\s*[\w-]+)*$")),
    ("block link", re.compile(r"\s\^[A-Za-z0-9-]+$")),
    ("tag", re.compile(r"(?:^|\s)#(?=[\w/-]*[^\W\d])[\w/-]+$")),
)
REASONS = {
    "mark": "the checkbox mark is neither [ ] nor [x]",
    "date": "the date after 📅 does not exist",
    "field": "an emoji field is not at the end of the line, or mono cannot read its value",
    "areas": "the line has tags for more than one area",
    "empty": "no text is left once tags and fields are removed",
    "ticked": "ticked in the notes after import; still open here",
    "changed": "edited in the notes after import; not imported again",
    "gone": "no longer in the notes (rewritten, moved or deleted); still open here",
    "occurrence": "a newer occurrence of a repeating task mono already has; not imported",
    "phrase": "a repeat phrase mono does not know; the phrase is kept beside the task",
    "noday": "it repeats, but neither the phrase nor a 📅 gives the day; the phrase is kept",
}
UNREAD = ("mark", "date", "field", "areas", "empty")
NO_RULE = ("phrase", "noday")  # imported, but without a repeat rule


@dataclass(frozen=True)
class Settings:
    folder: Path
    daily: str
    extra: tuple[str, ...]
    areas: dict[str, str]  # tag, lower case -> area
    repeating: str
    repeating_area: str


@dataclass
class Line:
    """A tagged checkbox line. `raw` is shown to nobody; the report masks it."""

    file: str  # its path inside the notes folder
    number: int
    raw: str = ""
    mark: str = " "
    key: str = ""  # what recognises this line again
    text: str = ""
    area: str = ""
    tags: tuple[str, ...] = ()
    day: date | None = None
    phrase: str | None = None
    rule: dict | None = None  # the repeat rule, when the phrase is one mono knows
    problem: str | None = None  # a key of REASONS when the line cannot be read


@dataclass
class Plan:
    """What an import would do. The dry run prints it and --apply carries it out."""

    create: list[Line] = field(default_factory=list)
    notes: list[tuple[Line, str, str | None]] = field(default_factory=list)  # line, reason, task
    files: dict[str, Counter] = field(default_factory=dict)
    finished: dict[str, list[int]] = field(default_factory=dict)
    unreadable: list[str] = field(default_factory=list)
    shapes: Counter = field(default_factory=Counter)  # counts only, for the report
    daily: int = 0  # how many daily notes were found
    other: int = 0  # how many other files were named


def settings(home: Path) -> Settings:
    """The import settings from config.toml. Errors name the setting, never its value."""
    config = read_config(home)
    notes, rules = config.get("notes", {}), config.get("import", {})
    if not isinstance(notes, dict) or not isinstance(rules, dict):
        raise SafeError("config.toml: [notes] and [import] must be tables")
    folder, daily, extra = notes.get("folder"), notes.get("daily", "daily"), notes.get("extra", [])
    work, personal = rules.get("work", ["work"]), rules.get("personal", ["personal"])
    repeating, area = rules.get("repeating", "recurring"), rules.get("repeating_area", "personal")
    if not isinstance(folder, str) or not folder:
        raise SafeError("config.toml: set notes.folder to the folder your notes are in")
    if not isinstance(daily, str) or not _inside(daily):
        raise SafeError("config.toml: notes.daily must be a folder inside the notes folder")
    if not _strings(extra) or not all(_inside(name) for name in extra):
        raise SafeError("config.toml: notes.extra must list files inside the notes folder")
    if not _strings(work) or not _strings(personal) or not isinstance(repeating, str):
        raise SafeError("config.toml: import.work, import.personal and import.repeating are tags")
    if area not in store.AREAS:
        raise SafeError("config.toml: import.repeating_area must be work or personal")
    path = Path(folder).expanduser()
    if not path.is_absolute() or not path.is_dir():
        raise SafeError("config.toml: notes.folder is not a folder that exists")
    if not (path / daily).is_dir():
        # Reading nothing from a folder that is not there would look like every
        # imported line had been deleted.
        raise SafeError("config.toml: notes.daily is not a folder in the notes folder")
    tags = {_tag(tag): "work" for tag in work} | {_tag(tag): "personal" for tag in personal}
    return Settings(path.resolve(), daily, tuple(extra), tags, _tag(repeating), area)


def _strings(value) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _inside(name: str) -> bool:
    return not Path(name).is_absolute() and ".." not in Path(name).parts


def _tag(name: str) -> str:
    return name.lstrip("#").lower()


# --- reading the notes ------------------------------------------------------------


def _daily(config: Settings) -> list[Path]:
    """The daily notes: every file named like 20261221.md under the daily folder."""
    daily = config.folder / config.daily
    return sorted(path for path in daily.rglob("*.md") if DAILY.fullmatch(path.name))


def _files(config: Settings) -> dict[str, Path]:
    """The files to read, by their name inside the notes folder: daily notes, then the extras."""
    files = {path.relative_to(config.folder).as_posix(): path for path in _daily(config)}
    for name in config.extra:
        if (config.folder / name).resolve() not in files.values():
            files[name] = config.folder / name
    return files


def _alike(old: str, new: str) -> bool:
    """Whether one text is the other edited, and not another task written in its place.

    More than half the words of the shorter one are in the longer one.
    """
    a, b = set(WORD.findall(old.lower())), set(WORD.findall(new.lower()))
    return len(a & b) * 2 > min(len(a), len(b))


def _peel(rest: str):
    """The last field, tag or block link on a line, if it ends in one."""
    for kind, pattern in TAIL:
        if hit := pattern.search(rest):
            return kind, hit
    return None


def _scan(name: str, text: str, config: Settings, shapes: Counter) -> list[Line]:
    """Every tagged checkbox line in one file, outside code fences."""
    lines, fence, seen = [], "", Counter()
    for number, raw in enumerate(text.split("\n"), start=1):
        raw = raw.rstrip("\r")
        edge, box = FENCE.match(raw), CHECKBOX.match(raw)
        if fence:
            closes = edge and edge[1].startswith(fence) and not raw.strip().strip(fence[0])
            fence = "" if closes else fence
            shapes["checkboxes inside code fences"] += bool(box)
            continue
        if edge:
            fence = edge[1]
            continue
        if not box:
            continue
        mark, body = box[1], box[2]
        names = [found[1] for found in TAG.finditer(body)]
        areas = {config.areas[n.lower()] for n in names if n.lower() in config.areas}
        if not areas and config.repeating not in [n.lower() for n in names]:
            shapes["untagged checkboxes"] += 1
            continue
        content = " ".join(CLOSED_ON.sub("", body).split())
        seen[content] += 1
        digest = hashlib.sha256(json.dumps([name, content, seen[content]]).encode()).hexdigest()
        line = Line(name, number, raw, mark, key=digest[:32])
        if mark == " ":
            _read(line, body, names, areas, config, shapes)
            shapes["same content twice in one file"] += seen[content] == 2
        elif mark != "x":
            line.problem = "mark"
        lines.append(line)
    return lines


def _read(line: Line, body: str, names: list[str], areas: set, config: Settings, shapes) -> None:
    """Fill in an open line: its text, area, tags, day and repeat phrase."""
    rest, due = body.rstrip(), None
    while found := _peel(rest):
        kind, hit = found
        rest = rest[: hit.start()].rstrip()
        if kind == "date" and DATES[hit[1]] == "day":
            due = hit[2]
        elif kind == "repeat":
            line.phrase = " ".join(hit[1].split())
        elif kind != "tag":
            shapes[f"dropped {DATES[hit[1]] if kind == 'date' else kind}"] += 1
    ours = {*config.areas, config.repeating}
    other: dict[str, str] = {}
    for name in names:  # tags do not differ by case; keep the first spelling
        if name.lower() not in ours:
            other.setdefault(name.lower(), name)
    line.tags = tuple(other.values())
    line.area = next(iter(areas)) if areas else config.repeating_area
    # Area and repeating tags leave the text wherever they are. Other tags in
    # the middle of a sentence stay as written.
    line.text = " ".join(TAG.sub(lambda m: "" if m[1].lower() in ours else m[0], rest).split())
    shapes["indented with a tab"] += "\t" in line.raw[: len(line.raw) - len(line.raw.lstrip())]
    shapes["with a link"] += bool(LINK.search(line.text))
    shapes["ending in a space"] += line.raw != line.raw.rstrip()
    shapes["with a day" if due else "without a day"] += 1
    if len(areas) > 1:
        line.problem = "areas"
    elif LEFT_OVER.search(rest):
        line.problem = "field"
    elif not line.text:
        line.problem = "empty"
    elif due:
        try:
            line.day = date.fromisoformat(due)
        except ValueError:
            line.problem = "date"


# --- the plan ---------------------------------------------------------------------


def plan(conn, config: Settings) -> Plan:
    """Read the notes and decide, without writing anything."""
    files, daily = _files(config), len(_daily(config))
    out, lines = Plan(daily=daily, other=len(files) - daily), []
    for name, path in files.items():
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            out.unreadable.append(name)
            continue
        found = _scan(name, text, config, out.shapes)
        out.files[name] = Counter()
        lines += found
    imported = [
        store.Task.from_row(row)
        for row in conn.execute(
            "SELECT * FROM tasks WHERE source_key IS NOT NULL AND status != 'void'"
        )
    ]
    known = {task.source_key: task for task in imported}
    present, fresh = {line.key for line in lines}, []
    for line in lines:
        task = known.get(line.key)
        if task:
            out.files[line.file]["already imported"] += 1
            if line.mark != " " and task.status == "open":
                out.notes.append((line, "ticked", task.id))
        elif line.problem:
            out.files[line.file]["unread"] += 1
            out.notes.append((line, line.problem, None))
        elif line.mark == "x":
            out.files[line.file]["finished"] += 1
            out.finished.setdefault(line.file, []).append(line.number)
        else:
            fresh.append(line)
    # A task whose line has gone: an edited version of it may still be there, and
    # that is not a new task. The same text is the same line, wherever it went. So is
    # a line at the same place whose text is mostly the same. Any other line at that
    # place is another task, written where the old one was.
    # Open tasks choose first, and are listed. For a task that is closed here there
    # is nothing to say, and it is looked for in its own file only.
    for task in sorted(imported, key=lambda task: task.status != "open"):
        if task.source_key in present:
            continue
        is_open, origin = task.status == "open", json.loads(task.source)
        same_text = [line for line in fresh if line.text == origin["text"]]
        same_text.sort(key=lambda line: line.file != origin["file"])
        if not is_open:
            same_text = [line for line in same_text if line.file == origin["file"]]
        same_place = [
            line
            for line in fresh
            if (line.file, line.number) == (origin["file"], origin["line"])
            and _alike(origin["text"], line.text)
        ]
        twin = next(iter(same_text + same_place), None)
        if twin:
            fresh.remove(twin)
        if twin and is_open:
            out.notes.append((twin, "changed", task.id))
        elif twin:
            out.files[twin.file]["already imported"] += 1
        elif is_open:
            out.notes.append((Line(origin["file"], origin["line"]), "gone", task.id))
    # The notes app writes the next occurrence of a repeating line when it is
    # ticked there. mono already has that series.
    repeating = set()
    for task in imported:
        if task.repeat or task.repeat_phrase:
            origin = json.loads(task.source)
            repeating.add((origin["file"], origin["text"]))
    for line in fresh:
        if line.phrase and (line.file, line.text) in repeating:
            out.notes.append((line, "occurrence", None))
            continue
        out.files[line.file]["new"] += 1
        out.create.append(line)
        if line.phrase:  # an unknown phrase does not block the import
            try:
                line.rule = repeat.parse(line.phrase, line.day)
            except repeat.NeedsDay:
                out.notes.append((line, "noday", None))
            except repeat.Unknown:
                out.notes.append((line, "phrase", None))
    return out


def apply(conn, planned: Plan) -> int:
    """Create exactly what the plan lists, as one group, so one undo takes it all back."""
    changes = []
    for line in planned.create:
        origin = json.dumps({"file": line.file, "line": line.number, "text": line.text})
        new = store.fields(
            line.text, line.area, do_on=line.day, tags=list(line.tags), repeat=line.rule,
            repeat_phrase=None if line.rule else line.phrase,
            series=store.new_id() if line.rule else None, source=origin, source_key=line.key,
        )  # fmt: skip
        changes.append((store.new_id(), "create", new))
    if changes:
        store.write(conn, changes, "import")
    return len(changes)


# --- what the owner sees, and what is safe to paste ---------------------------------


def render(planned: Plan, applied: bool) -> list[str]:
    """The import report for the terminal. It shows task text: it is for the owner."""
    unread = [note for note in planned.notes if note[1] in UNREAD]
    no_rule = [note for note in planned.notes if note[1] in NO_RULE]
    changed = [note for note in planned.notes if note[1] not in UNREAD + NO_RULE]
    out = [f"Daily notes found: {planned.daily}. Other files: {planned.other}."]
    if not planned.daily:
        out.append("No daily notes were found. They are files named like 20261221.md, in the")
        out.append("folder that notes.daily names in config.toml.")
    out += ["", f"Files with tagged lines ({sum(1 for c in planned.files.values() if c)})"]
    for name, counts in planned.files.items():
        if counts:
            where = ", ".join(map(str, planned.finished.get(name, [])))
            parts = [
                f"{kind} {n}" + (f" (lines {where})" if kind == "finished" else "")
                for kind, n in sorted(counts.items())
            ]
            out.append(f"  {name}: {', '.join(parts)}")
    out += [f"  {name}: could not be read" for name in planned.unreadable]
    out += ["", "Finished lines are skipped in this phase: only open tasks come in."]
    for title, notes in (
        ("Lines mono could not read", unread),
        ("Repeating lines that come in without a repeat rule", no_rule),
        ("Changed in the notes since import: listed, not acted on", changed),
    ):
        out += ["", f"{title} ({len(notes)})"]
        for line, reason, task_id in notes:
            task = f"  [task {task_id[:8]}]" if task_id else ""
            out.append(f"  {line.file}:{line.number}  {REASONS[reason]}{task}")
    out += ["", f"{'Created' if applied else 'Would create'} ({len(planned.create)})"]
    for line in planned.create:
        day = line.day.isoformat() if line.day else "no day"
        out.append(f"  {line.area:<8}  {day:<10}  {line.text}  [{line.file}:{line.number}]")
    by_area = Counter(line.area for line in planned.create)
    dropped = [f"{k[8:]} {n}" for k, n in sorted(planned.shapes.items()) if k.startswith("dropped")]
    out += [
        "",
        f"{'Created' if applied else 'Would create'} {len(planned.create)} tasks: "
        + ", ".join(f"{area} {by_area[area]}" for area in store.AREAS)
        + f". Unread lines: {len(unread)}. Without a repeat rule: {len(no_rule)}. "
        f"Changed since import: {len(changed)}.",
        f"Fields dropped: {', '.join(dropped) or 'none'}.",
    ]
    if not applied:
        out.append("This was a dry run: nothing was written. `mono tasks import --apply` does it.")
    return out


def checks(home: Path, conn) -> list[tuple[str, str]]:
    try:
        config = settings(home)
    except SafeError as exc:
        return [("warn", f"import is not ready: {exc.safe()}")]
    if home.is_relative_to(config.folder):
        return [("warn", "the data home is inside the notes folder; keep them apart")]
    if not _daily(config):
        return [("warn", "the notes folder has no daily notes: files named like 20261221.md")]
    if in_git_work_tree(config.folder):
        return [("ok", "the notes folder is set (it is a git work tree; mono only reads it)")]
    return [("ok", "the notes folder is set and can be read")]


def section(home: Path, conn) -> list[str]:
    """The shape of the notes for `mono report`: counts and masked samples only."""
    config = settings(home)
    planned = plan(conn, config)
    names = list(planned.files)
    reasons = Counter(reason for _, reason, _ in planned.notes)

    def place(line: Line) -> str:
        # A daily note's name is digits. Any other file is named by its position.
        if DAILY.fullmatch(Path(line.file).name):
            return f"{Path(line.file).name}:{line.number}"
        return f"extra[{config.extra.index(line.file)}]:{line.number}"

    out = [
        f"files read: {len(names)}, daily notes: {planned.daily}, "
        f"unreadable: {len(planned.unreadable)}, "
        f"extra files configured: {len(config.extra)}",
        f"would create: {len(planned.create)}, already imported: "
        f"{sum(c['already imported'] for c in planned.files.values())}, finished: "
        f"{sum(c['finished'] for c in planned.files.values())}",
        "open lines by area: " + _counts(Counter(line.area for line in planned.create)),
        "shapes: " + _counts(planned.shapes),
        "distinct other tags: " + str(len({t for line in planned.create for t in line.tags})),
        "notes for the owner: " + _counts(reasons),
        "unread lines, masked:",
    ]
    for line, reason, _ in planned.notes:
        if reason in UNREAD:
            # A masked mark always looks like [x]; say what kind of character it is.
            kind = f" ({unicodedata.category(line.mark)})" if reason == "mark" else ""
            out.append(f"  {place(line)} {reason}{kind}: {mask(line.raw)}")
    out.append("repeat phrases without a rule, masked:")
    for line, reason, _ in planned.notes:
        if reason in NO_RULE:
            out.append(f"  {place(line)} {reason}: {mask(line.phrase)}")
    return out


def _counts(counter: Counter) -> str:
    return ", ".join(f"{key} {n}" for key, n in sorted(counter.items()) if n) or "none"
