import { describe, expect, it } from 'vitest';
import {
  encryptOpBatch,
  formatRecoveryKey,
  generateSyncKey,
  parseRecoveryKey,
} from '../src/core/crypto.js';
import {
  HLCGenerator,
  compareHLC,
  randomDeviceId,
  uuidV4,
} from '../src/core/hlc.js';
import { type Op, canonicalJSON } from '../src/core/op.js';
import {
  MAX_ERROR_LOG_ENTRIES,
  MemoryStorageBackend,
  openMonoStorage,
} from '../src/storage/idb.js';
import {
  MAX_OPS_PER_BATCH,
  SyncClient,
  type SyncConfig,
  type SyncStatus,
  type SyncableStore,
} from '../src/storage/sync.js';
import worker, {
  type D1Database,
  type D1PreparedStatement,
  type D1Result,
  type Env,
  MAX_BATCH_BODY_BYTES,
} from '../src/worker/index.js';

// MARK: - In-Memory Mock D1Database (matches migrations/0001_sync_batches.sql)

interface MockSyncBatchRow {
  seq: number;
  batch_id: string;
  v: number;
  kv: number;
  blob: string;
  created_at: string;
}

class MockD1Database implements D1Database {
  readonly rows: MockSyncBatchRow[] = [];
  private nextSeq = 1;
  private readonly byBatchId = new Map<string, MockSyncBatchRow>();

  insertRawRow(row: Omit<MockSyncBatchRow, 'seq'>): MockSyncBatchRow {
    const existing = this.byBatchId.get(row.batch_id);
    if (existing) return existing;
    const inserted: MockSyncBatchRow = {
      seq: this.nextSeq++,
      ...row,
    };
    this.rows.push(inserted);
    this.byBatchId.set(inserted.batch_id, inserted);
    return inserted;
  }

  prepare(query: string): D1PreparedStatement {
    const normalized = query.replace(/\s+/g, ' ').trim();
    const db = this;

    const makeStatement = (bindings: unknown[]): D1PreparedStatement => ({
      bind(...values: unknown[]): D1PreparedStatement {
        return makeStatement(values);
      },

      async run<T = Record<string, unknown>>(): Promise<D1Result<T>> {
        if (
          normalized.startsWith(
            'INSERT OR IGNORE INTO sync_batches (batch_id, v, kv, blob, created_at) VALUES (?, ?, ?, ?, ?)',
          )
        ) {
          const [batch_id, v, kv, blob, created_at] = bindings as [
            string,
            number,
            number,
            string,
            string,
          ];
          db.insertRawRow({ batch_id, v, kv, blob, created_at });
          return { results: [], success: true };
        }
        throw new Error(`Unsupported D1 run query: ${normalized}`);
      },

      async first<T = Record<string, unknown>>(colName?: string): Promise<T | null> {
        if (normalized === 'SELECT seq FROM sync_batches WHERE batch_id = ?') {
          const [batchId] = bindings as [string];
          const found = db.byBatchId.get(batchId);
          if (!found) return null;
          if (colName) {
            return (found[colName as keyof MockSyncBatchRow] ?? null) as T | null;
          }
          return { seq: found.seq } as unknown as T;
        }
        throw new Error(`Unsupported D1 first query: ${normalized}`);
      },

      async all<T = Record<string, unknown>>(): Promise<D1Result<T>> {
        if (
          normalized ===
          'SELECT seq, batch_id, v, kv, blob, created_at FROM sync_batches WHERE seq > ? ORDER BY seq ASC LIMIT ?'
        ) {
          const [after, limit] = bindings as [number, number];
          const matched = db.rows
            .filter((row) => row.seq > after)
            .sort((a, b) => a.seq - b.seq)
            .slice(0, limit)
            .map((row) => ({ ...row }));
          return {
            results: matched as unknown as T[],
            success: true,
          };
        }
        throw new Error(`Unsupported D1 all query: ${normalized}`);
      },
    });

    return makeStatement([]);
  }
}

// MARK: - Test Helpers

class TestStore implements SyncableStore {
  private readonly opsByHlc = new Map<string, Op>();

  addLocalOp(op: Op): Op {
    this.opsByHlc.set(op.hlc, { ...op });
    return op;
  }

  allOps(): Op[] {
    return Array.from(this.opsByHlc.values()).sort((a, b) =>
      compareHLC(a.hlc, b.hlc),
    );
  }

  applyRemoteOps(ops: Op[]): { addedCount: number } {
    let addedCount = 0;
    for (const op of ops) {
      if (!this.opsByHlc.has(op.hlc)) {
        this.opsByHlc.set(op.hlc, { ...op });
        addedCount += 1;
      }
    }
    return { addedCount };
  }
}

function createWorkerFetch(env: Env): typeof fetch {
  return async (input, init) => {
    const req =
      input instanceof Request
        ? input
        : new Request(
            typeof input === 'string' && input.startsWith('/')
              ? `https://mono.example.test${input}`
              : input,
            init,
          );
    return worker.fetch(req, env);
  };
}

function makeTaskOp(
  hlcGen: HLCGenerator,
  nowMs: number,
  text: string,
  source: Op['source'] = 'user:mac',
): Op {
  return {
    hlc: hlcGen.next(nowMs),
    grp: uuidV4(),
    entity_type: 'task',
    entity_id: uuidV4(),
    op_kind: 'edit',
    field: 'text',
    payload: canonicalJSON({ text }),
    prev_payload: null,
    source,
    undoes_grp: null,
    device_id: hlcGen.deviceId,
  };
}

// MARK: - Storage Tests

describe('MemoryStorageBackend & openMonoStorage', () => {
  it('handles idempotent ops, pending queue, meta, seen/deferred batches, error cap, and clearAll', async () => {
    const storage = await openMonoStorage('mono-unit-test');
    expect(storage).toBeInstanceOf(MemoryStorageBackend);

    const dev = randomDeviceId();
    const hlcGen = new HLCGenerator(dev);
    const t0 = Date.parse('2026-12-21T09:00:00Z');
    const op1 = makeTaskOp(hlcGen, t0, 'First task');
    const op2 = makeTaskOp(hlcGen, t0 + 1000, 'Second task');

    // Append out of order + duplicate op1
    await storage.appendOps([op2, op1], true);
    await storage.appendOps([{ ...op1, payload: canonicalJSON({ text: 'Overwritten?' }) }], true);

    const loaded = await storage.loadAllOps();
    expect(loaded).toEqual([op1, op2]);
    expect(await storage.getPendingOpHlcs()).toEqual([op1.hlc, op2.hlc]);

    await storage.markOpsSynced([op1.hlc]);
    expect(await storage.getPendingOpHlcs()).toEqual([op2.hlc]);

    await storage.requeueAllOps();
    expect(await storage.getPendingOpHlcs()).toEqual([op1.hlc, op2.hlc]);

    // Meta CRUD
    expect(await storage.getMeta('sync.last_seq')).toBeNull();
    await storage.setMeta('sync.last_seq', '42');
    expect(await storage.getMeta('sync.last_seq')).toBe('42');
    await storage.setMeta('sync.last_seq', null);
    expect(await storage.getMeta('sync.last_seq')).toBeNull();

    // Seen batches (case-insensitive)
    const batchId = uuidV4();
    expect(await storage.hasSeenBatch(batchId)).toBe(false);
    await storage.markBatchSeen(batchId.toUpperCase());
    expect(await storage.hasSeenBatch(batchId.toLowerCase())).toBe(true);
    await storage.clearSeenBatches();
    expect(await storage.hasSeenBatch(batchId)).toBe(false);

    // Deferred batches
    await storage.saveDeferredBatch({
      batch_id: batchId.toUpperCase(),
      v: 1,
      kv: 1,
      blob: 'AAAA',
      received_at: '2026-12-21T09:00:00.000Z',
    });
    expect(await storage.listDeferredBatches()).toHaveLength(1);
    expect((await storage.listDeferredBatches())[0]!.batch_id).toBe(batchId.toLowerCase());
    await storage.removeDeferredBatch(batchId);
    expect(await storage.listDeferredBatches()).toHaveLength(0);

    // Error log ring buffer capped at 200 entries, newest first
    for (let i = 1; i <= MAX_ERROR_LOG_ENTRIES + 25; i++) {
      await storage.appendErrorLog({
        at: `2026-12-21T09:00:${String(i % 60).padStart(2, '0')}Z`,
        kind: 'sync',
        summary: `safe error #${i}`,
        where: 'test',
      });
    }
    const allErrors = await storage.getRecentErrors();
    expect(allErrors).toHaveLength(MAX_ERROR_LOG_ENTRIES);
    expect(allErrors[0]!.summary).toBe(`safe error #${MAX_ERROR_LOG_ENTRIES + 25}`);
    expect(allErrors[allErrors.length - 1]!.summary).toBe('safe error #26');

    const top3 = await storage.getRecentErrors(3);
    expect(top3.map((e) => e.summary)).toEqual([
      `safe error #${MAX_ERROR_LOG_ENTRIES + 25}`,
      `safe error #${MAX_ERROR_LOG_ENTRIES + 24}`,
      `safe error #${MAX_ERROR_LOG_ENTRIES + 23}`,
    ]);

    // clearAll wipes everything
    await storage.clearAll();
    expect(await storage.loadAllOps()).toEqual([]);
    expect(await storage.getPendingOpHlcs()).toEqual([]);
    expect(await storage.getRecentErrors()).toEqual([]);
  });
});

// MARK: - Cloudflare Worker Tests

describe('Cloudflare Worker (/api/health, /api/sync/batches, security)', () => {
  const SYNC_TOKEN = 'test-sync-token-0123456789abcdef';

  function makeEnv(overrides?: Partial<Env>): { db: MockD1Database; env: Env } {
    const db = new MockD1Database();
    const env: Env = {
      DB: db,
      SYNC_TOKEN,
      ...overrides,
    };
    return { db, env };
  }

  it('serves GET /api/health without auth and sets security + no-store headers', async () => {
    const { env } = makeEnv();
    const res = await worker.fetch(
      new Request('https://mono.example.test/api/health'),
      env,
    );
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ ok: true });
    expect(res.headers.get('X-Content-Type-Options')).toBe('nosniff');
    expect(res.headers.get('Referrer-Policy')).toBe('no-referrer');
    expect(res.headers.get('X-Frame-Options')).toBe('DENY');
    expect(res.headers.get('Cache-Control')).toBe('no-store');

    const badMethod = await worker.fetch(
      new Request('https://mono.example.test/api/health', { method: 'POST' }),
      env,
    );
    expect(badMethod.status).toBe(405);
  });

  it('enforces Bearer token auth on /api/sync/batches', async () => {
    const { env } = makeEnv();

    // Missing Authorization header
    const noAuth = await worker.fetch(
      new Request('https://mono.example.test/api/sync/batches'),
      env,
    );
    expect(noAuth.status).toBe(401);

    // Wrong token (different length and same length)
    const wrongShort = await worker.fetch(
      new Request('https://mono.example.test/api/sync/batches', {
        headers: { Authorization: 'Bearer nope' },
      }),
      env,
    );
    expect(wrongShort.status).toBe(401);

    const wrongSameLen = await worker.fetch(
      new Request('https://mono.example.test/api/sync/batches', {
        headers: { Authorization: `Bearer ${'x'.repeat(SYNC_TOKEN.length)}` },
      }),
      env,
    );
    expect(wrongSameLen.status).toBe(401);

    // Empty server secret fails closed
    const emptySecretEnv = makeEnv({ SYNC_TOKEN: '' }).env;
    const emptySecretRes = await worker.fetch(
      new Request('https://mono.example.test/api/sync/batches', {
        headers: { Authorization: 'Bearer anything' },
      }),
      emptySecretEnv,
    );
    expect(emptySecretRes.status).toBe(401);

    // Valid token -> 200
    const ok = await worker.fetch(
      new Request('https://mono.example.test/api/sync/batches', {
        headers: { Authorization: `Bearer ${SYNC_TOKEN}` },
      }),
      env,
    );
    expect(ok.status).toBe(200);
    expect(await ok.json()).toEqual({ batches: [], last_seq: 0, has_more: false });
  });

  it('validates payloads, rejects >512 KB bodies with 413, and deduplicates duplicate batch_id', async () => {
    const { db, env } = makeEnv();
    const authHeaders = {
      Authorization: `Bearer ${SYNC_TOKEN}`,
      'Content-Type': 'application/json',
    };

    // Malformed JSON -> 400
    const badJson = await worker.fetch(
      new Request('https://mono.example.test/api/sync/batches', {
        method: 'POST',
        headers: authHeaders,
        body: '{not-json',
      }),
      env,
    );
    expect(badJson.status).toBe(400);

    // Invalid fields -> 400
    const invalidPayloads = [
      { batch_id: 'not-a-uuid', v: 1, kv: 1, blob: 'AAAA' },
      { batch_id: uuidV4(), v: 0, kv: 1, blob: 'AAAA' },
      { batch_id: uuidV4(), v: 1, kv: -1, blob: 'AAAA' },
      { batch_id: uuidV4(), v: 1, kv: 1, blob: '' },
      { batch_id: uuidV4(), v: 1, kv: 1, blob: 'not base64!!!' },
    ];
    for (const payload of invalidPayloads) {
      const res = await worker.fetch(
        new Request('https://mono.example.test/api/sync/batches', {
          method: 'POST',
          headers: authHeaders,
          body: JSON.stringify(payload),
        }),
        env,
      );
      expect(res.status).toBe(400);
    }

    // Oversized body (> 512 KB) -> 413
    const hugeBlob = 'A'.repeat(MAX_BATCH_BODY_BYTES + 1024);
    const oversized = await worker.fetch(
      new Request('https://mono.example.test/api/sync/batches', {
        method: 'POST',
        headers: authHeaders,
        body: JSON.stringify({ batch_id: uuidV4(), v: 1, kv: 1, blob: hugeBlob }),
      }),
      env,
    );
    expect(oversized.status).toBe(413);

    // Valid batch + duplicate batch_id idempotency
    const batchId = uuidV4();
    const validBody = JSON.stringify({
      batch_id: batchId,
      v: 1,
      kv: 1,
      blob: 'SGVsbG8gd29ybGQ=',
    });

    const first = await worker.fetch(
      new Request('https://mono.example.test/api/sync/batches', {
        method: 'POST',
        headers: authHeaders,
        body: validBody,
      }),
      env,
    );
    expect(first.status).toBe(200);
    const firstData = (await first.json()) as { ok: boolean; batch_id: string; seq: number };
    expect(firstData).toEqual({ ok: true, batch_id: batchId, seq: 1 });

    // Re-POST same batch_id -> idempotent, same seq, still 1 row
    const duplicate = await worker.fetch(
      new Request('https://mono.example.test/api/sync/batches', {
        method: 'POST',
        headers: authHeaders,
        body: validBody,
      }),
      env,
    );
    expect(duplicate.status).toBe(200);
    expect(await duplicate.json()).toEqual({ ok: true, batch_id: batchId, seq: 1 });
    expect(db.rows).toHaveLength(1);
  });

  it('paginates GET /api/sync/batches with after/limit and delegates non-API requests to ASSETS with CSP', async () => {
    const { env } = makeEnv({
      ASSETS: {
        async fetch() {
          return new Response('<html>mono</html>', {
            status: 200,
            headers: { 'Content-Type': 'text/html' },
          });
        },
      },
    });
    const authHeaders = {
      Authorization: `Bearer ${SYNC_TOKEN}`,
      'Content-Type': 'application/json',
    };

    for (let i = 0; i < 5; i++) {
      await worker.fetch(
        new Request('https://mono.example.test/api/sync/batches', {
          method: 'POST',
          headers: authHeaders,
          body: JSON.stringify({
            batch_id: uuidV4(),
            v: 1,
            kv: 1,
            blob: 'AAAA',
          }),
        }),
        env,
      );
    }

    const page1 = (await (
      await worker.fetch(
        new Request('https://mono.example.test/api/sync/batches?after=0&limit=2', {
          headers: { Authorization: `Bearer ${SYNC_TOKEN}` },
        }),
        env,
      )
    ).json()) as { batches: MockSyncBatchRow[]; last_seq: number; has_more: boolean };
    expect(page1.batches.map((b) => b.seq)).toEqual([1, 2]);
    expect(page1.last_seq).toBe(2);
    expect(page1.has_more).toBe(true);

    const page2 = (await (
      await worker.fetch(
        new Request('https://mono.example.test/api/sync/batches?after=2&limit=2', {
          headers: { Authorization: `Bearer ${SYNC_TOKEN}` },
        }),
        env,
      )
    ).json()) as { batches: MockSyncBatchRow[]; last_seq: number; has_more: boolean };
    expect(page2.batches.map((b) => b.seq)).toEqual([3, 4]);
    expect(page2.last_seq).toBe(4);
    expect(page2.has_more).toBe(true);

    const page3 = (await (
      await worker.fetch(
        new Request('https://mono.example.test/api/sync/batches?after=4&limit=2', {
          headers: { Authorization: `Bearer ${SYNC_TOKEN}` },
        }),
        env,
      )
    ).json()) as { batches: MockSyncBatchRow[]; last_seq: number; has_more: boolean };
    expect(page3.batches.map((b) => b.seq)).toEqual([5]);
    expect(page3.last_seq).toBe(5);
    expect(page3.has_more).toBe(false);

    // Non-API request -> ASSETS with CSP + security headers
    const htmlRes = await worker.fetch(
      new Request('https://mono.example.test/'),
      env,
    );
    expect(htmlRes.status).toBe(200);
    expect(await htmlRes.text()).toBe('<html>mono</html>');
    expect(htmlRes.headers.get('Content-Security-Policy')).toContain("script-src 'self'");
    expect(htmlRes.headers.get('X-Frame-Options')).toBe('DENY');

    // Unbound ASSETS -> 404 with security headers
    const noAssetsEnv = makeEnv().env;
    const missingAsset = await worker.fetch(
      new Request('https://mono.example.test/index.html'),
      noAssetsEnv,
    );
    expect(missingAsset.status).toBe(404);
    expect(missingAsset.headers.get('Content-Security-Policy')).toContain("default-src 'self'");
  });
});

// MARK: - End-to-End SyncClient + Worker + D1 Tests

describe('E2E SyncClient over real Worker & Mock D1', () => {
  const SYNC_TOKEN = 'e2e-sync-token-abcdef0123456789';
  const RELAY_URL = 'https://mono.example.test';

  it('syncs two devices (Mac & iPhone) with offline writes, pagination, and duplicate delivery idempotency', async () => {
    const db = new MockD1Database();
    const env: Env = { DB: db, SYNC_TOKEN };
    const fetchFn = createWorkerFetch(env);
    const syncKey = generateSyncKey();
    const config: SyncConfig = { relayUrl: RELAY_URL, syncToken: SYNC_TOKEN, syncKey };

    const macStore = new TestStore();
    const macStorage = new MemoryStorageBackend();
    const macHlc = new HLCGenerator(randomDeviceId());
    let macRemoteCalls = 0;

    const iphoneStore = new TestStore();
    const iphoneStorage = new MemoryStorageBackend();
    const iphoneHlc = new HLCGenerator(randomDeviceId());
    let iphoneRemoteCalls = 0;

    const macSync = new SyncClient({
      store: macStore,
      storage: macStorage,
      config,
      fetchFn,
      pullLimit: 2, // force pagination across batches
      onRemoteOps: () => {
        macRemoteCalls += 1;
      },
    });
    const iphoneSync = new SyncClient({
      store: iphoneStore,
      storage: iphoneStorage,
      config,
      fetchFn,
      pullLimit: 2,
      onRemoteOps: () => {
        iphoneRemoteCalls += 1;
      },
    });

    const t0 = Date.parse('2026-12-21T10:00:00Z');

    // Mac makes 3 separate pushes -> 3 batches in D1
    for (let i = 1; i <= 3; i++) {
      const op = macStore.addLocalOp(makeTaskOp(macHlc, t0 + i * 1000, `Mac task ${i}`, 'user:mac'));
      await macSync.notifyLocalOps([op]);
      await macSync.syncNow();
    }

    // iPhone makes 2 offline ops before syncing -> pushed in 1 batch, pulls Mac's 3 batches across 2 pages (limit=2)
    const iosOp1 = iphoneStore.addLocalOp(makeTaskOp(iphoneHlc, t0 + 1500, 'iPhone task 1', 'user:ios'));
    const iosOp2 = iphoneStore.addLocalOp(makeTaskOp(iphoneHlc, t0 + 2500, 'iPhone task 2', 'user:ios'));
    await iphoneSync.notifyLocalOps([iosOp1, iosOp2]);
    expect(iphoneSync.getStatus().pendingCount).toBe(2);

    await iphoneSync.syncNow();
    expect(iphoneSync.getStatus().state).toBe('idle');
    expect(iphoneSync.getStatus().pendingCount).toBe(0);
    expect(iphoneRemoteCalls).toBe(1);
    expect(iphoneStore.allOps()).toHaveLength(5);

    // Mac syncs to pull iPhone's batch
    await macSync.syncNow();
    expect(macSync.getStatus().state).toBe('idle');
    expect(macRemoteCalls).toBe(1);

    // Bit-identical convergence on both devices
    expect(macStore.allOps()).toEqual(iphoneStore.allOps());
    expect(db.rows).toHaveLength(4);

    // Duplicate delivery / full cursor reset is completely idempotent
    await iphoneSync.resetCursorAndResync();
    expect(iphoneStore.allOps()).toEqual(macStore.allOps());
    expect(iphoneRemoteCalls).toBe(1); // addedCount was 0 on duplicate replay

    macSync.stop();
    iphoneSync.stop();
  });

  it('chunks > 200 pending ops into <= 200-op encrypted batches and serializes concurrent syncNow calls', async () => {
    const db = new MockD1Database();
    const env: Env = { DB: db, SYNC_TOKEN };
    const fetchFn = createWorkerFetch(env);
    const syncKey = generateSyncKey();
    const config: SyncConfig = { relayUrl: RELAY_URL, syncToken: SYNC_TOKEN, syncKey };

    const store = new TestStore();
    const storage = new MemoryStorageBackend();
    const hlc = new HLCGenerator(randomDeviceId());
    const t0 = Date.parse('2026-12-21T11:00:00Z');

    const ops: Op[] = [];
    for (let i = 0; i < MAX_OPS_PER_BATCH + 45; i++) {
      ops.push(store.addLocalOp(makeTaskOp(hlc, t0 + i, `Bulk task ${i}`)));
    }

    const client = new SyncClient({ store, storage, config, fetchFn });
    await client.notifyLocalOps(ops);

    // Fire 3 concurrent syncNow() calls; serialization prevents duplicate batch pushes
    await Promise.all([client.syncNow(), client.syncNow(), client.syncNow()]);

    expect(db.rows).toHaveLength(2); // 200 ops + 45 ops
    expect(client.getStatus().pendingCount).toBe(0);
    expect(client.getStatus().state).toBe('idle');

    // Second device recovers all 245 ops
    const receiverStore = new TestStore();
    const receiverStorage = new MemoryStorageBackend();
    const receiver = new SyncClient({
      store: receiverStore,
      storage: receiverStorage,
      config,
      fetchFn,
    });
    await receiver.syncNow();
    expect(receiverStore.allOps()).toEqual(store.allOps());

    client.stop();
    receiver.stop();
  });

  it('self-heals after an iOS Safari cache wipe using Recovery Key + sync token', async () => {
    const db = new MockD1Database();
    const env: Env = { DB: db, SYNC_TOKEN };
    const fetchFn = createWorkerFetch(env);
    const syncKey = generateSyncKey();
    const recoveryPhrase = await formatRecoveryKey(syncKey);

    // Device A writes & syncs ops across 2 batches
    const macStore = new TestStore();
    const macStorage = new MemoryStorageBackend();
    const macHlc = new HLCGenerator(randomDeviceId());
    const macSync = new SyncClient({
      store: macStore,
      storage: macStorage,
      config: { relayUrl: RELAY_URL, syncToken: SYNC_TOKEN, syncKey },
      fetchFn,
    });

    const t0 = Date.parse('2026-12-21T12:00:00Z');
    const opA = macStore.addLocalOp(makeTaskOp(macHlc, t0, 'Renew passport'));
    await macSync.notifyLocalOps([opA]);
    await macSync.syncNow();

    const opB = macStore.addLocalOp(makeTaskOp(macHlc, t0 + 5000, 'Pack carry-on bag'));
    await macSync.notifyLocalOps([opB]);
    await macSync.syncNow();

    // Device B syncs, then suffers a complete browser storage eviction (clearAll + fresh store)
    const iphoneStorage = new MemoryStorageBackend();
    const iphoneStoreBeforeWipe = new TestStore();
    const iphoneBeforeWipe = new SyncClient({
      store: iphoneStoreBeforeWipe,
      storage: iphoneStorage,
      config: { relayUrl: RELAY_URL, syncToken: SYNC_TOKEN, syncKey },
      fetchFn,
    });
    await iphoneBeforeWipe.syncNow();
    expect(iphoneStoreBeforeWipe.allOps()).toHaveLength(2);
    iphoneBeforeWipe.stop();

    // Wipe Device B completely!
    await iphoneStorage.clearAll();
    expect(await iphoneStorage.loadAllOps()).toEqual([]);

    // Re-enter Recovery Key + sync token on freshly booted Device B
    const restoredKey = await parseRecoveryKey(recoveryPhrase);
    const restoredStore = new TestStore();
    const restoredSync = new SyncClient({
      store: restoredStore,
      storage: iphoneStorage,
      fetchFn,
    });
    await restoredSync.setConfig({
      relayUrl: RELAY_URL,
      syncToken: SYNC_TOKEN,
      syncKey: restoredKey,
    });
    await restoredSync.syncNow();

    expect(restoredSync.getStatus().state).toBe('idle');
    expect(restoredStore.allOps()).toEqual(macStore.allOps());
    expect(await iphoneStorage.loadAllOps()).toEqual(macStore.allOps());

    macSync.stop();
    restoredSync.stop();
  });

  it('defers batches with wrong/missing key or newer format, then decodes automatically once the right Recovery Key is configured', async () => {
    const db = new MockD1Database();
    const env: Env = { DB: db, SYNC_TOKEN };
    const fetchFn = createWorkerFetch(env);
    const realKey = generateSyncKey();
    const wrongKey = generateSyncKey();
    const recoveryPhrase = await formatRecoveryKey(realKey);

    // Device A pushes encrypted batch using realKey
    const macStore = new TestStore();
    const macStorage = new MemoryStorageBackend();
    const macHlc = new HLCGenerator(randomDeviceId());
    const macSync = new SyncClient({
      store: macStore,
      storage: macStorage,
      config: { relayUrl: RELAY_URL, syncToken: SYNC_TOKEN, syncKey: realKey },
      fetchFn,
    });

    const t0 = Date.parse('2026-12-21T13:00:00Z');
    const op1 = macStore.addLocalOp(makeTaskOp(macHlc, t0, 'Secret itinerary'));
    await macSync.notifyLocalOps([op1]);
    await macSync.syncNow();

    // Case 1: Device B configured with WRONG key -> saved to deferred_batches with issue: 'missing_key'
    const statuses: SyncStatus[] = [];
    const iphoneStore = new TestStore();
    const iphoneStorage = new MemoryStorageBackend();
    let iphoneRemoteNotified = 0;

    const iphoneSync = new SyncClient({
      store: iphoneStore,
      storage: iphoneStorage,
      config: { relayUrl: RELAY_URL, syncToken: SYNC_TOKEN, syncKey: wrongKey },
      fetchFn,
      onRemoteOps: () => {
        iphoneRemoteNotified += 1;
      },
      onStatusChange: (s) => statuses.push(s),
    });

    await iphoneSync.syncNow();
    expect(iphoneStore.allOps()).toHaveLength(0);
    expect(await iphoneStorage.listDeferredBatches()).toHaveLength(1);
    expect(iphoneSync.getStatus().state).toBe('error');
    expect(iphoneSync.getStatus().issue).toBe('missing_key');
    expect(iphoneSync.getStatus().deferredCount).toBe(1);

    // Now configure the RIGHT Recovery Key -> automatically decodes deferred batch!
    const parsedKey = await parseRecoveryKey(recoveryPhrase);
    await iphoneSync.setConfig({
      relayUrl: RELAY_URL,
      syncToken: SYNC_TOKEN,
      syncKey: parsedKey,
    });

    expect(await iphoneStorage.listDeferredBatches()).toHaveLength(0);
    expect(iphoneStore.allOps()).toEqual(macStore.allOps());
    expect(iphoneRemoteNotified).toBe(1);
    expect(iphoneSync.getStatus().state).toBe('idle');
    expect(iphoneSync.getStatus().deferredCount).toBe(0);
    expect(iphoneSync.getStatus().issue).toBeUndefined();
    expect(statuses.length).toBeGreaterThan(0);

    // Case 2: Device C configured with MISSING (empty) key -> saved to deferred_batches, decoded once key provided
    const deviceCStore = new TestStore();
    const deviceCStorage = new MemoryStorageBackend();
    const deviceCSync = new SyncClient({
      store: deviceCStore,
      storage: deviceCStorage,
      config: { relayUrl: RELAY_URL, syncToken: SYNC_TOKEN, syncKey: new Uint8Array(0) },
      fetchFn,
    });
    await deviceCSync.syncNow();
    expect(deviceCSync.getStatus().issue).toBe('missing_key');
    expect(deviceCSync.getStatus().deferredCount).toBe(1);

    await deviceCSync.setConfig({
      relayUrl: RELAY_URL,
      syncToken: SYNC_TOKEN,
      syncKey: parsedKey,
    });
    expect(deviceCStore.allOps()).toEqual(macStore.allOps());
    expect(deviceCSync.getStatus().deferredCount).toBe(0);
    expect(deviceCSync.getStatus().state).toBe('idle');

    // Case 3: Future format version batch (v: 99) -> deferred with issue: 'newer_format'
    const futureBatchId = uuidV4();
    const futureEnvelope = await encryptOpBatch([op1], futureBatchId, realKey, 99, 1);
    db.insertRawRow({
      batch_id: futureEnvelope.batch_id,
      v: futureEnvelope.v,
      kv: futureEnvelope.kv,
      blob: futureEnvelope.blob,
      created_at: '2026-12-21T13:05:00.000Z',
    });

    await iphoneSync.syncNow();
    expect(iphoneSync.getStatus().state).toBe('error');
    expect(iphoneSync.getStatus().issue).toBe('newer_format');
    expect(iphoneSync.getStatus().deferredCount).toBe(1);

    macSync.stop();
    iphoneSync.stop();
    deviceCSync.stop();
  });

  it('reports auth_failed cleanly when sync token is wrong', async () => {
    const db = new MockD1Database();
    const env: Env = { DB: db, SYNC_TOKEN };
    const fetchFn = createWorkerFetch(env);

    const store = new TestStore();
    const storage = new MemoryStorageBackend();
    const client = new SyncClient({
      store,
      storage,
      config: {
        relayUrl: RELAY_URL,
        syncToken: 'wrong-token',
        syncKey: generateSyncKey(),
      },
      fetchFn,
    });

    await client.syncNow();
    expect(client.getStatus().state).toBe('error');
    expect(client.getStatus().issue).toBe('auth_failed');

    const errors = await storage.getRecentErrors();
    expect(errors.length).toBeGreaterThan(0);
    expect(errors[0]!.summary).not.toContain('wrong-token');
    client.stop();
  });

  it('chunks large payloads under 256 KB per batch and recovers cleanly after transient network failures', async () => {
    const db = new MockD1Database();
    const env: Env = { DB: db, SYNC_TOKEN };
    const realFetch = createWorkerFetch(env);
    let failNetwork = true;
    const flakyFetch: typeof fetch = async (input, init) => {
      if (failNetwork) {
        throw new TypeError('simulated offline network failure');
      }
      return realFetch(input, init);
    };

    const syncKey = generateSyncKey();
    const store = new TestStore();
    const storage = new MemoryStorageBackend();
    const hlc = new HLCGenerator(randomDeviceId());
    const t0 = Date.parse('2026-12-21T13:30:00Z');

    // 6 ops x ~60 KB each (~360 KB total) -> must split into >= 2 batches <= 256 KB
    const largeOps: Op[] = [];
    for (let i = 0; i < 6; i++) {
      largeOps.push(
        store.addLocalOp(makeTaskOp(hlc, t0 + i, `Note ${i}: ${'x'.repeat(60_000)}`)),
      );
    }

    const client = new SyncClient({
      store,
      storage,
      config: { relayUrl: RELAY_URL, syncToken: SYNC_TOKEN, syncKey },
      fetchFn: flakyFetch,
    });
    await client.notifyLocalOps(largeOps);

    // First sync fails on network -> pending ops preserved, status is error/network
    await client.syncNow();
    expect(client.getStatus().state).toBe('error');
    expect(client.getStatus().issue).toBe('network');
    expect(client.getStatus().pendingCount).toBe(6);
    expect(db.rows).toHaveLength(0);

    // Network recovers -> chunks flush cleanly in >= 2 batches
    failNetwork = false;
    await client.syncNow();
    expect(client.getStatus().state).toBe('idle');
    expect(client.getStatus().pendingCount).toBe(0);
    expect(db.rows.length).toBeGreaterThanOrEqual(2);

    // Second device pulls all 6 large ops intact
    const peerStore = new TestStore();
    const peerSync = new SyncClient({
      store: peerStore,
      storage: new MemoryStorageBackend(),
      config: { relayUrl: RELAY_URL, syncToken: SYNC_TOKEN, syncKey },
      fetchFn: realFetch,
    });
    await peerSync.syncNow();
    expect(peerStore.allOps()).toEqual(store.allOps());

    client.stop();
    peerSync.stop();
  });

  it('never leaks private task text, tags, steps, or values into D1 rows or diagnostic logs', async () => {
    const CANARIES = [
      'mzqleaktext',
      'mzqleaktag',
      'mzqleakstep',
      'mzqleakvalue',
    ] as const;

    const db = new MockD1Database();
    const env: Env = { DB: db, SYNC_TOKEN };
    const fetchFn = createWorkerFetch(env);
    const syncKey = generateSyncKey();
    const dev = randomDeviceId();
    const hlc = new HLCGenerator(dev);
    const t0 = Date.parse('2026-12-21T14:00:00Z');
    const taskId = uuidV4();
    const stepId = uuidV4();

    const sensitiveOps: Op[] = [
      {
        hlc: hlc.next(t0),
        grp: uuidV4(),
        entity_type: 'task',
        entity_id: taskId,
        op_kind: 'edit',
        field: 'text',
        payload: canonicalJSON({ text: 'Private note mzqleaktext for doctor' }),
        prev_payload: null,
        source: 'user:mac',
        undoes_grp: null,
        device_id: dev,
      },
      {
        hlc: hlc.next(t0 + 1),
        grp: uuidV4(),
        entity_type: 'tag',
        entity_id: taskId,
        op_kind: 'tag.add',
        field: 'mzqleaktag',
        payload: canonicalJSON({ present: true }),
        prev_payload: null,
        source: 'user:mac',
        undoes_grp: null,
        device_id: dev,
      },
      {
        hlc: hlc.next(t0 + 2),
        grp: uuidV4(),
        entity_type: 'step',
        entity_id: taskId,
        op_kind: 'step.add',
        field: stepId,
        payload: canonicalJSON({
          text: 'Check mzqleakstep privately',
          done: false,
          position: 'a0',
        }),
        prev_payload: null,
        source: 'user:mac',
        undoes_grp: null,
        device_id: dev,
      },
      {
        hlc: hlc.next(t0 + 3),
        grp: uuidV4(),
        entity_type: 'setting',
        entity_id: 'set.note',
        op_kind: 'setting.set',
        field: '',
        payload: canonicalJSON({ value: 'mzqleakvalue' }),
        prev_payload: null,
        source: 'user:mac',
        undoes_grp: null,
        device_id: dev,
      },
    ];

    const store = new TestStore();
    const storage = new MemoryStorageBackend();
    for (const op of sensitiveOps) {
      store.addLocalOp(op);
    }

    const client = new SyncClient({
      store,
      storage,
      config: { relayUrl: RELAY_URL, syncToken: SYNC_TOKEN, syncKey },
      fetchFn,
    });
    await client.notifyLocalOps(sensitiveOps);
    await client.syncNow();

    expect(db.rows.length).toBeGreaterThan(0);

    // Inspect EVERY column of EVERY D1 row
    for (const row of db.rows) {
      const columns = [
        String(row.seq),
        row.batch_id,
        String(row.v),
        String(row.kv),
        row.blob,
        row.created_at,
        JSON.stringify(row),
      ];
      for (const col of columns) {
        const lowered = col.toLowerCase();
        for (const marker of CANARIES) {
          expect(lowered).not.toContain(marker);
        }
      }
    }

    // Trigger deferred-batch error path on a wrong-key client and verify zero canary leaks in error_log or status
    const wrongStorage = new MemoryStorageBackend();
    const wrongClient = new SyncClient({
      store: new TestStore(),
      storage: wrongStorage,
      config: { relayUrl: RELAY_URL, syncToken: SYNC_TOKEN, syncKey: generateSyncKey() },
      fetchFn,
    });
    await wrongClient.syncNow();

    const diagnosticDump = JSON.stringify({
      status: wrongClient.getStatus(),
      errors: await wrongStorage.getRecentErrors(),
    }).toLowerCase();

    for (const marker of CANARIES) {
      expect(diagnosticDump).not.toContain(marker);
    }

    client.stop();
    wrongClient.stop();
  });
});
