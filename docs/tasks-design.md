# Tasks: what we take, what we leave

Written before the task code, and kept current with it. Every claim about the
other tools was checked against their documentation on 2026-12-21: the
Taskwarrior 3.6.0 manual and topic pages, and the Obsidian Tasks 8.7.0 docs
(read as Markdown from the plugin's repository, because the published site
needs JavaScript). Sources are at the end. mono depends on neither tool.

## From Taskwarrior

| Take | What they do | What mono does | Why |
| --- | --- | --- | --- |
| Identity is a UUID | "The UUID is permanent"; the ID is an index into the working set and is renumbered | `id` is a UUID. The command line shows its first 8 characters and accepts any unique prefix | A number that changes cannot be used in a log or an export |
| A deadline is not the day to act | `due` is "the last possible moment"; `scheduled` is "the earliest opportunity to work"; `wait` hides a task until a date | `deadline`, `do_on`, and `parked` for no day at all | One date doing both jobs is how the old list stopped meaning "today" |
| Every change is recorded and can be undone | `task undo` "reverts the most recent action"; version 3 cannot undo past a sync | An append-only log. Undo adds a group that reverses the latest one | Combing is fast, so slips must be cheap. The log will also judge later suggestions |
| One named filter everywhere | A context is a named filter applied to reports and to newly added tasks | The area switch. It filters every page, and the add box starts on it | Work and personal are two lists that share one tool |
| A plain export | JSON; unknown fields "MUST be preserved" as user-defined attributes | `mono tasks export --format taskwarrior` | To leave, or to cross-check |

| Leave | Why |
| --- | --- |
| Urgency coefficients, priority | The comb asks for a decision per task, not a score |
| Projects, dependencies, annotations | Not how these tasks are written; each is a line |
| User-defined attributes, hooks | Extension points for many users. There is one |
| Sync | One machine. Reaching it from a phone is solved outside the app |
| The filter and report language | Four fixed lists and one switch cover it |
| Recurrence as a template plus instances | See "Done differently" |
| `until` | No task here expires by itself |

## From Obsidian Tasks

| Take | What they do | What mono does | Why |
| --- | --- | --- | --- |
| The line format, as the import source | "Tasks reads task lines backwards from the end of the line"; only tags and block links may sit among the fields | The importer peels fields, tags and block links off the end in the same way | The notes are already in this format |
| Dates are `YYYY-MM-DD` | "The only format recognised" | Same | Nothing to guess |
| Rules start with `every` | A long list of phrases | Seven shapes (5.4), plus `every <month> on the <N>th`, which is the yearly rule with its day written out | Only the shapes the notes use |
| `[ ]` is to do, `[x]` is done | Those two are the core statuses. `[/]`, `[-]` and anything else are custom; `[X]` is not core | `[ ]` is imported, `[x]` is skipped, every other mark is listed as unread | A mark mono does not know is a question for the owner, not a guess |

| Leave | Why |
| --- | --- |
| Scheduled ⏳, start 🛫, created ➕, done ✅ and cancelled ❌ dates | Dropped at import and counted. `do_on` and `deadline` are the two dates |
| Priority 🔺 ⏫ 🔼 🔽 ⏬ | Dropped and counted |
| Id 🆔, depends on ⛔, on completion 🏁 | No dependencies, and nothing is deleted |
| Custom statuses, the query language, the global filter | The area tags say which lines are tasks |
| `when done` | Every rule here already counts from the day it is closed |

## Done differently

- **`📅` is not a deadline here.** Tasks calls it the due date. In these notes
  it only ever meant "show me this that day", so it becomes `do_on`.
- **Repeating tasks never pile up.** Taskwarrior keeps a hidden template that
  spawns instances, and several can be pending at once. Obsidian Tasks counts
  the next date from the original one, so after a gap the new line is already
  overdue. mono keeps one open task per series. The next `do_on` is the first
  date matching the rule after both today and the closed occurrence's `do_on`.
  Taskwarrior 3.6 has an experimental `iter:` that works this way too ("only
  one copy of the task exists at a time").
- **"On the 31st" means the last day of a shorter month.** Obsidian Tasks
  skips those months.
- **A date that does not exist is reported.** Obsidian Tasks leaves such a
  task out of date searches without saying so. mono lists the line as unread.
- **A field followed by more text is reported.** Obsidian Tasks stops reading
  there and treats the field as description. mono lists the line as unread.

## Decisions

**How an imported line is recognised (spec 6.6).** By its file and its
content: everything after the checkbox, with the done and cancelled dates
removed and spacing normalised, plus a counter when the same content appears
more than once in that file. Not by line number, and not by the checkbox mark,
so moving a line or ticking it does not change what it is. After import, mono
is where the task changes. A later import never updates an imported task. It
lists, for open tasks only:

| In the notes, after import | The import report says | mono does |
| --- | --- | --- |
| The line was ticked | ticked in notes, still open here | Nothing |
| The line's date, tags or fields were edited | changed in notes | Nothing. The edited line is not imported again |
| The line's text was edited in place | changed in notes | Nothing. Matched by file and line number, when most of the text is the same |
| Another task was written where the line was | no longer in notes | The new line is imported as a new task |
| The line is gone or moved to another file | no longer in notes | Nothing. A moved line with the same text is listed, not imported again |
| The notes app wrote the next occurrence of a repeating line | newer occurrence in notes | Nothing. The series already lives here |

"Most of the text is the same" means more than half the words of the shorter
text are in the longer one. That errs towards importing: a rewritten line may
come in as a second task, which shows and can be dropped, and a new task is
not held back because of where it was written.

A line whose text was edited and which also moved cannot be matched. It comes
in as a new task, and the old one is listed as no longer in the notes.

For a task that is done or dropped here there is nothing to list, but its
line is still recognised, so that editing it in the notes does not bring the
task back. It is looked for in its own file only: the same words on another
day's page are a task for that day.

**A daily folder that is not there stops the import.** Reading nothing would
look as if every imported line had been deleted. A folder with no file named
like `20261221.md` does not stop it, but the dry run and `mono doctor` say so.

**Undoing a creation.** Nothing is ever deleted, so a task whose creation is
undone stays in the table with a fourth, internal status, `void`. It appears
in no list and is not exported to Taskwarrior.

**Undo says what it undid.** On a page: the decision and the task's text, or
"the import of 78 tasks". On the command line: the decision and the task's
id. Undo reaches whatever was decided last, from any page, the command line
or another device, so one word was not enough to know what had just changed.

**Redo.** `U` takes the latest undo back, so one `u` too many does not lose a
task that was just typed or edited. A void task is in no list, and there was
no other way to it. Redo is logged like everything else: a new group, kind
`redo`, whose `undoes` names the undo it takes back. Nothing in the log is
rewritten. From then on that undo no longer stands, so the decision counts
again, and the next `u` undoes it again. Redo goes as deep as the undos did,
in the opposite order. A new decision ends it: what was undone before that
decision cannot be put back, because the tasks have moved on. The button is
on the page only while there is something to put back.

**The next occurrence.** Closing a repeating task writes two changes in one
group: the close, from whoever closed it, and the creation of the next task,
kind `next`, source `rule`. One undo takes both back. The next task copies the
text, area, tags, rule, series and `source`. It does not copy the deadline,
which belonged to that one occurrence, and it is not a line in the notes, so a
later import never matches it.

**A rule in words.** The edit form shows a rule with its day written out
(`every week on Friday`, `every March on the 15th`), so what is shown reads
back as the same rule. A phrase typed without a day takes it from the task's
`do_on`. A task with no day cannot take such a phrase.

**A repeating line that gets no rule.** An unknown phrase, or a phrase without
a day on a line without `📅`, does not block the import. The task comes in
without a rule, the phrase is kept beside it, and the import report lists the
line by file and line number. `mono report` shows the phrase masked. The edit
form shows the kept phrase, and a rule typed there replaces it.

**Reopening a repeating occurrence.** If its series already has another open
task, the reopened task leaves the series and loses its rule. Undo, used
straight after the slip, reverses the close exactly.

**mono's own export (spec 5.5).** One JSON file: `format`, `version`, every
task, void ones included, and every row of the change log. Version 2 added
`time`, every span of tracked time; a version 1 file still restores. `mono tasks restore
FILE` reads it into a new, empty data home. It puts the log back row for row,
so it is the one write that does not go through `store.write`. It then replays
the log, and keeps nothing unless the result equals the restored tasks. The
area switch is a setting of the web app, not a task, and is not exported. An
export is written for its owner alone, by default under `exports/` in the data
home, never over an existing file and never inside a git work tree.

**Taskwarrior export (spec 5.5).** The mapping below is tested against a real
`task import`, Taskwarrior 2.6.2, with a throwaway `TASKRC` and `TASKDATA`: it
takes the demo data without a warning, a second import doubles nothing, and
`task export` gives every mapped field back. The test is skipped, and says
so, where `task` is not installed. Nothing reads a Taskwarrior file back into
mono.

| mono | Taskwarrior | Note |
| --- | --- | --- |
| `id` | `uuid` | |
| `text` | `description` | |
| `status` open, done, dropped | `status` pending, completed, deleted | `void` tasks are left out |
| `do_on` | `scheduled` | The day it becomes "ready" |
| `parked` | `wait` of 9999-12-30 | Their `wait:someday` |
| `deadline` | `due` | |
| `area` | `project` | A context is usually defined on it |
| `tags` | `tags` | As written. `task import` takes `-` and `/` in a tag |
| `repeat`, `series` | `mono_repeat`, `mono_series` | The rule in words and the series id, kept as user-defined attributes, so Taskwarrior does not generate instances |
| first and last log entry | `entry`, `modified` | |
| the log entry that closed it | `end` | The moment, not midnight of `closed_on`: Taskwarrior warns when `end` is before `entry` |

`do_on` and `deadline` are local calendar days, written as local midnight in
UTC, in Taskwarrior's `YYYYMMDDTHHMMSSZ` form. Taskwarrior 2 shows a task with
a `wait` as `waiting`; Taskwarrior 3 calls it `pending`.

## Sources

- Taskwarrior: <https://taskwarrior.org/docs/ids/>,
  <https://taskwarrior.org/docs/using_dates/>,
  <https://taskwarrior.org/docs/named_dates/>,
  <https://taskwarrior.org/docs/context/>,
  <https://taskwarrior.org/docs/recurrence/>,
  <https://taskwarrior.org/docs/udas/>,
  <https://taskwarrior.org/docs/man/task.1/>,
  <https://taskwarrior.org/docs/man/task-sync.5/>,
  <https://taskwarrior.org/docs/man/task-iterative.5/>, and the JSON format at
  <https://github.com/GothenburgBitFactory/taskwarrior/blob/develop/doc/devel/rfcs/task.md>.
- Obsidian Tasks, under
  <https://github.com/obsidian-tasks-group/obsidian-tasks/tree/main/docs>:
  `Reference/Task Formats/Tasks Emoji Format.md`, and in `Getting Started/`:
  `Getting Started.md`, `Dates.md`, `Recurring Tasks.md`, `Priority.md`,
  `Tags.md`, `Global Filter.md`, `Statuses.md`, `Statuses/Core Statuses.md`.
