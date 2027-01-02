import { describe, expect, it } from 'vitest';
import { FixedClock, parseDay } from '../src/core/clock.js';
import {
  HLCGenerator,
  HLC_MAX_FUTURE_SKEW_MS,
  repeatTaskId,
} from '../src/core/hlc.js';
import { type Op, canonicalJSON } from '../src/core/op.js';
import { SafeError } from '../src/core/safe.js';
import { replayAll } from '../src/core/tasks/reducer.js';
import { MonoStore } from '../src/core/tasks/store.js';

const DEV_A = 'aaaaaaaaaaaaaaaa';
const DEV_B = 'bbbbbbbbbbbbbbbb';

function syncPair(a: MonoStore, b: MonoStore): void {
  const opsA = a.allOps();
  const opsB = b.allOps();
  a.applyRemoteOps(opsB);
  b.applyRemoteOps(opsA);
}

function deterministicShuffle<T>(items: readonly T[], seed: number): T[] {
  const copy = [...items];
  let s = seed >>> 0;
  for (let i = copy.length - 1; i > 0; i--) {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
    const j = s % (i + 1);
    const tmp = copy[i]!;
    copy[i] = copy[j]!;
    copy[j] = tmp;
  }
  return copy;
}

describe('CRDT / LWW multi-device merge convergence', () => {
  it('merges concurrent field edits, tags, and per-step OR-Map ops without clobbering', () => {
    const clock = new FixedClock('2026-04-15', '2026-04-15T10:00:00Z');
    const mac = new MonoStore({ clock, deviceId: DEV_A });
    const phone = new MonoStore({ clock, deviceId: DEV_B });

    const { taskId } = mac.add({
      text: 'Prepare release',
      in_today: true,
      tags: ['work'],
      steps: [
        { id: 'step-1', text: 'Run tests', done: false },
        { id: 'step-2', text: 'Write changelog', done: false },
      ],
    });
    syncPair(mac, phone);

    // Offline concurrent edits on Mac and iPhone:
    // Mac renames step-1, ticks step-1, adds tag #ops, sets deadline.
    mac.editStep(taskId, 'step-1', 'Run full Vitest suite');
    mac.toggleStep(taskId, 'step-1');
    mac.editLine(taskId, 'Prepare release >today >2026-04-20 #work #ops');

    // Phone ticks step-2, adds step-3, adds tag #mobile, edits title.
    phone.toggleStep(taskId, 'step-2');
    const { stepId: step3Id } = phone.addStep(taskId, 'Tag release');
    phone.editLine(taskId, 'Prepare v1 release >today #work #mobile');

    syncPair(mac, phone);

    expect(mac.sound()).toBe(true);
    expect(phone.sound()).toBe(true);
    expect(mac.allTasks(true)).toEqual(phone.allTasks(true));

    const merged = mac.getTask(taskId);
    expect(merged.deadline).toBe('2026-04-20');
    expect(merged.text).toBe('Prepare v1 release');
    // LWW-Element-Set keeps both concurrent tags sorted alphabetically!
    expect(merged.tags).toEqual(['mobile', 'ops', 'work']);
    // Per-step OR-Map preserves step-1 rename+tick, step-2 tick, and step-3 addition!
    expect(merged.steps).toEqual([
      { id: 'step-1', text: 'Run full Vitest suite', done: true },
      { id: 'step-2', text: 'Write changelog', done: true },
      { id: step3Id, text: 'Tag release', done: false },
    ]);

    // Permutation invariance: shuffling all ops produces bit-identical state.
    const allOps = mac.allOps();
    const baseline = replayAll(allOps);
    for (const seed of [1, 2, 3, 42, 99]) {
      const shuffled = replayAll(deterministicShuffle(allOps, seed));
      expect(canonicalJSON([...shuffled.tasks.values()])).toBe(
        canonicalJSON([...baseline.tasks.values()]),
      );
      expect(canonicalJSON([...shuffled.seenDays].sort())).toBe(
        canonicalJSON([...baseline.seenDays].sort()),
      );
      expect(canonicalJSON(shuffled.settings)).toBe(canonicalJSON(baseline.settings));
    }
  });

  it('protects offline user touch against stale automatic drift in BOTH HLC orders', () => {
    const baseClock = new FixedClock('2026-04-15', '2026-04-15T09:00:00Z');

    // Case 1: Touch has EARLIER HLC than Drift (guarded expected_touched_on blocks drift).
    const mac1 = new MonoStore({ clock: baseClock, deviceId: DEV_A });
    const phone1 = new MonoStore({ clock: baseClock.advanceMs(5000), deviceId: DEV_B });
    for (let i = -7; i <= 0; i++) {
      mac1.recordSeen(baseClock.advanceDays(i).today());
    }
    const { taskId: t1 } = mac1.add({
      text: 'Important task',
      in_today: true,
      touched_on: baseClock.advanceDays(-7).today(),
    });
    syncPair(mac1, phone1);

    mac1.act(t1, 'today'); // earlier HLC: updates touched_on = 2026-04-15 & placement in_today = true
    phone1.drift(); // later HLC: expected_touched_on = 2026-04-08 (stale!)
    syncPair(mac1, phone1);

    expect(mac1.getTask(t1).in_today).toBe(true);
    expect(mac1.getTask(t1).left_on).toBeNull();
    expect(phone1.getTask(t1)).toEqual(mac1.getTask(t1));

    // Case 2: Drift has EARLIER HLC than Touch (touch re-emits placement = {in_today: true, left_on: null}).
    const mac2 = new MonoStore({ clock: baseClock.advanceMs(5000), deviceId: DEV_A });
    const phone2 = new MonoStore({ clock: baseClock, deviceId: DEV_B });
    for (let i = -7; i <= 0; i++) {
      phone2.recordSeen(baseClock.advanceDays(i).today());
    }
    const { taskId: t2 } = phone2.add({
      text: 'Important task 2',
      in_today: true,
      touched_on: baseClock.advanceDays(-7).today(),
    });
    syncPair(mac2, phone2);

    phone2.drift(); // earlier HLC
    mac2.addStep(t2, 'Fresh step'); // later HLC: touches task & re-asserts in_today = true
    syncPair(mac2, phone2);

    expect(mac2.getTask(t2).in_today).toBe(true);
    expect(mac2.getTask(t2).left_on).toBeNull();
    expect(phone2.getTask(t2)).toEqual(mac2.getTask(t2));
  });

  it('converges offline double-closed repeating tasks with deterministic UUIDv5 IDs & zero duplicate steps', () => {
    const clock = new FixedClock('2026-04-15', '2026-04-15T09:00:00Z');
    const mac = new MonoStore({ clock, deviceId: DEV_A });
    const phone = new MonoStore({ clock, deviceId: DEV_B });

    const { taskId } = mac.add({
      text: 'Water plants',
      deadline: parseDay('2026-04-15'),
      repeat: { every: 'week', weekday: 2 },
      steps: [
        { id: 's1', text: 'Balcony', done: true },
        { id: 's2', text: 'Kitchen', done: true },
      ],
    });
    const series = mac.getTask(taskId).series!;
    syncPair(mac, phone);

    // Both devices close the same occurrence offline!
    const resMac = mac.act(taskId, 'done');
    const resPhone = phone.act(taskId, 'done');
    expect(resMac.followingDay).toBe('2026-04-22');
    expect(resPhone.followingDay).toBe('2026-04-22');

    // Mac ticks step 0 on the spawned successor before syncing!
    const nextId = repeatTaskId(series, parseDay('2026-04-22'));
    const nextSteps = mac.getTask(nextId).steps;
    expect(nextSteps.length).toBe(2);
    mac.toggleStep(nextId, nextSteps[0]!.id);

    syncPair(mac, phone);

    expect(mac.sound()).toBe(true);
    expect(phone.sound()).toBe(true);
    expect(mac.allTasks(true)).toEqual(phone.allTasks(true));

    const openInSeries = mac
      .allTasks(false)
      .filter((t) => t.status === 'open' && t.series === series);
    expect(openInSeries.length).toBe(1);
    expect(openInSeries[0]!.id).toBe(nextId);
    // Zero duplicate steps, and Mac's step tick survived Phone's duplicate rule spawn!
    expect(openInSeries[0]!.steps.length).toBe(2);
    expect(openInSeries[0]!.steps[0]!.done).toBe(true);
    expect(openInSeries[0]!.steps[1]!.done).toBe(false);
  });

  it('voids superseded untouched rule-spawned tasks (anti-zombie) and detaches user-edited rivals', () => {
    const day1 = new FixedClock('2026-04-15', '2026-04-15T09:00:00Z');
    const day10 = new FixedClock('2026-04-24', '2026-04-24T09:00:00Z');

    const mac = new MonoStore({ clock: day1, deviceId: DEV_A });
    const phone = new MonoStore({ clock: day10, deviceId: DEV_B });

    const { taskId } = mac.add({
      text: 'Weekly review',
      deadline: parseDay('2026-04-15'),
      repeat: { every: 'week', weekday: 2 },
    });
    const series = mac.getTask(taskId).series!;
    syncPair(mac, phone);

    // Mac closes on Apr 15 -> spawns Apr 22 (rule-spawned, 0 user ops).
    mac.act(taskId, 'done');
    const apr22Id = repeatTaskId(series, parseDay('2026-04-22'));

    // Phone closes offline on Apr 24 -> skips missed Apr 22 and spawns Apr 29.
    phone.act(taskId, 'done');
    const apr29Id = repeatTaskId(series, parseDay('2026-04-29'));

    syncPair(mac, phone);

    expect(mac.sound()).toBe(true);
    expect(phone.sound()).toBe(true);
    // Untouched Apr 22 task is voided permanently; Apr 29 is the single open series task!
    expect(mac.getTask(apr22Id).status).toBe('void');
    expect(mac.getTask(apr29Id).status).toBe('open');
    expect(mac.getTask(apr29Id).series).toBe(series);

    // Now test user-edited rival detachment:
    const mac2 = new MonoStore({ clock: day1, deviceId: DEV_A });
    const phone2 = new MonoStore({ clock: day10, deviceId: DEV_B });
    const { taskId: t2 } = mac2.add({
      text: 'Pay rent',
      deadline: parseDay('2026-04-15'),
      repeat: { every: 'week', weekday: 2 },
    });
    const series2 = mac2.getTask(t2).series!;
    syncPair(mac2, phone2);

    mac2.act(t2, 'done');
    const rivalId = repeatTaskId(series2, parseDay('2026-04-22'));
    mac2.addStep(rivalId, 'Check bank balance'); // user edit!
    phone2.act(t2, 'done'); // spawns Apr 29

    syncPair(mac2, phone2);
    expect(mac2.sound()).toBe(true);
    const rival = mac2.getTask(rivalId);
    expect(rival.status).toBe('open');
    expect(rival.series).toBeNull();
    expect(rival.repeat).toBeNull();
    expect(rival.steps.length).toBe(1);
  });

  it('reconciles offline tasks.num collisions deterministically and never reuses void nums', () => {
    const clockA = new FixedClock('2026-04-15', '2026-04-15T09:00:00Z');
    const clockB = new FixedClock('2026-04-15', '2026-04-15T09:00:01Z');
    const mac = new MonoStore({ clock: clockA, deviceId: DEV_A });
    const phone = new MonoStore({ clock: clockB, deviceId: DEV_B });

    const { taskId: tMac } = mac.add({ text: 'Created on Mac' });
    const { taskId: tPhone } = phone.add({ text: 'Created on iPhone' });
    expect(mac.getTask(tMac).num).toBe(1);
    expect(phone.getTask(tPhone).num).toBe(1);

    syncPair(mac, phone);

    expect(mac.sound()).toBe(true);
    expect(phone.sound()).toBe(true);
    expect(mac.getTask(tMac).num).toBe(1);
    expect(mac.getTask(tPhone).num).toBe(2);
    expect(phone.getTask(tMac).num).toBe(1);
    expect(phone.getTask(tPhone).num).toBe(2);

    // Undo creation of tMac (voiding num 1) -> next created task gets num 3, never 1!
    mac.undo();
    expect(mac.getTask(tMac).status).toBe('void');
    const { taskId: t3 } = mac.add({ text: 'Third task' });
    expect(mac.getTask(t3).num).toBe(3);
    expect(mac.sound()).toBe(true);
  });

  it('enforces device-scoped undo/redo, clears golden on close, and restores create/next on redo', () => {
    const clock = new FixedClock('2026-04-15', '2026-04-15T09:00:00Z');
    const mac = new MonoStore({ clock, deviceId: DEV_A });
    const phone = new MonoStore({ clock, deviceId: DEV_B });

    const { taskId } = mac.add({
      text: 'Golden repeating',
      in_today: true,
      golden: true,
      deadline: parseDay('2026-04-15'),
      repeat: { every: 'day' },
      tags: ['work'],
      steps: [{ id: 'st1', text: 'First step', done: false }],
    });
    const series = mac.getTask(taskId).series!;

    // Close task -> clears golden and spawns next occurrence in same grp.
    const { followingDay } = mac.act(taskId, 'done');
    expect(followingDay).toBe('2026-04-16');
    expect(mac.getTask(taskId).status).toBe('done');
    expect(mac.getTask(taskId).golden).toBe(false);
    const nextId = repeatTaskId(series, parseDay('2026-04-16'));
    expect(mac.getTask(nextId).status).toBe('open');

    // Sync a remote task from Phone; Mac's undo must still undo Mac's close, NOT Phone's task!
    const { taskId: phoneTask } = phone.add({ text: 'Phone task' });
    syncPair(mac, phone);

    const { undone } = mac.undo();
    expect(undone?.kind).toBe('done');
    expect(mac.getTask(taskId).status).toBe('open');
    expect(mac.getTask(taskId).golden).toBe(true);
    expect(mac.getTask(nextId).status).toBe('void');
    expect(mac.getTask(phoneTask).status).toBe('open');
    expect(mac.redoable()).not.toBeNull();

    // Redo restores the close AND un-voids the spawned next occurrence!
    const { redone } = mac.redo();
    expect(redone?.kind).toBe('done');
    expect(mac.getTask(taskId).status).toBe('done');
    expect(mac.getTask(taskId).golden).toBe(false);
    expect(mac.getTask(nextId).status).toBe('open');
    expect(mac.getTask(nextId).steps.length).toBe(1);
    expect(mac.redoable()).toBeNull();

    // Auto ops (recordSeen / drift) are skipped by undo.
    mac.recordSeen(parseDay('2026-04-15'), 'auto');
    const { undone: u2 } = mac.undo();
    expect(u2?.kind).toBe('done');
    expect(mac.sound()).toBe(true);
  });

  it('syncs settings including reset-to-default and records >24h remote clock-skew warnings', () => {
    const clock = new FixedClock('2026-04-15', '2026-04-15T09:00:00Z');
    const mac = new MonoStore({ clock, deviceId: DEV_A });
    const phone = new MonoStore({ clock, deviceId: DEV_B });

    mac.setSetting('full', 7);
    mac.setSetting('palette', 'gruvbox');
    syncPair(mac, phone);
    expect(phone.settings()).toEqual({ full: 7, life: 7, soon: 7, palette: 'gruvbox' });

    phone.resetSettings();
    syncPair(mac, phone);
    expect(mac.settings()).toEqual({ full: 5, life: 7, soon: 7, palette: 'nord' });

    // Inject a remote op 48h in the future -> accepted, clamped, warning recorded.
    const farFutureGen = new HLCGenerator(DEV_B);
    const farHlc = farFutureGen.next(clock.nowMs() + HLC_MAX_FUTURE_SKEW_MS * 2);
    const skewedOp: Op = {
      hlc: farHlc,
      grp: '11111111-1111-4111-8111-111111111111',
      entity_type: 'seen_day',
      entity_id: '2026-04-17',
      op_kind: 'day.seen',
      field: '',
      payload: '{}',
      prev_payload: null,
      source: 'auto',
      undoes_grp: null,
      device_id: DEV_B,
    };
    const { addedCount } = mac.applyRemoteOps([skewedOp]);
    expect(addedCount).toBe(1);
    expect(mac.seenDays()).toContain('2026-04-17');
    expect(mac.clockSkewWarnings().length).toBe(1);
    expect(mac.clockSkewWarnings()[0]!.remoteDeviceId).toBe(DEV_B);
  });

  it('roundtrips lossless exportSnapshotV2 / restoreSnapshotV2 and rejects tampered backups', () => {
    const clock = new FixedClock('2026-04-15', '2026-04-15T09:00:00Z');
    const store = new MonoStore({ clock, deviceId: DEV_A });
    store.openDay();
    const { taskId } = store.addLine('Draft design doc >fri #work');
    store.addLine('- Write overview', { contextTaskId: taskId });
    store.addLine('x Shipped scaffold #ops');
    store.setSetting('life', 14);
    store.dueText(taskId, 'eom');
    expect(store.findTask('#1').id).toBe(taskId);
    expect(store.findTask(taskId.slice(0, 6)).id).toBe(taskId);

    const exported = store.exportSnapshotV2();
    expect(exported.format).toBe('mono-tasks');
    expect(exported.version).toBe(2);

    const restored = MonoStore.restoreSnapshotV2(exported, { clock });
    expect(restored.sound()).toBe(true);
    expect(restored.allTasks(true)).toEqual(store.allTasks(true));
    expect(restored.seenDays()).toEqual(store.seenDays());
    expect(restored.settings()).toEqual(store.settings());

    // Tampered snapshot tasks must be rejected!
    const tampered = {
      ...exported,
      tasks: exported.tasks.map((t) => ({ ...t, text: 'Tampered' })),
    };
    expect(() => MonoStore.restoreSnapshotV2(tampered, { clock })).toThrow(SafeError);
    expect(() => MonoStore.restoreSnapshotV2({ format: 'wrong', version: 1 })).toThrow(
      SafeError,
    );
  });
});
