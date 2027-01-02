import { describe, expect, it } from 'vitest';
import {
  FixedClock,
  SystemClock,
  addDays,
  addMonths,
  addYears,
  daysInMonth,
  diffDays,
  isLeapYear,
  isValidDay,
  parseDay,
  startOfWeek,
  weekEnd,
  weekdayMonday0,
  weekdaySunday0,
} from '../src/core/clock.js';
import {
  PADDING_BUCKET_BYTES,
  decryptOpBatch,
  encryptOpBatch,
  formatRecoveryKey,
  generateSyncKey,
  padToBucket,
  parseRecoveryKey,
} from '../src/core/crypto.js';
import {
  HLCGenerator,
  HLC_BYTE_LENGTH,
  HLC_MAX_FUTURE_SKEW_MS,
  compareHLC,
  parseHLC,
  randomDeviceId,
  repeatStepId,
  repeatTaskId,
  uuidV4,
  uuidV5,
} from '../src/core/hlc.js';
import { MAX_OP_BYTES, type Op, canonicalJSON, validateOpSize } from '../src/core/op.js';
import { SafeError, safeCount, safeId } from '../src/core/safe.js';
import {
  DEFAULT_SETTINGS,
  SETTING_STOPS,
  normalizeRepeatRule,
  settingsFromStored,
  settingsToStored,
} from '../src/core/tasks/model.js';

describe('clock & LocalDay', () => {
  it('validates leap years, month lengths, and strict ISO dates', () => {
    expect(isLeapYear(2024)).toBe(true);
    expect(isLeapYear(2026)).toBe(false);
    expect(isLeapYear(2000)).toBe(true);
    expect(isLeapYear(1900)).toBe(false);

    expect(daysInMonth(2024, 2)).toBe(29);
    expect(daysInMonth(2026, 2)).toBe(28);
    expect(daysInMonth(2026, 12)).toBe(31);

    expect(isValidDay('2026-12-21')).toBe(true);
    expect(isValidDay('2024-02-29')).toBe(true);
    expect(isValidDay('2026-02-29')).toBe(false);
    expect(isValidDay('2026-13-01')).toBe(false);
    expect(isValidDay('2026-1-1')).toBe(false);
    expect(() => parseDay('not-a-date')).toThrow(SafeError);
  });

  it('performs DST-free date arithmetic and Saturday-start week math', () => {
    const mon = parseDay('2026-12-21');
    expect(weekdayMonday0(mon)).toBe(0);
    expect(weekdaySunday0(mon)).toBe(1);
    expect(startOfWeek(mon)).toBe('2026-12-19'); // Saturday
    expect(weekEnd(mon)).toBe('2026-12-25'); // Friday

    expect(addDays(mon, 3)).toBe('2026-12-24');
    expect(addDays(mon, -2)).toBe('2026-12-19');
    expect(diffDays(mon, parseDay('2026-12-24'))).toBe(3);
    expect(diffDays(parseDay('2026-12-24'), mon)).toBe(-3);

    expect(addMonths(parseDay('2026-01-31'), 1)).toBe('2026-02-28');
    expect(addMonths(parseDay('2024-01-31'), 1)).toBe('2024-02-29');
    expect(addYears(parseDay('2024-02-29'), 1)).toBe('2025-02-28');
    expect(addYears(parseDay('2024-02-29'), 4)).toBe('2028-02-29');
  });

  it('supports FixedClock and SystemClock', () => {
    const clock = new FixedClock('2026-12-21', '2026-12-21T09:05:00Z');
    expect(clock.today()).toBe('2026-12-21');
    expect(clock.now().toISOString()).toBe('2026-12-21T09:05:00.000Z');
    expect(clock.advanceDays(2).today()).toBe('2026-12-23');

    const sys = new SystemClock();
    expect(isValidDay(sys.today())).toBe(true);
    expect(sys.nowMs()).toBeGreaterThan(0);
  });
});

describe('HLC & synchronous RFC 4122 UUIDv5', () => {
  it('mints strictly increasing 37-byte HLCs and clamps >24h remote future skew', () => {
    const devA = randomDeviceId();
    const devB = randomDeviceId();
    const gen = new HLCGenerator(devA);
    const t0 = Date.parse('2026-12-21T09:05:00.000Z');

    const h1 = gen.next(t0);
    const h2 = gen.next(t0);
    const h3 = gen.next(t0 - 5000); // wall clock went backwards
    expect(h1.length).toBe(HLC_BYTE_LENGTH);
    expect(compareHLC(h1, h2)).toBe(-1);
    expect(compareHLC(h2, h3)).toBe(-1);

    const parsed = parseHLC(h2);
    expect(parsed).toEqual({
      timestampMs: t0,
      counter: 1,
      deviceId: devA,
      raw: h2,
    });

    // Observe a remote clock 48 hours ahead -> clamped to +24h with warning
    const remoteGen = new HLCGenerator(devB);
    const farFuture = remoteGen.next(t0 + HLC_MAX_FUTURE_SKEW_MS * 2);
    const warning = gen.observe(farFuture, t0);
    expect(warning).not.toBeNull();
    expect(warning?.remoteDeviceId).toBe(devB);
    expect(warning?.skewMs).toBe(HLC_MAX_FUTURE_SKEW_MS * 2);
    expect(gen.getState().timestampMs).toBe(t0 + HLC_MAX_FUTURE_SKEW_MS);
  });

  it('produces standard RFC 4122 UUIDv5 outputs synchronously', () => {
    const DNS_NS = '6ba7b810-9dad-11d1-80b4-00c04fd430c8';
    expect(uuidV5(DNS_NS, 'python.org')).toBe('886313e1-3b8a-5372-9b90-0c9aee199e5d');
    expect(uuidV5(DNS_NS, 'www.example.com')).toBe(
      '2ed6657d-e927-568b-95e1-2665a8aea6a2',
    );

    const series = '238c5942-f3c7-4bf8-a514-10e8b7f83166';
    const nextTaskA = repeatTaskId(series, parseDay('2026-12-28'));
    const nextTaskB = repeatTaskId(series.toUpperCase(), parseDay('2026-12-28'));
    expect(nextTaskA).toBe(nextTaskB);
    expect(repeatStepId(nextTaskA, 0)).toBe(repeatStepId(nextTaskB, 0));
  });
});

describe('crypto: AES-256-GCM batches & Crockford Base32 recovery key', () => {
  it('roundtrips encrypted op batches with 1 KB space padding and AAD binding', async () => {
    const key = generateSyncKey();
    const batchId = uuidV4();
    const dev = randomDeviceId();
    const hlc = new HLCGenerator(dev).next(Date.parse('2026-12-21T09:05:00Z'));

    const ops: Op[] = [
      {
        hlc,
        grp: uuidV4(),
        entity_type: 'task',
        entity_id: uuidV4(),
        op_kind: 'edit',
        field: 'text',
        payload: canonicalJSON({ text: 'Water the balcony plants' }),
        prev_payload: null,
        source: 'user:web',
        undoes_grp: null,
        device_id: dev,
      },
    ];

    validateOpSize(ops[0]!);
    expect(MAX_OP_BYTES).toBe(512 * 1024);

    const padded = padToBucket(new TextEncoder().encode('[]'));
    expect(padded.byteLength).toBe(PADDING_BUCKET_BYTES);
    expect(padded[padded.byteLength - 1]).toBe(0x20);

    const envelope = await encryptOpBatch(ops, batchId, key);
    expect(envelope.v).toBe(1);
    expect(envelope.kv).toBe(1);
    expect(envelope.batch_id).toBe(batchId);
    expect(envelope.blob).not.toContain('Water the balcony plants');

    const decoded = await decryptOpBatch(envelope, key);
    expect(decoded).toEqual(ops);

    // Tampered AAD (batch_id) must fail authentication
    await expect(
      decryptOpBatch({ ...envelope, batch_id: uuidV4() }, key),
    ).rejects.toThrow(SafeError);

    // Wrong key must fail authentication
    await expect(decryptOpBatch(envelope, generateSyncKey())).rejects.toThrow(SafeError);
  });

  it('roundtrips Crockford Base32 recovery key with typo normalization & checksum validation', async () => {
    const key = generateSyncKey();
    const phrase = await formatRecoveryKey(key);
    expect(phrase.startsWith('MONO-1-')).toBe(true);

    const parsed = await parseRecoveryKey(phrase);
    expect(parsed).toEqual(key);

    // Case-insensitive, whitespace-tolerant, O/I/L lookalikes accepted
    const noisy = phrase
      .replace(/^MONO-1-/, '')
      .toLowerCase()
      .replaceAll('0', 'o')
      .replaceAll('1', 'l')
      .replaceAll('-', ' ');
    expect(await parseRecoveryKey(noisy)).toEqual(key);

    // Single-character corruption fails SHA-256 checksum
    const lastChar = phrase.at(-1)!;
    const mutated = phrase.slice(0, -1) + (lastChar === '0' ? '1' : '0');
    await expect(parseRecoveryKey(mutated)).rejects.toThrow(SafeError);
  });
});

describe('safe errors & task/settings models', () => {
  it('redacts non-identifier values in SafeFact and preserves settings stops', () => {
    const err = new SafeError('cannot apply op', {
      kind: 'storage',
      facts: [safeCount('ops', 3), safeId('task', 'mzqleaktext private')],
    });
    expect(err.safeDescription()).not.toContain('mzqleaktext');
    expect(err.safeDescription()).toContain('<redacted>');

    expect(SETTING_STOPS.full.stops).toEqual([3, 5, 7, 10]);
    expect(SETTING_STOPS.life.stops).toEqual([3, 7, 14, 30]);
    expect(SETTING_STOPS.soon.stops).toEqual([3, 7, 14, 30]);
    expect(DEFAULT_SETTINGS).toEqual({ full: 5, life: 7, soon: 7, palette: 'nord' });

    const stored = settingsToStored({ full: 6, life: 10, soon: 30, palette: 'gruvbox' });
    expect(settingsFromStored(stored)).toEqual({
      full: 5, // tie between 5 and 7 breaks to smaller stop (5)
      life: 7, // closer to 7 than 14
      soon: 30,
      palette: 'gruvbox',
    });

    expect(normalizeRepeatRule({ every: 'day', n: 1 })).toEqual({ every: 'day' });
    expect(normalizeRepeatRule({ every: 'week', weekday: 4, n: 2 })).toEqual({
      every: 'week',
      weekday: 4,
      n: 2,
    });
  });
});
