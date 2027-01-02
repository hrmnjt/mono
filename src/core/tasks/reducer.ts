import { type LocalDay, isValidDay } from '../clock.js';
import { compareHLC } from '../hlc.js';
import {
  type CreateTaskPayload,
  type DriftPayload,
  type LifecyclePayload,
  type Op,
  type PlacementPayload,
  type RecurrencePayload,
  type SettingPayload,
  type StepAddPayload,
  type StepDeletePayload,
  type StepDonePayload,
  type StepMovePayload,
  type StepRenamePayload,
  type TagPayload,
  isUserOpSource,
} from '../op.js';
import { SafeError } from '../safe.js';
import {
  type Step,
  type Task,
  type TaskSource,
  isClosedStatus,
  normalizeRepeatRule,
} from './model.js';

/** Last-Write-Wins register holding a value and the winning 37-byte HLC. */
export interface LWWRegister<T> {
  value: T;
  hlc: string;
}

/** Per-step OR-Map entry with independent LWW sub-registers. */
export interface StepCRDTState {
  step_id: string;
  created_hlc: string;
  initialized: boolean;
  text: LWWRegister<string>;
  done: LWWRegister<boolean>;
  deleted: LWWRegister<boolean>;
  position: LWWRegister<string>;
}

/** Per-task CRDT fold state (compaction-ready via `checkpoint_hlc`). */
export interface TaskCRDTState {
  task_id: string;
  checkpoint_hlc: string | null;
  created_hlc: string;
  done_hlc: string | null;
  proposed_num: number;
  is_rule_spawned: boolean;
  has_user_op: boolean;
  initial_deadline: LocalDay | null;
  known_series: Set<string>;
  text: LWWRegister<string> | null;
  lifecycle: LWWRegister<LifecyclePayload> | null;
  placement: LWWRegister<PlacementPayload> | null;
  deadline: LWWRegister<LocalDay | null> | null;
  recurrence: LWWRegister<RecurrencePayload> | null;
  golden: LWWRegister<boolean> | null;
  touched_on: LWWRegister<LocalDay | null> | null;
  source: LWWRegister<TaskSource> | null;
  steps: Map<string, StepCRDTState>;
  tags: Map<string, LWWRegister<boolean>>;
}

/** Complete materialized state derived purely from the `ops` log. */
export interface MaterializedState {
  tasks: Map<string, Task>;
  seenDays: Set<LocalDay>;
  settings: Record<string, string>;
}

function createEmptyTaskState(taskId: string): TaskCRDTState {
  return {
    task_id: taskId.toLowerCase(),
    checkpoint_hlc: null,
    created_hlc: '',
    done_hlc: null,
    proposed_num: 1,
    is_rule_spawned: false,
    has_user_op: false,
    initial_deadline: null,
    known_series: new Set<string>(),
    text: null,
    lifecycle: null,
    placement: null,
    deadline: null,
    recurrence: null,
    golden: null,
    touched_on: null,
    source: null,
    steps: new Map(),
    tags: new Map(),
  };
}

function cloneTaskState(base: TaskCRDTState): TaskCRDTState {
  const steps = new Map<string, StepCRDTState>();
  for (const [k, s] of base.steps) {
    steps.set(k, {
      step_id: s.step_id,
      created_hlc: s.created_hlc,
      initialized: s.initialized,
      text: { ...s.text },
      done: { ...s.done },
      deleted: { ...s.deleted },
      position: { ...s.position },
    });
  }
  const tags = new Map<string, LWWRegister<boolean>>();
  for (const [k, r] of base.tags) {
    tags.set(k, { ...r });
  }
  return {
    task_id: base.task_id,
    checkpoint_hlc: base.checkpoint_hlc,
    created_hlc: base.created_hlc,
    done_hlc: base.done_hlc,
    proposed_num: base.proposed_num,
    is_rule_spawned: base.is_rule_spawned,
    has_user_op: base.has_user_op,
    initial_deadline: base.initial_deadline,
    known_series: new Set(base.known_series),
    text: base.text ? { ...base.text } : null,
    lifecycle: base.lifecycle ? { ...base.lifecycle, value: { ...base.lifecycle.value } } : null,
    placement: base.placement ? { ...base.placement, value: { ...base.placement.value } } : null,
    deadline: base.deadline ? { ...base.deadline } : null,
    recurrence: base.recurrence
      ? { ...base.recurrence, value: { ...base.recurrence.value } }
      : null,
    golden: base.golden ? { ...base.golden } : null,
    touched_on: base.touched_on ? { ...base.touched_on } : null,
    source: base.source ? { ...base.source } : null,
    steps,
    tags,
  };
}

function applyLWW<T>(
  current: LWWRegister<T> | null,
  value: T,
  hlc: string,
): LWWRegister<T> {
  if (current === null || hlc >= current.hlc) {
    return { value, hlc };
  }
  return current;
}

function decodePayload<T>(raw: string): T {
  try {
    return JSON.parse(raw) as T;
  } catch {
    throw new SafeError('could not decode op payload', { kind: 'storage' });
  }
}

function normalizeRecurrence(rec: RecurrencePayload): RecurrencePayload {
  return {
    repeat: rec.repeat ? normalizeRepeatRule(rec.repeat) : null,
    series: rec.series ? rec.series.toLowerCase() : null,
  };
}

function placeholderStep(stepId: string, hlc: string): StepCRDTState {
  return {
    step_id: stepId,
    created_hlc: '',
    initialized: false,
    text: { value: '', hlc: '' },
    done: { value: false, hlc: '' },
    deleted: { value: false, hlc: '' },
    position: { value: hlc, hlc: '' },
  };
}

function applyStepOp(op: Op, state: TaskCRDTState): void {
  const stepId = op.field;
  if (!stepId) return;

  switch (op.op_kind) {
    case 'step.add': {
      const payload = decodePayload<StepAddPayload>(op.payload);
      const existing = state.steps.get(stepId);
      if (existing) {
        if (!existing.created_hlc || op.hlc < existing.created_hlc) {
          existing.created_hlc = op.hlc;
        }
        if (op.source === 'rule' && existing.initialized) {
          // Duplicate deterministic UUIDv5 repeat step from a second offline device:
          // preserve existing sub-registers (e.g. user ticks or renames).
          return;
        }
        existing.initialized = true;
        existing.text = applyLWW(existing.text, payload.text, op.hlc);
        existing.done = applyLWW(existing.done, payload.done, op.hlc);
        existing.deleted = applyLWW(existing.deleted, false, op.hlc);
        existing.position = applyLWW(existing.position, payload.position, op.hlc);
      } else {
        state.steps.set(stepId, {
          step_id: stepId,
          created_hlc: op.hlc,
          initialized: true,
          text: { value: payload.text, hlc: op.hlc },
          done: { value: payload.done, hlc: op.hlc },
          deleted: { value: false, hlc: op.hlc },
          position: { value: payload.position, hlc: op.hlc },
        });
      }
      break;
    }

    case 'step.done': {
      const payload = decodePayload<StepDonePayload>(op.payload);
      const step = state.steps.get(stepId) ?? placeholderStep(stepId, op.hlc);
      step.done = applyLWW(step.done, payload.done, op.hlc);
      state.steps.set(stepId, step);
      break;
    }

    case 'step.rename': {
      const payload = decodePayload<StepRenamePayload>(op.payload);
      const step = state.steps.get(stepId) ?? placeholderStep(stepId, op.hlc);
      step.text = applyLWW(step.text, payload.text, op.hlc);
      state.steps.set(stepId, step);
      break;
    }

    case 'step.remove':
    case 'step.restore': {
      const payload = decodePayload<StepDeletePayload>(op.payload);
      const step = state.steps.get(stepId) ?? placeholderStep(stepId, op.hlc);
      step.deleted = applyLWW(step.deleted, payload.deleted, op.hlc);
      state.steps.set(stepId, step);
      break;
    }

    case 'step.move': {
      const payload = decodePayload<StepMovePayload>(op.payload);
      const step = state.steps.get(stepId) ?? placeholderStep(stepId, op.hlc);
      step.position = applyLWW(step.position, payload.position, op.hlc);
      state.steps.set(stepId, step);
      break;
    }

    default:
      break;
  }
}

function applyTagOp(op: Op, state: TaskCRDTState): void {
  const tag = op.field.trim().toLowerCase();
  if (!tag) return;
  const payload = decodePayload<TagPayload>(op.payload);
  state.tags.set(tag, applyLWW(state.tags.get(tag) ?? null, payload.present, op.hlc));
}

function applyTaskLevelOp(op: Op, state: TaskCRDTState): boolean {
  switch (op.op_kind) {
    case 'create':
    case 'next': {
      const payload = decodePayload<CreateTaskPayload>(op.payload);
      const recurrence = normalizeRecurrence(payload.recurrence);
      if (recurrence.series !== null) {
        state.known_series.add(recurrence.series);
      }

      const isDuplicateRuleSpawn = op.source === 'rule' && state.created_hlc !== '';
      if (state.created_hlc === '' || op.hlc < state.created_hlc) {
        state.created_hlc = op.hlc;
        state.proposed_num = Math.max(1, Math.trunc(payload.num));
        state.is_rule_spawned = op.op_kind === 'next' || op.source === 'rule';
        state.initial_deadline = payload.deadline;
      }

      if (isDuplicateRuleSpawn) {
        if (state.text === null) state.text = { value: payload.text, hlc: op.hlc };
        if (state.lifecycle === null) {
          state.lifecycle = { value: payload.lifecycle, hlc: op.hlc };
          if (payload.lifecycle.status === 'done') {
            state.done_hlc = op.hlc;
          }
        }
        if (state.placement === null) {
          state.placement = { value: payload.placement, hlc: op.hlc };
        }
        if (state.deadline === null) state.deadline = { value: payload.deadline, hlc: op.hlc };
        if (state.recurrence === null) state.recurrence = { value: recurrence, hlc: op.hlc };
        if (state.golden === null) state.golden = { value: payload.golden, hlc: op.hlc };
        if (state.touched_on === null) {
          state.touched_on = { value: payload.touched_on, hlc: op.hlc };
        }
        if (state.source === null) state.source = { value: payload.source, hlc: op.hlc };
      } else {
        state.text = applyLWW(state.text, payload.text, op.hlc);
        const prevLifecycleHlc = state.lifecycle?.hlc ?? '';
        state.lifecycle = applyLWW(state.lifecycle, payload.lifecycle, op.hlc);
        if (op.hlc >= prevLifecycleHlc) {
          if (payload.lifecycle.status === 'done') {
            if (state.done_hlc === null || op.hlc > state.done_hlc) {
              state.done_hlc = op.hlc;
            }
          } else if (prevLifecycleHlc === '') {
            state.done_hlc = null;
          }
        }
        state.placement = applyLWW(state.placement, payload.placement, op.hlc);
        state.deadline = applyLWW(state.deadline, payload.deadline, op.hlc);
        state.recurrence = applyLWW(state.recurrence, recurrence, op.hlc);
        state.golden = applyLWW(state.golden, payload.golden, op.hlc);
        state.touched_on = applyLWW(state.touched_on, payload.touched_on, op.hlc);
        state.source = applyLWW(state.source, payload.source, op.hlc);
      }
      return true;
    }

    case 'drift': {
      const payload = decodePayload<DriftPayload>(op.payload);
      // Guarded automatic drift:
      // 1) status === 'open' && in_today === true
      // 2) deadline has not arrived on or before left_on
      // 3) touched_on === expected_touched_on
      if (
        state.lifecycle?.value.status !== 'open' ||
        state.placement?.value.in_today !== true
      ) {
        return false;
      }
      const currentDeadline = state.deadline?.value ?? null;
      if (currentDeadline !== null && currentDeadline <= payload.left_on) {
        return false;
      }
      const currentTouchedOn = state.touched_on?.value ?? null;
      if (currentTouchedOn !== payload.expected_touched_on) {
        return false;
      }
      state.placement = applyLWW(
        state.placement,
        { in_today: payload.in_today, left_on: payload.left_on },
        op.hlc,
      );
      state.golden = applyLWW(state.golden, payload.golden, op.hlc);
      return true;
    }

    default: {
      switch (op.field) {
        case 'text': {
          const value = decodePayload<string>(op.payload);
          state.text = applyLWW(state.text, value, op.hlc);
          return true;
        }
        case 'lifecycle': {
          const value = decodePayload<LifecyclePayload>(op.payload);
          const prevHlc = state.lifecycle?.hlc ?? '';
          state.lifecycle = applyLWW(state.lifecycle, value, op.hlc);
          if (op.hlc >= prevHlc) {
            state.done_hlc = value.status === 'done' ? op.hlc : null;
          }
          return true;
        }
        case 'placement': {
          const value = decodePayload<PlacementPayload>(op.payload);
          state.placement = applyLWW(state.placement, value, op.hlc);
          return true;
        }
        case 'deadline': {
          const value = decodePayload<LocalDay | null>(op.payload);
          state.deadline = applyLWW(state.deadline, value, op.hlc);
          return true;
        }
        case 'recurrence': {
          const raw = decodePayload<RecurrencePayload>(op.payload);
          const value = normalizeRecurrence(raw);
          if (value.series !== null) {
            state.known_series.add(value.series);
          }
          state.recurrence = applyLWW(state.recurrence, value, op.hlc);
          return true;
        }
        case 'golden': {
          const value = decodePayload<boolean>(op.payload);
          state.golden = applyLWW(state.golden, value, op.hlc);
          return true;
        }
        case 'touched_on': {
          const value = decodePayload<LocalDay | null>(op.payload);
          state.touched_on = applyLWW(state.touched_on, value, op.hlc);
          return true;
        }
        case 'source': {
          const value = decodePayload<TaskSource>(op.payload);
          state.source = applyLWW(state.source, value, op.hlc);
          return true;
        }
        default:
          return false;
      }
    }
  }
}

function applyTaskOp(op: Op, state: TaskCRDTState): boolean {
  if (isUserOpSource(op.source)) {
    state.has_user_op = true;
  }
  switch (op.entity_type) {
    case 'task':
      return applyTaskLevelOp(op, state);
    case 'step':
      applyStepOp(op, state);
      return true;
    case 'tag':
      applyTagOp(op, state);
      return true;
    case 'seen_day':
    case 'setting':
      return false;
  }
}

/** Folds all `task`, `step`, and `tag` ops for a single task in strict `hlc ASC` order. */
export function reduceTask(
  base: TaskCRDTState | null,
  ops: readonly Op[],
): TaskCRDTState {
  const sorted = [...ops].sort((a, b) => compareHLC(a.hlc, b.hlc));
  const taskId = base?.task_id ?? sorted[0]?.entity_id.toLowerCase();
  if (!taskId) {
    throw new SafeError('cannot reduce empty task ops without base state', {
      kind: 'invalid_input',
    });
  }

  const state = base ? cloneTaskState(base) : createEmptyTaskState(taskId);
  for (const op of sorted) {
    if (state.checkpoint_hlc !== null && op.hlc <= state.checkpoint_hlc) {
      continue;
    }
    applyTaskOp(op, state);
    state.checkpoint_hlc = op.hlc;
  }
  return state;
}

/**
 * Returns the set of `hlc`s for `drift` ops that actually took effect during reduction
 * (used by `buildAuditLog` to collapse no-op duplicate offline drifts).
 */
export function effectiveDriftHlcs(taskOps: readonly Op[]): Set<string> {
  const sorted = [...taskOps].sort((a, b) => compareHLC(a.hlc, b.hlc));
  const first = sorted[0];
  if (!first) return new Set();

  const state = createEmptyTaskState(first.entity_id);
  const effective = new Set<string>();
  for (const op of sorted) {
    const applied = applyTaskOp(op, state);
    if (op.entity_type === 'task' && op.op_kind === 'drift' && applied) {
      effective.add(op.hlc);
    }
  }
  return effective;
}

/** G-Set union over `day.seen` ops. */
export function reduceSeenDays(
  base: ReadonlySet<LocalDay> | null,
  ops: readonly Op[],
): Set<LocalDay> {
  const result = new Set<LocalDay>(base ?? []);
  for (const op of ops) {
    if (op.entity_type === 'seen_day' && op.op_kind === 'day.seen') {
      if (isValidDay(op.entity_id)) {
        result.add(op.entity_id);
      }
    }
  }
  return result;
}

/** Per-key LWW over `setting.set` ops (`value: null` clears override). */
export function reduceSettings(
  base: ReadonlyMap<string, LWWRegister<string | null>> | null,
  ops: readonly Op[],
): Map<string, LWWRegister<string | null>> {
  const state = new Map<string, LWWRegister<string | null>>();
  if (base) {
    for (const [k, v] of base) {
      state.set(k, { ...v });
    }
  }
  const sorted = ops
    .filter((op) => op.entity_type === 'setting' && op.op_kind === 'setting.set')
    .sort((a, b) => compareHLC(a.hlc, b.hlc));
  for (const op of sorted) {
    const payload = decodePayload<SettingPayload>(op.payload);
    state.set(op.entity_id, applyLWW(state.get(op.entity_id) ?? null, payload.value, op.hlc));
  }
  return state;
}

/** Projects LWW setting registers to the active key/value map (omitting `null` resets). */
export function materializeSettings(
  registers: ReadonlyMap<string, LWWRegister<string | null>>,
): Record<string, string> {
  const out: Record<string, string> = {};
  const keys = [...registers.keys()].sort();
  for (const key of keys) {
    const reg = registers.get(key);
    if (reg && reg.value !== null) {
      out[key] = reg.value;
    }
  }
  return out;
}

/** Projects a single `TaskCRDTState` to a `Task` (returns `null` for partial out-of-order tasks). */
export function materializeTask(
  state: TaskCRDTState,
  assignedNum?: number,
): Task | null {
  if (!state.created_hlc || !state.text || !state.text.value) {
    return null;
  }

  const lifecycle: LifecyclePayload = state.lifecycle?.value ?? {
    status: 'open',
    closed_on: null,
  };
  const placement: PlacementPayload = state.placement?.value ?? {
    in_today: false,
    left_on: null,
  };
  const recurrence: RecurrencePayload = state.recurrence?.value ?? {
    repeat: null,
    series: null,
  };
  const deadline = state.deadline?.value ?? null;
  const golden = state.golden?.value ?? false;
  const touchedOn = state.touched_on?.value ?? null;
  const source: TaskSource = state.source?.value ?? 'manual';

  const activeTags: string[] = [];
  for (const [tag, reg] of state.tags) {
    if (reg.value) {
      activeTags.push(tag);
    }
  }
  activeTags.sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));

  const activeSteps: Step[] = [...state.steps.values()]
    .filter((s) => s.initialized && !s.deleted.value && s.text.value.length > 0)
    .sort((a, b) => {
      if (a.position.value !== b.position.value) {
        return a.position.value < b.position.value ? -1 : 1;
      }
      if (a.created_hlc !== b.created_hlc) {
        return a.created_hlc < b.created_hlc ? -1 : 1;
      }
      return a.step_id < b.step_id ? -1 : a.step_id > b.step_id ? 1 : 0;
    })
    .map((s) => ({ id: s.step_id, text: s.text.value, done: s.done.value }));

  return {
    id: state.task_id,
    num: assignedNum ?? Math.max(1, state.proposed_num),
    text: state.text.value,
    status: lifecycle.status,
    in_today: placement.in_today,
    deadline,
    repeat: recurrence.repeat,
    series: recurrence.series,
    tags: activeTags,
    steps: activeSteps,
    golden,
    touched_on: touchedOn,
    left_on: placement.left_on,
    source,
    closed_on: isClosedStatus(lifecycle.status) ? lifecycle.closed_on : null,
    created_hlc: state.created_hlc,
    done_hlc: lifecycle.status === 'done' ? state.done_hlc : null,
  };
}

/**
 * Deterministically assigns collision-free `tasks.num` across all materialized tasks
 * (including `void` tasks so short numbers are never reused).
 */
export function reconcileTaskNums(
  states: ReadonlyMap<string, TaskCRDTState>,
): Map<string, number> {
  const materialized = [...states.values()].filter(
    (s) => s.created_hlc !== '' && s.text !== null && s.text.value.length > 0,
  );
  materialized.sort((a, b) => {
    const cmp = compareHLC(a.created_hlc, b.created_hlc);
    if (cmp !== 0) return cmp;
    return a.task_id < b.task_id ? -1 : a.task_id > b.task_id ? 1 : 0;
  });

  const used = new Set<number>();
  const assigned = new Map<string, number>();

  for (const state of materialized) {
    let candidate = Math.max(1, state.proposed_num);
    while (used.has(candidate)) {
      candidate += 1;
    }
    used.add(candidate);
    assigned.set(state.task_id, candidate);
  }
  return assigned;
}

function isLaterSeriesPosition(
  lhsDeadline: LocalDay | null,
  lhsHlc: string,
  rhsDeadline: LocalDay | null,
  rhsHlc: string,
): boolean {
  if (lhsDeadline !== rhsDeadline) {
    if (lhsDeadline !== null && rhsDeadline !== null) {
      return lhsDeadline > rhsDeadline;
    }
    return lhsDeadline !== null;
  }
  return lhsHlc > rhsHlc;
}

/**
 * Applies anti-zombie repeating-task convergence and `one_open_task_per_series`
 * across all materialized tasks and their CRDT states.
 */
export function convergeSeries(
  tasks: ReadonlyMap<string, Task>,
  states: ReadonlyMap<string, TaskCRDTState>,
): Map<string, Task> {
  const result = new Map<string, Task>(tasks);

  const seriesMembers = new Map<string, Set<string>>();
  for (const [id, state] of states) {
    const task = result.get(id);
    if (!task) continue;
    const allSeries = new Set<string>(state.known_series);
    if (task.series !== null) {
      allSeries.add(task.series.toLowerCase());
    }
    for (const seriesId of allSeries) {
      let bucket = seriesMembers.get(seriesId);
      if (!bucket) {
        bucket = new Set<string>();
        seriesMembers.set(seriesId, bucket);
      }
      bucket.add(id);
    }
  }

  for (const [seriesId, memberSet] of seriesMembers) {
    const uniqueIds = [...memberSet];

    // 1) Anti-zombie suppression:
    // Any rule-spawned task with zero `user:*` ops currently in `seriesId` becomes `void`
    // whenever ANY other non-void task (open, done, dropped, or detached) in `seriesId`
    // has a strictly later deadline (or equal deadline & strictly higher `created_hlc`).
    for (const candidateId of uniqueIds) {
      const candidate = result.get(candidateId);
      const candState = states.get(candidateId);
      if (
        !candidate ||
        !candState ||
        candidate.status === 'void' ||
        candidate.series !== seriesId ||
        !candState.is_rule_spawned ||
        candState.has_user_op
      ) {
        continue;
      }

      const candDeadline = candidate.deadline ?? candState.initial_deadline;
      const superseded = uniqueIds.some((otherId) => {
        if (otherId === candidateId) return false;
        const other = result.get(otherId);
        const otherState = states.get(otherId);
        if (!other || !otherState || other.status === 'void') return false;
        const otherDeadline = other.deadline ?? otherState.initial_deadline;
        return isLaterSeriesPosition(
          otherDeadline,
          other.created_hlc,
          candDeadline,
          candidate.created_hlc,
        );
      });

      if (superseded) {
        result.set(candidateId, {
          ...candidate,
          status: 'void',
          in_today: false,
          golden: false,
          closed_on: null,
          done_hlc: null,
        });
      }
    }

    // 2) Resolve any remaining > 1 open tasks currently in `seriesId`:
    // Winner has furthest-forward deadline (tie-break: highest created_hlc, then id ASC).
    // All other open tasks detach (`repeat = null, series = null`), keeping user edits.
    const openInSeries: Task[] = [];
    for (const id of uniqueIds) {
      const t = result.get(id);
      if (t && t.status === 'open' && t.series === seriesId) {
        openInSeries.push(t);
      }
    }

    if (openInSeries.length > 1) {
      openInSeries.sort((a, b) => {
        if (a.deadline !== b.deadline) {
          if (a.deadline !== null && b.deadline !== null) {
            return a.deadline > b.deadline ? -1 : 1;
          }
          return a.deadline !== null ? -1 : 1;
        }
        if (a.created_hlc !== b.created_hlc) {
          return a.created_hlc > b.created_hlc ? -1 : 1;
        }
        return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
      });

      for (let i = 1; i < openInSeries.length; i++) {
        const loser = openInSeries[i]!;
        result.set(loser.id, {
          ...loser,
          repeat: null,
          series: null,
        });
      }
    }
  }

  return result;
}

/** Purely folds the entire `ops` log into materialized `tasks`, `seenDays`, and `settings`. */
export function replayAll(ops: readonly Op[]): MaterializedState {
  const taskOpsById = new Map<string, Op[]>();
  const seenOps: Op[] = [];
  const settingOps: Op[] = [];

  for (const op of ops) {
    switch (op.entity_type) {
      case 'task':
      case 'step':
      case 'tag': {
        const id = op.entity_id.toLowerCase();
        let list = taskOpsById.get(id);
        if (!list) {
          list = [];
          taskOpsById.set(id, list);
        }
        list.push(op);
        break;
      }
      case 'seen_day':
        seenOps.push(op);
        break;
      case 'setting':
        settingOps.push(op);
        break;
    }
  }

  const taskStates = new Map<string, TaskCRDTState>();
  for (const [id, entityOps] of taskOpsById) {
    taskStates.set(id, reduceTask(null, entityOps));
  }

  const nums = reconcileTaskNums(taskStates);
  const rawTasks = new Map<string, Task>();
  for (const [id, state] of taskStates) {
    const task = materializeTask(state, nums.get(id));
    if (task !== null) {
      rawTasks.set(id, task);
    }
  }

  const convergedTasks = convergeSeries(rawTasks, taskStates);
  const seenDays = reduceSeenDays(null, seenOps);
  const settingRegs = reduceSettings(null, settingOps);
  const settings = materializeSettings(settingRegs);

  return { tasks: convergedTasks, seenDays, settings };
}
