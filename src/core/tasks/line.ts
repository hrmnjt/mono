import {
  type LocalDay,
  addDays,
  addMonths,
  dayParts,
  daysInMonth,
  makeDay,
  weekdayMonday0,
  weekdaySunday0,
} from '../clock.js';
import { SafeError } from '../safe.js';
import { type RepeatRule, type Task, normalizeRepeatRule } from './model.js';
import {
  MONTH_NAMES,
  MONTH_SHORT,
  WEEKDAYS_SUN0,
  matchPrefix,
  normalizeSpaces,
  parseRepeat,
  shortPhraseRepeat,
} from './repeat.js';

/** Parsed deadline / placement directive from `>` or the `p` (due) bar. */
export interface ParsedDue {
  day: LocalDay | null;
  repeat: RepeatRule | null;
  maybe: boolean;
  in_today: boolean;
  clear: boolean;
}

/** Result of parsing one task line (`text`, `deadline`, `repeat`, `tags`, `in_today`, `maybe`, `unread`). */
export interface ParsedLine {
  text: string;
  deadline: LocalDay | null;
  repeat: RepeatRule | null;
  tags: string[];
  in_today: boolean;
  maybe: boolean;
  unread: string[];
}

/** Result of parsing one line typed in the top capture bar (`- step`, `x done`, or plain task). */
export type ParsedAddLine =
  | { kind: 'step'; text: string }
  | { kind: 'done'; line: ParsedLine }
  | { kind: 'task'; line: ParsedLine };

const TAG_PATTERN =
  /^#\p{Alphabetic}[\p{Alphabetic}\p{Decimal_Number}\p{Nonspacing_Mark}\p{Spacing_Mark}\p{Connector_Punctuation}-]*$/u;

/**
 * Returns the lowercased tag name if `word` is a `#tag` (starts with `#` followed by
 * a Unicode letter, then word chars or `-`). Numeric `#42` and bare `#` return `null`.
 */
export function isTag(word: string): string | null {
  if (!TAG_PATTERN.test(word)) {
    return null;
  }
  return word.slice(1).toLowerCase();
}

function tryMakeDay(year: number, month: number, day: number): LocalDay | null {
  if (
    !Number.isInteger(year) ||
    !Number.isInteger(month) ||
    !Number.isInteger(day) ||
    year < 1 ||
    year > 9999 ||
    month < 1 ||
    month > 12
  ) {
    return null;
  }
  const maxD = daysInMonth(year, month);
  if (day < 1 || day > maxD) return null;
  return makeDay(year, month, day);
}

function parseOffset(s: string, today: LocalDay): LocalDay | null {
  const match = /^(\+)?([0-9]{1,3}) ?(d|w|m|y|days?|weeks?|months?|years?)?$/.exec(s);
  if (!match) return null;
  const hasPlus = match[1] === '+';
  const n = Number.parseInt(match[2]!, 10);
  const unitToken = match[3] ?? '';
  if (!unitToken && !hasPlus) return null;

  const unit = unitToken ? unitToken[0]! : 'd';
  switch (unit) {
    case 'd':
      return addDays(today, n);
    case 'w':
      return addDays(today, 7 * n);
    case 'm':
      return addMonths(today, n);
    case 'y':
      return addMonths(today, 12 * n);
    default:
      return null;
  }
}

function parseISODate(s: string): LocalDay | null {
  const match = /^([0-9]{4})-([0-9]{1,2})-([0-9]{1,2})$/.exec(s);
  if (!match) return null;
  return tryMakeDay(
    Number.parseInt(match[1]!, 10),
    Number.parseInt(match[2]!, 10),
    Number.parseInt(match[3]!, 10),
  );
}

function parseCompactISODate(s: string): LocalDay | null {
  const match = /^([0-9]{4})([0-9]{2})([0-9]{2})$/.exec(s);
  if (!match) return null;
  return tryMakeDay(
    Number.parseInt(match[1]!, 10),
    Number.parseInt(match[2]!, 10),
    Number.parseInt(match[3]!, 10),
  );
}

function parseDayMonthOrMonthDay(s: string, today: LocalDay): LocalDay | null {
  let dayValue: number | null = null;
  let monthWord: string | null = null;
  let yearValue: number | null = null;

  const dm = /^([0-9]{1,2})(?:st|nd|rd|th)? ?([a-z]{3,9})(?: ([0-9]{4}))?$/.exec(s);
  if (dm) {
    dayValue = Number.parseInt(dm[1]!, 10);
    monthWord = dm[2]!;
    yearValue = dm[3] !== undefined ? Number.parseInt(dm[3], 10) : null;
  } else {
    const md = /^([a-z]{3,9}) ?([0-9]{1,2})(?:st|nd|rd|th)?(?:,? ([0-9]{4}))?$/.exec(s);
    if (md) {
      monthWord = md[1]!;
      dayValue = Number.parseInt(md[2]!, 10);
      yearValue = md[3] !== undefined ? Number.parseInt(md[3], 10) : null;
    }
  }

  if (dayValue === null || monthWord === null) return null;
  const monthIdx = matchPrefix(MONTH_NAMES, monthWord);
  if (monthIdx === null) return null;
  const month = monthIdx + 1;

  if (yearValue !== null) {
    return tryMakeDay(yearValue, month, dayValue);
  }
  const { year } = dayParts(today);
  const thisYear = tryMakeDay(year, month, dayValue);
  if (thisYear !== null && thisYear >= today) {
    return thisYear;
  }
  return tryMakeDay(year + 1, month, dayValue);
}

function parseDayOnly(s: string): number | null {
  const match = /^([0-9]{1,2})(?:st|nd|rd|th)?$/.exec(s);
  if (!match) return null;
  return Number.parseInt(match[1]!, 10);
}

/**
 * Parses natural words for a calendar day relative to `today`:
 * `today`, `tomorrow`, `+3`, `2w`, `1m`, `fri`, `eom`, `weekend`, `next week`,
 * `12 mar`, `mar 12`, `mar`, `2026-03-15`, `20260315`, `15th`.
 */
export function readDay(words: string, today: LocalDay): LocalDay | null {
  const s = normalizeSpaces(words).toLowerCase();
  if (!s) return null;

  if (s === 'today' || s === 'tod' || s === 'now') {
    return today;
  }
  if (s === 'tomorrow' || s === 'tom' || s === 'tmr') {
    return addDays(today, 1);
  }

  const offset = parseOffset(s, today);
  if (offset !== null) return offset;

  const wd = weekdaySunday0(today);
  const parts = dayParts(today);

  if (s === 'next week') {
    const delta = (8 - wd) % 7;
    return addDays(today, delta === 0 ? 7 : delta);
  }
  if (s === 'weekend') {
    const delta = (6 - wd + 7) % 7;
    return addDays(today, delta === 0 ? 7 : delta);
  }
  if (s === 'next month') {
    const nextYear = parts.month < 12 ? parts.year : parts.year + 1;
    const nextMonth = parts.month < 12 ? parts.month + 1 : 1;
    return tryMakeDay(nextYear, nextMonth, 1);
  }
  if (s === 'next year') {
    return tryMakeDay(parts.year + 1, 1, 1);
  }
  if (s === 'eom' || s === 'end of month') {
    return tryMakeDay(parts.year, parts.month, daysInMonth(parts.year, parts.month));
  }

  const iso = parseISODate(s) ?? parseCompactISODate(s);
  if (iso !== null) return iso;

  // A weekday is always the next occurrence, never today.
  const hitDay = matchPrefix(WEEKDAYS_SUN0, s);
  if (hitDay !== null) {
    const delta = (hitDay - wd + 7) % 7;
    return addDays(today, delta === 0 ? 7 : delta);
  }

  // A month alone is its 1st day, the next time that month starts.
  const hitMonth = matchPrefix(MONTH_NAMES, s);
  if (hitMonth !== null) {
    const month = hitMonth + 1;
    const year = month > parts.month ? parts.year : parts.year + 1;
    return tryMakeDay(year, month, 1);
  }

  const dmOrMd = parseDayMonthOrMonthDay(s, today);
  if (dmOrMd !== null) return dmOrMd;

  const dayOnly = parseDayOnly(s);
  if (dayOnly !== null) {
    for (let k = 0; k < 12; k++) {
      const total = parts.year * 12 + (parts.month - 1) + k;
      const yr = Math.floor(total / 12);
      const mo = total - yr * 12 + 1;
      const cand = tryMakeDay(yr, mo, dayOnly);
      if (cand !== null && cand >= today) {
        return cand;
      }
    }
  }

  return null;
}

function splitOnEvery(s: string): { prefix: string; everyPart: string } | null {
  const match = /^(.*?) ?\bevery (.+)$/i.exec(s);
  if (!match) return null;
  const prefix = match[1]!.trim();
  const everyPart = match[2]!.trim();
  if (!everyPart) return null;
  return { prefix, everyPart };
}

function readEvery(
  words: string,
  anchor: LocalDay,
): { rule: RepeatRule; startDay: LocalDay } | null {
  const s = normalizeSpaces(words).toLowerCase();

  // 1) Try full repeat phrase grammar first.
  const fullRule = parseRepeat(`every ${s}`, anchor);
  if (fullRule !== null) {
    return { rule: fullRule, startDay: anchor };
  }

  // 2) Shorthands: 'day', '2 weeks', '3 days', etc.
  const tokens = s.split(' ');
  if (tokens.length === 1 || tokens.length === 2) {
    let n: number | null = null;
    let unitToken = '';
    if (tokens.length === 1) {
      n = 1;
      unitToken = tokens[0]!;
    } else if (/^[0-9]{1,2}$/.test(tokens[0]!)) {
      const parsedN = Number.parseInt(tokens[0]!, 10);
      if (parsedN >= 1) {
        n = parsedN;
        unitToken = tokens[1]!;
      }
    }
    if (n !== null) {
      const parts = dayParts(anchor);
      switch (unitToken) {
        case 'day':
        case 'days':
          return { rule: normalizeRepeatRule({ every: 'day', n }), startDay: anchor };
        case 'week':
        case 'weeks':
          return {
            rule: normalizeRepeatRule({ every: 'week', weekday: weekdayMonday0(anchor), n }),
            startDay: anchor,
          };
        case 'month':
        case 'months':
          return {
            rule: normalizeRepeatRule({ every: 'month', day: parts.day, n }),
            startDay: anchor,
          };
        case 'year':
        case 'years':
          return {
            rule: normalizeRepeatRule({
              every: 'year',
              month: parts.month,
              day: parts.day,
              n,
            }),
            startDay: anchor,
          };
      }
    }
  }

  // 3) Weekday shorthand: 'every friday', 'every fri', etc.
  const wd = matchPrefix(WEEKDAYS_SUN0, s);
  if (wd !== null) {
    const monZero = (wd - 1 + 7) % 7;
    const startDay =
      weekdaySunday0(anchor) === wd
        ? anchor
        : (readDay(WEEKDAYS_SUN0[wd]!, anchor) ?? anchor);
    return { rule: { every: 'week', weekday: monZero }, startDay };
  }

  return null;
}

/** Parses what follows `>`: a deadline day, repeat rule, `today`, `maybe`, or `clear`. */
export function readWhen(words: string, today: LocalDay): ParsedDue | null {
  const s = normalizeSpaces(words);
  if (!s) return null;

  const low = s.toLowerCase();
  if (low === 'maybe' || low === 'someday' || low === '?') {
    return { day: null, repeat: null, maybe: true, in_today: false, clear: false };
  }
  if (low === 'clear' || low === 'none' || low === 'no date' || low === '-') {
    return { day: null, repeat: null, maybe: false, in_today: false, clear: true };
  }
  if (low === 'today' || low === 'tod' || low === 'now') {
    return { day: null, repeat: null, maybe: false, in_today: true, clear: false };
  }

  const split = splitOnEvery(s);
  if (!split) {
    const day = readDay(s, today);
    if (day === null) return null;
    return { day, repeat: null, maybe: false, in_today: false, clear: false };
  }

  let anchor: LocalDay;
  if (split.prefix) {
    const parsedAnchor = readDay(split.prefix, today);
    if (parsedAnchor === null) return null;
    anchor = parsedAnchor;
  } else {
    anchor = today;
  }

  const parsedEvery = readEvery(split.everyPart, anchor);
  if (!parsedEvery) return null;

  let startDay = parsedEvery.startDay;
  if (
    !split.prefix &&
    parsedEvery.rule.every === 'week' &&
    parsedEvery.rule.weekday !== weekdayMonday0(today)
  ) {
    const delta = ((parsedEvery.rule.weekday - weekdayMonday0(today)) % 7 + 7) % 7;
    startDay = addDays(today, delta);
  }
  return {
    day: startDay,
    repeat: parsedEvery.rule,
    maybe: false,
    in_today: false,
    clear: false,
  };
}

/**
 * Parses the `p` (deadline) bar: a deadline day (with optional repeat), `maybe`, or `clear`.
 * Unlike `readWhen`, `"today"` sets a deadline of `today` rather than `in_today`.
 */
export function readDue(raw: string, today: LocalDay): ParsedDue | null {
  let s = raw.trim();
  if (!s) return null;
  if (s.endsWith('!')) {
    s = s.slice(0, -1).trim();
  }
  const low = s.toLowerCase();
  if (low === 'today' || low === 'tod' || low === 'now') {
    return { day: today, repeat: null, maybe: false, in_today: false, clear: false };
  }
  return readWhen(s, today);
}

/**
 * Parses one line of task text into text, deadline, repeat rule, tags, Today/Maybe flags,
 * and any unread `>` tokens preserved in `text`.
 */
export function readLine(raw: string, today: LocalDay): ParsedLine {
  const trimmed = raw.trim();
  const words = trimmed.length > 0 ? trimmed.split(/\s+/) : [];
  const textParts: string[] = [];
  const tags: string[] = [];
  const unread: string[] = [];
  let deadline: LocalDay | null = null;
  let repeat: RepeatRule | null = null;
  let inToday = false;
  let maybe = false;

  const isSign = (word: string): boolean => {
    const ch = word[0];
    return ch === '>' || ch === '!' || ch === '#';
  };

  let i = 0;
  while (i < words.length) {
    const w = words[i]!;
    const tag = isTag(w);
    if (tag !== null) {
      if (!tags.includes(tag)) {
        tags.push(tag);
      }
      i += 1;
      continue;
    }

    const sign = w[0] === '>' || w[0] === '!' ? w[0] : null;
    const own = w.length > 1;
    if (sign !== null && (own || (i + 1 < words.length && !isSign(words[i + 1]!)))) {
      const run: string[] = own ? [w.slice(1)] : [];
      let j = i + 1;
      while (j < words.length && run.length < 6 && !isSign(words[j]!)) {
        run.push(words[j]!);
        j += 1;
      }

      let got: ParsedDue | null = null;
      let took = 0;
      for (let n = run.length; n >= 1; n--) {
        let candidate = run.slice(0, n).join(' ');
        if (candidate.endsWith('!')) {
          candidate = candidate.slice(0, -1);
        }
        if (sign === '!') {
          const d = readDay(candidate, today);
          got =
            d !== null
              ? { day: d, repeat: null, maybe: false, in_today: false, clear: false }
              : null;
        } else {
          got = readWhen(candidate, today);
        }
        if (got !== null) {
          took = n;
          break;
        }
      }

      if (got !== null) {
        if (got.in_today) {
          inToday = true;
          maybe = false;
        } else if (got.maybe) {
          maybe = true;
          inToday = false;
        } else if (got.clear) {
          deadline = null;
          repeat = null;
        } else {
          deadline = got.day;
          if (got.repeat !== null) {
            repeat = got.repeat;
          }
        }
        i += took - (own ? 1 : 0) + 1;
        continue;
      }

      if (sign === '>' && own) {
        unread.push(w);
      }
    }

    textParts.push(w);
    i += 1;
  }

  return {
    text: textParts.join(' '),
    deadline,
    repeat,
    tags,
    in_today: inToday,
    maybe,
    unread,
  };
}

/**
 * Parses one line typed in the top capture bar: `- step`, `x done`, or a plain task.
 * Throws `SafeError` when the line has no usable text.
 */
export function readAddLine(raw: string, today: LocalDay): ParsedAddLine {
  const v = raw.trim();
  if (!v) {
    throw new SafeError('a task needs some text', { kind: 'invalid_input' });
  }

  const stepMatch = /^-\s+(.+)$/.exec(v);
  if (stepMatch) {
    const cleaned = normalizeSpaces(stepMatch[1]!);
    if (!cleaned) {
      throw new SafeError('a step needs some text', { kind: 'invalid_input' });
    }
    return { kind: 'step', text: cleaned };
  }

  const doneMatch = /^[xX]\s+(.+)$/.exec(v);
  if (doneMatch) {
    const parsed = readLine(doneMatch[1]!, today);
    if (!parsed.text) {
      throw new SafeError('a task needs some text', { kind: 'invalid_input' });
    }
    return {
      kind: 'done',
      line: {
        text: parsed.text,
        deadline: null,
        repeat: null,
        tags: parsed.tags,
        in_today: false,
        maybe: false,
        unread: parsed.unread,
      },
    };
  }

  const parsed = readLine(v, today);
  if (!parsed.text) {
    throw new SafeError('a task needs some text', { kind: 'invalid_input' });
  }
  return { kind: 'task', line: parsed };
}

/** The shortest day string that reads back as `day` relative to `today`. */
export function writeDay(day: LocalDay, today: LocalDay): string {
  const { year, month, day: d } = dayParts(day);
  const short = `${d} ${MONTH_SHORT[month - 1]!}`;
  return readDay(short, today) === day ? short : `${short} ${year}`;
}

export type LineFormattableTask = Pick<
  Task,
  'text' | 'in_today' | 'deadline' | 'repeat' | 'tags'
>;

/** Formats a task (or parsed fields) into an editable one-line string that roundtrips cleanly. */
export function writeLine(task: LineFormattableTask, today: LocalDay): string {
  let out = task.text;
  if (task.in_today && (task.deadline === null || task.deadline > today)) {
    out += ' >today';
  }
  if (task.deadline !== null) {
    const dayStr = writeDay(task.deadline, today);
    if (task.repeat !== null) {
      out += ` >${dayStr} ${shortPhraseRepeat(task.repeat)}`;
    } else {
      out += ` >${dayStr}`;
    }
  }
  for (const tag of task.tags) {
    out += ` #${tag}`;
  }
  return out;
}
