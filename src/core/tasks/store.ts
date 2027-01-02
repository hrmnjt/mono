import { type Clock, type LocalDay, SystemClock, isValidDay } from '../clock.js';
import {
  type HLCClockSkewWarning,
  HLCGenerator,
  compareHLC,
  isValidDeviceId,
  parseHLC,
  randomDeviceId,
  repeatStepId,
  repeatTaskId,
  uuidV4,
} from '../hlc.js';
import {
  type CreateTaskPayload,
  type DriftPayload,
  type LifecyclePayload,
  type Op,
  type OpKind,
  type OpSource,
  type PlacementPayload,
  type RecurrencePayload,
  type SettingPayload,
  type StepAddPayload,
  type StepDeletePayload,
  type StepDonePayload,
  type TagPayload,
  type TaskField,
  canonicalJSON,
  validateOpSize,
} from '../op.js';
import { SafeError, safeTask } from '../safe.js';
import { readAddLine, readDue, readLine } from './line.js';
import {
  type Palette,
  type RepeatRule,
  SETTING_STOPS,
  type SettingKey,
  type Settings,
  type Step,
  type Task,
  type TaskSource,
  isClosedStatus,
  normalizeRepeatRule,
  parsePalette,
  settingsFromStored,
  snapSetting,
} from './model.js';
import { type MaterializedState, replayAll } from './reducer.js';
import { nextAfter, normalizeSpaces } from './repeat.js';

/** Action performed on a single task via `MonoStore.act(...)`. */
export type TaskAction =
  | 'done'
  | 'drop'
  | 'reopen'
  | 'park'
  | 'today'
  | 'golden'
  | 'due';

/** Input fields for `MonoStore.add(...)`. */
export interface AddTaskInput {
  text: string;
  in_today?: boolean;
  deadline?: LocalDay | null;
  tags?: readonly string[];
  repeat?: RepeatRule | null;
  steps?: readonly Step[];
  touched_on?: LocalDay | null;
  golden?: boolean;
  done?: boolean;
  taskSource?: TaskSource;
  taskId?: string;
}

/** Summary of an undone or redone user decision. */
export interface UndoneDecision {
  kind: string;
  taskCount: number;
  firstTaskId: string;
}

/** Lossless JSON v2 export/restore format (`mono-tasks` version 2). */
export interface MonoExportV2 {
  format: 'mono-tasks';
  version: 2;
  exported: string;
  ops: Op[];
  tasks: Task[];
  seen_days: LocalDay[];
  settings: Record<string, string>;
}

export interface MonoStoreOptions {
  clock?: Clock;
  deviceId?: string;
  initialOps?: readonly Op[];
}

export interface ActOptions {
  source?: OpSource;
  on?: LocalDay | null;
  repeatRule?: RepeatRule | null;
  clearDeadline?: boolean;
}

export interface AddLineOptions {
  source?: OpSource;
  defaultTags?: readonly string[];
  contextTaskId?: string | null;
}

function cleanTags(tags: readonly string[]): string[] {
  const seen = new Set<string>();
  for (const raw of tags) {
    const t = raw.trim().toLowerCase();
    if (t) seen.add(t);
  }
  return [...seen].sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
}

function repeatRulesEqual(a: RepeatRule | null, b: RepeatRule | null): boolean {
  if (a === b) return true;
  if (a === null || b === null) return false;
  return canonicalJSON(normalizeRepeatRule(a)) === canonicalJSON(normalizeRepeatRule(b));
}

function cloneTask(t: Task): Task {
  return {
    ...t,
    repeat: t.repeat ? { ...t.repeat } : null,
    tags: [...t.tags],
    steps: t.steps.map((s) => ({ ...s })),
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/**
 * Local-first in-memory op-log store backed by deterministic CRDT/LWW reducers
 * (`replay(ops) == snapshot()`).
 */
export class MonoStore {
  readonly deviceId: string;
  private readonly clock: Clock;
  private readonly hlcGen: HLCGenerator;
  private readonly opsByHlc = new Map<string, Op>();
  private opsSorted: Op[] = [];
  private state: MaterializedState = {
    tasks: new Map(),
    seenDays: new Set(),
    settings: {},
  };
  private readonly skewWarnings: HLCClockSkewWarning[] = [];

  constructor(opts: MonoStoreOptions = {}) {
    this.clock = opts.clock ?? new SystemClock();
    const chosenDeviceId = opts.deviceId ?? randomDeviceId();
    if (!isValidDeviceId(chosenDeviceId)) {
      throw new SafeError('invalid device identifier', { kind: 'invalid_input' });
    }
    this.deviceId = chosenDeviceId;
    this.hlcGen = new HLCGenerator(this.deviceId);

    if (opts.initialOps && opts.initialOps.length > 0) {
      this.applyRemoteOps(opts.initialOps);
    }
  }

  getClock(): Clock {
    return this.clock;
  }

  // MARK: - Core Task Mutations

  /** Adds a new task. Lands in Maybe by default unless `in_today` or `deadline <= today`. */
  add(
    input: AddTaskInput,
    source: OpSource = 'user:web',
  ): { taskId: string; ops: Op[] } {
    const cleanedText = normalizeSpaces(input.text);
    if (!cleanedText) {
      throw new SafeError('a task needs some text', { kind: 'invalid_input' });
    }
    const cleanedTags = cleanTags(input.tags ?? []);
    const today = this.clock.today();
    const done = input.done ?? false;
    const taskId = (input.taskId ?? uuidV4()).toLowerCase();
    const grp = uuidV4();
    const proposedNum = this.nextProposedNum();
    const normalizedRepeat =
      !done && input.repeat ? normalizeRepeatRule(input.repeat) : null;
    const effectiveSeries = normalizedRepeat !== null ? uuidV4() : null;

    const payload: CreateTaskPayload = {
      num: proposedNum,
      text: cleanedText,
      lifecycle: {
        status: done ? 'done' : 'open',
        closed_on: done ? today : null,
      },
      placement: {
        in_today: done ? false : (input.in_today ?? false),
        left_on: null,
      },
      deadline: done ? null : (input.deadline ?? null),
      recurrence: {
        repeat: normalizedRepeat,
        series: effectiveSeries,
      },
      golden: done ? false : (input.golden ?? false),
      touched_on: input.touched_on ?? today,
      source: input.taskSource ?? 'manual',
    };

    const ops: Op[] = [];
    ops.push({
      hlc: this.hlcGen.next(this.clock),
      grp,
      entity_type: 'task',
      entity_id: taskId,
      op_kind: 'create',
      field: '',
      payload: canonicalJSON(payload),
      prev_payload: null,
      source,
      undoes_grp: null,
      device_id: this.deviceId,
    });

    for (const tag of cleanedTags) {
      const tagPayload: TagPayload = { present: true };
      ops.push({
        hlc: this.hlcGen.next(this.clock),
        grp,
        entity_type: 'tag',
        entity_id: taskId,
        op_kind: 'tag.add',
        field: tag,
        payload: canonicalJSON(tagPayload),
        prev_payload: null,
        source,
        undoes_grp: null,
        device_id: this.deviceId,
      });
    }

    for (const step of input.steps ?? []) {
      const stepText = normalizeSpaces(step.text);
      if (!stepText) continue;
      const sid = step.id ? step.id : uuidV4();
      const h = this.hlcGen.next(this.clock);
      const stepPayload: StepAddPayload = {
        text: stepText,
        done: step.done,
        position: h,
      };
      ops.push({
        hlc: h,
        grp,
        entity_type: 'step',
        entity_id: taskId,
        op_kind: 'step.add',
        field: sid,
        payload: canonicalJSON(stepPayload),
        prev_payload: null,
        source,
        undoes_grp: null,
        device_id: this.deviceId,
      });
    }

    this.commitLocalOps(ops);
    return { taskId, ops };
  }

  /**
   * Parses one line typed in the top capture bar (`- step`, `x done`, or plain task)
   * and commits it to the store.
   */
  addLine(
    raw: string,
    opts: AddLineOptions = {},
  ): {
    kind: 'step' | 'done' | 'task';
    taskId: string;
    stepId?: string;
    text: string;
    ops: Op[];
  } {
    const source = opts.source ?? 'user:web';
    const defaultTags = opts.defaultTags ?? [];
    const today = this.clock.today();
    const parsed = readAddLine(raw, today);

    switch (parsed.kind) {
      case 'step': {
        const targetId = opts.contextTaskId;
        if (!targetId) {
          throw new SafeError('there is no task to give a step to', {
            kind: 'invalid_input',
          });
        }
        const { stepId, ops } = this.addStep(targetId, parsed.text, source);
        return { kind: 'step', taskId: targetId.toLowerCase(), stepId, text: parsed.text, ops };
      }

      case 'done': {
        const tags = parsed.line.tags.length > 0 ? parsed.line.tags : defaultTags;
        const { taskId, ops } = this.add(
          {
            text: parsed.line.text,
            in_today: false,
            deadline: null,
            tags,
            repeat: null,
            done: true,
          },
          source,
        );
        return { kind: 'done', taskId, text: parsed.line.text, ops };
      }

      case 'task': {
        const tags = parsed.line.tags.length > 0 ? parsed.line.tags : defaultTags;
        const { taskId, ops } = this.add(
          {
            text: parsed.line.text,
            in_today: parsed.line.in_today,
            deadline: parsed.line.deadline,
            tags,
            repeat: parsed.line.repeat,
            done: false,
          },
          source,
        );
        return { kind: 'task', taskId, text: parsed.line.text, ops };
      }
    }
  }

  /**
   * Performs one decision on one task. Closing a repeating task spawns its deterministic
   * UUIDv5 next occurrence in the same `grp`.
   */
  act(
    taskId: string,
    action: TaskAction,
    opts: ActOptions = {},
  ): { followingDay: LocalDay | null; ops: Op[] } {
    const source = opts.source ?? 'user:web';
    const today = this.clock.today();
    const task = this.getTask(taskId);
    const idStr = task.id;
    const grp = uuidV4();
    const ops: Op[] = [];

    const appendTaskOp = (
      kind: OpKind,
      field: TaskField,
      payload: unknown,
      prevPayload: unknown,
      opSource: OpSource = source,
    ): void => {
      ops.push({
        hlc: this.hlcGen.next(this.clock),
        grp,
        entity_type: 'task',
        entity_id: idStr,
        op_kind: kind,
        field,
        payload: canonicalJSON(payload),
        prev_payload: canonicalJSON(prevPayload),
        source: opSource,
        undoes_grp: null,
        device_id: this.deviceId,
      });
    };

    switch (action) {
      case 'reopen': {
        if (!isClosedStatus(task.status)) {
          throw new SafeError('that task is not closed', {
            kind: 'invalid_input',
            facts: [safeTask(task.id)],
          });
        }
        appendTaskOp(
          'reopen',
          'lifecycle',
          { status: 'open', closed_on: null } satisfies LifecyclePayload,
          { status: task.status, closed_on: task.closed_on } satisfies LifecyclePayload,
        );
        appendTaskOp(
          'reopen',
          'placement',
          { in_today: true, left_on: null } satisfies PlacementPayload,
          { in_today: task.in_today, left_on: task.left_on } satisfies PlacementPayload,
        );
        appendTaskOp('reopen', 'touched_on', today, task.touched_on);

        if (task.series !== null) {
          let hasOtherOpen = false;
          for (const other of this.state.tasks.values()) {
            if (other.id !== idStr && other.status === 'open' && other.series === task.series) {
              hasOtherOpen = true;
              break;
            }
          }
          if (hasOtherOpen) {
            appendTaskOp(
              'reopen',
              'recurrence',
              { repeat: null, series: null } satisfies RecurrencePayload,
              { repeat: task.repeat, series: task.series } satisfies RecurrencePayload,
            );
          }
        }
        this.commitLocalOps(ops);
        return { followingDay: null, ops };
      }

      case 'done':
      case 'drop': {
        if (task.status !== 'open') {
          throw new SafeError('that task is not open', {
            kind: 'invalid_input',
            facts: [safeTask(task.id)],
          });
        }
        const kind: OpKind = action === 'done' ? 'done' : 'drop';
        const nextStatus = action === 'done' ? 'done' : 'dropped';

        appendTaskOp(
          kind,
          'lifecycle',
          { status: nextStatus, closed_on: today } satisfies LifecyclePayload,
          { status: task.status, closed_on: task.closed_on } satisfies LifecyclePayload,
        );

        const prevPlacement: PlacementPayload = {
          in_today: task.in_today,
          left_on: task.left_on,
        };
        const newPlacement: PlacementPayload = {
          in_today: false,
          left_on: task.left_on,
        };
        if (canonicalJSON(prevPlacement) !== canonicalJSON(newPlacement)) {
          appendTaskOp(kind, 'placement', newPlacement, prevPlacement);
        }

        // `done` and `drop` explicitly clear `golden`.
        appendTaskOp(kind, 'golden', false, task.golden);

        let followingDay: LocalDay | null = null;
        if (task.repeat !== null && task.series !== null) {
          const after =
            task.deadline !== null && task.deadline > today ? task.deadline : today;
          const nextDay = nextAfter(task.repeat, after);
          followingDay = nextDay;

          const nextTaskId = repeatTaskId(task.series, nextDay);
          const nextNum = this.nextProposedNum();
          const createPayload: CreateTaskPayload = {
            num: nextNum,
            text: task.text,
            lifecycle: { status: 'open', closed_on: null },
            placement: { in_today: false, left_on: null },
            deadline: nextDay,
            recurrence: { repeat: normalizeRepeatRule(task.repeat), series: task.series },
            golden: false,
            touched_on: today,
            source: 'rule',
          };

          ops.push({
            hlc: this.hlcGen.next(this.clock),
            grp,
            entity_type: 'task',
            entity_id: nextTaskId,
            op_kind: 'next',
            field: '',
            payload: canonicalJSON(createPayload),
            prev_payload: null,
            source: 'rule',
            undoes_grp: null,
            device_id: this.deviceId,
          });

          for (const tag of task.tags) {
            ops.push({
              hlc: this.hlcGen.next(this.clock),
              grp,
              entity_type: 'tag',
              entity_id: nextTaskId,
              op_kind: 'tag.add',
              field: tag,
              payload: canonicalJSON({ present: true } satisfies TagPayload),
              prev_payload: null,
              source: 'rule',
              undoes_grp: null,
              device_id: this.deviceId,
            });
          }

          for (let index = 0; index < task.steps.length; index++) {
            const step = task.steps[index]!;
            const stepId = repeatStepId(nextTaskId, index);
            const pos = String(index).padStart(6, '0');
            ops.push({
              hlc: this.hlcGen.next(this.clock),
              grp,
              entity_type: 'step',
              entity_id: nextTaskId,
              op_kind: 'step.add',
              field: stepId,
              payload: canonicalJSON({
                text: step.text,
                done: false,
                position: pos,
              } satisfies StepAddPayload),
              prev_payload: null,
              source: 'rule',
              undoes_grp: null,
              device_id: this.deviceId,
            });
          }
        }

        this.commitLocalOps(ops);
        return { followingDay, ops };
      }

      case 'park': {
        if (task.status !== 'open') {
          throw new SafeError('that task is not open', {
            kind: 'invalid_input',
            facts: [safeTask(task.id)],
          });
        }
        const prevPlacement: PlacementPayload = {
          in_today: task.in_today,
          left_on: task.left_on,
        };
        const newPlacement: PlacementPayload = { in_today: false, left_on: null };
        if (canonicalJSON(prevPlacement) !== canonicalJSON(newPlacement)) {
          appendTaskOp('park', 'placement', newPlacement, prevPlacement);
        }
        if (task.touched_on !== today || ops.length === 0) {
          appendTaskOp('park', 'touched_on', today, task.touched_on);
        }
        this.commitLocalOps(ops);
        return { followingDay: null, ops };
      }

      case 'today': {
        if (task.status !== 'open') {
          throw new SafeError('that task is not open', {
            kind: 'invalid_input',
            facts: [safeTask(task.id)],
          });
        }
        const isUpNow = task.in_today || (task.deadline !== null && task.deadline <= today);
        const kind: OpKind = isUpNow ? 'stay' : 'move';
        // Always emit placement on `today` for guarded-drift offline touch protection.
        appendTaskOp(
          kind,
          'placement',
          { in_today: true, left_on: null } satisfies PlacementPayload,
          { in_today: task.in_today, left_on: task.left_on } satisfies PlacementPayload,
        );
        appendTaskOp(kind, 'touched_on', today, task.touched_on);
        this.commitLocalOps(ops);
        return { followingDay: null, ops };
      }

      case 'golden': {
        if (task.status !== 'open') {
          throw new SafeError('that task is not open', {
            kind: 'invalid_input',
            facts: [safeTask(task.id)],
          });
        }
        const nextGold = !task.golden;
        const kind: OpKind = nextGold ? 'golden' : 'ungolden';
        appendTaskOp(kind, 'golden', nextGold, task.golden);
        appendTaskOp(kind, 'touched_on', today, task.touched_on);
        if (task.in_today) {
          appendTaskOp(
            kind,
            'placement',
            { in_today: true, left_on: null } satisfies PlacementPayload,
            { in_today: task.in_today, left_on: task.left_on } satisfies PlacementPayload,
          );
        }
        this.commitLocalOps(ops);
        return { followingDay: null, ops };
      }

      case 'due': {
        if (task.status !== 'open') {
          throw new SafeError('that task is not open', {
            kind: 'invalid_input',
            facts: [safeTask(task.id)],
          });
        }
        if (opts.clearDeadline) {
          appendTaskOp('move', 'deadline', null, task.deadline);
          if (task.repeat !== null || task.series !== null) {
            appendTaskOp(
              'move',
              'recurrence',
              { repeat: null, series: null } satisfies RecurrencePayload,
              { repeat: task.repeat, series: task.series } satisfies RecurrencePayload,
            );
          }
          appendTaskOp('move', 'touched_on', today, task.touched_on);
          if (task.in_today) {
            appendTaskOp(
              'move',
              'placement',
              { in_today: true, left_on: null } satisfies PlacementPayload,
              { in_today: task.in_today, left_on: task.left_on } satisfies PlacementPayload,
            );
          }
          this.commitLocalOps(ops);
          return { followingDay: null, ops };
        }

        const day = opts.on ?? null;
        if (day === null || day < today) {
          throw new SafeError('pick a day that is today or later', {
            kind: 'invalid_input',
          });
        }
        appendTaskOp('move', 'deadline', day, task.deadline);
        appendTaskOp(
          'move',
          'placement',
          { in_today: task.in_today, left_on: null } satisfies PlacementPayload,
          { in_today: task.in_today, left_on: task.left_on } satisfies PlacementPayload,
        );
        appendTaskOp('move', 'touched_on', today, task.touched_on);
        if (opts.repeatRule) {
          const nextSeries = task.series ?? uuidV4();
          appendTaskOp(
            'move',
            'recurrence',
            {
              repeat: normalizeRepeatRule(opts.repeatRule),
              series: nextSeries,
            } satisfies RecurrencePayload,
            { repeat: task.repeat, series: task.series } satisfies RecurrencePayload,
          );
        }
        this.commitLocalOps(ops);
        return { followingDay: null, ops };
      }
    }
  }

  /** Edits a task's fields and tags, emitting only diffs plus guarded-drift touch protection. */
  edit(
    taskId: string,
    updates: {
      text: string;
      in_today: boolean;
      deadline: LocalDay | null;
      repeat: RepeatRule | null;
      tags: readonly string[];
    },
    source: OpSource = 'user:web',
  ): { ops: Op[] } {
    const cleanedText = normalizeSpaces(updates.text);
    if (!cleanedText) {
      throw new SafeError('a task needs some text', { kind: 'invalid_input' });
    }
    const cleanedTags = cleanTags(updates.tags);
    const today = this.clock.today();
    const task = this.getTask(taskId);
    if (task.status === 'void') {
      throw new SafeError('there is no such task', {
        kind: 'not_found',
        facts: [safeTask(task.id)],
      });
    }

    const idStr = task.id;
    const grp = uuidV4();
    const ops: Op[] = [];

    const appendTaskOp = (field: TaskField, payload: unknown, prevPayload: unknown): void => {
      ops.push({
        hlc: this.hlcGen.next(this.clock),
        grp,
        entity_type: 'task',
        entity_id: idStr,
        op_kind: 'edit',
        field,
        payload: canonicalJSON(payload),
        prev_payload: canonicalJSON(prevPayload),
        source,
        undoes_grp: null,
        device_id: this.deviceId,
      });
    };

    if (cleanedText !== task.text) {
      appendTaskOp('text', cleanedText, task.text);
    }

    if (updates.deadline !== task.deadline) {
      appendTaskOp('deadline', updates.deadline, task.deadline);
    }

    const normalizedRepeat = updates.repeat ? normalizeRepeatRule(updates.repeat) : null;
    if (!repeatRulesEqual(normalizedRepeat, task.repeat)) {
      const newSeries = normalizedRepeat !== null ? (task.series ?? uuidV4()) : null;
      appendTaskOp(
        'recurrence',
        { repeat: normalizedRepeat, series: newSeries } satisfies RecurrencePayload,
        { repeat: task.repeat, series: task.series } satisfies RecurrencePayload,
      );
    }

    const oldTagSet = new Set(task.tags);
    const newTagSet = new Set(cleanedTags);
    const addedTags = [...newTagSet].filter((t) => !oldTagSet.has(t)).sort();
    const removedTags = [...oldTagSet].filter((t) => !newTagSet.has(t)).sort();

    for (const added of addedTags) {
      ops.push({
        hlc: this.hlcGen.next(this.clock),
        grp,
        entity_type: 'tag',
        entity_id: idStr,
        op_kind: 'tag.add',
        field: added,
        payload: canonicalJSON({ present: true } satisfies TagPayload),
        prev_payload: canonicalJSON({ present: false } satisfies TagPayload),
        source,
        undoes_grp: null,
        device_id: this.deviceId,
      });
    }
    for (const removed of removedTags) {
      ops.push({
        hlc: this.hlcGen.next(this.clock),
        grp,
        entity_type: 'tag',
        entity_id: idStr,
        op_kind: 'tag.remove',
        field: removed,
        payload: canonicalJSON({ present: false } satisfies TagPayload),
        prev_payload: canonicalJSON({ present: true } satisfies TagPayload),
        source,
        undoes_grp: null,
        device_id: this.deviceId,
      });
    }

    if (task.status === 'open') {
      const placementChanged = updates.in_today !== task.in_today || task.left_on !== null;
      const touchNeedsPlacement = updates.in_today && (ops.length > 0 || task.touched_on !== today);
      if (placementChanged || touchNeedsPlacement) {
        appendTaskOp(
          'placement',
          { in_today: updates.in_today, left_on: null } satisfies PlacementPayload,
          { in_today: task.in_today, left_on: task.left_on } satisfies PlacementPayload,
        );
      }
    }

    if (ops.length > 0 || task.touched_on !== today) {
      appendTaskOp('touched_on', today, task.touched_on);
    }

    if (ops.length > 0) {
      this.commitLocalOps(ops);
    }
    return { ops };
  }

  /** Applies a natural deadline string (`fri`, `+3`, `20260315`, `maybe`, `clear`, repeats). */
  dueText(
    taskId: string,
    raw: string,
    source: OpSource = 'user:web',
  ): { result: string; ops: Op[] } {
    const today = this.clock.today();
    const when = readDue(raw, today);
    if (when === null) {
      throw new SafeError('that is not a day mono can read', { kind: 'invalid_input' });
    }
    if (when.maybe) {
      const { ops } = this.act(taskId, 'park', { source });
      return { result: 'maybe', ops };
    }
    if (when.clear) {
      const { ops } = this.act(taskId, 'due', { source, clearDeadline: true });
      return { result: 'clear', ops };
    }
    if (when.day === null) {
      throw new SafeError('that is not a day mono can read', { kind: 'invalid_input' });
    }
    const { ops } = this.act(taskId, 'due', {
      source,
      on: when.day,
      repeatRule: when.repeat,
      clearDeadline: false,
    });
    return { result: when.day, ops };
  }

  /** Edits a task from its one-line representation. An empty line drops an open task. */
  editLine(
    taskId: string,
    raw: string,
    source: OpSource = 'user:web',
  ): { result: 'saved' | 'dropped'; ops: Op[] } {
    const existing = this.getTask(taskId);
    if (existing.status === 'void') {
      throw new SafeError('there is no such task', {
        kind: 'not_found',
        facts: [safeTask(existing.id)],
      });
    }

    const today = this.clock.today();
    const parsed = readLine(raw, today);
    if (!parsed.text) {
      if (existing.status === 'open') {
        const { ops } = this.act(existing.id, 'drop', { source });
        return { result: 'dropped', ops };
      }
      return { result: 'dropped', ops: [] };
    }

    const inToday =
      existing.status === 'open' ? parsed.in_today && !parsed.maybe : existing.in_today;

    const { ops } = this.edit(
      existing.id,
      {
        text: parsed.text,
        in_today: inToday,
        deadline: parsed.deadline,
        repeat: parsed.repeat,
        tags: parsed.tags,
      },
      source,
    );
    return { result: 'saved', ops };
  }

  // MARK: - Step Mutations

  /** Appends a checklist step to an open task. */
  addStep(
    taskId: string,
    text: string,
    source: OpSource = 'user:web',
    stepId?: string,
  ): { stepId: string; ops: Op[] } {
    const cleaned = normalizeSpaces(text);
    if (!cleaned) {
      throw new SafeError('a step needs some text', { kind: 'invalid_input' });
    }
    const task = this.getTask(taskId);
    if (task.status !== 'open') {
      throw new SafeError('that task is not open', {
        kind: 'invalid_input',
        facts: [safeTask(task.id)],
      });
    }

    const sid = stepId && stepId.length > 0 ? stepId : uuidV4();
    const today = this.clock.today();
    const grp = uuidV4();
    const ops: Op[] = [];

    const stepHlc = this.hlcGen.next(this.clock);
    ops.push({
      hlc: stepHlc,
      grp,
      entity_type: 'step',
      entity_id: task.id,
      op_kind: 'step.add',
      field: sid,
      payload: canonicalJSON({
        text: cleaned,
        done: false,
        position: stepHlc,
      } satisfies StepAddPayload),
      prev_payload: null,
      source,
      undoes_grp: null,
      device_id: this.deviceId,
    });

    this.appendTouchOps(task, today, grp, source, ops);
    this.commitLocalOps(ops);
    return { stepId: sid, ops };
  }

  /** Toggles a step's done state using an explicit target boolean (`{"done": true/false}`). */
  toggleStep(
    taskId: string,
    stepId: string,
    source: OpSource = 'user:web',
  ): { done: boolean; ops: Op[] } {
    const task = this.getTask(taskId);
    if (task.status === 'void') {
      throw new SafeError('there is no such task', {
        kind: 'not_found',
        facts: [safeTask(task.id)],
      });
    }
    const existing = task.steps.find((s) => s.id === stepId);
    if (!existing) {
      throw new SafeError('there is no such step', {
        kind: 'not_found',
        facts: [safeTask(task.id)],
      });
    }

    const nextDone = !existing.done;
    const today = this.clock.today();
    const grp = uuidV4();
    const ops: Op[] = [];

    ops.push({
      hlc: this.hlcGen.next(this.clock),
      grp,
      entity_type: 'step',
      entity_id: task.id,
      op_kind: 'step.done',
      field: stepId,
      payload: canonicalJSON({ done: nextDone }),
      prev_payload: canonicalJSON({ done: existing.done }),
      source,
      undoes_grp: null,
      device_id: this.deviceId,
    });

    this.appendTouchOps(task, today, grp, source, ops);
    this.commitLocalOps(ops);
    return { done: nextDone, ops };
  }

  /** Renames a step, or tombstones (`step.remove`) it if `text` is empty. */
  editStep(
    taskId: string,
    stepId: string,
    text: string,
    source: OpSource = 'user:web',
  ): { result: 'saved' | 'removed'; ops: Op[] } {
    const cleaned = normalizeSpaces(text);
    const task = this.getTask(taskId);
    if (task.status === 'void') {
      throw new SafeError('there is no such task', {
        kind: 'not_found',
        facts: [safeTask(task.id)],
      });
    }
    const existing = task.steps.find((s) => s.id === stepId);
    if (!existing) {
      throw new SafeError('there is no such step', {
        kind: 'not_found',
        facts: [safeTask(task.id)],
      });
    }

    const today = this.clock.today();
    const grp = uuidV4();
    const ops: Op[] = [];
    let result: 'saved' | 'removed';

    if (!cleaned) {
      ops.push({
        hlc: this.hlcGen.next(this.clock),
        grp,
        entity_type: 'step',
        entity_id: task.id,
        op_kind: 'step.remove',
        field: stepId,
        payload: canonicalJSON({ deleted: true } satisfies StepDeletePayload),
        prev_payload: canonicalJSON({ deleted: false } satisfies StepDeletePayload),
        source,
        undoes_grp: null,
        device_id: this.deviceId,
      });
      result = 'removed';
    } else {
      ops.push({
        hlc: this.hlcGen.next(this.clock),
        grp,
        entity_type: 'step',
        entity_id: task.id,
        op_kind: 'step.rename',
        field: stepId,
        payload: canonicalJSON({ text: cleaned }),
        prev_payload: canonicalJSON({ text: existing.text }),
        source,
        undoes_grp: null,
        device_id: this.deviceId,
      });
      result = 'saved';
    }

    this.appendTouchOps(task, today, grp, source, ops);
    this.commitLocalOps(ops);
    return { result, ops };
  }

  // MARK: - Settings, Seen Days, Drift & Open Day

  /** Sets one opinionated setting dial (`full`, `life`, `soon`, or `palette`). */
  setSetting(
    key: SettingKey,
    value: number | Palette,
    source: OpSource = 'user:web',
  ): { ops: Op[] } {
    const storageKey = `set.${key}`;
    let serialized: string;
    if (key === 'palette') {
      const parsed = parsePalette(String(value));
      if (parsed === null) {
        throw new SafeError('invalid palette setting', { kind: 'invalid_input' });
      }
      serialized = parsed;
    } else {
      const numeric = typeof value === 'number' ? value : Number.parseInt(String(value), 10);
      const spec = SETTING_STOPS[key];
      serialized = String(snapSetting(numeric, spec.stops, spec.default));
    }

    const prev = this.state.settings[storageKey] ?? null;
    const op: Op = {
      hlc: this.hlcGen.next(this.clock),
      grp: uuidV4(),
      entity_type: 'setting',
      entity_id: storageKey,
      op_kind: 'setting.set',
      field: '',
      payload: canonicalJSON({ value: serialized } satisfies SettingPayload),
      prev_payload: canonicalJSON({ value: prev } satisfies SettingPayload),
      source,
      undoes_grp: null,
      device_id: this.deviceId,
    };
    this.commitLocalOps([op]);
    return { ops: [op] };
  }

  /** Clears all setting overrides by emitting `setting.set` ops with `{"value": null}`. */
  resetSettings(source: OpSource = 'user:web'): { ops: Op[] } {
    const keys = Object.keys(this.state.settings).sort();
    if (keys.length === 0) {
      return { ops: [] };
    }
    const grp = uuidV4();
    const ops: Op[] = [];
    for (const key of keys) {
      const prevVal = this.state.settings[key] ?? null;
      ops.push({
        hlc: this.hlcGen.next(this.clock),
        grp,
        entity_type: 'setting',
        entity_id: key,
        op_kind: 'setting.set',
        field: '',
        payload: canonicalJSON({ value: null } satisfies SettingPayload),
        prev_payload: canonicalJSON({ value: prevVal } satisfies SettingPayload),
        source,
        undoes_grp: null,
        device_id: this.deviceId,
      });
    }
    this.commitLocalOps(ops);
    return { ops };
  }

  /** Idempotently records that `mono` was opened on `day` (G-Set union). */
  recordSeen(day?: LocalDay, source: OpSource = 'auto'): { ops: Op[] } {
    const targetDay = day ?? this.clock.today();
    if (this.state.seenDays.has(targetDay)) {
      return { ops: [] };
    }
    const op: Op = {
      hlc: this.hlcGen.next(this.clock),
      grp: uuidV4(),
      entity_type: 'seen_day',
      entity_id: targetDay,
      op_kind: 'day.seen',
      field: '',
      payload: '{}',
      prev_payload: null,
      source,
      undoes_grp: null,
      device_id: this.deviceId,
    };
    this.commitLocalOps([op]);
    return { ops: [op] };
  }

  /** Moves open Today tasks passed over for `settings.life` seen days to Maybe via guarded `drift` ops. */
  drift(today?: LocalDay): { driftedIds: string[]; ops: Op[] } {
    const day = today ?? this.clock.today();
    const life = this.settings().life;
    const seen = this.state.seenDays;
    const openToday = this.allTasks(false).filter(
      (t) => t.status === 'open' && t.in_today,
    );

    const grp = uuidV4();
    const ops: Op[] = [];
    const driftedIds: string[] = [];

    for (const task of openToday) {
      if (task.deadline !== null && task.deadline <= day) {
        continue;
      }
      const since = task.touched_on ?? day;
      let age = 0;
      for (const d of seen) {
        if (d > since && d <= day) {
          age += 1;
        }
      }
      if (age < life) continue;

      const driftPayload: DriftPayload = {
        in_today: false,
        left_on: day,
        golden: false,
        expected_touched_on: task.touched_on,
      };
      const prevPlacement: PlacementPayload = {
        in_today: task.in_today,
        left_on: task.left_on,
      };
      ops.push({
        hlc: this.hlcGen.next(this.clock),
        grp,
        entity_type: 'task',
        entity_id: task.id,
        op_kind: 'drift',
        field: 'placement',
        payload: canonicalJSON(driftPayload),
        prev_payload: canonicalJSON(prevPlacement),
        source: 'auto',
        undoes_grp: null,
        device_id: this.deviceId,
      });
      driftedIds.push(task.id);
    }

    if (ops.length > 0) {
      this.commitLocalOps(ops);
    }
    return { driftedIds, ops };
  }

  /** Starts or revisits `today`: idempotently records `today` in `seen_days` and runs guarded `drift`. */
  openDay(today?: LocalDay): { driftedIds: string[]; ops: Op[] } {
    const day = today ?? this.clock.today();
    const seenRes = this.recordSeen(day, 'auto');
    const driftRes = this.drift(day);
    return {
      driftedIds: driftRes.driftedIds,
      ops: [...seenRes.ops, ...driftRes.ops],
    };
  }

  // MARK: - Device-Scoped Undo & Redo

  /** Reverses the latest non-`auto` decision made on *this* device (`device_id === this.deviceId`). */
  undo(source: OpSource = 'user:web'): { undone: UndoneDecision | null; ops: Op[] } {
    let targetGrp: string | null = null;
    for (let i = this.opsSorted.length - 1; i >= 0; i--) {
      const op = this.opsSorted[i]!;
      if (
        op.device_id === this.deviceId &&
        op.undoes_grp === null &&
        op.source !== 'auto' &&
        (op.entity_type === 'task' ||
          op.entity_type === 'step' ||
          op.entity_type === 'tag') &&
        !this.isGroupUndone(op.grp)
      ) {
        targetGrp = op.grp;
        break;
      }
    }

    if (targetGrp === null) {
      return { undone: null, ops: [] };
    }

    const ops = this.reverseGroup(targetGrp, 'undo', source);
    const undone = this.describeDecision(targetGrp);
    return { undone, ops };
  }

  /** Returns the standing undo `grp` string that `redo()` would reverse on this device, or `null`. */
  redoable(): string | null {
    let latestDecidedHlc = '';
    for (let i = this.opsSorted.length - 1; i >= 0; i--) {
      const op = this.opsSorted[i]!;
      if (
        op.device_id === this.deviceId &&
        op.undoes_grp === null &&
        op.source !== 'auto' &&
        (op.entity_type === 'task' ||
          op.entity_type === 'step' ||
          op.entity_type === 'tag')
      ) {
        latestDecidedHlc = op.hlc;
        break;
      }
    }

    const originalDecisionGrps = new Set<string>();
    for (const op of this.opsSorted) {
      if (op.undoes_grp === null) {
        originalDecisionGrps.add(op.grp);
      }
    }

    for (let i = this.opsSorted.length - 1; i >= 0; i--) {
      const op = this.opsSorted[i]!;
      if (op.hlc <= latestDecidedHlc) break;
      if (
        op.device_id === this.deviceId &&
        (op.entity_type === 'task' ||
          op.entity_type === 'step' ||
          op.entity_type === 'tag') &&
        op.undoes_grp !== null &&
        originalDecisionGrps.has(op.undoes_grp) &&
        !this.hasLaterReversal(op.grp)
      ) {
        return op.grp;
      }
    }
    return null;
  }

  /** Reverses the latest standing undo on this device (`device_id === this.deviceId`), logged as `redo`. */
  redo(source: OpSource = 'user:web'): { redone: UndoneDecision | null; ops: Op[] } {
    const undoGrp = this.redoable();
    if (undoGrp === null) {
      return { redone: null, ops: [] };
    }
    const undoOp = this.opsSorted.find(
      (o) => o.grp === undoGrp && o.undoes_grp !== null,
    );
    const originalGrp = undoOp?.undoes_grp ?? null;
    if (originalGrp === null) {
      return { redone: null, ops: [] };
    }

    const ops = this.reverseGroup(undoGrp, 'redo', source);
    const redone = this.describeDecision(originalGrp);
    return { redone, ops };
  }

  private hasLaterReversal(grp: string): boolean {
    return this.opsSorted.some((op) => op.undoes_grp === grp);
  }

  private isGroupUndone(grp: string): boolean {
    const undoGrps = new Set<string>();
    for (const op of this.opsSorted) {
      if (op.undoes_grp === grp) {
        undoGrps.add(op.grp);
      }
    }
    for (const uGrp of undoGrps) {
      if (!this.hasLaterReversal(uGrp)) {
        return true;
      }
    }
    return false;
  }

  private reverseGroup(targetGrp: string, kind: 'undo' | 'redo', source: OpSource): Op[] {
    const groupOps = this.opsSorted
      .filter((o) => o.grp === targetGrp)
      .reverse(); // hlc DESC
    if (groupOps.length === 0) return [];

    // Tasks created inside this group are reversed by voiding them (preserving their
    // tags & steps so a subsequent redo restores them intact).
    const createdTaskIds = new Set<string>();
    for (const op of groupOps) {
      if (op.entity_type === 'task' && (op.op_kind === 'create' || op.op_kind === 'next')) {
        createdTaskIds.add(op.entity_id.toLowerCase());
      }
    }

    const newGrp = uuidV4();
    const compensatingOps: Op[] = [];

    for (const op of groupOps) {
      const entityId = op.entity_id.toLowerCase();
      switch (op.entity_type) {
        case 'task': {
          if (op.op_kind === 'create' || op.op_kind === 'next') {
            const currentTask = this.state.tasks.get(entityId) ?? null;
            const createPayload = JSON.parse(op.payload) as CreateTaskPayload;

            const priorLifecycle: LifecyclePayload = currentTask
              ? { status: currentTask.status, closed_on: currentTask.closed_on }
              : createPayload.lifecycle;
            const priorPlacement: PlacementPayload = currentTask
              ? { in_today: currentTask.in_today, left_on: currentTask.left_on }
              : createPayload.placement;
            const priorGolden = currentTask ? currentTask.golden : createPayload.golden;

            const voidLifecycle: LifecyclePayload = { status: 'void', closed_on: null };
            const voidPlacement: PlacementPayload = { in_today: false, left_on: null };

            compensatingOps.push({
              hlc: this.hlcGen.next(this.clock),
              grp: newGrp,
              entity_type: 'task',
              entity_id: entityId,
              op_kind: kind,
              field: 'lifecycle',
              payload: canonicalJSON(voidLifecycle),
              prev_payload: canonicalJSON(priorLifecycle),
              source,
              undoes_grp: targetGrp,
              device_id: this.deviceId,
            });
            compensatingOps.push({
              hlc: this.hlcGen.next(this.clock),
              grp: newGrp,
              entity_type: 'task',
              entity_id: entityId,
              op_kind: kind,
              field: 'placement',
              payload: canonicalJSON(voidPlacement),
              prev_payload: canonicalJSON(priorPlacement),
              source,
              undoes_grp: targetGrp,
              device_id: this.deviceId,
            });
            compensatingOps.push({
              hlc: this.hlcGen.next(this.clock),
              grp: newGrp,
              entity_type: 'task',
              entity_id: entityId,
              op_kind: kind,
              field: 'golden',
              payload: canonicalJSON(false),
              prev_payload: canonicalJSON(priorGolden),
              source,
              undoes_grp: targetGrp,
              device_id: this.deviceId,
            });
          } else if (op.prev_payload !== null) {
            compensatingOps.push({
              hlc: this.hlcGen.next(this.clock),
              grp: newGrp,
              entity_type: 'task',
              entity_id: entityId,
              op_kind: kind,
              field: op.field,
              payload: op.prev_payload,
              prev_payload: op.payload,
              source,
              undoes_grp: targetGrp,
              device_id: this.deviceId,
            });
          }
          break;
        }

        case 'step': {
          if (createdTaskIds.has(entityId)) continue;
          switch (op.op_kind) {
            case 'step.add':
            case 'step.restore':
              compensatingOps.push({
                hlc: this.hlcGen.next(this.clock),
                grp: newGrp,
                entity_type: 'step',
                entity_id: entityId,
                op_kind: 'step.remove',
                field: op.field,
                payload: canonicalJSON({ deleted: true } satisfies StepDeletePayload),
                prev_payload: canonicalJSON({ deleted: false } satisfies StepDeletePayload),
                source,
                undoes_grp: targetGrp,
                device_id: this.deviceId,
              });
              break;
            case 'step.remove':
              compensatingOps.push({
                hlc: this.hlcGen.next(this.clock),
                grp: newGrp,
                entity_type: 'step',
                entity_id: entityId,
                op_kind: 'step.restore',
                field: op.field,
                payload: canonicalJSON({ deleted: false } satisfies StepDeletePayload),
                prev_payload: canonicalJSON({ deleted: true } satisfies StepDeletePayload),
                source,
                undoes_grp: targetGrp,
                device_id: this.deviceId,
              });
              break;
            case 'step.done':
            case 'step.rename':
            case 'step.move':
              if (op.prev_payload !== null) {
                compensatingOps.push({
                  hlc: this.hlcGen.next(this.clock),
                  grp: newGrp,
                  entity_type: 'step',
                  entity_id: entityId,
                  op_kind: op.op_kind,
                  field: op.field,
                  payload: op.prev_payload,
                  prev_payload: op.payload,
                  source,
                  undoes_grp: targetGrp,
                  device_id: this.deviceId,
                });
              }
              break;
            default:
              break;
          }
          break;
        }

        case 'tag': {
          if (createdTaskIds.has(entityId)) continue;
          if (op.op_kind === 'tag.add') {
            compensatingOps.push({
              hlc: this.hlcGen.next(this.clock),
              grp: newGrp,
              entity_type: 'tag',
              entity_id: entityId,
              op_kind: 'tag.remove',
              field: op.field,
              payload: canonicalJSON({ present: false } satisfies TagPayload),
              prev_payload: canonicalJSON({ present: true } satisfies TagPayload),
              source,
              undoes_grp: targetGrp,
              device_id: this.deviceId,
            });
          } else if (op.op_kind === 'tag.remove') {
            compensatingOps.push({
              hlc: this.hlcGen.next(this.clock),
              grp: newGrp,
              entity_type: 'tag',
              entity_id: entityId,
              op_kind: 'tag.add',
              field: op.field,
              payload: canonicalJSON({ present: true } satisfies TagPayload),
              prev_payload: canonicalJSON({ present: false } satisfies TagPayload),
              source,
              undoes_grp: targetGrp,
              device_id: this.deviceId,
            });
          }
          break;
        }

        case 'seen_day':
        case 'setting':
          break;
      }
    }

    if (compensatingOps.length > 0) {
      this.commitLocalOps(compensatingOps);
    }
    return compensatingOps;
  }

  private describeDecision(group: string): UndoneDecision | null {
    const groupOps = this.opsSorted.filter(
      (o) =>
        o.grp === group &&
        (o.entity_type === 'task' || o.entity_type === 'step' || o.entity_type === 'tag'),
    );
    const first = groupOps[0];
    if (!first) return null;

    let kind: string;
    if (first.source === 'import') {
      kind = 'import';
    } else if (first.entity_type === 'step') {
      kind = 'step';
    } else if (first.entity_type === 'tag') {
      kind = 'edit';
    } else {
      kind = first.op_kind;
    }

    const taskIds = new Set(groupOps.map((o) => o.entity_id.toLowerCase()));
    return {
      kind,
      taskCount: taskIds.size,
      firstTaskId: first.entity_id.toLowerCase(),
    };
  }

  // MARK: - Remote Op Ingestion

  /**
   * Applies remote ops idempotently by `hlc`, updates `HLCGenerator.observe` (recording
   * any >24h future clock-skew warning), and recomputes materialized projections.
   */
  applyRemoteOps(ops: readonly Op[]): { addedCount: number } {
    let addedCount = 0;
    for (const op of ops) {
      validateOpSize(op);
      const parsed = parseHLC(op.hlc);
      if (parsed) {
        const warning = this.hlcGen.observe(parsed, this.clock);
        if (warning !== null) {
          this.skewWarnings.push(warning);
        }
      }
      if (!this.opsByHlc.has(op.hlc)) {
        this.opsByHlc.set(op.hlc, { ...op });
        addedCount += 1;
      }
    }

    if (addedCount > 0) {
      this.rebuildState();
    }
    return { addedCount };
  }

  // MARK: - Lossless JSON Export & Restore (v2)

  exportSnapshotV2(): MonoExportV2 {
    return {
      format: 'mono-tasks',
      version: 2,
      exported: this.clock.now().toISOString(),
      ops: this.allOps(),
      tasks: this.allTasks(true),
      seen_days: this.seenDays(),
      settings: this.rawSettings(),
    };
  }

  static restoreSnapshotV2(
    data: unknown,
    opts: { clock?: Clock; deviceId?: string } = {},
  ): MonoStore {
    if (!isRecord(data)) {
      throw new SafeError('invalid backup payload', { kind: 'transfer' });
    }
    if (data.format !== 'mono-tasks' || data.version !== 2) {
      throw new SafeError('unsupported backup format or version', { kind: 'transfer' });
    }
    if (!Array.isArray(data.ops)) {
      throw new SafeError('backup is missing its op log', { kind: 'transfer' });
    }

    const ops: Op[] = [];
    for (const rawOp of data.ops) {
      if (
        !isRecord(rawOp) ||
        typeof rawOp.hlc !== 'string' ||
        typeof rawOp.grp !== 'string' ||
        typeof rawOp.entity_type !== 'string' ||
        typeof rawOp.entity_id !== 'string' ||
        typeof rawOp.op_kind !== 'string' ||
        typeof rawOp.field !== 'string' ||
        typeof rawOp.payload !== 'string' ||
        (rawOp.prev_payload !== null && typeof rawOp.prev_payload !== 'string') ||
        typeof rawOp.source !== 'string' ||
        (rawOp.undoes_grp !== null && typeof rawOp.undoes_grp !== 'string') ||
        typeof rawOp.device_id !== 'string'
      ) {
        throw new SafeError('backup contains a malformed op record', { kind: 'transfer' });
      }
      ops.push(rawOp as unknown as Op);
    }

    const store = new MonoStore({
      clock: opts.clock,
      deviceId: opts.deviceId,
      initialOps: ops,
    });

    if (!store.sound()) {
      throw new SafeError('restored store failed soundness verification', {
        kind: 'transfer',
      });
    }

    // If snapshot arrays were included, verify replay == snapshot.
    if (Array.isArray(data.tasks)) {
      const replayedTasks = store.allTasks(true);
      const snapshotTasks = [...(data.tasks as Task[])].sort((a, b) => {
        const cmp = compareHLC(a.created_hlc, b.created_hlc);
        if (cmp !== 0) return cmp;
        return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
      });
      if (canonicalJSON(replayedTasks) !== canonicalJSON(snapshotTasks)) {
        throw new SafeError('backup tasks disagree with the op log', { kind: 'transfer' });
      }
    }

    if (Array.isArray(data.seen_days)) {
      const replayedSeen = store.seenDays();
      const snapshotSeen = [...(data.seen_days as LocalDay[])].sort();
      if (canonicalJSON(replayedSeen) !== canonicalJSON(snapshotSeen)) {
        throw new SafeError('backup seen days disagree with the op log', { kind: 'transfer' });
      }
    }

    if (isRecord(data.settings)) {
      const replayedSettings = store.rawSettings();
      if (canonicalJSON(replayedSettings) !== canonicalJSON(data.settings)) {
        throw new SafeError('backup settings disagree with the op log', { kind: 'transfer' });
      }
    }

    return store;
  }

  // MARK: - Queries & Soundness

  getTask(id: string): Task {
    const found = this.getTaskIfPresent(id);
    if (found === null) {
      throw new SafeError('there is no such task', {
        kind: 'not_found',
        facts: [safeTask(id)],
      });
    }
    return found;
  }

  getTaskIfPresent(id: string): Task | null {
    const t = this.state.tasks.get(id.toLowerCase());
    return t ? cloneTask(t) : null;
  }

  /** Finds a non-void task by short number (`42` or `#42`) or unique UUID prefix (>= 4 chars). */
  findTask(ref: string): Task {
    const trimmed = ref.trim();
    const s = trimmed.startsWith('#') ? trimmed.slice(1) : trimmed;
    const nonVoid = this.allTasks(false);

    if (/^[0-9]+$/.test(s)) {
      const num = Number.parseInt(s, 10);
      const byNum = nonVoid.find((t) => t.num === num);
      if (byNum) return byNum;
      if (trimmed.startsWith('#') || s.length < 4) {
        throw new SafeError('there is no such task', { kind: 'not_found' });
      }
    }

    const lower = s.toLowerCase();
    if (lower.length < 4 || lower.length > 36 || !/^[0-9a-f-]+$/.test(lower)) {
      throw new SafeError(
        'a task id is a number or at least 4 characters of 0-9, a-f and dashes',
        { kind: 'invalid_input' },
      );
    }

    const matches = nonVoid.filter((t) => t.id.startsWith(lower));
    if (matches.length === 0) {
      throw new SafeError('there is no such task', { kind: 'not_found' });
    }
    if (matches.length > 1) {
      throw new SafeError(
        'more than one task id starts like that; type more of it',
        { kind: 'invalid_input' },
      );
    }
    return matches[0]!;
  }

  /** Returns all tasks ordered by `created_hlc ASC, id ASC`. */
  allTasks(includeVoid = false): Task[] {
    const list: Task[] = [];
    for (const task of this.state.tasks.values()) {
      if (!includeVoid && task.status === 'void') continue;
      list.push(cloneTask(task));
    }
    list.sort((a, b) => {
      const cmp = compareHLC(a.created_hlc, b.created_hlc);
      if (cmp !== 0) return cmp;
      return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
    });
    return list;
  }

  /** Returns all distinct active tags across non-void tasks, sorted alphabetically. */
  allTags(): string[] {
    const found = new Set<string>();
    for (const task of this.state.tasks.values()) {
      if (task.status === 'void') continue;
      for (const tag of task.tags) {
        found.add(tag);
      }
    }
    return [...found].sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
  }

  /** Counts non-undone `move`/`park` decisions per task via distinct `grp`. */
  movedCounts(): Map<string, number> {
    const grpsByTask = new Map<string, Set<string>>();
    for (const op of this.opsSorted) {
      if (
        op.entity_type === 'task' &&
        (op.op_kind === 'move' || op.op_kind === 'park') &&
        !this.isGroupUndone(op.grp)
      ) {
        const id = op.entity_id.toLowerCase();
        let set = grpsByTask.get(id);
        if (!set) {
          set = new Set();
          grpsByTask.set(id, set);
        }
        set.add(op.grp);
      }
    }
    const counts = new Map<string, number>();
    for (const [id, set] of grpsByTask) {
      counts.set(id, set.size);
    }
    return counts;
  }

  /** Returns every op in `ops` ordered by `hlc ASC`. */
  allOps(): Op[] {
    return this.opsSorted.map((op) => ({ ...op }));
  }

  /** All recorded seen days, oldest first. */
  seenDays(): LocalDay[] {
    return [...this.state.seenDays].sort();
  }

  /** Typed settings snapshot decoded from raw `set.<key>` overrides. */
  settings(): Settings {
    return settingsFromStored(this.state.settings);
  }

  /** Raw `set.<key>` override map. */
  rawSettings(): Record<string, string> {
    return { ...this.state.settings };
  }

  /** Recorded >24h remote clock-skew warnings (non-private). */
  clockSkewWarnings(): HLCClockSkewWarning[] {
    return this.skewWarnings.map((w) => ({ ...w }));
  }

  /** Verifies `replay(ops) == snapshot`, unique `num`s, `one_open_task_per_series`, and `closed_on` invariants. */
  sound(): boolean {
    try {
      const replayed = replayAll(this.opsSorted);

      // 1) Replay == Snapshot
      const snapTasks = this.allTasks(true);
      const repTasks = [...replayed.tasks.values()].sort((a, b) => {
        const cmp = compareHLC(a.created_hlc, b.created_hlc);
        if (cmp !== 0) return cmp;
        return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
      });
      if (canonicalJSON(snapTasks) !== canonicalJSON(repTasks)) return false;

      const snapSeen = this.seenDays();
      const repSeen = [...replayed.seenDays].sort();
      if (canonicalJSON(snapSeen) !== canonicalJSON(repSeen)) return false;

      if (canonicalJSON(this.state.settings) !== canonicalJSON(replayed.settings)) {
        return false;
      }

      // 2) Unique `num` across all tasks (including void)
      const seenNums = new Set<number>();
      // 3) At most one open task per series + closed_on consistency
      const openSeries = new Set<string>();
      for (const task of snapTasks) {
        if (!Number.isInteger(task.num) || task.num < 1 || seenNums.has(task.num)) {
          return false;
        }
        seenNums.add(task.num);

        if (task.status === 'open' && task.series !== null) {
          if (openSeries.has(task.series)) return false;
          openSeries.add(task.series);
        }

        if (isClosedStatus(task.status)) {
          if (task.closed_on !== null && !isValidDay(task.closed_on)) return false;
        } else {
          if (task.closed_on !== null) return false;
        }
      }

      return true;
    } catch {
      return false;
    }
  }

  // MARK: - Internal Helpers

  private nextProposedNum(): number {
    let maxNum = 0;
    for (const task of this.state.tasks.values()) {
      if (task.num > maxNum) maxNum = task.num;
    }
    return maxNum + 1;
  }

  private appendTouchOps(
    task: Task,
    today: LocalDay,
    grp: string,
    source: OpSource,
    ops: Op[],
  ): void {
    ops.push({
      hlc: this.hlcGen.next(this.clock),
      grp,
      entity_type: 'task',
      entity_id: task.id,
      op_kind: 'edit',
      field: 'touched_on',
      payload: canonicalJSON(today),
      prev_payload: canonicalJSON(task.touched_on),
      source,
      undoes_grp: null,
      device_id: this.deviceId,
    });

    // Guarded-drift offline touch fix: whenever a user touches an open task currently
    // `in_today === true`, also emit `placement = { in_today: true, left_on: null }` in the same `grp`.
    if (task.status === 'open' && task.in_today) {
      ops.push({
        hlc: this.hlcGen.next(this.clock),
        grp,
        entity_type: 'task',
        entity_id: task.id,
        op_kind: 'edit',
        field: 'placement',
        payload: canonicalJSON({ in_today: true, left_on: null } satisfies PlacementPayload),
        prev_payload: canonicalJSON({
          in_today: task.in_today,
          left_on: task.left_on,
        } satisfies PlacementPayload),
        source,
        undoes_grp: null,
        device_id: this.deviceId,
      });
    }
  }

  private commitLocalOps(ops: readonly Op[]): void {
    for (const op of ops) {
      validateOpSize(op);
      this.opsByHlc.set(op.hlc, { ...op });
    }
    this.rebuildState();
  }

  private rebuildState(): void {
    this.opsSorted = [...this.opsByHlc.values()].sort((a, b) =>
      compareHLC(a.hlc, b.hlc),
    );
    this.state = replayAll(this.opsSorted);
  }
}
