import type { LocalDay } from './clock.js';
import { SafeError, safeCount } from './safe.js';
import type { RepeatRule, TaskSource, TaskStatus } from './tasks/model.js';

/** Entity class targeted by an immutable op-log record. */
export type EntityType = 'task' | 'step' | 'tag' | 'seen_day' | 'setting';

/** Actor/origin recorded on an immutable op (`ops.source`). */
export type OpSource =
  | 'user:web'
  | 'user:ios'
  | 'user:mac'
  | 'import'
  | 'rule'
  | 'auto';

export function isUserOpSource(source: OpSource): boolean {
  return source === 'user:web' || source === 'user:ios' || source === 'user:mac';
}

/** Canonical op-kind taxonomy matching `docs/local-first-design.md`. */
export type OpKind =
  // Task ops
  | 'create'
  | 'next'
  | 'edit'
  | 'move'
  | 'stay'
  | 'park'
  | 'drift'
  | 'golden'
  | 'ungolden'
  | 'done'
  | 'drop'
  | 'reopen'
  | 'undo'
  | 'redo'
  // Step ops
  | 'step.add'
  | 'step.done'
  | 'step.rename'
  | 'step.remove'
  | 'step.restore'
  | 'step.move'
  // Tag ops
  | 'tag.add'
  | 'tag.remove'
  // Seen-day ops
  | 'day.seen'
  // Setting ops
  | 'setting.set';

/** Scalar and coupled register field names for `entity_type === 'task'` ops. */
export type TaskField =
  | 'text'
  | 'lifecycle'
  | 'placement'
  | 'deadline'
  | 'recurrence'
  | 'golden'
  | 'touched_on'
  | 'source';

/** Hard upper bound per serialized op (512 KB). */
export const MAX_OP_BYTES = 512 * 1024;

/** One immutable op-log record stored locally and synced inside encrypted batches. */
export interface Op {
  hlc: string;
  grp: string;
  entity_type: EntityType;
  entity_id: string;
  op_kind: OpKind;
  field: string;
  payload: string;
  prev_payload: string | null;
  source: OpSource;
  undoes_grp: string | null;
  device_id: string;
}

// MARK: - Typed Op Payloads

export interface LifecyclePayload {
  status: TaskStatus;
  closed_on: LocalDay | null;
}

export interface PlacementPayload {
  in_today: boolean;
  left_on: LocalDay | null;
}

export interface RecurrencePayload {
  repeat: RepeatRule | null;
  series: string | null;
}

export interface CreateTaskPayload {
  num: number;
  text: string;
  lifecycle: LifecyclePayload;
  placement: PlacementPayload;
  deadline: LocalDay | null;
  recurrence: RecurrencePayload;
  golden: boolean;
  touched_on: LocalDay | null;
  source: TaskSource;
}

export interface DriftPayload {
  in_today: boolean;
  left_on: LocalDay;
  golden: boolean;
  expected_touched_on: LocalDay | null;
}

export interface StepAddPayload {
  text: string;
  done: boolean;
  position: string;
}

export interface StepDonePayload {
  done: boolean;
}

export interface StepRenamePayload {
  text: string;
}

export interface StepDeletePayload {
  deleted: boolean;
}

export interface StepMovePayload {
  position: string;
}

export interface TagPayload {
  present: boolean;
}

export interface SettingPayload {
  value: string | null;
}

// MARK: - Canonical Deterministic JSON

function sortForCanonicalJSON(value: unknown): unknown {
  if (value === null || typeof value !== 'object') {
    return value;
  }
  if (Array.isArray(value)) {
    return value.map(sortForCanonicalJSON);
  }
  if (typeof (value as { toJSON?: unknown }).toJSON === 'function') {
    return sortForCanonicalJSON((value as { toJSON: () => unknown }).toJSON());
  }
  const record = value as Record<string, unknown>;
  const keys = Object.keys(record).sort();
  const out: Record<string, unknown> = {};
  for (const key of keys) {
    const v = record[key];
    if (v !== undefined) {
      out[key] = sortForCanonicalJSON(v);
    }
  }
  return out;
}

/** Deterministic sorted-key compact JSON stringify. */
export function canonicalJSON(value: unknown): string {
  const result = JSON.stringify(sortForCanonicalJSON(value));
  if (result === undefined) {
    throw new SafeError('could not encode canonical JSON', { kind: 'internal' });
  }
  return result;
}

const utf8Encoder = new TextEncoder();

/** Enforces the 512 KB per-op serialization cap. */
export function validateOpSize(op: Op): void {
  const bytes = utf8Encoder.encode(canonicalJSON(op)).byteLength;
  if (bytes > MAX_OP_BYTES) {
    throw new SafeError('that line is too long for mono', {
      kind: 'invalid_input',
      facts: [safeCount('bytes', bytes)],
    });
  }
}
