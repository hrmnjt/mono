import { describe, expect, it } from 'vitest';
import {
  AES_GCM_IV_BYTES,
  AES_GCM_TAG_BYTES,
  PADDING_BUCKET_BYTES,
  SYNC_KEY_BYTES,
  buildAssociatedData,
  decryptOpBatch,
  encryptOpBatch,
  formatRecoveryKey,
  generateSyncKey,
  padToBucket,
  parseRecoveryKey,
} from '../src/core/crypto.js';
import { HLCGenerator, randomDeviceId, uuidV4 } from '../src/core/hlc.js';
import { type Op, canonicalJSON } from '../src/core/op.js';
import { SafeError } from '../src/core/safe.js';

function sampleOp(text: string): Op {
  const dev = randomDeviceId();
  return {
    hlc: new HLCGenerator(dev).next(Date.parse('2026-04-15T10:00:00Z')),
    grp: uuidV4(),
    entity_type: 'task',
    entity_id: uuidV4(),
    op_kind: 'edit',
    field: 'text',
    payload: canonicalJSON(text),
    prev_payload: null,
    source: 'user:web',
    undoes_grp: null,
    device_id: dev,
  };
}

describe('crypto: padding, AES-256-GCM batches, AAD, and Recovery Keys', () => {
  it('pads plaintexts to exact 1 KB buckets with trailing 0x20 ASCII spaces', () => {
    for (const len of [0, 1, 500, 1023, 1024, 1025, 2048, 2500]) {
      const input = new Uint8Array(len).fill(0x61); // 'a'
      const padded = padToBucket(input);
      const expectedLen = len === 0 ? PADDING_BUCKET_BYTES : Math.ceil(len / 1024) * 1024;
      expect(padded.byteLength).toBe(expectedLen);
      for (let i = 0; i < len; i++) {
        expect(padded[i]).toBe(0x61);
      }
      for (let i = len; i < expectedLen; i++) {
        expect(padded[i]).toBe(0x20);
      }
    }
  });

  it('encrypts with fresh random IVs and authenticates AAD fields (v, kv, batch_id)', async () => {
    const key = generateSyncKey();
    expect(key.byteLength).toBe(SYNC_KEY_BYTES);

    const ops = [sampleOp('Buy coffee beans'), sampleOp('Pay utility bill')];
    const batchId = uuidV4();

    const env1 = await encryptOpBatch(ops, batchId, key, 1, 1);
    const env2 = await encryptOpBatch(ops, batchId, key, 1, 1);

    // Distinct random 96-bit IVs produce distinct ciphertexts.
    expect(env1.blob).not.toBe(env2.blob);

    // Ciphertext length reflects 1 KB bucket + 12-byte IV + 16-byte GCM tag.
    const rawBytes = Buffer.from(env1.blob, 'base64');
    expect(rawBytes.byteLength).toBe(
      AES_GCM_IV_BYTES + PADDING_BUCKET_BYTES + AES_GCM_TAG_BYTES,
    );

    expect(await decryptOpBatch(env1, key)).toEqual(ops);
    expect(await decryptOpBatch(env2, key)).toEqual(ops);

    // Canonical AAD format
    const aadStr = new TextDecoder().decode(buildAssociatedData(batchId.toUpperCase(), 1, 2));
    expect(aadStr).toBe(`mono-op-batch|v1|kv2|${batchId.toLowerCase()}`);

    // Tampering with batch_id, kv, v, ciphertext, or key must throw SafeError
    await expect(decryptOpBatch({ ...env1, batch_id: uuidV4() }, key)).rejects.toThrow(
      SafeError,
    );
    await expect(decryptOpBatch({ ...env1, kv: 2 }, key)).rejects.toThrow(SafeError);
    await expect(decryptOpBatch({ ...env1, v: 2 }, key)).rejects.toThrow(SafeError);
    await expect(decryptOpBatch(env1, generateSyncKey())).rejects.toThrow(SafeError);

    const mutated = Buffer.from(env1.blob, 'base64');
    mutated[mutated.length - 1] = mutated[mutated.length - 1]! ^ 0x01;
    await expect(
      decryptOpBatch({ ...env1, blob: mutated.toString('base64') }, key),
    ).rejects.toThrow(SafeError);

    // Truncated blob rejected
    await expect(
      decryptOpBatch({ ...env1, blob: Buffer.alloc(10).toString('base64') }, key),
    ).rejects.toThrow(SafeError);
  });

  it('handles multi-KB op batches seamlessly', async () => {
    const key = generateSyncKey();
    const ops = Array.from({ length: 40 }, (_, i) =>
      sampleOp(`Task number ${i} with enough text to exceed multiple padding buckets`),
    );
    const env = await encryptOpBatch(ops, uuidV4(), key);
    const rawBytes = Buffer.from(env.blob, 'base64');
    expect((rawBytes.byteLength - AES_GCM_IV_BYTES - AES_GCM_TAG_BYTES) % 1024).toBe(0);
    expect(await decryptOpBatch(env, key)).toEqual(ops);
  });

  it('validates Crockford Base32 recovery keys and rejects corruptions & bad versions', async () => {
    const key = generateSyncKey();
    const formatted = await formatRecoveryKey(key);
    expect(formatted).toMatch(/^MONO-1-[0-9A-HJKMNP-TV-Z]{4}(-[0-9A-HJKMNP-TV-Z]{3,4})+$/);

    // Roundtrip exact, bare, lowercase, and with O/I/L lookalikes
    expect(await parseRecoveryKey(formatted)).toEqual(key);
    expect(await parseRecoveryKey(formatted.replace(/^MONO-1-/, 'MONO1'))).toEqual(key);
    expect(
      await parseRecoveryKey(
        formatted
          .replace(/^MONO-1-/, '')
          .toLowerCase()
          .replaceAll('0', 'O')
          .replaceAll('1', 'i')
          .replaceAll('-', '  '),
      ),
    ).toEqual(key);

    // Unsupported version rejected
    await expect(
      parseRecoveryKey(formatted.replace(/^MONO-1-/, 'MONO-2-')),
    ).rejects.toThrow(SafeError);

    // Bad length rejected
    await expect(parseRecoveryKey('MONO-1-ABCD-EFGH')).rejects.toThrow(SafeError);

    // Flipping any character in the payload or checksum fails checksum/padding validation
    const chars = formatted.split('');
    const idx = formatted.indexOf('-', 7) - 1;
    chars[idx] = chars[idx] === 'A' ? 'B' : 'A';
    await expect(parseRecoveryKey(chars.join(''))).rejects.toThrow(SafeError);

    // Wrong key length rejected by formatRecoveryKey
    await expect(formatRecoveryKey(new Uint8Array(16))).rejects.toThrow(SafeError);
  });
});
