import { describe, expect, it } from 'vitest';
import { parseDay } from '../src/core/clock.js';
import { SafeError } from '../src/core/safe.js';
import {
  type ParsedDue,
  type ParsedLine,
  isTag,
  readAddLine,
  readDay,
  readDue,
  readLine,
  writeLine,
} from '../src/core/tasks/line.js';
import type { RepeatRule } from '../src/core/tasks/model.js';
import vectors from './fixtures/parity_vectors.json' with { type: 'json' };

interface ReadLineVector {
  name: string;
  today: string;
  input: string;
  expected: ParsedLine;
  write_line: string;
  roundtrip: ParsedLine;
}

interface ReadDueVector {
  name: string;
  today: string;
  input: string;
  expected: ParsedDue | null;
}

interface AddLineVector {
  name: string;
  today: string;
  input: string;
  kind: 'step' | 'done' | 'task';
  description: string;
  step_text?: string;
  step_done?: boolean;
  task?: {
    text: string;
    status: string;
    in_today: boolean;
    deadline: string | null;
    repeat: RepeatRule | null;
    tags: string[];
    closed_on: string | null;
  };
}

const readLineVectors = vectors.line_parse.read_line as ReadLineVector[];
const readDueVectors = vectors.line_parse.read_due as ReadDueVector[];
const addLineVectors = vectors.line_parse.add_line as AddLineVector[];

describe('line_parse parity vectors (36/36)', () => {
  it('loads all 36 line_parse parity vectors', () => {
    expect(readLineVectors.length + readDueVectors.length + addLineVectors.length).toBe(36);
  });

  describe('read_line + write_line + roundtrip (23)', () => {
    for (const vec of readLineVectors) {
      it(`read_line: ${vec.name}`, () => {
        const today = parseDay(vec.today);
        const parsed = readLine(vec.input, today);
        expect(parsed).toEqual(vec.expected);

        const formatted = writeLine(parsed, today);
        expect(formatted).toBe(vec.write_line);

        const roundtripped = readLine(formatted, today);
        expect(roundtripped).toEqual(vec.roundtrip);
      });
    }
  });

  describe('read_due (9)', () => {
    for (const vec of readDueVectors) {
      it(`read_due: ${vec.name}`, () => {
        const today = parseDay(vec.today);
        expect(readDue(vec.input, today)).toEqual(vec.expected);
      });
    }
  });

  describe('add_line (4)', () => {
    for (const vec of addLineVectors) {
      it(`add_line: ${vec.name}`, () => {
        const today = parseDay(vec.today);
        const parsed = readAddLine(vec.input, today);
        expect(parsed.kind).toBe(vec.kind);

        if (parsed.kind === 'step') {
          expect(parsed.text).toBe(vec.step_text);
        } else if (parsed.kind === 'done' && vec.task) {
          expect(parsed.line.text).toBe(vec.task.text);
          expect(parsed.line.in_today).toBe(vec.task.in_today);
          expect(parsed.line.deadline).toBe(vec.task.deadline);
          expect(parsed.line.repeat).toBe(vec.task.repeat);
          expect(parsed.line.tags).toEqual(vec.task.tags);
        }
      });
    }
  });
});

describe('line parser helpers & edge cases', () => {
  const today = parseDay('2026-12-21');

  it('validates tags properly', () => {
    expect(isTag('#work')).toBe('work');
    expect(isTag('#Q1-Plan')).toBe('q1-plan');
    expect(isTag('#café')).toBe('café');
    expect(isTag('#42')).toBeNull();
    expect(isTag('#')).toBeNull();
    expect(isTag('work')).toBeNull();
    expect(isTag('#bad!tag')).toBeNull();
  });

  it('parses additional natural dates in readDay', () => {
    expect(readDay('today', today)).toBe('2026-12-21');
    expect(readDay('tom', today)).toBe('2026-12-22');
    expect(readDay('next month', today)).toBe('2027-01-01');
    expect(readDay('next year', today)).toBe('2027-01-01');
    expect(readDay('mar', today)).toBe('2027-03-01');
    expect(readDay('mar 12', today)).toBe('2027-03-12');
    expect(readDay('march 12th, 2028', today)).toBe('2028-03-12');
    expect(readDay('2026-12-31', today)).toBe('2026-12-31');
    expect(readDay('25th', today)).toBe('2026-12-25');
    expect(readDay('15th', today)).toBe('2027-01-15');
    expect(readDay('2y', today)).toBe('2028-12-21');
    expect(readDay('', today)).toBeNull();
    expect(readDay('2027-02-30', today)).toBeNull();
  });

  it('throws SafeError on empty add lines', () => {
    expect(() => readAddLine('', today)).toThrow(SafeError);
    expect(() => readAddLine('   ', today)).toThrow(SafeError);
    expect(() => readAddLine('x >today #work', today)).toThrow(SafeError);
    expect(() => readAddLine('>today #work', today)).toThrow(SafeError);
  });
});
