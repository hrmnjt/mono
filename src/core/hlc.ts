import type { Clock, LocalDay } from './clock.js';
import { SafeError } from './safe.js';

/** Fixed UTF-8 byte length of a canonical HLC string. */
export const HLC_BYTE_LENGTH = 37;
/** Maximum 15-digit decimal millisecond timestamp representable in HLC. */
export const HLC_MAX_TIMESTAMP_MS = 999_999_999_999_999;
/** Maximum 16-bit logical counter (`0xffff`). */
export const HLC_MAX_COUNTER = 0xffff;
/** Maximum allowed forward physical clock jump from a remote op (24 hours). */
export const HLC_MAX_FUTURE_SKEW_MS = 86_400_000;
/** Reserved device ID for imported legacy records. */
export const IMPORTED_DEVICE_ID = '0000000000000000';

/** Fixed namespace UUID for deterministic repeat-spawned task IDs. */
export const REPEAT_TASK_NAMESPACE = '7e8e3f4a-5b2c-51d0-9a14-6d4f8c2a1001';
/** Fixed namespace UUID for deterministic repeat-spawned step IDs. */
export const REPEAT_STEP_NAMESPACE = '7e8e3f4a-5b2c-51d0-9a14-6d4f8c2a1002';

export interface ParsedHLC {
  readonly timestampMs: number;
  readonly counter: number;
  readonly deviceId: string;
  readonly raw: string;
}

export interface HLCState {
  timestampMs: number;
  counter: number;
}

export interface HLCClockSkewWarning {
  readonly remoteTimestampMs: number;
  readonly localTimestampMs: number;
  readonly skewMs: number;
  readonly remoteDeviceId: string;
}

const DEVICE_ID_PATTERN = /^[0-9a-f]{16}$/;
const HLC_PATTERN = /^([0-9]{15})-([0-9a-f]{4})-([0-9a-f]{16})$/;

/** Validates that `id` is exactly 16 lowercase hexadecimal ASCII characters. */
export function isValidDeviceId(id: string): boolean {
  return DEVICE_ID_PATTERN.test(id);
}

/** Generates a fresh 16-character lowercase hex device ID from 8 random bytes. */
export function randomDeviceId(): string {
  const bytes = new Uint8Array(8);
  globalThis.crypto.getRandomValues(bytes);
  let out = '';
  for (let i = 0; i < bytes.length; i++) {
    out += bytes[i]!.toString(16).padStart(2, '0');
  }
  return out;
}

/** Formats a canonical 37-byte fixed-width HLC string. */
export function formatHLC(
  timestampMs: number,
  counter: number,
  deviceId: string,
): string {
  if (
    !Number.isInteger(timestampMs) ||
    timestampMs < 0 ||
    timestampMs > HLC_MAX_TIMESTAMP_MS
  ) {
    throw new SafeError('invalid HLC timestamp', { kind: 'invalid_input' });
  }
  if (!Number.isInteger(counter) || counter < 0 || counter > HLC_MAX_COUNTER) {
    throw new SafeError('invalid HLC counter', { kind: 'invalid_input' });
  }
  if (!isValidDeviceId(deviceId)) {
    throw new SafeError('invalid device identifier', { kind: 'invalid_input' });
  }
  const ts = String(timestampMs).padStart(15, '0');
  const ctr = counter.toString(16).padStart(4, '0');
  return `${ts}-${ctr}-${deviceId}`;
}

/** Strictly parses a 37-byte canonical HLC string, or returns `null`. */
export function parseHLC(raw: string): ParsedHLC | null {
  if (raw.length !== HLC_BYTE_LENGTH) {
    return null;
  }
  const match = HLC_PATTERN.exec(raw);
  if (!match) {
    return null;
  }
  const timestampMs = Number(match[1]!);
  const counter = Number.parseInt(match[2]!, 16);
  const deviceId = match[3]!;
  return { timestampMs, counter, deviceId, raw };
}

export function isValidHLC(raw: string): boolean {
  return parseHLC(raw) !== null;
}

/** Lexicographic total-order comparison for canonical 37-byte HLC strings. */
export function compareHLC(a: string, b: string): number {
  if (a < b) return -1;
  if (a > b) return 1;
  return 0;
}

function resolveNowMs(nowOrClock: number | Clock): number {
  const raw = typeof nowOrClock === 'number' ? nowOrClock : nowOrClock.nowMs();
  const trunc = Math.trunc(raw);
  if (trunc < 0) return 0;
  if (trunc > HLC_MAX_TIMESTAMP_MS) return HLC_MAX_TIMESTAMP_MS;
  return trunc;
}

/**
 * Monotonic Hybrid Logical Clock generator with a >24-hour future-skew guard.
 */
export class HLCGenerator {
  readonly deviceId: string;
  private timestampMs: number;
  private counter: number;

  constructor(deviceId: string, lastState: HLCState = { timestampMs: 0, counter: 0 }) {
    if (!isValidDeviceId(deviceId)) {
      throw new SafeError('invalid device identifier', { kind: 'invalid_input' });
    }
    if (
      !Number.isInteger(lastState.timestampMs) ||
      lastState.timestampMs < 0 ||
      lastState.timestampMs > HLC_MAX_TIMESTAMP_MS
    ) {
      throw new SafeError('invalid HLC state timestamp', { kind: 'invalid_input' });
    }
    if (
      !Number.isInteger(lastState.counter) ||
      lastState.counter < 0 ||
      lastState.counter > HLC_MAX_COUNTER
    ) {
      throw new SafeError('invalid HLC state counter', { kind: 'invalid_input' });
    }
    this.deviceId = deviceId;
    this.timestampMs = lastState.timestampMs;
    this.counter = lastState.counter;
  }

  getState(): HLCState {
    return { timestampMs: this.timestampMs, counter: this.counter };
  }

  /** Mints the next strictly greater local 37-byte HLC string. */
  next(nowOrClock: number | Clock): string {
    const clampedNow = resolveNowMs(nowOrClock);
    if (clampedNow > this.timestampMs) {
      this.timestampMs = clampedNow;
      this.counter = 0;
    } else {
      this.incrementCounter();
    }
    return formatHLC(this.timestampMs, this.counter, this.deviceId);
  }

  /**
   * Observes a remote HLC so future local writes causally follow it.
   * Clamps forward physical jumps at `nowMs + 24h` and returns a non-private
   * `HLCClockSkewWarning` when the remote timestamp exceeds that limit.
   */
  observe(
    remote: string | ParsedHLC,
    nowOrClock: number | Clock,
  ): HLCClockSkewWarning | null {
    const parsed = typeof remote === 'string' ? parseHLC(remote) : remote;
    if (!parsed) {
      throw new SafeError('invalid remote HLC', { kind: 'invalid_input' });
    }

    const clampedNow = resolveNowMs(nowOrClock);
    const maxAllowedTs = Math.min(
      clampedNow + HLC_MAX_FUTURE_SKEW_MS,
      HLC_MAX_TIMESTAMP_MS,
    );

    if (parsed.timestampMs > maxAllowedTs) {
      const warning: HLCClockSkewWarning = {
        remoteTimestampMs: parsed.timestampMs,
        localTimestampMs: clampedNow,
        skewMs: parsed.timestampMs - clampedNow,
        remoteDeviceId: parsed.deviceId,
      };
      if (maxAllowedTs > this.timestampMs) {
        this.timestampMs = maxAllowedTs;
        this.counter = 0;
      } else {
        this.incrementCounter();
      }
      return warning;
    }

    const maxTs = Math.max(clampedNow, this.timestampMs, parsed.timestampMs);
    if (maxTs === this.timestampMs && maxTs === parsed.timestampMs) {
      this.counter = Math.max(this.counter, parsed.counter);
    } else if (maxTs === this.timestampMs) {
      // Keep existing logical counter.
    } else if (maxTs === parsed.timestampMs) {
      this.timestampMs = maxTs;
      this.counter = parsed.counter;
    } else {
      this.timestampMs = maxTs;
      this.counter = 0;
    }
    return null;
  }

  private incrementCounter(): void {
    if (this.counter >= HLC_MAX_COUNTER) {
      this.timestampMs = Math.min(this.timestampMs + 1, HLC_MAX_TIMESTAMP_MS);
      this.counter = 0;
    } else {
      this.counter += 1;
    }
  }
}

// MARK: - UUIDv4 and Synchronous Pure-TS RFC 4122 UUIDv5 (SHA-1)

const UUID_HEX_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function uuidToBytes(uuid: string): Uint8Array {
  if (!UUID_HEX_PATTERN.test(uuid)) {
    throw new SafeError('invalid UUID namespace', { kind: 'invalid_input' });
  }
  const hex = uuid.replace(/-/g, '');
  const bytes = new Uint8Array(16);
  for (let i = 0; i < 16; i++) {
    bytes[i] = Number.parseInt(hex.slice(i * 2, i * 2 + 2), 16);
  }
  return bytes;
}

function bytesToUuid(bytes: Uint8Array): string {
  let hex = '';
  for (let i = 0; i < 16; i++) {
    hex += bytes[i]!.toString(16).padStart(2, '0');
  }
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20, 32)}`;
}

/** Generates a random lowercase RFC 4122 UUIDv4. */
export function uuidV4(): string {
  if (typeof globalThis.crypto.randomUUID === 'function') {
    return globalThis.crypto.randomUUID().toLowerCase();
  }
  const bytes = new Uint8Array(16);
  globalThis.crypto.getRandomValues(bytes);
  bytes[6] = (bytes[6]! & 0x0f) | 0x40;
  bytes[8] = (bytes[8]! & 0x3f) | 0x80;
  return bytesToUuid(bytes);
}

/**
 * Pure TypeScript RFC 3174 SHA-1 used strictly for synchronous RFC 4122 UUIDv5
 * deterministic naming (never for security or integrity).
 */
function sha1(bytes: Uint8Array): Uint8Array {
  const len = bytes.length;
  const paddedLen = Math.ceil((len + 9) / 64) * 64;
  const msg = new Uint8Array(paddedLen);
  msg.set(bytes, 0);
  msg[len] = 0x80;

  const bitLen = len * 8;
  const bitLenHi = Math.floor(bitLen / 0x1_0000_0000);
  const bitLenLo = bitLen >>> 0;
  const view = new DataView(msg.buffer);
  view.setUint32(paddedLen - 8, bitLenHi, false);
  view.setUint32(paddedLen - 4, bitLenLo, false);

  let h0 = 0x67452301;
  let h1 = 0xefcdab89;
  let h2 = 0x98badcfe;
  let h3 = 0x10325476;
  let h4 = 0xc3d2e1f0;

  const w = new Uint32Array(80);

  for (let offset = 0; offset < paddedLen; offset += 64) {
    for (let i = 0; i < 16; i++) {
      w[i] = view.getUint32(offset + i * 4, false);
    }
    for (let i = 16; i < 80; i++) {
      const x = w[i - 3]! ^ w[i - 8]! ^ w[i - 14]! ^ w[i - 16]!;
      w[i] = ((x << 1) | (x >>> 31)) >>> 0;
    }

    let a = h0;
    let b = h1;
    let c = h2;
    let d = h3;
    let e = h4;

    for (let i = 0; i < 80; i++) {
      let f: number;
      let k: number;
      if (i < 20) {
        f = ((b & c) | (~b & d)) >>> 0;
        k = 0x5a827999;
      } else if (i < 40) {
        f = (b ^ c ^ d) >>> 0;
        k = 0x6ed9eba1;
      } else if (i < 60) {
        f = ((b & c) | (b & d) | (c & d)) >>> 0;
        k = 0x8f1bbcdc;
      } else {
        f = (b ^ c ^ d) >>> 0;
        k = 0xca62c1d6;
      }

      const rotA = ((a << 5) | (a >>> 27)) >>> 0;
      const temp = (rotA + f + e + k + w[i]!) >>> 0;
      e = d;
      d = c;
      c = ((b << 30) | (b >>> 2)) >>> 0;
      b = a;
      a = temp;
    }

    h0 = (h0 + a) >>> 0;
    h1 = (h1 + b) >>> 0;
    h2 = (h2 + c) >>> 0;
    h3 = (h3 + d) >>> 0;
    h4 = (h4 + e) >>> 0;
  }

  const digest = new Uint8Array(20);
  const outView = new DataView(digest.buffer);
  outView.setUint32(0, h0, false);
  outView.setUint32(4, h1, false);
  outView.setUint32(8, h2, false);
  outView.setUint32(12, h3, false);
  outView.setUint32(16, h4, false);
  return digest;
}

const utf8Encoder = new TextEncoder();

/**
 * Generates a synchronous RFC 4122 version-5 UUID from `namespace` and UTF-8 `name`.
 */
export function uuidV5(namespace: string, name: string): string {
  const nsBytes = uuidToBytes(namespace);
  const nameBytes = utf8Encoder.encode(name);
  const combined = new Uint8Array(16 + nameBytes.length);
  combined.set(nsBytes, 0);
  combined.set(nameBytes, 16);

  const digest = sha1(combined);
  // RFC 4122 §4.3: version 5 and variant 10xx.
  digest[6] = (digest[6]! & 0x0f) | 0x50;
  digest[8] = (digest[8]! & 0x3f) | 0x80;
  return bytesToUuid(digest);
}

/** Deterministic task ID for the next repeating occurrence of `(series, followingDay)`. */
export function repeatTaskId(series: string, followingDay: LocalDay): string {
  return uuidV5(REPEAT_TASK_NAMESPACE, `${series.toLowerCase()}:${followingDay}`);
}

/** Deterministic step ID for copied unticked step `index` on a repeat-spawned task. */
export function repeatStepId(taskId: string, index: number): string {
  return uuidV5(REPEAT_STEP_NAMESPACE, `${taskId.toLowerCase()}:${Math.trunc(index)}`);
}
