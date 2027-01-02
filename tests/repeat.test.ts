import { describe, expect, it } from 'vitest';
import { type LocalDay, parseDay } from '../src/core/clock.js';
import { SafeError } from '../src/core/safe.js';
import type { RepeatRule } from '../src/core/tasks/model.js';
import {
  nextAfter,
  parseRepeat,
  parseRepeatStrict,
  phraseRepeat,
  shortPhraseRepeat,
} from '../src/core/tasks/repeat.js';
import vectors from './fixtures/parity_vectors.json' with { type: 'json' };

interface RepeatVector {
  name: string;
  rule: RepeatRule;
  after: string;
  expected: string;
  phrase: string;
  short_phrase: string;
  close_scenario?: {
    today: string;
    deadline: string;
    effective_after: string;
  };
}

const repeatVectors = vectors.repeat_next as RepeatVector[];

describe('repeat parity vectors (30/30)', () => {
  it('has all 30 parity vectors loaded', () => {
    expect(repeatVectors.length).toBe(30);
  });

  for (const vec of repeatVectors) {
    it(`vector: ${vec.name}`, () => {
      const after = parseDay(vec.after);
      const expected = parseDay(vec.expected);

      expect(nextAfter(vec.rule, after)).toBe(expected);
      expect(phraseRepeat(vec.rule)).toBe(vec.phrase);
      expect(shortPhraseRepeat(vec.rule)).toBe(vec.short_phrase);

      // Every n == 1 rule roundtrips via phraseRepeat -> parseRepeat without an anchor.
      const interval = vec.rule.n ?? 1;
      if (interval === 1) {
        expect(parseRepeat(vec.phrase)).toEqual(vec.rule);
      } else if (vec.rule.every === 'day') {
        expect(parseRepeat(vec.phrase)).toEqual(vec.rule);
      } else {
        expect(parseRepeat(vec.phrase)).toBeNull();
      }

      if (vec.close_scenario) {
        const today = parseDay(vec.close_scenario.today);
        const deadline = parseDay(vec.close_scenario.deadline);
        const effectiveAfter: LocalDay = deadline > today ? deadline : today;
        expect(effectiveAfter).toBe(vec.close_scenario.effective_after);
        expect(nextAfter(vec.rule, effectiveAfter)).toBe(expected);
      }
    });
  }
});

describe('parseRepeat & parseRepeatStrict edge cases', () => {
  const anchor = parseDay('2026-12-21'); // Monday

  it('parses anchor-dependent and self-contained phrases', () => {
    expect(parseRepeatStrict('every day')).toEqual({ every: 'day' });
    expect(parseRepeatStrict('EVERY   WEEK  ON  FRIDAY')).toEqual({
      every: 'week',
      weekday: 4,
    });
    expect(parseRepeatStrict('every week', anchor)).toEqual({
      every: 'week',
      weekday: 0,
    });
    expect(parseRepeatStrict('every month', anchor)).toEqual({
      every: 'month',
      day: 21,
    });
    expect(parseRepeatStrict('every month on the 1st')).toEqual({
      every: 'month',
      day: 1,
    });
    expect(parseRepeatStrict('every month on the 31st')).toEqual({
      every: 'month',
      day: 31,
    });
    expect(parseRepeatStrict('every year', anchor)).toEqual({
      every: 'year',
      month: 12,
      day: 21,
    });
    expect(parseRepeatStrict('every March', anchor)).toEqual({
      every: 'year',
      month: 3,
      day: 21,
    });
    expect(parseRepeatStrict('every February on the 29th')).toEqual({
      every: 'year',
      month: 2,
      day: 29,
    });
    expect(parseRepeatStrict('every 2 weeks', anchor)).toEqual({
      every: 'week',
      weekday: 0,
      n: 2,
    });
    expect(parseRepeatStrict('every 1 day')).toEqual({ every: 'day' });
    expect(parseRepeatStrict('every 3 months', anchor)).toEqual({
      every: 'month',
      day: 21,
      n: 3,
    });
    expect(parseRepeatStrict('every 2 years', anchor)).toEqual({
      every: 'year',
      month: 12,
      day: 21,
      n: 2,
    });
  });

  it('throws SafeError on missing anchor or invalid repeat syntax', () => {
    expect(() => parseRepeatStrict('every week')).toThrow(SafeError);
    expect(() => parseRepeatStrict('every month')).toThrow(SafeError);
    expect(() => parseRepeatStrict('every year')).toThrow(SafeError);
    expect(() => parseRepeatStrict('every March')).toThrow(SafeError);
    expect(() => parseRepeatStrict('every 2 weeks')).toThrow(SafeError);
    expect(() => parseRepeatStrict('every fortnight')).toThrow(SafeError);
    expect(() => parseRepeatStrict('weekly')).toThrow(SafeError);
    expect(() => parseRepeatStrict('every month on the 32nd')).toThrow(SafeError);
    expect(() => parseRepeatStrict('every month on the 0th')).toThrow(SafeError);
    expect(parseRepeat('not a repeat')).toBeNull();
  });
});
