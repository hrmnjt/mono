import { SafeError } from './safe.js';

/**
 * A floating local calendar date (`YYYY-MM-DD`) without timezone or time-of-day.
 * Deadlines, `seen_days`, `touched_on`, `left_on`, and `closed_on` never shift
 * when traveling across time zones.
 */
export type LocalDay = string & { readonly __brand: 'LocalDay' };

/** Default week start: Saturday (`6` in Sunday = 0 ... Saturday = 6). */
export const WEEK_STARTS = 6;

const MS_PER_DAY = 86_400_000;
const HALF_DAY_MS = 43_200_000;

export function isLeapYear(year: number): boolean {
  return (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0;
}

export function daysInMonth(year: number, month: number): number {
  switch (month) {
    case 1:
    case 3:
    case 5:
    case 7:
    case 8:
    case 10:
    case 12:
      return 31;
    case 4:
    case 6:
    case 9:
    case 11:
      return 30;
    case 2:
      return isLeapYear(year) ? 29 : 28;
    default:
      return 0;
  }
}

function pad(value: number, width: number): string {
  return String(value).padStart(width, '0');
}

function formatDayUnchecked(year: number, month: number, day: number): LocalDay {
  return `${pad(year, 4)}-${pad(month, 2)}-${pad(day, 2)}` as LocalDay;
}

/** Strictly validates an exact 10-character ASCII Gregorian `YYYY-MM-DD` date. */
export function isValidDay(value: string): value is LocalDay {
  if (value.length !== 10 || value.charCodeAt(4) !== 45 || value.charCodeAt(7) !== 45) {
    return false;
  }
  const parseDigits = (start: number, count: number): number => {
    let acc = 0;
    for (let i = start; i < start + count; i++) {
      const code = value.charCodeAt(i);
      if (code < 48 || code > 57) return -1;
      acc = acc * 10 + (code - 48);
    }
    return acc;
  };
  const year = parseDigits(0, 4);
  const month = parseDigits(5, 2);
  const day = parseDigits(8, 2);
  if (year < 1 || year > 9999 || month < 1 || month > 12) {
    return false;
  }
  return day >= 1 && day <= daysInMonth(year, month);
}

/** Parses `YYYY-MM-DD` or returns `null` when invalid. */
export function tryParseDay(value: string): LocalDay | null {
  return isValidDay(value) ? value : null;
}

/** Parses `YYYY-MM-DD` or throws a `SafeError` (without echoing invalid input). */
export function parseDay(value: string): LocalDay {
  if (!isValidDay(value)) {
    throw new SafeError('invalid local calendar date', { kind: 'invalid_input' });
  }
  return value;
}

/** Constructs a validated `LocalDay` from `(year, month, day)`. */
export function makeDay(year: number, month: number, day: number): LocalDay {
  if (
    !Number.isInteger(year) ||
    !Number.isInteger(month) ||
    !Number.isInteger(day) ||
    year < 1 ||
    year > 9999 ||
    month < 1 ||
    month > 12 ||
    day < 1 ||
    day > daysInMonth(year, month)
  ) {
    throw new SafeError('invalid local calendar date', { kind: 'invalid_input' });
  }
  return formatDayUnchecked(year, month, day);
}

/** Constructs a `LocalDay`, clamping `day` to the target month's last valid day. */
export function clampedDay(year: number, month: number, day: number): LocalDay {
  const y = Math.min(Math.max(Math.trunc(year), 1), 9999);
  const m = Math.min(Math.max(Math.trunc(month), 1), 12);
  const maxDay = daysInMonth(y, m);
  const d = Math.min(Math.max(Math.trunc(day), 1), maxDay);
  return formatDayUnchecked(y, m, d);
}

export function dayParts(day: LocalDay): { year: number; month: number; day: number } {
  return {
    year: Number(day.slice(0, 4)),
    month: Number(day.slice(5, 7)),
    day: Number(day.slice(8, 10)),
  };
}

/** Days since 1970-01-01 using Howard Hinnant's civil-to-days algorithm. */
export function dayToEpochDays(day: LocalDay): number {
  const { year, month, day: d } = dayParts(day);
  const y = year - (month <= 2 ? 1 : 0);
  const era = Math.floor(y / 400);
  const yoe = y - era * 400;
  const mAdj = month + (month > 2 ? -3 : 9);
  const doy = Math.floor((153 * mAdj + 2) / 5) + d - 1;
  const doe = yoe * 365 + Math.floor(yoe / 4) - Math.floor(yoe / 100) + doy;
  return era * 146_097 + doe - 719_468;
}

/** Converts days since 1970-01-01 back to a Gregorian `LocalDay`. */
export function dayFromEpochDays(days: number): LocalDay {
  const z = Math.trunc(days) + 719_468;
  const era = Math.floor(z / 146_097);
  const doe = z - era * 146_097;
  const yoe = Math.floor(
    (doe -
      Math.floor(doe / 1460) +
      Math.floor(doe / 36_524) -
      Math.floor(doe / 146_096)) /
      365,
  );
  const y = yoe + era * 400;
  const doy = doe - (365 * yoe + Math.floor(yoe / 4) - Math.floor(yoe / 100));
  const mp = Math.floor((5 * doy + 2) / 153);
  const d = doy - Math.floor((153 * mp + 2) / 5) + 1;
  const m = mp + (mp < 10 ? 3 : -9);
  const finalYear = y + (m <= 2 ? 1 : 0);
  return formatDayUnchecked(finalYear, m, d);
}

/** Extracts the local calendar date from a JavaScript `Date`. */
export function dayFromDate(date: Date): LocalDay {
  return clampedDay(date.getFullYear(), date.getMonth() + 1, date.getDate());
}

/** Returns `day` shifted by `days` (positive or negative). */
export function addDays(day: LocalDay, days: number): LocalDay {
  return dayFromEpochDays(dayToEpochDays(day) + Math.trunc(days));
}

/**
 * Signed day delta from `from` to `to` (`to - from`).
 * Positive when `to` is in the future relative to `from`.
 */
export function diffDays(from: LocalDay, to: LocalDay): number {
  return dayToEpochDays(to) - dayToEpochDays(from);
}

/** Advances `day` by `months`, clamping to the target month's length. */
export function addMonths(
  day: LocalDay,
  months: number,
  preferredDay?: number,
): LocalDay {
  const parts = dayParts(day);
  const total = parts.year * 12 + (parts.month - 1) + Math.trunc(months);
  const targetYear = Math.floor(total / 12);
  const targetMonth = total - targetYear * 12 + 1;
  return clampedDay(targetYear, targetMonth, preferredDay ?? parts.day);
}

/** Advances `day` by `years`, clamping Feb 29 to Feb 28 in non-leap years. */
export function addYears(
  day: LocalDay,
  years: number,
  preferredDay?: number,
): LocalDay {
  const parts = dayParts(day);
  return clampedDay(parts.year + Math.trunc(years), parts.month, preferredDay ?? parts.day);
}

/** Weekday with Monday = 0 ... Sunday = 6 (matches Python `date.weekday()`). */
export function weekdayMonday0(day: LocalDay): number {
  return (((dayToEpochDays(day) + 3) % 7) + 7) % 7;
}

/** Weekday with Sunday = 0 ... Saturday = 6 (matches `WEEK_STARTS = 6`). */
export function weekdaySunday0(day: LocalDay): number {
  return (((dayToEpochDays(day) + 4) % 7) + 7) % 7;
}

/** First day of the week containing `day` (default: Saturday). */
export function startOfWeek(day: LocalDay, weekStartsSunday0 = WEEK_STARTS): LocalDay {
  const offset = (weekdaySunday0(day) - weekStartsSunday0 + 7) % 7;
  return addDays(day, -offset);
}

/** Last day of the week containing `day` (default: Friday). */
export function weekEnd(day: LocalDay, weekStartsSunday0 = WEEK_STARTS): LocalDay {
  return addDays(startOfWeek(day, weekStartsSunday0), 6);
}

/** Time abstraction injected across mono so tests are 100% deterministic. */
export interface Clock {
  today(): LocalDay;
  now(): Date;
  nowMs(): number;
}

/** Production clock backed by system wall-clock time. */
export class SystemClock implements Clock {
  today(): LocalDay {
    return dayFromDate(new Date());
  }

  now(): Date {
    return new Date();
  }

  nowMs(): number {
    return Date.now();
  }
}

/** Deterministic immutable clock for tests and demo mode. */
export class FixedClock implements Clock {
  readonly fixedToday: LocalDay;
  private readonly fixedNowMs: number;

  constructor(today: LocalDay | string, now?: Date | string | number) {
    this.fixedToday = parseDay(today);
    if (now === undefined) {
      this.fixedNowMs = dayToEpochDays(this.fixedToday) * MS_PER_DAY + HALF_DAY_MS;
    } else if (typeof now === 'number') {
      this.fixedNowMs = Math.trunc(now);
    } else if (now instanceof Date) {
      this.fixedNowMs = now.getTime();
    } else {
      const parsed = Date.parse(now);
      if (Number.isNaN(parsed)) {
        throw new SafeError('invalid clock timestamp', { kind: 'invalid_input' });
      }
      this.fixedNowMs = parsed;
    }
  }

  today(): LocalDay {
    return this.fixedToday;
  }

  now(): Date {
    return new Date(this.fixedNowMs);
  }

  nowMs(): number {
    return this.fixedNowMs;
  }

  advanceDays(days: number): FixedClock {
    const wholeDays = Math.trunc(days);
    return new FixedClock(
      addDays(this.fixedToday, wholeDays),
      this.fixedNowMs + wholeDays * MS_PER_DAY,
    );
  }

  advanceMs(ms: number): FixedClock {
    return new FixedClock(this.fixedToday, this.fixedNowMs + Math.trunc(ms));
  }
}
