import {
  type LocalDay,
  WEEK_STARTS,
  addDays,
  dayFromDate,
  dayParts,
  diffDays,
  weekEnd,
  weekdaySunday0,
} from '../clock.js';
import { compareHLC, parseHLC } from '../hlc.js';
import {
  type CreateTaskPayload,
  type DriftPayload,
  type LifecyclePayload,
  type Op,
  type OpKind,
  type OpSource,
  type PlacementPayload,
  type RecurrencePayload,
  type StepAddPayload,
  type StepDonePayload,
  type StepRenamePayload,
  type TagPayload,
} from '../op.js';
import { writeLine } from './line.js';
import {
  DEFAULT_SETTINGS,
  type Place,
  type RepeatRule,
  type Settings,
  type Task,
  type TaskRow,
  type TaskSource,
} from './model.js';
import { effectiveDriftHlcs } from './reducer.js';
import {
  MONTH_NAMES,
  MONTH_SHORT,
  WEEKDAYS_SUN0,
  WEEKDAY_LETTERS_SUN0,
  phraseRepeat,
  shortPhraseRepeat,
} from './repeat.js';
import type { MonoStore } from './store.js';

/** Days a drifted task is named in Bubbled up. */
export const RECENT_DRIFT_DAYS = 7;

/** Maximum number of `Done earlier` (`past`) tasks returned during search. */
export const PAST_SEARCH_LIMIT = 30;

/** Tasks partitioned and sorted into the desk sections (`today`, `doneToday`, `maybe`, `past`). */
export interface PlacedTasks {
  today: Task[];
  doneToday: Task[];
  maybe: Task[];
  past: Task[];
}

/** One task surfaced in the Bubbled up left rail. */
export interface BubbleItem {
  task: Task;
  says: string;
}

/** One titled section in the Bubbled up left rail. */
export interface BubbleSection {
  title: string;
  items: BubbleItem[];
}

/** One day cell in the three-week calendar. */
export interface CalDay {
  day: LocalDay;
  iso: string;
  number: number;
  openCount: number;
  doneCount: number;
  hardCount: number;
  level: number;
  restGrow: number;
  isToday: boolean;
  picked: boolean;
  label: string;
}

/** One 7-day week row in the three-week calendar. */
export interface CalWeek {
  title: string;
  rangeText: string;
  isCurrent: boolean;
  days: CalDay[];
}

/** Three-week calendar grid (`WEEK_STARTS = 6` Saturday). */
export interface CalendarGrid {
  span: number;
  weekStarts: number;
  weekdayLetters: string[];
  prevWeek: CalWeek;
  tallWeek: CalWeek;
  nextWeek: CalWeek;
}

/** What one picked calendar day holds: open deadlines on that day, and tasks done on it. */
export interface DayView {
  day: LocalDay;
  deadlines: Task[];
  done: Task[];
}

/** Visual/semantic category of a row remark. */
export type RemarkKind =
  | 'why'
  | 'when'
  | 'came'
  | 'aged'
  | 'leaving'
  | 'repeat'
  | 'moved'
  | 'hard'
  | 'hard soon';

/** One human-readable remark rendered beside a `TaskRow`. */
export interface Remark {
  kind: RemarkKind;
  text: string;
}

/** A single `before -> after` field change rendered on the Audit Log page. */
export interface AuditFieldChange {
  label: string;
  before: string | null;
  after: string;
}

/** One change to one task within an audit group. */
export interface AuditEntry {
  taskId: string;
  num: number;
  text: string;
  gone: boolean;
  did: string;
  fields: AuditFieldChange[];
}

/** One user/auto decision (`grp`) containing one or more task entries. */
export interface AuditGroup {
  grp: string;
  hlc: string;
  at: Date;
  by: string;
  deviceId: string;
  undone: boolean;
  entries: AuditEntry[];
}

/** Day bucket of audit groups. */
export interface AuditDay {
  day: LocalDay;
  groups: AuditGroup[];
}

/** Paginated audit log page, newest first. */
export interface AuditPage {
  days: AuditDay[];
  beforeHlc: string | null;
  earlierHlc: string | null;
}

// MARK: - Human Date Formatting

function capitalize(word: string): string {
  return word.length === 0 ? word : word[0]!.toUpperCase() + word.slice(1);
}

/** Half-to-even rounding matching Python `round()`. */
function roundHalfToEven(x: number): number {
  const floor = Math.floor(x);
  const diff = x - floor;
  if (diff < 0.5) return floor;
  if (diff > 0.5) return floor + 1;
  return floor % 2 === 0 ? floor : floor + 1;
}

/** Short calendar date such as `"Mon 21 Dec"`. */
export function sayDate(day: LocalDay): string {
  const wd = capitalize(WEEKDAYS_SUN0[weekdaySunday0(day)]!.slice(0, 3));
  const { month, day: d } = dayParts(day);
  const mo = capitalize(MONTH_SHORT[month - 1]!);
  return `${wd} ${d} ${mo}`;
}

/** Long calendar date such as `"Monday 21 December"`. */
export function sayLong(day: LocalDay): string {
  const wd = capitalize(WEEKDAYS_SUN0[weekdaySunday0(day)]!);
  const { month, day: d } = dayParts(day);
  const mo = capitalize(MONTH_NAMES[month - 1]!);
  return `${wd} ${d} ${mo}`;
}

/** Day and capitalized short month such as `"18 Dec"` or `"1 Jan"`. */
export function shortDay(day: LocalDay): string {
  const { month, day: d } = dayParts(day);
  return `${d} ${capitalize(MONTH_SHORT[month - 1]!)}`;
}

/** Relative or short date: `"today"`, `"tomorrow"`, `"yesterday"`, `"Sat 2 Jan"`, or `"Mon 21 Dec 2028"`. */
export function sayDay(day: LocalDay, today: LocalDay): string {
  const n = diffDays(today, day);
  if (n === 0) return 'today';
  if (n === 1) return 'tomorrow';
  if (n === -1) return 'yesterday';
  return Math.abs(n) > 300 ? `${sayDate(day)} ${dayParts(day).year}` : sayDate(day);
}

/** Relative distance phrase: `"today"`, `"in 1 day"`, `"in 3 days"`, `"in 2 weeks"`, `"1 day ago"`. */
export function sayIn(day: LocalDay, today: LocalDay): string {
  const n = diffDays(today, day);
  const a = Math.abs(n);
  if (a === 0) return 'today';
  let much: string;
  if (a < 14) {
    much = `${a} day${a === 1 ? '' : 's'}`;
  } else if (a < 60) {
    const weeks = roundHalfToEven(a / 7);
    much = `${weeks} weeks`;
  } else {
    const months = roundHalfToEven(a / 30);
    much = `${months} months`;
  }
  return n > 0 ? `in ${much}` : `${much} ago`;
}

/** Prepositional day phrase: `"today"`, `"tomorrow"`, `"yesterday"`, or `"on Sat 12 Dec"`. */
export function onDay(day: LocalDay, today: LocalDay): string {
  return Math.abs(diffDays(today, day)) <= 1 ? sayDay(day, today) : `on ${sayDay(day, today)}`;
}

/** Human-readable calendar date (`"Monday 21 December"` without `today`, or relative `sayDay` with `today`). */
export function formatHumanDate(day: LocalDay, today?: LocalDay): string {
  return today !== undefined ? sayDay(day, today) : sayLong(day);
}

// MARK: - Places, Ageing, Pressure & Search

function toSeenSet(seenDays: ReadonlySet<LocalDay> | readonly LocalDay[]): ReadonlySet<LocalDay> {
  return seenDays instanceof Set ? seenDays : new Set(seenDays as readonly LocalDay[]);
}

/** Whether an open task is in Today (pulled into Today, or its deadline has arrived/passed). */
export function isUp(task: Task, today: LocalDay): boolean {
  if (task.status !== 'open') return false;
  if (task.in_today) return true;
  if (task.deadline !== null && task.deadline <= today) return true;
  return false;
}

/** Whether an open task's deadline is today or already passed. */
export function hasArrivedDeadline(task: Task, today: LocalDay): boolean {
  return task.status === 'open' && task.deadline !== null && task.deadline <= today;
}

/** Where a task sits: `'today'`, `'maybe'`, or its closed/void status. */
export function placeOf(task: Task, today: LocalDay): Place {
  switch (task.status) {
    case 'open':
      return isUp(task, today) ? 'today' : 'maybe';
    case 'done':
      return 'done';
    case 'dropped':
      return 'dropped';
    case 'void':
      return 'void';
  }
}

/**
 * Count of opened (`seenDays`) days strictly after `touched_on` up to and including `today`
 * while the task is in Today without an arrived deadline.
 */
export function taskAge(
  task: Task,
  today: LocalDay,
  seenDays: ReadonlySet<LocalDay> | readonly LocalDay[],
): number {
  if (!isUp(task, today) || hasArrivedDeadline(task, today)) {
    return 0;
  }
  const since = task.touched_on ?? today;
  const set = toSeenSet(seenDays);
  let count = 0;
  for (const d of set) {
    if (since < d && d <= today) {
      count += 1;
    }
  }
  return count;
}

/**
 * How strongly a task rises in Today: arrived/overdue deadlines first (`100 - (deadline - today)`),
 * then days passed over (`taskAge`).
 */
export function taskPressure(
  task: Task,
  today: LocalDay,
  seenDays: ReadonlySet<LocalDay> | readonly LocalDay[],
): number {
  if (task.deadline !== null && task.deadline <= today) {
    return 100 - diffDays(today, task.deadline);
  }
  return taskAge(task, today, seenDays);
}

/** Builds a `TaskRow` with computed `place`, `age`, `moved`, `deadline_in`, and `line_text`. */
export function taskRow(
  task: Task,
  today: LocalDay,
  seenDays: ReadonlySet<LocalDay> | readonly LocalDay[],
  movedCount = 0,
): TaskRow {
  return {
    task,
    place: placeOf(task, today),
    age: taskAge(task, today, seenDays),
    moved: movedCount,
    deadline_in: task.deadline !== null ? diffDays(today, task.deadline) : null,
    line_text: writeLine(task, today),
  };
}

/** Builds `TaskRow`s for a list of tasks. */
export function taskRows(
  tasks: readonly Task[],
  today: LocalDay,
  seenDays: ReadonlySet<LocalDay> | readonly LocalDay[],
  movedCounts?: ReadonlyMap<string, number>,
): TaskRow[] {
  const seenSet = toSeenSet(seenDays);
  return tasks.map((t) => taskRow(t, today, seenSet, movedCounts?.get(t.id) ?? 0));
}

/**
 * Returns whether `task` matches all tokens in `query`:
 * - `*` or `golden` (Golden Tickets only)
 * - `#tag` prefix matching (lowercased; bare `#` ignored)
 * - Case-insensitive substring match on task text, step text, or exact match on `task.num`
 */
export function matchesQuery(task: Task, query: string): boolean {
  const trimmed = query.trim().toLowerCase();
  if (!trimmed) return true;
  const tokens = trimmed.split(/\s+/);

  const words: string[] = [];
  const tags: string[] = [];
  let wantGolden = false;

  for (const token of tokens) {
    if (token === '*' || token === 'golden') {
      wantGolden = true;
    } else if (token.startsWith('#')) {
      if (token.length > 1) {
        tags.push(token.slice(1));
      }
    } else {
      words.push(token);
    }
  }

  if (wantGolden && !task.golden) return false;

  if (tags.length > 0) {
    const lowerTags = task.tags.map((t) => t.toLowerCase());
    for (const part of tags) {
      if (!lowerTags.some((t) => t.startsWith(part))) {
        return false;
      }
    }
  }

  if (words.length > 0) {
    const lowerText = task.text.toLowerCase();
    const lowerSteps = task.steps.map((s) => s.text.toLowerCase());
    const numStr = String(task.num);
    for (const w of words) {
      const matched =
        lowerText.includes(w) ||
        w === numStr ||
        lowerSteps.some((s) => s.includes(w));
      if (!matched) return false;
    }
  }

  return true;
}

/**
 * Partitions and sorts non-void tasks into `today`, `doneToday`, `maybe`, and (when `query`
 * is non-empty) `past` (capped at 30).
 */
export function partitionTasks(
  tasks: readonly Task[],
  today: LocalDay,
  seenDays: ReadonlySet<LocalDay> | readonly LocalDay[],
  query = '',
): PlacedTasks {
  const seenSet = toSeenSet(seenDays);
  const hasQuery = query.length > 0;

  const todayItems: Array<{ task: Task; idx: number }> = [];
  const doneTodayItems: Array<{ task: Task; idx: number }> = [];
  const maybeItems: Array<{ task: Task; idx: number }> = [];
  const pastItems: Array<{ task: Task; idx: number }> = [];

  for (let idx = 0; idx < tasks.length; idx++) {
    const t = tasks[idx]!;
    if (t.status === 'void') continue;
    if (hasQuery && !matchesQuery(t, query)) continue;

    switch (placeOf(t, today)) {
      case 'today':
        todayItems.push({ task: t, idx });
        break;
      case 'maybe':
        maybeItems.push({ task: t, idx });
        break;
      case 'done':
        if (t.closed_on === today) {
          doneTodayItems.push({ task: t, idx });
        } else if (hasQuery) {
          pastItems.push({ task: t, idx });
        }
        break;
      case 'dropped':
      case 'void':
        break;
    }
  }

  // Today: (-golden, -pressure, created_hlc ASC, idx ASC)
  todayItems.sort((a, b) => {
    if (a.task.golden !== b.task.golden) return a.task.golden ? -1 : 1;
    const lp = taskPressure(a.task, today, seenSet);
    const rp = taskPressure(b.task, today, seenSet);
    if (lp !== rp) return rp - lp;
    const cmp = compareHLC(a.task.created_hlc, b.task.created_hlc);
    if (cmp !== 0) return cmp;
    return a.idx - b.idx;
  });

  // Done today: ((done_hlc ?? created_hlc) ASC, idx ASC)
  doneTodayItems.sort((a, b) => {
    const lk = a.task.done_hlc ?? a.task.created_hlc;
    const rk = b.task.done_hlc ?? b.task.created_hlc;
    const cmp = compareHLC(lk, rk);
    if (cmp !== 0) return cmp;
    return a.idx - b.idx;
  });

  // Maybe: (-golden, deadline === null, deadline ASC, created_hlc ASC, idx ASC)
  maybeItems.sort((a, b) => {
    if (a.task.golden !== b.task.golden) return a.task.golden ? -1 : 1;
    if (a.task.deadline !== b.task.deadline) {
      if (a.task.deadline !== null && b.task.deadline !== null) {
        return a.task.deadline < b.task.deadline ? -1 : 1;
      }
      return a.task.deadline !== null ? -1 : 1;
    }
    const cmp = compareHLC(a.task.created_hlc, b.task.created_hlc);
    if (cmp !== 0) return cmp;
    return a.idx - b.idx;
  });

  // Past: (closed_on DESC, (done_hlc ?? created_hlc) DESC, idx DESC), cap 30
  pastItems.sort((a, b) => {
    if (a.task.closed_on !== b.task.closed_on) {
      if (a.task.closed_on !== null && b.task.closed_on !== null) {
        return a.task.closed_on > b.task.closed_on ? -1 : 1;
      }
      return a.task.closed_on !== null ? -1 : 1;
    }
    const lk = a.task.done_hlc ?? a.task.created_hlc;
    const rk = b.task.done_hlc ?? b.task.created_hlc;
    const cmp = compareHLC(lk, rk);
    if (cmp !== 0) return -cmp;
    return b.idx - a.idx;
  });

  return {
    today: todayItems.map((i) => i.task),
    doneToday: doneTodayItems.map((i) => i.task),
    maybe: maybeItems.map((i) => i.task),
    past: pastItems.slice(0, PAST_SEARCH_LIMIT).map((i) => i.task),
  };
}

/** Filters non-void tasks by `query`, returning `PlacedTasks` (including `past` capped at 30). */
export function searchTasks(
  tasks: readonly Task[],
  today: LocalDay,
  seenDays: ReadonlySet<LocalDay> | readonly LocalDay[],
  query: string,
): PlacedTasks {
  return partitionTasks(tasks, today, seenDays, query);
}

// MARK: - Bubbled Up

/**
 * Computes the 4 Bubbled up sections:
 * 1. `"Deadlines"`
 * 2. `"Leaving for maybe"`
 * 3. `"Went to maybe by itself"`
 * 4. `"Came up today"`
 */
export function buildBubbledUp(
  tasks: readonly Task[],
  today: LocalDay,
  seenDays: ReadonlySet<LocalDay> | readonly LocalDay[],
  settings: Settings = DEFAULT_SETTINGS,
  query = '',
): BubbleSection[] {
  const seenSet = toSeenSet(seenDays);
  const hasQuery = query.length > 0;

  const ordered = tasks
    .map((task, offset) => ({ task, offset }))
    .sort((a, b) => {
      const cmp = compareHLC(a.task.created_hlc, b.task.created_hlc);
      if (cmp !== 0) return cmp;
      return a.offset - b.offset;
    });

  const hard: Array<{ key: number; idx: number; item: BubbleItem }> = [];
  const leaving: Array<{ key: number; idx: number; item: BubbleItem }> = [];
  const gone: Array<{ key: number; idx: number; item: BubbleItem }> = [];
  const came: Array<{ key: number; item: BubbleItem }> = [];

  for (let rank = 0; rank < ordered.length; rank++) {
    const t = ordered[rank]!.task;
    if (t.status !== 'open') continue;
    if (hasQuery && !matchesQuery(t, query)) continue;

    if (t.deadline !== null) {
      const n = diffDays(today, t.deadline);
      if (n <= settings.soon) {
        const says = n < 0 ? `passed ${sayIn(t.deadline, today)}` : sayIn(t.deadline, today);
        hard.push({ key: n, idx: rank, item: { task: t, says } });
      }
    }

    if (isUp(t, today)) {
      const a = taskAge(t, today, seenSet);
      const stays = settings.life - a;
      if (!hasArrivedDeadline(t, today) && a >= 2 && stays <= 2) {
        const says = stays <= 1 ? 'tomorrow' : `in ${stays} days`;
        leaving.push({ key: stays, idx: rank, item: { task: t, says } });
      }
      if (t.deadline === today && t.touched_on !== null && t.touched_on < today) {
        const says = t.repeat !== null ? shortPhraseRepeat(t.repeat) : 'deadline today';
        came.push({ key: rank, item: { task: t, says } });
      }
    } else if (t.left_on !== null) {
      const n = diffDays(t.left_on, today);
      if (n >= 0 && n <= RECENT_DRIFT_DAYS) {
        gone.push({ key: n, idx: rank, item: { task: t, says: sayIn(t.left_on, today) } });
      }
    }
  }

  hard.sort((a, b) => (a.key !== b.key ? a.key - b.key : a.idx - b.idx));
  leaving.sort((a, b) => (a.key !== b.key ? a.key - b.key : a.idx - b.idx));
  gone.sort((a, b) => (a.key !== b.key ? a.key - b.key : a.idx - b.idx));
  came.sort((a, b) => a.key - b.key);

  const rawGroups: Array<[string, BubbleItem[]]> = [
    ['Deadlines', hard.map((x) => x.item)],
    ['Leaving for maybe', leaving.map((x) => x.item)],
    ['Went to maybe by itself', gone.map((x) => x.item)],
    ['Came up today', came.map((x) => x.item)],
  ];

  const sections: BubbleSection[] = [];
  for (const [title, items] of rawGroups) {
    if (items.length > 0) {
      sections.push({ title, items });
    }
  }
  return sections;
}

// MARK: - 3-Week Calendar & Day View

function weekLabel(
  start: LocalDay,
  thisWeek: LocalDay,
): { title: string; rangeText: string; isCurrent: boolean } {
  const n = Math.trunc(diffDays(thisWeek, start) / 7);
  const end = addDays(start, 6);
  const sp = dayParts(start);
  const ep = dayParts(end);
  const startPart =
    sp.year === ep.year && sp.month === ep.month ? String(sp.day) : shortDay(start);
  let title: string;
  if (n === 0) title = 'This week';
  else if (n === -1) title = 'Last week';
  else if (n === 1) title = 'Next week';
  else if (n < 0) title = `${-n} weeks ago`;
  else title = `In ${n} weeks`;

  return {
    title,
    rangeText: `${startPart} to ${shortDay(end)}`,
    isCurrent: n === 0,
  };
}

/**
 * Builds the three-week calendar grid (`WEEK_STARTS = 6` Saturday) centered on
 * `thisWeek + span * 7 days`.
 */
export function buildCalendar(
  tasks: readonly Task[],
  today: LocalDay,
  opts: { span?: number; pick?: LocalDay | null; query?: string } = {},
): CalendarGrid {
  const span = opts.span ?? 0;
  const pick = opts.pick ?? null;
  const query = opts.query ?? '';
  const hasQuery = query.length > 0;

  const thisWeek = addDays(weekEnd(today, WEEK_STARTS), -6);
  const tallStart = addDays(thisWeek, span * 7);

  const marks = new Map<LocalDay, { open: number; done: number; hard: number }>();
  const getMark = (d: LocalDay) => {
    let m = marks.get(d);
    if (!m) {
      m = { open: 0, done: 0, hard: 0 };
      marks.set(d, m);
    }
    return m;
  };

  for (const t of tasks) {
    if (t.status === 'void') continue;
    if (hasQuery && !matchesQuery(t, query)) continue;

    if (t.status === 'done' && t.closed_on !== null) {
      getMark(t.closed_on).done += 1;
    } else if (t.status === 'open') {
      if (t.deadline !== null) {
        const shown = t.deadline < today ? today : t.deadline;
        getMark(shown).open += 1;
        getMark(t.deadline).hard += 1;
      } else if (t.in_today) {
        getMark(today).open += 1;
      }
    }
  }

  const buildWeek = (start: LocalDay, tall: boolean): CalWeek => {
    const days: LocalDay[] = [];
    for (let i = 0; i < 7; i++) {
      days.push(addDays(start, i));
    }

    let most = 0;
    if (tall) {
      let maxTotal = 0;
      for (const d of days) {
        const m = marks.get(d);
        const total = m ? m.open + m.done : 0;
        if (total > maxTotal) maxTotal = total;
      }
      most = Math.max(6, maxTotal);
    }

    const cells: CalDay[] = days.map((d) => {
      const m = marks.get(d) ?? { open: 0, done: 0, hard: 0 };
      const total = m.open + m.done;
      let level: number;
      if (total === 0) level = 0;
      else if (total <= 2) level = 1;
      else if (total <= 4) level = 2;
      else level = 3;

      const holds: string[] = [];
      if (m.done > 0) holds.push(`${m.done} done`);
      if (m.open > 0) holds.push(`${m.open} open`);
      if (m.hard > 0) holds.push(m.hard > 1 ? `${m.hard} deadlines` : 'deadline');
      const desc = holds.length === 0 ? 'nothing' : holds.join(', ');

      return {
        day: d,
        iso: d,
        number: dayParts(d).day,
        openCount: m.open,
        doneCount: m.done,
        hardCount: m.hard,
        level,
        restGrow: tall ? Math.max(0, most - total) : 0,
        isToday: d === today,
        picked: d === pick,
        label: `${sayLong(d)}: ${desc}`,
      };
    });

    const { title, rangeText, isCurrent } = weekLabel(start, thisWeek);
    return { title, rangeText, isCurrent, days: cells };
  };

  const weekdayLetters: string[] = [];
  for (let i = 0; i < 7; i++) {
    weekdayLetters.push(WEEKDAY_LETTERS_SUN0[(WEEK_STARTS + i) % 7]!);
  }

  return {
    span,
    weekStarts: WEEK_STARTS,
    weekdayLetters,
    prevWeek: buildWeek(addDays(tallStart, -7), false),
    tallWeek: buildWeek(tallStart, true),
    nextWeek: buildWeek(addDays(tallStart, 7), false),
  };
}

/** Returns the open deadlines and done tasks for a specific calendar `day`. */
export function buildDayView(
  tasks: readonly Task[],
  day: LocalDay,
  query = '',
): DayView {
  const hasQuery = query.length > 0;
  const deadlines: Task[] = [];
  const done: Task[] = [];
  for (const t of tasks) {
    if (t.status === 'void') continue;
    if (hasQuery && !matchesQuery(t, query)) continue;
    if (t.status === 'open' && t.deadline === day) {
      deadlines.push(t);
    } else if (t.status === 'done' && t.closed_on === day) {
      done.push(t);
    }
  }
  return { day, deadlines, done };
}

// MARK: - Human Remarks

/** Computes human remarks rendered beside a `TaskRow`. */
export function buildRemarks(
  row: TaskRow,
  today: LocalDay,
  settings: Settings = DEFAULT_SETTINGS,
  pick: LocalDay | null = null,
): Remark[] {
  const t = row.task;
  const out: Remark[] = [];

  if (row.place === 'maybe' && t.left_on !== null) {
    out.push({ kind: 'why', text: `left for maybe ${onDay(t.left_on, today)}` });
  }

  if (
    row.place === 'done' &&
    t.closed_on !== null &&
    t.closed_on !== today &&
    t.closed_on !== pick
  ) {
    out.push({ kind: 'when', text: `done ${onDay(t.closed_on, today)}` });
  }

  if (row.place === 'today') {
    const a = row.age;
    const stays = settings.life - a;
    if (t.deadline === today && t.touched_on !== null && t.touched_on < today) {
      out.push({ kind: 'came', text: 'came up today' });
    }
    if (a >= 2 && !hasArrivedDeadline(t, today)) {
      out.push({ kind: 'aged', text: `passed over ${a} of ${settings.life} days` });
      if (stays <= 2) {
        const leaveText =
          stays <= 1
            ? 'leaves for maybe tomorrow'
            : `leaves for maybe in ${stays} days`;
        out.push({ kind: 'leaving', text: leaveText });
      }
    }
  }

  if (t.repeat !== null) {
    out.push({ kind: 'repeat', text: shortPhraseRepeat(t.repeat) });
  }

  if (row.moved > 1 && t.status === 'open') {
    out.push({ kind: 'moved', text: `moved ${row.moved}×` });
  }

  if (t.deadline !== null && t.status === 'open') {
    const n = diffDays(today, t.deadline);
    let text: string;
    if (n < 0) {
      text = `deadline passed ${sayIn(t.deadline, today)}`;
    } else if (n === 0) {
      text = 'deadline today';
    } else if (n <= settings.soon) {
      text = `deadline ${sayIn(t.deadline, today)}`;
    } else {
      text = `deadline ${sayDay(t.deadline, today)}`;
    }
    const kind: RemarkKind = n <= settings.soon ? 'hard soon' : 'hard';
    out.push({ kind, text });
  }

  return out;
}

// MARK: - Audit Log

function didLabel(opKind: OpKind): string {
  switch (opKind) {
    case 'create':
      return 'added';
    case 'edit':
      return 'changed';
    case 'move':
      return 'moved';
    case 'stay':
      return 'kept for today';
    case 'park':
      return 'sent to maybe';
    case 'drift':
      return 'went to maybe';
    case 'golden':
      return 'golden ticket';
    case 'ungolden':
      return 'removed golden ticket';
    case 'step.add':
    case 'step.done':
    case 'step.rename':
    case 'step.remove':
    case 'step.restore':
    case 'step.move':
      return 'updated steps';
    case 'tag.add':
    case 'tag.remove':
      return 'changed';
    case 'done':
      return 'done';
    case 'drop':
      return 'dropped';
    case 'reopen':
      return 'reopened';
    case 'next':
      return 'next one made';
    case 'undo':
      return 'undone';
    case 'redo':
      return 'put back';
    case 'day.seen':
      return 'opened day';
    case 'setting.set':
      return 'changed setting';
  }
}

function byLabel(source: OpSource): string {
  switch (source) {
    case 'user:mac':
      return 'on Mac';
    case 'user:ios':
      return 'on iPhone';
    case 'user:web':
      return 'in the pages';
    case 'import':
      return 'by an import';
    case 'rule':
      return 'by a repeat rule';
    case 'auto':
      return 'automatically';
  }
}

function primaryOpKind(ops: readonly Op[]): OpKind {
  const createOrNext = ops.find((o) => o.op_kind === 'create' || o.op_kind === 'next');
  if (createOrNext) return createOrNext.op_kind;
  const undoOrRedo = ops.find((o) => o.op_kind === 'undo' || o.op_kind === 'redo');
  if (undoOrRedo) return undoOrRedo.op_kind;
  const stepOp = ops.find((o) => o.entity_type === 'step');
  if (stepOp) return stepOp.op_kind;
  const nonEdit = ops.find((o) => o.entity_type === 'task' && o.op_kind !== 'edit');
  if (nonEdit) return nonEdit.op_kind;
  return ops[0]!.op_kind;
}

function parseJSONSafe<T>(raw: string | null): T | null {
  if (raw === null) return null;
  try {
    return JSON.parse(raw) as T;
  } catch {
    return null;
  }
}

function appendTaskFieldDiff(
  field: string,
  beforeJSON: string | null,
  afterJSON: string,
  changes: AuditFieldChange[],
): void {
  switch (field) {
    case 'text': {
      const after = parseJSONSafe<string>(afterJSON);
      if (after === null) return;
      const before = parseJSONSafe<string>(beforeJSON);
      changes.push({ label: 'text', before, after });
      break;
    }
    case 'lifecycle': {
      const after = parseJSONSafe<LifecyclePayload>(afterJSON);
      if (!after) return;
      const before = parseJSONSafe<LifecyclePayload>(beforeJSON);
      if (before?.status !== after.status) {
        changes.push({
          label: 'status',
          before: before?.status ?? null,
          after: after.status,
        });
      }
      if ((before?.closed_on ?? null) !== after.closed_on) {
        changes.push({
          label: 'closed on',
          before: before?.closed_on ?? 'nothing',
          after: after.closed_on ?? 'nothing',
        });
      }
      break;
    }
    case 'placement': {
      const after = parseJSONSafe<PlacementPayload>(afterJSON);
      if (!after) return;
      const before = parseJSONSafe<PlacementPayload>(beforeJSON);
      if (before?.in_today !== after.in_today) {
        changes.push({
          label: 'today',
          before: before !== null ? (before.in_today ? 'yes' : 'no') : null,
          after: after.in_today ? 'yes' : 'no',
        });
      }
      if ((before?.left_on ?? null) !== after.left_on) {
        changes.push({
          label: 'left for maybe on',
          before: before?.left_on ?? 'nothing',
          after: after.left_on ?? 'nothing',
        });
      }
      break;
    }
    case 'deadline': {
      const after = parseJSONSafe<LocalDay | null>(afterJSON);
      const before = parseJSONSafe<LocalDay | null>(beforeJSON);
      changes.push({
        label: 'deadline',
        before: before ?? 'nothing',
        after: after ?? 'nothing',
      });
      break;
    }
    case 'recurrence': {
      const after = parseJSONSafe<RecurrencePayload>(afterJSON);
      if (!after) return;
      const before = parseJSONSafe<RecurrencePayload>(beforeJSON);
      changes.push({
        label: 'repeat',
        before: before?.repeat ? phraseRepeat(before.repeat) : 'nothing',
        after: after.repeat ? phraseRepeat(after.repeat) : 'nothing',
      });
      break;
    }
    case 'golden': {
      const after = parseJSONSafe<boolean>(afterJSON);
      if (after === null) return;
      const before = parseJSONSafe<boolean>(beforeJSON);
      if (before !== after) {
        changes.push({
          label: 'golden ticket',
          before: before !== null ? (before ? 'yes' : 'no') : null,
          after: after ? 'yes' : 'no',
        });
      }
      break;
    }
    case 'touched_on': {
      const after = parseJSONSafe<LocalDay | null>(afterJSON);
      const before = parseJSONSafe<LocalDay | null>(beforeJSON);
      changes.push({
        label: 'touched',
        before: before ?? 'nothing',
        after: after ?? 'nothing',
      });
      break;
    }
    case 'source': {
      const after = parseJSONSafe<TaskSource>(afterJSON);
      if (after === null) return;
      const before = parseJSONSafe<TaskSource>(beforeJSON);
      changes.push({ label: 'came from', before, after });
      break;
    }
  }
}

function buildFieldChanges(ops: readonly Op[]): AuditFieldChange[] {
  const changes: AuditFieldChange[] = [];
  const hasNonTouchedOp = ops.some(
    (o) => !(o.entity_type === 'task' && o.field === 'touched_on'),
  );

  for (const op of ops) {
    switch (op.entity_type) {
      case 'task':
        if (op.op_kind === 'create' || op.op_kind === 'next') {
          const created = parseJSONSafe<CreateTaskPayload>(op.payload);
          if (!created) break;
          if (created.lifecycle.status !== 'open') {
            changes.push({
              label: 'status',
              before: null,
              after: created.lifecycle.status,
            });
          }
          if (created.lifecycle.closed_on !== null) {
            changes.push({
              label: 'closed on',
              before: null,
              after: created.lifecycle.closed_on,
            });
          }
          if (created.placement.in_today) {
            changes.push({ label: 'today', before: null, after: 'yes' });
          }
          if (created.deadline !== null) {
            changes.push({ label: 'deadline', before: null, after: created.deadline });
          }
          if (created.recurrence.repeat !== null) {
            changes.push({
              label: 'repeat',
              before: null,
              after: phraseRepeat(created.recurrence.repeat),
            });
          }
          if (created.golden) {
            changes.push({ label: 'golden ticket', before: null, after: 'yes' });
          }
          if (created.source !== 'manual') {
            changes.push({ label: 'came from', before: null, after: created.source });
          }
        } else if (op.op_kind === 'drift') {
          const drift = parseJSONSafe<DriftPayload>(op.payload);
          if (!drift) break;
          changes.push({ label: 'today', before: 'yes', after: 'no' });
          changes.push({
            label: 'left for maybe on',
            before: 'nothing',
            after: drift.left_on,
          });
        } else {
          if (op.field === 'touched_on' && hasNonTouchedOp) {
            continue;
          }
          appendTaskFieldDiff(op.field, op.prev_payload, op.payload, changes);
        }
        break;

      case 'step':
        switch (op.op_kind) {
          case 'step.add': {
            const p = parseJSONSafe<StepAddPayload>(op.payload);
            if (p) changes.push({ label: 'steps', before: null, after: `+ ${p.text}` });
            break;
          }
          case 'step.done': {
            const p = parseJSONSafe<StepDonePayload>(op.payload);
            const prev = parseJSONSafe<StepDonePayload>(op.prev_payload);
            if (p) {
              changes.push({
                label: 'steps',
                before: prev !== null ? (prev.done ? 'done' : 'open') : null,
                after: p.done ? 'done' : 'open',
              });
            }
            break;
          }
          case 'step.rename': {
            const p = parseJSONSafe<StepRenamePayload>(op.payload);
            const prev = parseJSONSafe<StepRenamePayload>(op.prev_payload);
            if (p) {
              changes.push({ label: 'steps', before: prev?.text ?? null, after: p.text });
            }
            break;
          }
          case 'step.remove':
            changes.push({ label: 'steps', before: 'present', after: 'removed' });
            break;
          case 'step.restore':
            changes.push({ label: 'steps', before: 'removed', after: 'restored' });
            break;
          case 'step.move':
            changes.push({ label: 'steps', before: null, after: 'reordered' });
            break;
        }
        break;

      case 'tag': {
        const p = parseJSONSafe<TagPayload>(op.payload);
        if (p) {
          if (p.present) {
            changes.push({ label: 'tags', before: null, after: `+ #${op.field}` });
          } else {
            changes.push({ label: 'tags', before: `#${op.field}`, after: 'removed' });
          }
        }
        break;
      }

      case 'seen_day':
      case 'setting':
        break;
    }
  }

  return changes;
}

/**
 * Builds a paginated, day-grouped audit log page directly from the store's HLC op-log,
 * collapsing no-op duplicate offline `drift` ops.
 */
export function buildAuditLog(
  store: MonoStore,
  opts: { beforeHlc?: string | null; limit?: number } = {},
): AuditPage {
  const beforeHlc = opts.beforeHlc ?? null;
  const limit = opts.limit ?? 200;
  const upperBound = beforeHlc ?? '\x7f';

  const allOps = store.allOps();
  const tasksById = new Map<string, Task>();
  for (const t of store.allTasks(true)) {
    tasksById.set(t.id, t);
  }

  // Precompute undone groups across the entire op log.
  const reversedBy = new Map<string, Set<string>>();
  for (const op of allOps) {
    if (op.undoes_grp !== null) {
      let set = reversedBy.get(op.undoes_grp);
      if (!set) {
        set = new Set();
        reversedBy.set(op.undoes_grp, set);
      }
      set.add(op.grp);
    }
  }
  const isGroupUndone = (grp: string): boolean => {
    const undoGrps = reversedBy.get(grp);
    if (!undoGrps) return false;
    for (const u of undoGrps) {
      if (!reversedBy.has(u)) return true;
    }
    return false;
  };

  // Collapse no-op duplicate offline drifts before slicing the page so a page
  // never comes back empty when only duplicate drifts sit at the head.
  const driftTaskIds = new Set<string>();
  for (const op of allOps) {
    if (op.op_kind === 'drift') {
      driftTaskIds.add(op.entity_id.toLowerCase());
    }
  }
  const effectiveDrifts = new Set<string>();
  if (driftTaskIds.size > 0) {
    for (const tid of driftTaskIds) {
      const taskOps = allOps.filter(
        (o) =>
          (o.entity_type === 'task' ||
            o.entity_type === 'step' ||
            o.entity_type === 'tag') &&
          o.entity_id.toLowerCase() === tid,
      );
      for (const hlc of effectiveDriftHlcs(taskOps)) {
        effectiveDrifts.add(hlc);
      }
    }
  }

  // All visible task/step/tag ops belonging to materialized tasks, newest first.
  const taskEntityOpsDesc: Op[] = [];
  for (let i = allOps.length - 1; i >= 0; i--) {
    const op = allOps[i]!;
    if (
      (op.entity_type === 'task' ||
        op.entity_type === 'step' ||
        op.entity_type === 'tag') &&
      op.hlc < upperBound &&
      tasksById.has(op.entity_id.toLowerCase())
    ) {
      if (op.op_kind === 'drift' && !effectiveDrifts.has(op.hlc)) {
        continue;
      }
      taskEntityOpsDesc.push(op);
    }
  }

  const pageOps: Op[] = taskEntityOpsDesc.slice(0, limit);
  if (pageOps.length > 0 && taskEntityOpsDesc.length > limit) {
    const lastGrp = pageOps[pageOps.length - 1]!.grp;
    const lastHlc = pageOps[pageOps.length - 1]!.hlc;
    for (let i = limit; i < taskEntityOpsDesc.length; i++) {
      const op = taskEntityOpsDesc[i]!;
      if (op.grp === lastGrp && op.hlc < lastHlc) {
        pageOps.push(op);
      }
    }
  }

  const earliestHlc = pageOps.length > 0 ? pageOps[pageOps.length - 1]!.hlc : null;
  let earlierHlc: string | null = null;
  if (earliestHlc !== null) {
    const hasEarlier = taskEntityOpsDesc.some((op) => op.hlc < earliestHlc);
    earlierHlc = hasEarlier ? earliestHlc : null;
  }

  const groupOrder: string[] = [];
  const grouped = new Map<string, Op[]>();
  for (const op of pageOps) {
    let list = grouped.get(op.grp);
    if (!list) {
      list = [];
      grouped.set(op.grp, list);
      groupOrder.push(op.grp);
    }
    list.push(op);
  }

  const dayOrder: LocalDay[] = [];
  const groupsByDay = new Map<LocalDay, AuditGroup[]>();

  for (const grp of groupOrder) {
    const descOps = grouped.get(grp);
    if (!descOps || descOps.length === 0) continue;
    const ascOps = [...descOps].reverse();
    const first = ascOps[0]!;
    const parsedHlc = parseHLC(first.hlc);
    const at = new Date(parsedHlc ? parsedHlc.timestampMs : 0);
    const day = dayFromDate(at);

    const taskOrder: string[] = [];
    const byTask = new Map<string, Op[]>();
    for (const op of ascOps) {
      const tid = op.entity_id.toLowerCase();
      let list = byTask.get(tid);
      if (!list) {
        list = [];
        byTask.set(tid, list);
        taskOrder.push(tid);
      }
      list.push(op);
    }

    const entries: AuditEntry[] = [];
    for (const tid of taskOrder) {
      const taskOps = byTask.get(tid);
      const task = tasksById.get(tid);
      if (!taskOps || !task) continue;
      entries.push({
        taskId: tid,
        num: task.num,
        text: task.text,
        gone: task.status === 'void',
        did: didLabel(primaryOpKind(taskOps)),
        fields: buildFieldChanges(taskOps),
      });
    }

    const auditGroup: AuditGroup = {
      grp,
      hlc: first.hlc,
      at,
      by: byLabel(first.source),
      deviceId: first.device_id,
      undone: isGroupUndone(grp),
      entries,
    };

    let dayBucket = groupsByDay.get(day);
    if (!dayBucket) {
      dayBucket = [];
      groupsByDay.set(day, dayBucket);
      dayOrder.push(day);
    }
    dayBucket.push(auditGroup);
  }

  return {
    days: dayOrder.map((day) => ({ day, groups: groupsByDay.get(day) ?? [] })),
    beforeHlc,
    earlierHlc,
  };
}
