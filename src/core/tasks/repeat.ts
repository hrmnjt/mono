import {
  type LocalDay,
  addDays,
  addMonths,
  clampedDay,
  dayParts,
  weekdayMonday0,
} from '../clock.js';
import { SafeError } from '../safe.js';
import { type RepeatRule, normalizeRepeatRule } from './model.js';

/** Lowercase weekday names indexed Sunday = 0 ... Saturday = 6. */
export const WEEKDAYS_SUN0: readonly string[] = [
  'sunday',
  'monday',
  'tuesday',
  'wednesday',
  'thursday',
  'friday',
  'saturday',
] as const;

/** Lowercase weekday names indexed Monday = 0 ... Sunday = 6 (matches `RepeatRule.weekday`). */
export const WEEKDAYS_MON0: readonly string[] = [
  'monday',
  'tuesday',
  'wednesday',
  'thursday',
  'friday',
  'saturday',
  'sunday',
] as const;

/** Single-letter weekday headers indexed Sunday = 0 ... Saturday = 6. */
export const WEEKDAY_LETTERS_SUN0: readonly string[] = [
  'S',
  'M',
  'T',
  'W',
  'T',
  'F',
  'S',
] as const;

/** Lowercase full month names indexed 0 = January ... 11 = December. */
export const MONTH_NAMES: readonly string[] = [
  'january',
  'february',
  'march',
  'april',
  'may',
  'june',
  'july',
  'august',
  'september',
  'october',
  'november',
  'december',
] as const;

/** 3-letter lowercase month abbreviations indexed 0 = jan ... 11 = dec. */
export const MONTH_SHORT: readonly string[] = [
  'jan',
  'feb',
  'mar',
  'apr',
  'may',
  'jun',
  'jul',
  'aug',
  'sep',
  'oct',
  'nov',
  'dec',
] as const;

/** Collapses arbitrary whitespace into single spaces and trims ends. */
export function normalizeSpaces(raw: string): string {
  return raw.trim().replace(/\s+/g, ' ');
}

/** Prefix lookup into a lowercase table, requiring at least 3 characters. */
export function matchPrefix(names: readonly string[], word: string): number | null {
  if (word.length < 3) return null;
  for (let i = 0; i < names.length; i++) {
    if (names[i]!.startsWith(word)) {
      return i;
    }
  }
  return null;
}

/** Formats a day of month with English ordinal suffix (`1st`, `2nd`, `3rd`, `11th`, `31st`). */
export function ordinal(day: number): string {
  const mod100 = day % 100;
  let suffix = 'th';
  if (mod100 < 11 || mod100 > 13) {
    switch (day % 10) {
      case 1:
        suffix = 'st';
        break;
      case 2:
        suffix = 'nd';
        break;
      case 3:
        suffix = 'rd';
        break;
    }
  }
  return `${day}${suffix}`;
}

function capitalize(word: string): string {
  return word.length === 0 ? word : word[0]!.toUpperCase() + word.slice(1);
}

function ruleInterval(rule: RepeatRule): number {
  return rule.n !== undefined && rule.n > 1 ? Math.trunc(rule.n) : 1;
}

/**
 * Returns the first calendar day matching `rule` strictly later than `after`.
 *
 * Parity with `tests/fixtures/parity_vectors.json`:
 * - Daily: `after + n days`
 * - Weekly: next matching weekday when `n == 1`; `after + 7 * n days` when `n > 1`
 * - Monthly: same month when `n == 1` and clamped day is `> after`; otherwise `+ n months`
 *   clamped to the target month's length (31st -> Feb 28/29, Apr 30)
 * - Yearly: same year when `n == 1` and clamped `(month, day)` is `> after`; otherwise
 *   `after.year + n` clamped (Feb 29 -> Feb 28 in non-leap years including 2100)
 */
export function nextAfter(rule: RepeatRule, after: LocalDay): LocalDay {
  const n = ruleInterval(rule);
  switch (rule.every) {
    case 'day':
      return addDays(after, n);

    case 'week':
      if (n === 1) {
        const delta = (((rule.weekday - weekdayMonday0(after) - 1) % 7) + 7) % 7 + 1;
        return addDays(after, delta);
      }
      return addDays(after, 7 * n);

    case 'month': {
      const { year, month } = dayParts(after);
      if (n === 1) {
        const thisMonth = clampedDay(year, month, rule.day);
        if (thisMonth > after) {
          return thisMonth;
        }
      }
      return addMonths(after, n, rule.day);
    }

    case 'year': {
      const { year } = dayParts(after);
      if (n === 1) {
        const thisYear = clampedDay(year, rule.month, rule.day);
        if (thisYear > after) {
          return thisYear;
        }
      }
      return clampedDay(year + n, rule.month, rule.day);
    }
  }
}

/**
 * Full-word description of `rule` (`"every week on Friday"`, `"every month on the 15th"`,
 * `"every March on the 15th"`, `"every 2 weeks"`).
 */
export function phraseRepeat(rule: RepeatRule): string {
  const n = ruleInterval(rule);
  if (n > 1) {
    return `every ${n} ${rule.every}s`;
  }
  switch (rule.every) {
    case 'day':
      return 'every day';
    case 'week':
      return `every week on ${capitalize(WEEKDAYS_MON0[rule.weekday]!)}`;
    case 'month':
      return `every month on the ${ordinal(rule.day)}`;
    case 'year':
      return `every ${capitalize(MONTH_NAMES[rule.month - 1]!)} on the ${ordinal(rule.day)}`;
  }
}

/**
 * Concise rule text for inline display and one-line editing
 * (`"every day"`, `"every week"`, `"every 2 weeks"`, `"every month"`, `"every year"`).
 */
export function shortPhraseRepeat(rule: RepeatRule): string {
  const n = ruleInterval(rule);
  return n === 1 ? `every ${rule.every}` : `every ${n} ${rule.every}s`;
}

function parseRequiredOrdinalDay(token: string): number | null {
  const match = /^([0-9]{1,2})(?:st|nd|rd|th)$/.exec(token);
  if (!match) return null;
  const n = Number.parseInt(match[1]!, 10);
  return n >= 1 && n <= 31 ? n : null;
}

function parseCountDigits(token: string): number | null {
  if (!/^[0-9]{1,2}$/.test(token)) return null;
  const n = Number.parseInt(token, 10);
  return n >= 1 ? n : null;
}

function parseUnitSingularOrPlural(
  token: string,
): 'day' | 'week' | 'month' | 'year' | null {
  switch (token) {
    case 'day':
    case 'days':
      return 'day';
    case 'week':
    case 'weeks':
      return 'week';
    case 'month':
    case 'months':
      return 'month';
    case 'year':
    case 'years':
      return 'year';
    default:
      return null;
  }
}

function requireAnchor(anchor?: LocalDay): LocalDay {
  if (anchor === undefined) {
    throw new SafeError(
      'that repeat needs a day to count from, and the task has none',
      { kind: 'invalid_input' },
    );
  }
  return anchor;
}

/**
 * Strict repeat-phrase parser, filling open days from `anchor` when supplied.
 * Throws `SafeError` for unknown phrases or missing anchor days.
 */
export function parseRepeatStrict(words: string, anchor?: LocalDay): RepeatRule {
  const cleaned = normalizeSpaces(words).toLowerCase();
  const tokens = cleaned.length > 0 ? cleaned.split(' ') : [];
  if (tokens.length < 2 || tokens[0] !== 'every') {
    throw new SafeError('that is not a repeat mono knows', { kind: 'invalid_input' });
  }

  const rest = tokens.slice(1);

  // 1) "every day"
  if (rest.length === 1 && rest[0] === 'day') {
    return { every: 'day' };
  }

  // 2) "every week" | "every week on <weekday>"
  if (rest[0] === 'week') {
    if (rest.length === 1) {
      const day = requireAnchor(anchor);
      return { every: 'week', weekday: weekdayMonday0(day) };
    }
    if (rest.length === 3 && rest[1] === 'on') {
      const idx = WEEKDAYS_MON0.indexOf(rest[2]!);
      if (idx >= 0) {
        return { every: 'week', weekday: idx };
      }
    }
    throw new SafeError('that is not a repeat mono knows', { kind: 'invalid_input' });
  }

  // 3) "every month" | "every month on the <1..31>(st|nd|rd|th)"
  if (rest[0] === 'month') {
    if (rest.length === 1) {
      const day = requireAnchor(anchor);
      return { every: 'month', day: dayParts(day).day };
    }
    if (rest.length === 4 && rest[1] === 'on' && rest[2] === 'the') {
      const num = parseRequiredOrdinalDay(rest[3]!);
      if (num !== null) {
        return { every: 'month', day: num };
      }
    }
    throw new SafeError('that is not a repeat mono knows', { kind: 'invalid_input' });
  }

  // 4) "every year"
  if (rest.length === 1 && rest[0] === 'year') {
    const day = requireAnchor(anchor);
    const parts = dayParts(day);
    return { every: 'year', month: parts.month, day: parts.day };
  }

  // 5) "every <month>" | "every <month> on the <1..31>(st|nd|rd|th)"
  const monthIdx = MONTH_NAMES.indexOf(rest[0]!);
  if (monthIdx >= 0) {
    const month = monthIdx + 1;
    if (rest.length === 1) {
      const day = requireAnchor(anchor);
      return { every: 'year', month, day: dayParts(day).day };
    }
    if (rest.length === 4 && rest[1] === 'on' && rest[2] === 'the') {
      const num = parseRequiredOrdinalDay(rest[3]!);
      if (num !== null) {
        return { every: 'year', month, day: num };
      }
    }
    throw new SafeError('that is not a repeat mono knows', { kind: 'invalid_input' });
  }

  // 6) "every <1..99> (day|week|month|year)s?"
  if (rest.length === 2) {
    const n = parseCountDigits(rest[0]!);
    const unit = parseUnitSingularOrPlural(rest[1]!);
    if (n !== null && unit !== null) {
      if (unit === 'day') {
        return normalizeRepeatRule({ every: 'day', n });
      }
      const day = requireAnchor(anchor);
      const parts = dayParts(day);
      switch (unit) {
        case 'week':
          return normalizeRepeatRule({ every: 'week', weekday: weekdayMonday0(day), n });
        case 'month':
          return normalizeRepeatRule({ every: 'month', day: parts.day, n });
        case 'year':
          return normalizeRepeatRule({
            every: 'year',
            month: parts.month,
            day: parts.day,
            n,
          });
      }
    }
  }

  throw new SafeError('that is not a repeat mono knows', { kind: 'invalid_input' });
}

/**
 * Parses a repeat phrase, returning `null` if unknown or if an anchor day is required
 * and omitted.
 */
export function parseRepeat(words: string, anchor?: LocalDay): RepeatRule | null {
  try {
    return parseRepeatStrict(words, anchor);
  } catch {
    return null;
  }
}
