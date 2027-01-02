import {
  type Clock,
  type LocalDay,
  SystemClock,
  addDays,
  parseDay,
} from '../clock.js';
import { HLCGenerator, randomDeviceId } from '../hlc.js';
import {
  type CreateTaskPayload,
  type Op,
  type OpSource,
  type TagPayload,
  canonicalJSON,
} from '../op.js';
import type { Step, TaskSource, TaskStatus } from './model.js';
import { parseRepeat } from './repeat.js';
import { MonoStore } from './store.js';

/** Canary leak markers planted in Demo Mode & leak tests (must never appear in SafeError, diagnostics, or sync metadata). */
export const LEAK_TEXT_MARKER = 'mzqleaktext';
export const LEAK_TAG_MARKER = 'mzqleaktag';
export const LEAK_STEP_MARKER = 'mzqleakstep';
export const LEAK_VALUE_MARKER = 'mzqleakvalue';

export const LEAK_MARKERS: readonly string[] = [
  LEAK_TEXT_MARKER,
  LEAK_TAG_MARKER,
  LEAK_STEP_MARKER,
  LEAK_VALUE_MARKER,
] as const;

/** Default fixed reference day for deterministic demo tests. */
export const DEMO_REFERENCE_DAY: LocalDay = parseDay('2026-04-15');

const VERBS: readonly string[] = [
  'Renew',
  'Book',
  'Call about',
  'Order',
  'Return',
  'Review',
  'Draft',
  'Send',
  'Fix',
  'Plan',
  'Check',
  'Update',
];

const THINGS: ReadonlyArray<readonly [string, readonly string[]]> = [
  ['the vendor contract', ['work']],
  ['the quarterly summary', ['work']],
  ['the budget sheet', ['work', 'money']],
  ['the meeting room', ['work']],
  ['the onboarding guide', ['work']],
  ['the expense report', ['work', 'money']],
  ['the review slides', ['work']],
  ['the open ticket', ['work']],
  ['the car registration', ['personal']],
  ['the dentist visit', ['personal']],
  ['the leaking tap', ['personal']],
  ['the printer ink', ['personal']],
  ['the library books', ['personal']],
  ['the gutters', ['personal']],
  ['the birthday card', ['personal']],
  ['the passport', ['personal']],
];

const REPEATING_SPECS: ReadonlyArray<readonly [string, readonly string[], string]> = [
  ['Stretch for ten minutes', ['personal'], 'every day'],
  ['Take out the bins', ['personal'], 'every week'],
  ['Send the weekly update', ['work'], 'every week on Friday'],
  ['Check the smoke alarm', ['personal'], 'every month'],
  ['Pay the electricity bill', ['personal', 'money'], 'every month on the 1st'],
  ['Renew the travel card', ['personal'], 'every year'],
  ['Book the boiler service', ['personal'], 'every March'],
];

const EARLIER_DONE_SPECS: ReadonlyArray<readonly [string, readonly string[], number]> = [
  ['Ship the copy for the pricing page', ['work'], 1],
  ['Take the bike in for a service', ['personal'], 1],
  ['Send the November invoice', ['work'], 1],
  ['Buy a birthday card for Wren', ['personal'], 1],
  ['Merge the logging clean-up', ['work'], 2],
  ['Return the library books', ['personal'], 2],
  ['Answer the security questionnaire', ['work'], 2],
  ['Debrief on the designer interview', ['work', 'hiring'], 3],
  ['Defrost the freezer', ['personal'], 3],
  ['Close out the December budget', ['work', 'money'], 4],
  ['Pick up the dry cleaning', ['personal'], 4],
  ['Rotate the API keys', ['work'], 4],
  ['Fix the dripping tap', ['personal'], 6],
  ['Plan the week', ['work'], 7],
  ['Book the train to the coast', ['personal'], 7],
  ['Archive last year’s projects', ['work'], 10],
  ['Renew the parking permit', ['personal'], 12],
];

const MASK64 = 0xffff_ffff_ffff_ffffn;

class SplitMix64 {
  private state: bigint;

  constructor(seed: bigint) {
    this.state = seed & MASK64;
  }

  next(): bigint {
    this.state = (this.state + 0x9e37_79b9_7f4a_7c15n) & MASK64;
    let z = this.state;
    z = ((z ^ (z >> 30n)) * 0xbf58_476d_1ce4_e5b9n) & MASK64;
    z = ((z ^ (z >> 27n)) * 0x94d0_49bb_1331_11ebn) & MASK64;
    return (z ^ (z >> 31n)) & MASK64;
  }

  nextInt(upperBound: number): number {
    return Number(this.next() % BigInt(upperBound));
  }
}

function deterministicUuid(rng: SplitMix64): string {
  const hi = rng.next();
  const lo = rng.next();
  const bytes = new Uint8Array(16);
  for (let i = 0; i < 8; i++) {
    bytes[i] = Number((hi >> BigInt((7 - i) * 8)) & 0xffn);
    bytes[i + 8] = Number((lo >> BigInt((7 - i) * 8)) & 0xffn);
  }
  bytes[6] = (bytes[6]! & 0x0f) | 0x40;
  bytes[8] = (bytes[8]! & 0x3f) | 0x80;
  let hex = '';
  for (let i = 0; i < 16; i++) {
    hex += bytes[i]!.toString(16).padStart(2, '0');
  }
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20, 32)}`;
}

function deterministicStepId(rng: SplitMix64): string {
  const val = rng.next() & 0xff_ffff_ffffn;
  return val.toString(16).padStart(10, '0').slice(0, 10);
}

/**
 * Seeds a fresh `MonoStore` with a complete invented dataset covering all task shapes
 * (Today, Maybe, Golden Tickets, approaching/overdue deadlines, all 7 repeat rules,
 * steps, tags, moved counts, auto-drift, done/dropped/void, undo/redo) and all 4 canary
 * leak markers. Nothing here comes from real owner data.
 */
export function seedDemoStore(clock?: Clock, deviceId?: string): MonoStore {
  const effectiveClock = clock ?? new SystemClock();
  const devId = deviceId ?? randomDeviceId();
  const store = new MonoStore({ clock: effectiveClock, deviceId: devId });
  const today = effectiveClock.today();
  const rng = new SplitMix64(1n);

  const day = (ahead: number): LocalDay => addDays(today, ahead);

  // 1) Record 14 seen days up to `today` so ageing and drift show immediately.
  for (let offset = -13; offset <= 0; offset++) {
    store.recordSeen(day(offset), 'auto');
  }

  // 2) Historical / bulk-imported backlog, drifted-earlier, and done-earlier tasks.
  const historicalOps: Op[] = [];
  const baseMs = Math.max(1_000_000, effectiveClock.nowMs() - 60_000);
  const hlcGen = new HLCGenerator(store.deviceId);
  let nextNum = 1;

  const appendHistoricalTask = (spec: {
    text: string;
    tags: readonly string[];
    status?: TaskStatus;
    in_today?: boolean;
    deadline?: LocalDay | null;
    touched_on: LocalDay;
    left_on?: LocalDay | null;
    closed_on?: LocalDay | null;
    taskSource?: TaskSource;
    opSource?: OpSource;
    grp?: string;
  }): void => {
    const tid = deterministicUuid(rng);
    const grp = spec.grp ?? deterministicUuid(rng);
    const opSource = spec.opSource ?? 'user:web';
    const payload: CreateTaskPayload = {
      num: nextNum++,
      text: spec.text,
      lifecycle: {
        status: spec.status ?? 'open',
        closed_on: spec.closed_on ?? null,
      },
      placement: {
        in_today: spec.in_today ?? false,
        left_on: spec.left_on ?? null,
      },
      deadline: spec.deadline ?? null,
      recurrence: { repeat: null, series: null },
      golden: false,
      touched_on: spec.touched_on,
      source: spec.taskSource ?? 'manual',
    };

    historicalOps.push({
      hlc: hlcGen.next(baseMs),
      grp,
      entity_type: 'task',
      entity_id: tid,
      op_kind: 'create',
      field: '',
      payload: canonicalJSON(payload),
      prev_payload: null,
      source: opSource,
      undoes_grp: null,
      device_id: store.deviceId,
    });

    const uniqueTags = [...new Set(spec.tags.map((t) => t.toLowerCase()))].sort();
    for (const tag of uniqueTags) {
      historicalOps.push({
        hlc: hlcGen.next(baseMs),
        grp,
        entity_type: 'tag',
        entity_id: tid,
        op_kind: 'tag.add',
        field: tag,
        payload: canonicalJSON({ present: true } satisfies TagPayload),
        prev_payload: null,
        source: opSource,
        undoes_grp: null,
        device_id: store.deviceId,
      });
    }
  };

  const importGrp = deterministicUuid(rng);
  for (let i = 0; i < 18; i++) {
    const [thing, tags] = THINGS[rng.nextInt(THINGS.length)]!;
    const verb = VERBS[rng.nextInt(VERBS.length)]!;
    const ago = 12 + rng.nextInt(79);
    appendHistoricalTask({
      text: `${verb} ${thing}`,
      tags,
      touched_on: day(-ago),
      taskSource: 'import',
      opSource: 'import',
      grp: importGrp,
    });
  }
  appendHistoricalTask({
    text: 'Read the [[onboarding guide]] and [the form](https://example.com/form)',
    tags: ['work'],
    touched_on: day(-10),
    taskSource: 'import',
    opSource: 'import',
    grp: importGrp,
  });
  appendHistoricalTask({
    text: 'Chase the missing invoice',
    tags: ['work'],
    touched_on: day(-10),
    taskSource: 'import',
    opSource: 'import',
    grp: importGrp,
  });
  appendHistoricalTask({
    text: 'Chase the missing invoice',
    tags: ['work'],
    touched_on: day(-10),
    taskSource: 'import',
    opSource: 'import',
    grp: importGrp,
  });

  // Drifted-earlier tasks (including LEAK_TAG_MARKER).
  appendHistoricalTask({
    text: 'Sort the photo backlog',
    tags: ['personal', LEAK_TAG_MARKER],
    touched_on: today,
    left_on: today,
  });
  appendHistoricalTask({
    text: 'Decide on the standing desk',
    tags: ['personal'],
    touched_on: day(-9),
    left_on: day(-9),
  });

  // Done earlier across the last 12 days.
  for (const [text, tags, ago] of EARLIER_DONE_SPECS) {
    const doneDay = day(-ago);
    appendHistoricalTask({
      text,
      tags,
      status: 'done',
      touched_on: doneDay,
      closed_on: doneDay,
    });
  }

  store.applyRemoteOps(historicalOps);

  const makeSteps = (items: readonly string[]): Step[] =>
    items.map((raw) => {
      const done = raw.startsWith('+ ');
      const text = done ? raw.slice(2) : raw;
      return { id: deterministicStepId(rng), text, done };
    });

  // 3) Golden Tickets & steps (planting LEAK_TEXT_MARKER and LEAK_STEP_MARKER).
  store.add({
    text: `Write the Q1 plan for the ${LEAK_TEXT_MARKER} team`,
    in_today: true,
    tags: ['work'],
    steps: makeSteps([
      '+ Pull last quarter’s numbers',
      `+ List what slipped (${LEAK_STEP_MARKER})`,
      'Draft the three bets',
      'Cost each bet in weeks',
      'Send it to Odile for a read',
    ]),
    touched_on: today,
    golden: true,
    taskId: deterministicUuid(rng),
  });
  store.add({
    text: 'Prepare the slides for the design review',
    in_today: false,
    deadline: day(2),
    tags: ['work'],
    steps: makeSteps([
      '+ Outline',
      'Screenshots of the new flow',
      'A dry run with Tobias',
    ]),
    touched_on: today,
    golden: true,
    taskId: deterministicUuid(rng),
  });

  // 4) Aged Today tasks leaving for Maybe (6, 5, and 3 days).
  store.add({
    text: 'Book the dentist',
    in_today: true,
    tags: ['personal'],
    touched_on: day(-6),
    taskId: deterministicUuid(rng),
  });
  store.add({
    text: 'Send the signed lease back to the agency',
    in_today: true,
    tags: ['personal'],
    touched_on: day(-5),
    taskId: deterministicUuid(rng),
  });
  store.add({
    text: 'Read Imogen’s draft of the onboarding guide',
    in_today: true,
    tags: ['work'],
    touched_on: day(-3),
    taskId: deterministicUuid(rng),
  });

  // 5) Overdue, near, and upcoming deadlines.
  store.add({
    text: 'Prepare the board pack',
    in_today: false,
    deadline: day(-1),
    tags: ['work'],
    touched_on: day(-2),
    taskId: deterministicUuid(rng),
  });
  store.add({
    text: 'Cancel the gym trial before it bills',
    in_today: true,
    deadline: day(2),
    tags: ['personal', 'money'],
    touched_on: day(-2),
    taskId: deterministicUuid(rng),
  });
  store.add({
    text: 'Claim the conference tickets on expenses',
    deadline: day(3),
    tags: ['work', 'money'],
    touched_on: today,
    taskId: deterministicUuid(rng),
  });
  store.add({
    text: 'Renew the car insurance',
    deadline: day(3),
    tags: ['personal', 'money'],
    touched_on: today,
    taskId: deterministicUuid(rng),
  });
  store.add({
    text: 'Pay the quarterly tax estimate',
    deadline: day(7),
    tags: ['personal', 'money'],
    touched_on: today,
    taskId: deterministicUuid(rng),
  });

  // 6) Came up today (repeating) & Today task with steps.
  store.add({
    text: 'Water the balcony plants',
    deadline: today,
    tags: ['personal'],
    repeat: parseRepeat('every week', today),
    touched_on: day(-7),
    taskId: deterministicUuid(rng),
  });
  store.add({
    text: 'Fix the checkout test that fails one run in ten',
    in_today: true,
    tags: ['work'],
    steps: makeSteps([
      'Make it fail on my machine',
      'Find the commit that started it',
    ]),
    touched_on: today,
    taskId: deterministicUuid(rng),
  });

  // 7) Future deadlines in Maybe.
  store.add({
    text: 'Call the bank about the card limit',
    deadline: day(1),
    tags: ['personal'],
    touched_on: today,
    taskId: deterministicUuid(rng),
  });
  store.add({
    text: 'Reply to the landlord about the boiler',
    deadline: day(1),
    tags: ['personal'],
    touched_on: today,
    taskId: deterministicUuid(rng),
  });
  store.add({
    text: 'One-to-one with Tobias: bring the hiring plan',
    deadline: day(4),
    tags: ['work', 'hiring'],
    touched_on: today,
    taskId: deterministicUuid(rng),
  });
  store.add({
    text: 'Book flights for the March offsite',
    deadline: day(12),
    tags: ['work'],
    touched_on: today,
    taskId: deterministicUuid(rng),
  });
  store.add({
    text: 'Get passport photos taken',
    deadline: day(18),
    tags: ['personal'],
    touched_on: today,
    taskId: deterministicUuid(rng),
  });
  store.add({
    text: 'Renew the domain name',
    deadline: day(45),
    tags: ['work'],
    touched_on: today,
    taskId: deterministicUuid(rng),
  });

  // 8) All 7 repeat rules: one closed occurrence (`done`) and its open successor (`next`).
  for (const [text, tags, ruleText] of REPEATING_SPECS) {
    const dl = day(-1);
    const rule = parseRepeat(ruleText, dl);
    const { taskId } = store.add({
      text,
      deadline: dl,
      tags,
      repeat: rule,
      touched_on: today,
      taskId: deterministicUuid(rng),
    });
    store.act(taskId, 'done');
  }

  // 9) Undated Maybe task planting LEAK_VALUE_MARKER canary.
  store.add({
    text: `Learn window functions well enough to stop looking them up (${LEAK_VALUE_MARKER})`,
    tags: ['work'],
    touched_on: today,
    taskId: deterministicUuid(rng),
  });

  // 10) Done today & dropped tasks.
  store.add({
    text: 'Post the stand-up notes',
    tags: ['work'],
    touched_on: today,
    done: true,
    taskId: deterministicUuid(rng),
  });
  store.add({
    text: 'Order printer ink',
    tags: ['personal'],
    touched_on: today,
    done: true,
    taskId: deterministicUuid(rng),
  });
  const { taskId: spiceId } = store.add({
    text: 'Alphabetise the spice rack',
    tags: ['personal'],
    touched_on: today,
    taskId: deterministicUuid(rng),
  });
  store.act(spiceId, 'drop');

  // 11) Step undo/redo exercise + moved-4x task + auto-drift + void (undone create).
  const { taskId: auditId } = store.add({
    text: 'Audit the backup script',
    in_today: true,
    tags: ['work', 'ops'],
    touched_on: today,
    taskId: deterministicUuid(rng),
  });
  const { stepId: s1 } = store.addStep(
    auditId,
    'Check cron schedule',
    'user:web',
    deterministicStepId(rng),
  );
  store.addStep(
    auditId,
    'Verify restore checksums',
    'user:web',
    deterministicStepId(rng),
  );
  store.toggleStep(auditId, s1);
  store.editStep(auditId, s1, '');
  store.undo();
  store.redo();

  const { taskId: movedId } = store.add({
    text: 'Reconcile the travel receipts',
    in_today: true,
    tags: ['work', 'money'],
    touched_on: today,
    taskId: deterministicUuid(rng),
  });
  store.act(movedId, 'park');
  store.act(movedId, 'today');
  store.act(movedId, 'park');
  store.act(movedId, 'today');

  // Auto-drift: create a stale Today task and drift it.
  store.add({
    text: 'Review the draft handbook',
    in_today: true,
    tags: ['work'],
    touched_on: day(-8),
    taskId: deterministicUuid(rng),
  });
  store.drift(today);

  // Void task via standing undo of creation.
  store.add({
    text: 'Temporary scratch item',
    in_today: true,
    tags: ['personal'],
    touched_on: today,
    taskId: deterministicUuid(rng),
  });
  store.undo();

  return store;
}
