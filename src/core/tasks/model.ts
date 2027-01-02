import type { LocalDay } from '../clock.js';

/** Lifecycle status of a task. Tasks are never deleted; undone creations become `'void'`. */
export type TaskStatus = 'open' | 'done' | 'dropped' | 'void';

export function isClosedStatus(status: TaskStatus): boolean {
  return status === 'done' || status === 'dropped';
}

/** Where a task sits in the UI (`'today'`, `'maybe'`, or its closed/void status). */
export type Place = 'today' | 'maybe' | 'done' | 'dropped' | 'void';

export const OPEN_PLACES: readonly Place[] = ['today', 'maybe'] as const;

export function isOpenPlace(place: Place): boolean {
  return place === 'today' || place === 'maybe';
}

/** Origin recorded on a materialized task (`'manual'`, `'import'`, `'rule'`). */
export type TaskSource = 'manual' | 'import' | 'rule' | (string & {});

/** A checklist step belonging to a task. */
export interface Step {
  id: string;
  text: string;
  done: boolean;
}

/**
 * Recurrence rule matching canonical mono JSON shapes:
 * - `{"every":"day"}` (optional `"n": 2`)
 * - `{"every":"week","weekday":0}` (Monday = 0 ... Sunday = 6; optional `"n": 2`)
 * - `{"every":"month","day":31}` (1...31; optional `"n": 2`)
 * - `{"every":"year","month":2,"day":29}` (month 1...12, day 1...31; optional `"n": 2`)
 */
export type RepeatRule =
  | { every: 'day'; n?: number }
  | { every: 'week'; weekday: number; n?: number }
  | { every: 'month'; day: number; n?: number }
  | { every: 'year'; month: number; day: number; n?: number };

/** Strips redundant `n: 1` so serialized JSON matches canonical parity vectors. */
export function normalizeRepeatRule(rule: RepeatRule): RepeatRule {
  const n = rule.n !== undefined && rule.n > 1 ? Math.trunc(rule.n) : undefined;
  switch (rule.every) {
    case 'day':
      return n ? { every: 'day', n } : { every: 'day' };
    case 'week':
      return n
        ? { every: 'week', weekday: rule.weekday, n }
        : { every: 'week', weekday: rule.weekday };
    case 'month':
      return n
        ? { every: 'month', day: rule.day, n }
        : { every: 'month', day: rule.day };
    case 'year':
      return n
        ? { every: 'year', month: rule.month, day: rule.day, n }
        : { every: 'year', month: rule.month, day: rule.day };
  }
}

/** Materialized task projection. */
export interface Task {
  id: string;
  num: number;
  text: string;
  status: TaskStatus;
  in_today: boolean;
  deadline: LocalDay | null;
  repeat: RepeatRule | null;
  series: string | null;
  tags: string[];
  steps: Step[];
  golden: boolean;
  touched_on: LocalDay | null;
  left_on: LocalDay | null;
  source: TaskSource;
  closed_on: LocalDay | null;
  created_hlc: string;
  done_hlc: string | null;
}

/** A task paired with computed display metadata for Today/Maybe/Search/Day views. */
export interface TaskRow {
  task: Task;
  place: Place;
  age: number;
  moved: number;
  deadline_in: number | null;
  line_text: string;
}

/** Color palette choice for mono. */
export type Palette = 'nord' | 'gruvbox';

export const PALETTES: readonly Palette[] = ['nord', 'gruvbox'] as const;

export type SettingKey = 'full' | 'life' | 'soon' | 'palette';

/** Discrete stops and defaults for mono's opinionated dials. */
export const SETTING_STOPS = {
  full: {
    stops: [3, 5, 7, 10] as const,
    default: 5,
  },
  life: {
    stops: [3, 7, 14, 30] as const,
    default: 7,
  },
  soon: {
    stops: [3, 7, 14, 30] as const,
    default: 7,
  },
} as const;

/** Materialized settings snapshot. */
export interface Settings {
  /** Today's focus soft limit (`3`, `5`, `7`, `10`; default `5`). */
  full: number;
  /** Days passed over before a Today task drifts to Maybe (`3`, `7`, `14`, `30`; default `7`). */
  life: number;
  /** Days ahead for surfacing upcoming deadlines in Bubbled up (`3`, `7`, `14`, `30`; default `7`). */
  soon: number;
  /** Active color palette (`'nord'` or `'gruvbox'`; default `'nord'`). */
  palette: Palette;
}

export const DEFAULT_SETTINGS: Readonly<Settings> = Object.freeze({
  full: SETTING_STOPS.full.default,
  life: SETTING_STOPS.life.default,
  soon: SETTING_STOPS.soon.default,
  palette: 'nord',
});

/** Snaps `value` to the nearest allowed stop, breaking ties toward the smaller stop. */
export function snapSetting(
  value: number,
  stops: readonly number[],
  fallback: number,
): number {
  if (!Number.isFinite(value) || stops.length === 0) {
    return fallback;
  }
  let best = stops[0]!;
  let bestDist = Math.abs(best - value);
  for (let i = 1; i < stops.length; i++) {
    const candidate = stops[i]!;
    const dist = Math.abs(candidate - value);
    if (dist < bestDist || (dist === bestDist && candidate < best)) {
      best = candidate;
      bestDist = dist;
    }
  }
  return best;
}

/** Parses either a stored palette name (`'nord'`, `'gruvbox'`) or legacy index (`'0'`, `'1'`). */
export function parsePalette(raw: string): Palette | null {
  const trimmed = raw.trim().toLowerCase();
  if (trimmed === 'nord' || trimmed === '0') return 'nord';
  if (trimmed === 'gruvbox' || trimmed === '1') return 'gruvbox';
  return null;
}

/** Decodes a `Settings` snapshot from raw `set.<key>` key/value pairs. */
export function settingsFromStored(stored: Readonly<Record<string, string>>): Settings {
  const readInt = (
    storageKey: string,
    stops: readonly number[],
    fallback: number,
  ): number => {
    const raw = stored[storageKey];
    if (raw === undefined) return fallback;
    const parsed = Number.parseInt(raw.trim(), 10);
    if (Number.isNaN(parsed)) return fallback;
    return snapSetting(parsed, stops, fallback);
  };

  const rawPalette = stored['set.palette'];
  const palette = rawPalette !== undefined ? (parsePalette(rawPalette) ?? 'nord') : 'nord';

  return {
    full: readInt('set.full', SETTING_STOPS.full.stops, SETTING_STOPS.full.default),
    life: readInt('set.life', SETTING_STOPS.life.stops, SETTING_STOPS.life.default),
    soon: readInt('set.soon', SETTING_STOPS.soon.stops, SETTING_STOPS.soon.default),
    palette,
  };
}

/** Serializes settings to the `set.<key>` dictionary stored in the op-log/store. */
export function settingsToStored(settings: Settings): Record<string, string> {
  return {
    'set.full': String(
      snapSetting(settings.full, SETTING_STOPS.full.stops, SETTING_STOPS.full.default),
    ),
    'set.life': String(
      snapSetting(settings.life, SETTING_STOPS.life.stops, SETTING_STOPS.life.default),
    ),
    'set.soon': String(
      snapSetting(settings.soon, SETTING_STOPS.soon.stops, SETTING_STOPS.soon.default),
    ),
    'set.palette': settings.palette,
  };
}
