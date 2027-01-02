import { describe, expect, it } from 'vitest';
import { FixedClock, type LocalDay, parseDay } from '../src/core/clock.js';
import { formatHLC } from '../src/core/hlc.js';
import {
  type RepeatRule,
  type Step,
  type Task,
  type TaskStatus,
  settingsFromStored,
} from '../src/core/tasks/model.js';
import { DEMO_REFERENCE_DAY, seedDemoStore } from '../src/core/tasks/demo.js';
import { writeLine } from '../src/core/tasks/line.js';
import { MonoStore } from '../src/core/tasks/store.js';
import {
  buildAuditLog,
  buildBubbledUp,
  buildCalendar,
  buildDayView,
  buildRemarks,
  formatHumanDate,
  hasArrivedDeadline,
  isUp,
  partitionTasks,
  placeOf,
  searchTasks,
  taskAge,
  taskPressure,
  taskRow,
} from '../src/core/tasks/views.js';
import demoV1 from './fixtures/demo_v1_export.json' with { type: 'json' };
import parity from './fixtures/parity_vectors.json' with { type: 'json' };

interface ExportTask {
  id: string;
  num: number;
  text: string;
  status: TaskStatus;
  in_today: boolean;
  deadline: string | null;
  repeat: RepeatRule | null;
  series: string | null;
  tags: string[];
  steps: Step[];
  golden: boolean;
  touched_on: string | null;
  left_on: string | null;
  source: string;
  closed_on: string | null;
}

interface ExportChange {
  seq: number;
  at: string;
  task_id: string;
  kind: string;
  source: string;
  grp: string;
  undoes: string | null;
}

function loadDemoFixture(): {
  today: LocalDay;
  tasks: Task[];
  seenDays: LocalDay[];
  settings: ReturnType<typeof settingsFromStored>;
  movedCounts: Map<string, number>;
} {
  const today = parseDay(parity.demo_snapshot.today);
  const changes = demoV1.changes as ExportChange[];

  const createdHlcByTask = new Map<string, string>();
  const doneHlcByTask = new Map<string, string>();
  const reversedBy = new Map<string, Set<string>>();

  for (const ch of changes) {
    if (ch.undoes !== null) {
      let set = reversedBy.get(ch.undoes);
      if (!set) {
        set = new Set();
        reversedBy.set(ch.undoes, set);
      }
      set.add(ch.grp);
    }
  }

  const isUndone = (grp: string): boolean => {
    const undos = reversedBy.get(grp);
    if (!undos) return false;
    for (const u of undos) {
      if (!reversedBy.has(u)) return true;
    }
    return false;
  };

  const moveGrpsByTask = new Map<string, Set<string>>();

  for (const ch of changes) {
    const ms = Date.parse(ch.at);
    const hlc = formatHLC(ms, ch.seq, '0000000000000000');
    const tid = ch.task_id.toLowerCase();

    if (ch.kind === 'create' || ch.kind === 'next') {
      if (!createdHlcByTask.has(tid)) {
        createdHlcByTask.set(tid, hlc);
      }
    }
    if (ch.kind === 'done') {
      doneHlcByTask.set(tid, hlc);
    } else if (ch.kind === 'reopen') {
      doneHlcByTask.delete(tid);
    }

    if ((ch.kind === 'move' || ch.kind === 'park') && !isUndone(ch.grp)) {
      let set = moveGrpsByTask.get(tid);
      if (!set) {
        set = new Set();
        moveGrpsByTask.set(tid, set);
      }
      set.add(ch.grp);
    }
  }

  const rawTasks = demoV1.tasks as ExportTask[];
  const tasks: Task[] = rawTasks.map((t, index) => {
    const id = t.id.toLowerCase();
    const fallbackHlc = formatHLC(
      Date.parse('2026-12-21T09:00:00Z'),
      index,
      '0000000000000000',
    );
    const createdHlc = createdHlcByTask.get(id) ?? fallbackHlc;
    const doneHlc = t.status === 'done' ? (doneHlcByTask.get(id) ?? createdHlc) : null;

    return {
      id,
      num: t.num,
      text: t.text,
      status: t.status,
      in_today: t.in_today,
      deadline: t.deadline ? parseDay(t.deadline) : null,
      repeat: t.repeat,
      series: t.series ? t.series.toLowerCase() : null,
      tags: [...t.tags],
      steps: t.steps.map((s) => ({ ...s })),
      golden: t.golden,
      touched_on: t.touched_on ? parseDay(t.touched_on) : null,
      left_on: t.left_on ? parseDay(t.left_on) : null,
      source: t.source,
      closed_on: t.closed_on ? parseDay(t.closed_on) : null,
      created_hlc: createdHlc,
      done_hlc: doneHlc,
    };
  });

  const seenDays = (demoV1.seen_days as string[]).map(parseDay);
  const settings = settingsFromStored(demoV1.settings as Record<string, string>);
  const movedCounts = new Map<string, number>();
  for (const [tid, grps] of moveGrpsByTask) {
    movedCounts.set(tid, grps.size);
  }

  return { today, tasks, seenDays, settings, movedCounts };
}

function toStubs(tasks: readonly Task[]) {
  return tasks.map((t) => ({ id: t.id, num: t.num, text: t.text }));
}

describe('demo_snapshot parity vectors (100% parity)', () => {
  const fixture = loadDemoFixture();
  const snap = parity.demo_snapshot;

  it('matches Places (today, done_today, maybe)', () => {
    const placed = partitionTasks(fixture.tasks, fixture.today, fixture.seenDays);
    expect(toStubs(placed.today)).toEqual(snap.places.today);
    expect(toStubs(placed.doneToday)).toEqual(snap.places.done_today);
    expect(toStubs(placed.maybe)).toEqual(snap.places.maybe);
    expect(placed.past).toEqual([]);
  });

  it('matches all 4 search_queries (*, #work, #money, invoice)', () => {
    for (const [query, expected] of Object.entries(snap.search_queries)) {
      const res = searchTasks(fixture.tasks, fixture.today, fixture.seenDays, query);
      expect(toStubs(res.today)).toEqual(expected.today);
      expect(toStubs(res.doneToday)).toEqual(expected.done_today);
      expect(toStubs(res.maybe)).toEqual(expected.maybe);
      expect(toStubs(res.past)).toEqual(expected.past);
    }
  });

  it('matches all 4 BubbledUp sections', () => {
    const sections = buildBubbledUp(
      fixture.tasks,
      fixture.today,
      fixture.seenDays,
      fixture.settings,
    );
    const actual = sections.map((sec) => ({
      title: sec.title,
      items: sec.items.map((item) => ({
        task_id: item.task.id,
        num: item.task.num,
        text: item.task.text,
        says: item.says,
      })),
    }));
    expect(actual).toEqual(snap.bubbled_up);
  });

  it('matches the 3-week Saturday-start Calendar', () => {
    const cal = buildCalendar(fixture.tasks, fixture.today);
    const serializeWeek = (w: typeof cal.tallWeek) => ({
      title: w.title,
      range_text: w.rangeText,
      is_current: w.isCurrent,
      days: w.days.map((d) => ({
        iso: d.iso,
        number: d.number,
        open_count: d.openCount,
        done_count: d.doneCount,
        hard_count: d.hardCount,
        level: d.level,
        rest_grow: d.restGrow,
        is_today: d.isToday,
        picked: d.picked,
        label: d.label,
      })),
    });

    expect({
      span: cal.span,
      week_starts: cal.weekStarts,
      weekday_letters: cal.weekdayLetters,
      prev_week: serializeWeek(cal.prevWeek),
      tall_week: serializeWeek(cal.tallWeek),
      next_week: serializeWeek(cal.nextWeek),
    }).toEqual(snap.calendar);
  });

  it('matches all 21 key_tasks (place, age, pressure, moved, deadline_in, line_text, remarks)', () => {
    expect(snap.key_tasks.length).toBe(21);
    const byId = new Map(fixture.tasks.map((t) => [t.id, t]));

    for (const expected of snap.key_tasks) {
      const task = byId.get(expected.task_id);
      expect(task, `missing task ${expected.role}`).toBeDefined();
      if (!task) continue;

      const moved = fixture.movedCounts.get(task.id) ?? 0;
      const row = taskRow(task, fixture.today, fixture.seenDays, moved);
      const remarks = buildRemarks(row, fixture.today, fixture.settings);

      expect(task.num).toBe(expected.num);
      expect(task.text).toBe(expected.text);
      expect(task.status).toBe(expected.status);
      expect(placeOf(task, fixture.today)).toBe(expected.place);
      expect(isUp(task, fixture.today)).toBe(expected.is_up);
      expect(hasArrivedDeadline(task, fixture.today)).toBe(expected.has_arrived_deadline);
      expect(taskAge(task, fixture.today, fixture.seenDays)).toBe(expected.age);
      expect(taskPressure(task, fixture.today, fixture.seenDays)).toBe(expected.pressure);
      expect(row.moved).toBe(expected.moved);
      expect(row.deadline_in).toBe(expected.deadline_in);
      expect(writeLine(task, fixture.today)).toBe(expected.line_text);
      expect(remarks).toEqual(expected.remarks);
    }
  });
});

describe('DayView, AuditLog, formatHumanDate, and MonoDemo', () => {
  it('builds DayView and formats human dates', () => {
    const clock = new FixedClock(DEMO_REFERENCE_DAY);
    const store = seedDemoStore(clock);
    expect(store.sound()).toBe(true);

    const tasks = store.allTasks(false);
    const dayView = buildDayView(tasks, DEMO_REFERENCE_DAY);
    expect(dayView.day).toBe(DEMO_REFERENCE_DAY);
    expect(dayView.deadlines.length).toBeGreaterThan(0);
    expect(dayView.done.length).toBeGreaterThan(0);

    expect(formatHumanDate(parseDay('2026-12-21'))).toBe('Monday 21 December');
    expect(formatHumanDate(parseDay('2026-12-21'), parseDay('2026-12-21'))).toBe('today');
    expect(formatHumanDate(parseDay('2026-12-22'), parseDay('2026-12-21'))).toBe('tomorrow');
    expect(formatHumanDate(parseDay('2026-12-20'), parseDay('2026-12-21'))).toBe('yesterday');
  });

  it('builds paginated AuditLog and collapses no-op duplicate drifts', () => {
    const clock = new FixedClock('2026-04-15', '2026-04-15T10:00:00Z');
    const devA = '1111111111111111';
    const devB = '2222222222222222';
    const storeA = new MonoStore({ clock, deviceId: devA });
    const storeB = new MonoStore({ clock, deviceId: devB });

    // Record 7 seen days so a stale Today task drifts.
    for (let i = -7; i <= 0; i++) {
      storeA.recordSeen(clock.advanceDays(i).today());
    }
    const { taskId, ops: addOps } = storeA.add({
      text: 'Old today task',
      in_today: true,
      touched_on: clock.advanceDays(-7).today(),
    });
    storeB.applyRemoteOps(storeA.allOps());

    // Both devices independently drift the same task offline.
    const driftA = storeA.drift();
    const driftB = storeB.drift();
    expect(driftA.driftedIds).toEqual([taskId]);
    expect(driftB.driftedIds).toEqual([taskId]);

    storeA.applyRemoteOps(driftB.ops);
    expect(storeA.sound()).toBe(true);

    // Audit log should collapse the duplicate no-op drift to a single drift group.
    const page = buildAuditLog(storeA);
    const driftGroups = page.days.flatMap((d) =>
      d.groups.filter((g) => g.entries.some((e) => e.did === 'went to maybe')),
    );
    expect(driftGroups.length).toBe(1);

    // Test pagination cursor when limit is small.
    const smallPage = buildAuditLog(storeA, { limit: 1 });
    expect(smallPage.days.length).toBeGreaterThan(0);
    expect(smallPage.earlierHlc).not.toBeNull();
    expect(addOps.length).toBe(1);
  });
});
