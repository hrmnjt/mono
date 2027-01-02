import { type Op, canonicalJSON } from './op.js';
import { SafeError, safeCode, safeId } from './safe.js';

export const SYNC_FORMAT_VERSION = 1;
export const SYNC_KEY_BYTES = 32;
export const PADDING_BUCKET_BYTES = 1024;
export const AES_GCM_IV_BYTES = 12;
export const AES_GCM_TAG_BYTES = 16;
export const RECOVERY_KEY_PREFIX = 'MONO-1';

const RECOVERY_CHECKSUM_BYTES = 2;
const RECOVERY_PAYLOAD_BYTES = SYNC_KEY_BYTES + RECOVERY_CHECKSUM_BYTES; // 34 bytes
const RECOVERY_ENCODED_CHARS = Math.ceil((RECOVERY_PAYLOAD_BYTES * 8) / 5); // 55 chars
const CROCKFORD_ALPHABET = '0123456789ABCDEFGHJKMNPQRSTVWXYZ';

const CROCKFORD_LOOKUP: ReadonlyMap<string, number> = new Map(
  Array.from(CROCKFORD_ALPHABET, (ch, idx) => [ch, idx]),
);

const utf8Encoder = new TextEncoder();
const utf8Decoder = new TextDecoder('utf-8', { fatal: true });

export interface EncryptedBatchEnvelope {
  v: number;
  kv: number;
  batch_id: string;
  blob: string;
}

function getSubtle(): SubtleCrypto {
  const subtle = globalThis.crypto?.subtle;
  if (!subtle) {
    throw new SafeError('Web Crypto API is unavailable', { kind: 'security' });
  }
  return subtle;
}

function toArrayBuffer(bytes: Uint8Array): ArrayBuffer {
  const copy = new Uint8Array(bytes.byteLength);
  copy.set(bytes);
  return copy.buffer;
}

function encodeBase64(bytes: Uint8Array): string {
  const chunkSize = 0x8000;
  let binary = '';
  for (let i = 0; i < bytes.length; i += chunkSize) {
    const chunk = bytes.subarray(i, i + chunkSize);
    binary += String.fromCharCode(...chunk);
  }
  return btoa(binary);
}

function decodeBase64(base64: string): Uint8Array {
  let binary: string;
  try {
    binary = atob(base64);
  } catch {
    throw new SafeError('sync batch payload is not valid base64', { kind: 'security' });
  }
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

/** Generates a fresh 256-bit (32-byte) cryptographically random symmetric sync key. */
export function generateSyncKey(): Uint8Array {
  const key = new Uint8Array(SYNC_KEY_BYTES);
  globalThis.crypto.getRandomValues(key);
  return key;
}

/**
 * Pads `plaintext` with trailing ASCII spaces (`0x20`, valid RFC 8259 JSON whitespace)
 * to the next multiple of `bucketSize` (default 1 KB).
 */
export function padToBucket(
  plaintext: Uint8Array,
  bucketSize = PADDING_BUCKET_BYTES,
): Uint8Array {
  if (!Number.isInteger(bucketSize) || bucketSize <= 0) {
    throw new SafeError('invalid padding bucket size', { kind: 'internal' });
  }
  const targetLen =
    plaintext.byteLength === 0
      ? bucketSize
      : Math.ceil(plaintext.byteLength / bucketSize) * bucketSize;
  if (targetLen === plaintext.byteLength) {
    return plaintext;
  }
  const out = new Uint8Array(targetLen);
  out.set(plaintext, 0);
  out.fill(0x20, plaintext.byteLength);
  return out;
}

/**
 * Canonical AES-256-GCM Additional Authenticated Data binding format version,
 * key version, and batch identity.
 */
export function buildAssociatedData(
  batchId: string,
  formatVersion: number,
  keyVersion: number,
): Uint8Array {
  return utf8Encoder.encode(
    `mono-op-batch|v${formatVersion}|kv${keyVersion}|${batchId.toLowerCase()}`,
  );
}

/**
 * Serializes `ops` to canonical UTF-8 JSON, pads to 1 KB buckets with `0x20`,
 * and seals with AES-256-GCM + AAD using a fresh 96-bit IV.
 * Output `blob` is base64(`iv || ciphertext || tag`).
 */
export async function encryptOpBatch(
  ops: readonly Op[],
  batchId: string,
  key: Uint8Array,
  formatVersion = SYNC_FORMAT_VERSION,
  keyVersion = 1,
): Promise<EncryptedBatchEnvelope> {
  if (key.byteLength !== SYNC_KEY_BYTES) {
    throw new SafeError('invalid sync encryption key', { kind: 'security' });
  }
  if (!Number.isInteger(keyVersion) || keyVersion <= 0) {
    throw new SafeError('invalid sync key version', {
      kind: 'security',
      facts: [safeCode('kv', keyVersion)],
    });
  }
  if (!Number.isInteger(formatVersion) || formatVersion <= 0) {
    throw new SafeError('invalid sync format version', {
      kind: 'sync',
      facts: [safeCode('version', formatVersion)],
    });
  }

  const normalizedBatchId = batchId.toLowerCase();
  const plaintext = utf8Encoder.encode(canonicalJSON(ops));
  const padded = padToBucket(plaintext, PADDING_BUCKET_BYTES);

  const iv = new Uint8Array(AES_GCM_IV_BYTES);
  globalThis.crypto.getRandomValues(iv);
  const aad = buildAssociatedData(normalizedBatchId, formatVersion, keyVersion);

  try {
    const subtle = getSubtle();
    const cryptoKey = await subtle.importKey(
      'raw',
      toArrayBuffer(key),
      { name: 'AES-GCM' },
      false,
      ['encrypt'],
    );
    const sealedBuffer = await subtle.encrypt(
      {
        name: 'AES-GCM',
        iv: toArrayBuffer(iv),
        additionalData: toArrayBuffer(aad),
        tagLength: AES_GCM_TAG_BYTES * 8,
      },
      cryptoKey,
      toArrayBuffer(padded),
    );

    const sealedBytes = new Uint8Array(sealedBuffer);
    const combined = new Uint8Array(AES_GCM_IV_BYTES + sealedBytes.byteLength);
    combined.set(iv, 0);
    combined.set(sealedBytes, AES_GCM_IV_BYTES);

    return {
      v: formatVersion,
      kv: keyVersion,
      batch_id: normalizedBatchId,
      blob: encodeBase64(combined),
    };
  } catch (err) {
    if (err instanceof SafeError) throw err;
    throw new SafeError('sync batch encryption failed', {
      kind: 'security',
      facts: [safeId('batch', normalizedBatchId)],
    });
  }
}

/**
 * Authenticates, decrypts, and decodes an encrypted op-batch envelope into `Op[]`.
 */
export async function decryptOpBatch(
  envelope: EncryptedBatchEnvelope,
  key: Uint8Array,
): Promise<Op[]> {
  if (envelope.v !== SYNC_FORMAT_VERSION) {
    throw new SafeError('sync batch format version is not supported', {
      kind: 'sync',
      facts: [safeId('batch', envelope.batch_id), safeCode('version', envelope.v)],
    });
  }
  if (key.byteLength !== SYNC_KEY_BYTES) {
    throw new SafeError('invalid sync encryption key', { kind: 'security' });
  }
  if (!Number.isInteger(envelope.kv) || envelope.kv <= 0) {
    throw new SafeError('invalid sync key version', {
      kind: 'security',
      facts: [safeCode('kv', envelope.kv)],
    });
  }

  const combined = decodeBase64(envelope.blob);
  if (combined.byteLength < AES_GCM_IV_BYTES + AES_GCM_TAG_BYTES) {
    throw new SafeError('sync batch ciphertext is truncated', {
      kind: 'security',
      facts: [safeId('batch', envelope.batch_id)],
    });
  }

  const iv = combined.subarray(0, AES_GCM_IV_BYTES);
  const ciphertextWithTag = combined.subarray(AES_GCM_IV_BYTES);
  const aad = buildAssociatedData(envelope.batch_id, envelope.v, envelope.kv);

  let plaintextBuffer: ArrayBuffer;
  try {
    const subtle = getSubtle();
    const cryptoKey = await subtle.importKey(
      'raw',
      toArrayBuffer(key),
      { name: 'AES-GCM' },
      false,
      ['decrypt'],
    );
    plaintextBuffer = await subtle.decrypt(
      {
        name: 'AES-GCM',
        iv: toArrayBuffer(iv),
        additionalData: toArrayBuffer(aad),
        tagLength: AES_GCM_TAG_BYTES * 8,
      },
      cryptoKey,
      toArrayBuffer(ciphertextWithTag),
    );
  } catch (err) {
    if (err instanceof SafeError) throw err;
    throw new SafeError('sync batch authentication failed', {
      kind: 'security',
      facts: [safeId('batch', envelope.batch_id)],
    });
  }

  try {
    const json = utf8Decoder.decode(new Uint8Array(plaintextBuffer));
    const parsed: unknown = JSON.parse(json);
    if (!Array.isArray(parsed)) {
      throw new Error('not array');
    }
    return parsed as Op[];
  } catch {
    throw new SafeError('sync batch payload could not be decoded', {
      kind: 'sync',
      facts: [safeId('batch', envelope.batch_id)],
    });
  }
}

// MARK: - Crockford Base32 Recovery Key (32-byte key + 2-byte SHA-256 checksum)

function encodeCrockfordBase32(data: Uint8Array): string {
  let out = '';
  let buffer = 0;
  let bitCount = 0;

  for (let i = 0; i < data.length; i++) {
    buffer = (buffer << 8) | data[i]!;
    bitCount += 8;
    while (bitCount >= 5) {
      bitCount -= 5;
      out += CROCKFORD_ALPHABET[(buffer >>> bitCount) & 0x1f]!;
    }
  }
  if (bitCount > 0) {
    out += CROCKFORD_ALPHABET[(buffer << (5 - bitCount)) & 0x1f]!;
  }
  return out;
}

function decodeCrockfordBase32(chars: string, expectedByteCount: number): Uint8Array {
  const out = new Uint8Array(expectedByteCount);
  let outIndex = 0;
  let buffer = 0;
  let bitCount = 0;

  for (let i = 0; i < chars.length; i++) {
    const val = CROCKFORD_LOOKUP.get(chars[i]!);
    if (val === undefined) {
      throw new SafeError('invalid recovery key character', { kind: 'invalid_input' });
    }
    buffer = (buffer << 5) | val;
    bitCount += 5;
    if (bitCount >= 8) {
      bitCount -= 8;
      if (outIndex >= expectedByteCount) {
        throw new SafeError('invalid recovery key length', { kind: 'invalid_input' });
      }
      out[outIndex++] = (buffer >>> bitCount) & 0xff;
    }
  }

  // Remaining trailing padding bits (275 - 272 = 3 bits) must be zero.
  if (bitCount > 0) {
    const mask = (1 << bitCount) - 1;
    if ((buffer & mask) !== 0) {
      throw new SafeError('invalid recovery key padding', { kind: 'security' });
    }
  }

  if (outIndex !== expectedByteCount) {
    throw new SafeError('invalid recovery key length', { kind: 'invalid_input' });
  }
  return out;
}

async function sha256Prefix(data: Uint8Array, length: number): Promise<Uint8Array> {
  const digest = new Uint8Array(
    await getSubtle().digest('SHA-256', toArrayBuffer(data)),
  );
  return digest.subarray(0, length);
}

/**
 * Formats a 32-byte sync key into a typo-checked Crockford Base32 recovery phrase
 * grouped in 4-character blocks (`MONO-1-XXXX-XXXX-...`).
 */
export async function formatRecoveryKey(key: Uint8Array): Promise<string> {
  if (key.byteLength !== SYNC_KEY_BYTES) {
    throw new SafeError('invalid recovery key length', { kind: 'security' });
  }
  const checksum = await sha256Prefix(key, RECOVERY_CHECKSUM_BYTES);
  const payload = new Uint8Array(RECOVERY_PAYLOAD_BYTES);
  payload.set(key, 0);
  payload.set(checksum, SYNC_KEY_BYTES);

  const encoded = encodeCrockfordBase32(payload);
  const groups: string[] = [];
  for (let i = 0; i < encoded.length; i += 4) {
    groups.push(encoded.slice(i, i + 4));
  }
  return `${RECOVERY_KEY_PREFIX}-${groups.join('-')}`;
}

/**
 * Parses and validates a Crockford Base32 recovery phrase (with or without `MONO-1-`
 * prefix), verifying its 2-byte SHA-256 checksum and returning the raw 32-byte key.
 */
export async function parseRecoveryKey(phrase: string): Promise<Uint8Array> {
  let upper = phrase.trim().toUpperCase();

  if (upper.startsWith('MONO-')) {
    const afterMono = upper.slice(5);
    const dashIndex = afterMono.indexOf('-');
    if (dashIndex < 0) {
      throw new SafeError('invalid recovery key prefix', { kind: 'invalid_input' });
    }
    const versionToken = afterMono.slice(0, dashIndex);
    if (versionToken !== '1') {
      throw new SafeError('unsupported recovery key version', { kind: 'security' });
    }
    upper = afterMono.slice(dashIndex + 1);
  } else if (upper.startsWith('MONO1')) {
    upper = upper.slice(5);
  }

  let normalized = '';
  for (let i = 0; i < upper.length; i++) {
    const ch = upper[i]!;
    if (ch === '-' || ch === ' ' || ch === '\t' || ch === '\n' || ch === '\r') {
      continue;
    }
    if (ch === 'O') {
      normalized += '0';
    } else if (ch === 'I' || ch === 'L') {
      normalized += '1';
    } else {
      normalized += ch;
    }
  }

  if (normalized.length !== RECOVERY_ENCODED_CHARS) {
    throw new SafeError('invalid recovery key length', { kind: 'invalid_input' });
  }

  const payload = decodeCrockfordBase32(normalized, RECOVERY_PAYLOAD_BYTES);
  const key = payload.slice(0, SYNC_KEY_BYTES);
  const providedChecksum = payload.subarray(SYNC_KEY_BYTES);
  const expectedChecksum = await sha256Prefix(key, RECOVERY_CHECKSUM_BYTES);

  let diff = 0;
  for (let i = 0; i < RECOVERY_CHECKSUM_BYTES; i++) {
    diff |= providedChecksum[i]! ^ expectedChecksum[i]!;
  }
  if (diff !== 0) {
    throw new SafeError('recovery key checksum mismatch', { kind: 'security' });
  }
  return key;
}
