import {
  type EncryptedBatchEnvelope,
  SYNC_FORMAT_VERSION,
  SYNC_KEY_BYTES,
  decryptOpBatch,
  encryptOpBatch,
} from '../core/crypto.js';
import { compareHLC, uuidV4 } from '../core/hlc.js';
import { type Op, canonicalJSON } from '../core/op.js';
import { isSafeError } from '../core/safe.js';
import type { DeferredBatchRecord, StorageBackend } from './idb.js';

export type SyncIssue = 'missing_key' | 'auth_failed' | 'newer_format' | 'network';

export interface SyncStatus {
  state: 'disabled' | 'idle' | 'syncing' | 'offline' | 'error';
  lastSyncAt: string | null;
  pendingCount: number;
  deferredCount: number;
  issue?: SyncIssue;
}

export interface SyncConfig {
  relayUrl: string;
  syncToken: string;
  syncKey: Uint8Array;
}

/**
 * Minimal decoupled interface accepted by `SyncClient` (satisfied directly by `MonoStore`).
 */
export interface SyncableStore {
  allOps(): readonly Op[];
  applyRemoteOps(ops: Op[]): { addedCount: number };
}

export interface SyncClientOptions {
  store: SyncableStore;
  storage: StorageBackend;
  config?: SyncConfig | null;
  fetchFn?: typeof fetch;
  debounceMs?: number;
  pollIntervalMs?: number;
  pullLimit?: number;
  onRemoteOps?: () => void;
  onStatusChange?: (status: SyncStatus) => void;
}

export const MAX_OPS_PER_BATCH = 200;
export const MAX_BATCH_PLAINTEXT_BYTES = 256 * 1024;
export const DEFAULT_DEBOUNCE_MS = 2_000;
export const DEFAULT_POLL_INTERVAL_MS = 20_000;
export const DEFAULT_PULL_LIMIT = 100;

const META_LAST_SEQ = 'sync.last_seq';
const META_LAST_SYNC_AT = 'sync.last_sync_at';

const utf8Encoder = new TextEncoder();

interface RemoteBatchItem {
  seq: number;
  batch_id: string;
  v: number;
  kv: number;
  blob: string;
  created_at: string;
}

interface PullResponseBody {
  batches: RemoteBatchItem[];
  last_seq: number;
  has_more: boolean;
}

function cloneConfig(config: SyncConfig): SyncConfig {
  const keyCopy = new Uint8Array(config.syncKey.byteLength);
  keyCopy.set(config.syncKey);
  return {
    relayUrl: config.relayUrl.trim(),
    syncToken: config.syncToken.trim(),
    syncKey: keyCopy,
  };
}

function hasValidSyncKey(key: Uint8Array): boolean {
  return key.byteLength === SYNC_KEY_BYTES;
}

function normalizeBaseUrl(relayUrl: string): string {
  return relayUrl.replace(/\/+$/, '');
}

function buildSyncUrl(relayUrl: string, path: string): string {
  const base = normalizeBaseUrl(relayUrl);
  return base.length === 0 ? path : `${base}${path}`;
}

function parseNonNegativeInt(raw: string | null): number {
  if (!raw || !/^\d+$/.test(raw)) return 0;
  const parsed = Number(raw);
  return Number.isSafeInteger(parsed) && parsed >= 0 ? parsed : 0;
}

function isBrowserOffline(): boolean {
  return (
    typeof globalThis.navigator !== 'undefined' &&
    globalThis.navigator.onLine === false
  );
}

function isDocumentHidden(): boolean {
  return (
    typeof globalThis.document !== 'undefined' &&
    globalThis.document.visibilityState === 'hidden'
  );
}

function chunkOpsForBatching(ops: readonly Op[]): Op[][] {
  if (ops.length === 0) return [];
  const chunks: Op[][] = [];
  let current: Op[] = [];
  let currentBytes = 2; // "[]"

  for (const op of ops) {
    const opBytes = utf8Encoder.encode(canonicalJSON(op)).byteLength;
    const separatorBytes = current.length === 0 ? 0 : 1;
    const wouldExceedCount = current.length >= MAX_OPS_PER_BATCH;
    const wouldExceedBytes =
      current.length > 0 &&
      currentBytes + separatorBytes + opBytes > MAX_BATCH_PLAINTEXT_BYTES;

    if (wouldExceedCount || wouldExceedBytes) {
      chunks.push(current);
      current = [op];
      currentBytes = 2 + opBytes;
    } else {
      current.push(op);
      currentBytes += separatorBytes + opBytes;
    }
  }

  if (current.length > 0) {
    chunks.push(current);
  }
  return chunks;
}

function isValidRemoteBatchItem(value: unknown): value is RemoteBatchItem {
  if (!value || typeof value !== 'object') return false;
  const rec = value as Record<string, unknown>;
  return (
    typeof rec.seq === 'number' &&
    Number.isInteger(rec.seq) &&
    rec.seq >= 0 &&
    typeof rec.batch_id === 'string' &&
    rec.batch_id.length > 0 &&
    typeof rec.v === 'number' &&
    Number.isInteger(rec.v) &&
    rec.v > 0 &&
    typeof rec.kv === 'number' &&
    Number.isInteger(rec.kv) &&
    rec.kv > 0 &&
    typeof rec.blob === 'string' &&
    rec.blob.length > 0 &&
    typeof rec.created_at === 'string'
  );
}

function isValidPullResponse(value: unknown): value is PullResponseBody {
  if (!value || typeof value !== 'object') return false;
  const rec = value as Record<string, unknown>;
  return (
    Array.isArray(rec.batches) &&
    rec.batches.every(isValidRemoteBatchItem) &&
    typeof rec.last_seq === 'number' &&
    Number.isInteger(rec.last_seq) &&
    rec.last_seq >= 0 &&
    typeof rec.has_more === 'boolean'
  );
}

export class SyncClient {
  private readonly store: SyncableStore;
  private readonly storage: StorageBackend;
  private readonly fetchFn: typeof fetch;
  private readonly debounceMs: number;
  private readonly pollIntervalMs: number;
  private readonly pullLimit: number;
  private readonly onRemoteOps?: () => void;
  private readonly onStatusChange?: (status: SyncStatus) => void;

  private config: SyncConfig | null;
  private status: SyncStatus;
  private started = false;

  private debounceTimer: ReturnType<typeof setTimeout> | null = null;
  private pollTimer: ReturnType<typeof setInterval> | null = null;
  private inFlight: Promise<void> | null = null;
  private queuedSync: Promise<void> | null = null;

  private readonly handleOnline = (): void => {
    if (!this.config) return;
    void this.syncNow();
  };

  private readonly handleOffline = (): void => {
    if (!this.config) return;
    this.updateStatus({
      ...this.status,
      state: 'offline',
      issue: 'network',
    });
  };

  private readonly handleVisibilityChange = (): void => {
    if (!this.config) return;
    if (!isDocumentHidden()) {
      void this.syncNow();
    }
  };

  constructor(opts: SyncClientOptions) {
    this.store = opts.store;
    this.storage = opts.storage;
    this.config = opts.config ? cloneConfig(opts.config) : null;
    this.fetchFn = opts.fetchFn ?? ((input, init) => globalThis.fetch(input, init));
    this.debounceMs = opts.debounceMs ?? DEFAULT_DEBOUNCE_MS;
    this.pollIntervalMs = opts.pollIntervalMs ?? DEFAULT_POLL_INTERVAL_MS;
    this.pullLimit = Math.min(
      Math.max(Math.trunc(opts.pullLimit ?? DEFAULT_PULL_LIMIT), 1),
      200,
    );
    this.onRemoteOps = opts.onRemoteOps;
    this.onStatusChange = opts.onStatusChange;

    this.status = {
      state: this.config ? (isBrowserOffline() ? 'offline' : 'idle') : 'disabled',
      lastSyncAt: null,
      pendingCount: 0,
      deferredCount: 0,
    };
  }

  getStatus(): SyncStatus {
    return { ...this.status };
  }

  async setConfig(config: SyncConfig | null): Promise<void> {
    this.clearDebounceTimer();
    this.config = config ? cloneConfig(config) : null;

    if (this.inFlight) {
      await this.inFlight.catch(() => undefined);
    }

    const activeConfig = this.config ? cloneConfig(this.config) : null;

    const [pendingHlcs, deferred, lastSyncAt] = await Promise.all([
      this.storage.getPendingOpHlcs(),
      this.storage.listDeferredBatches(),
      this.storage.getMeta(META_LAST_SYNC_AT),
    ]);

    if (!activeConfig) {
      this.updateStatus({
        state: 'disabled',
        lastSyncAt,
        pendingCount: pendingHlcs.length,
        deferredCount: deferred.length,
      });
      return;
    }

    // Automatically replay any deferred batches once a key is configured.
    let deferredIssue: SyncIssue | undefined;
    if (deferred.length > 0) {
      const replay = await this.retryDeferredBatches(activeConfig);
      deferredIssue = replay.issue;
      if (replay.addedCount > 0) {
        this.onRemoteOps?.();
      }
    } else if (!hasValidSyncKey(activeConfig.syncKey)) {
      deferredIssue = 'missing_key';
    }

    const [updatedPending, updatedDeferred] = await Promise.all([
      this.storage.getPendingOpHlcs(),
      this.storage.listDeferredBatches(),
    ]);

    if (deferredIssue) {
      this.updateStatus({
        state: 'error',
        lastSyncAt,
        pendingCount: updatedPending.length,
        deferredCount: updatedDeferred.length,
        issue: deferredIssue,
      });
    } else {
      this.updateStatus({
        state: isBrowserOffline() ? 'offline' : 'idle',
        lastSyncAt,
        pendingCount: updatedPending.length,
        deferredCount: updatedDeferred.length,
      });
    }
  }

  start(): void {
    if (this.started) return;
    this.started = true;

    if (typeof globalThis.window !== 'undefined') {
      globalThis.window.addEventListener('online', this.handleOnline);
      globalThis.window.addEventListener('offline', this.handleOffline);
    }
    if (typeof globalThis.document !== 'undefined') {
      globalThis.document.addEventListener(
        'visibilitychange',
        this.handleVisibilityChange,
      );
    }
    if (this.pollIntervalMs > 0) {
      this.pollTimer = setInterval(() => {
        if (!this.config || isDocumentHidden()) return;
        void this.syncNow();
      }, this.pollIntervalMs);
    }
  }

  stop(): void {
    if (!this.started) {
      this.clearDebounceTimer();
      return;
    }
    this.started = false;
    this.clearDebounceTimer();

    if (this.pollTimer !== null) {
      clearInterval(this.pollTimer);
      this.pollTimer = null;
    }
    if (typeof globalThis.window !== 'undefined') {
      globalThis.window.removeEventListener('online', this.handleOnline);
      globalThis.window.removeEventListener('offline', this.handleOffline);
    }
    if (typeof globalThis.document !== 'undefined') {
      globalThis.document.removeEventListener(
        'visibilitychange',
        this.handleVisibilityChange,
      );
    }
  }

  async notifyLocalOps(ops: Op[]): Promise<void> {
    await this.storage.appendOps(ops, true);
    const pendingHlcs = await this.storage.getPendingOpHlcs();
    this.updateStatus({
      ...this.status,
      pendingCount: pendingHlcs.length,
    });
    if (this.config && pendingHlcs.length > 0) {
      this.schedulePush();
    }
  }

  async syncNow(): Promise<void> {
    this.clearDebounceTimer();

    if (this.inFlight) {
      if (!this.queuedSync) {
        this.queuedSync = this.inFlight
          .catch(() => undefined)
          .then(() => {
            this.queuedSync = null;
            return this.syncNow();
          });
      }
      return this.queuedSync;
    }

    const run = this.runSyncOnce().finally(() => {
      if (this.inFlight === run) {
        this.inFlight = null;
      }
    });
    this.inFlight = run;
    return run;
  }

  async resetCursorAndResync(): Promise<void> {
    if (this.inFlight) {
      await this.inFlight.catch(() => undefined);
    }
    await this.storage.setMeta(META_LAST_SEQ, '0');
    await this.storage.clearSeenBatches();
    await this.syncNow();
  }

  // MARK: - Internal Sync Execution

  private schedulePush(): void {
    this.clearDebounceTimer();
    this.debounceTimer = setTimeout(() => {
      this.debounceTimer = null;
      if (this.config) {
        void this.syncNow();
      }
    }, this.debounceMs);
  }

  private clearDebounceTimer(): void {
    if (this.debounceTimer !== null) {
      clearTimeout(this.debounceTimer);
      this.debounceTimer = null;
    }
  }

  private updateStatus(next: SyncStatus): void {
    const prev = this.status;
    const changed =
      prev.state !== next.state ||
      prev.lastSyncAt !== next.lastSyncAt ||
      prev.pendingCount !== next.pendingCount ||
      prev.deferredCount !== next.deferredCount ||
      prev.issue !== next.issue;
    this.status = next;
    if (changed) {
      this.onStatusChange?.({ ...next });
    }
  }

  private async logSafeError(
    kind: string,
    summary: string,
    where: string,
  ): Promise<void> {
    try {
      await this.storage.appendErrorLog({
        at: new Date().toISOString(),
        kind,
        summary,
        where,
      });
    } catch {
      // Never throw from secondary diagnostic logging.
    }
  }

  private async runSyncOnce(): Promise<void> {
    const config = this.config ? cloneConfig(this.config) : null;
    const [initialPending, initialDeferred, savedLastSyncAt] = await Promise.all([
      this.storage.getPendingOpHlcs(),
      this.storage.listDeferredBatches(),
      this.storage.getMeta(META_LAST_SYNC_AT),
    ]);

    if (!config) {
      this.updateStatus({
        state: 'disabled',
        lastSyncAt: savedLastSyncAt,
        pendingCount: initialPending.length,
        deferredCount: initialDeferred.length,
      });
      return;
    }

    if (isBrowserOffline()) {
      this.updateStatus({
        state: 'offline',
        lastSyncAt: savedLastSyncAt,
        pendingCount: initialPending.length,
        deferredCount: initialDeferred.length,
        issue: 'network',
      });
      return;
    }

    this.updateStatus({
      state: 'syncing',
      lastSyncAt: savedLastSyncAt,
      pendingCount: initialPending.length,
      deferredCount: initialDeferred.length,
    });

    let totalRemoteAdded = 0;
    let nonFatalIssue: SyncIssue | undefined;

    // 1. Retry any previously deferred batches first.
    const deferredReplay = await this.retryDeferredBatches(config);
    totalRemoteAdded += deferredReplay.addedCount;
    if (deferredReplay.issue) {
      nonFatalIssue = deferredReplay.issue;
    }

    // 2. Push pending local ops in <= 200 ops / <= 256 KB AES-256-GCM batches.
    const pushResult = await this.pushPendingOps(config);
    if (pushResult.fatalIssue) {
      if (totalRemoteAdded > 0) {
        this.onRemoteOps?.();
      }
      await this.finishWithIssue(pushResult.fatalIssue, savedLastSyncAt);
      return;
    }
    if (pushResult.nonFatalIssue && !nonFatalIssue) {
      nonFatalIssue = pushResult.nonFatalIssue;
    }

    // 3. Pull unseen remote batches until !has_more.
    const pullResult = await this.pullRemoteBatches(config);
    totalRemoteAdded += pullResult.addedCount;
    if (totalRemoteAdded > 0) {
      this.onRemoteOps?.();
    }
    if (pullResult.fatalIssue) {
      await this.finishWithIssue(pullResult.fatalIssue, savedLastSyncAt);
      return;
    }
    if (pullResult.nonFatalIssue) {
      nonFatalIssue = pullResult.nonFatalIssue;
    }

    const nowIso = new Date().toISOString();
    await this.storage.setMeta(META_LAST_SYNC_AT, nowIso);

    const [finalPending, finalDeferred] = await Promise.all([
      this.storage.getPendingOpHlcs(),
      this.storage.listDeferredBatches(),
    ]);

    if (nonFatalIssue) {
      this.updateStatus({
        state: 'error',
        lastSyncAt: nowIso,
        pendingCount: finalPending.length,
        deferredCount: finalDeferred.length,
        issue: nonFatalIssue,
      });
    } else {
      this.updateStatus({
        state: 'idle',
        lastSyncAt: nowIso,
        pendingCount: finalPending.length,
        deferredCount: finalDeferred.length,
      });
    }
  }

  private async finishWithIssue(
    issue: SyncIssue,
    lastSyncAt: string | null,
  ): Promise<void> {
    const [pending, deferred] = await Promise.all([
      this.storage.getPendingOpHlcs(),
      this.storage.listDeferredBatches(),
    ]);
    const state =
      issue === 'network' && isBrowserOffline() ? 'offline' : 'error';
    this.updateStatus({
      state,
      lastSyncAt,
      pendingCount: pending.length,
      deferredCount: deferred.length,
      issue,
    });
  }

  private async retryDeferredBatches(
    config: SyncConfig,
  ): Promise<{ addedCount: number; issue?: SyncIssue }> {
    const deferred = await this.storage.listDeferredBatches();
    if (deferred.length === 0) {
      return { addedCount: 0 };
    }

    let addedCount = 0;
    let remainingIssue: SyncIssue | undefined;

    for (const batch of deferred) {
      if (batch.v > SYNC_FORMAT_VERSION) {
        remainingIssue = remainingIssue ?? 'newer_format';
        continue;
      }
      if (!hasValidSyncKey(config.syncKey)) {
        remainingIssue = 'missing_key';
        continue;
      }
      try {
        const ops = await decryptOpBatch(
          {
            v: batch.v,
            kv: batch.kv,
            batch_id: batch.batch_id,
            blob: batch.blob,
          },
          config.syncKey,
        );
        await this.storage.appendOps(ops, false);
        const applied = this.store.applyRemoteOps(ops);
        addedCount += applied.addedCount;
        await this.storage.markBatchSeen(batch.batch_id);
        await this.storage.removeDeferredBatch(batch.batch_id);
      } catch (err) {
        if (isSafeError(err) && err.kind === 'security') {
          remainingIssue = 'missing_key';
        } else {
          remainingIssue = remainingIssue ?? 'newer_format';
        }
      }
    }

    return { addedCount, issue: remainingIssue };
  }

  private async pushPendingOps(
    config: SyncConfig,
  ): Promise<{ fatalIssue?: SyncIssue; nonFatalIssue?: SyncIssue }> {
    const pendingHlcs = await this.storage.getPendingOpHlcs();
    if (pendingHlcs.length === 0) {
      return {};
    }

    if (!hasValidSyncKey(config.syncKey)) {
      await this.logSafeError(
        'security',
        'cannot push ops without a valid sync key',
        'sync.push',
      );
      return { nonFatalIssue: 'missing_key' };
    }

    const opMap = new Map<string, Op>();
    for (const op of this.store.allOps()) {
      opMap.set(op.hlc, op);
    }
    for (const op of await this.storage.loadAllOps()) {
      opMap.set(op.hlc, op);
    }

    const pendingOps: Op[] = [];
    const missingHlcs: string[] = [];
    for (const hlc of pendingHlcs) {
      const op = opMap.get(hlc);
      if (op) {
        pendingOps.push(op);
      } else {
        missingHlcs.push(hlc);
      }
    }

    if (missingHlcs.length > 0) {
      await this.storage.markOpsSynced(missingHlcs);
    }

    if (pendingOps.length === 0) {
      return {};
    }

    pendingOps.sort((a, b) => compareHLC(a.hlc, b.hlc));
    const chunks = chunkOpsForBatching(pendingOps);
    const url = buildSyncUrl(config.relayUrl, '/api/sync/batches');

    for (const chunk of chunks) {
      const batchId = uuidV4();
      let envelope: EncryptedBatchEnvelope;
      try {
        envelope = await encryptOpBatch(chunk, batchId, config.syncKey);
      } catch {
        await this.logSafeError(
          'security',
          'failed to encrypt sync batch',
          'sync.push',
        );
        return { fatalIssue: 'missing_key' };
      }

      let response: Response;
      try {
        response = await this.fetchFn(url, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            Authorization: `Bearer ${config.syncToken}`,
          },
          body: JSON.stringify(envelope),
        });
      } catch {
        await this.logSafeError(
          'sync',
          'sync push network request failed',
          'sync.push',
        );
        return { fatalIssue: 'network' };
      }

      if (response.status === 401 || response.status === 403) {
        await this.logSafeError(
          'security',
          `sync relay rejected credentials (status ${response.status})`,
          'sync.push',
        );
        return { fatalIssue: 'auth_failed' };
      }

      if (!response.ok) {
        await this.logSafeError(
          'sync',
          `sync push rejected by relay (status ${response.status})`,
          'sync.push',
        );
        return { fatalIssue: 'network' };
      }

      await this.storage.markBatchSeen(batchId);
      await this.storage.markOpsSynced(chunk.map((op) => op.hlc));
    }

    return {};
  }

  private async pullRemoteBatches(
    config: SyncConfig,
  ): Promise<{
    addedCount: number;
    fatalIssue?: SyncIssue;
    nonFatalIssue?: SyncIssue;
  }> {
    let lastSeq = parseNonNegativeInt(await this.storage.getMeta(META_LAST_SEQ));
    let addedCount = 0;
    let nonFatalIssue: SyncIssue | undefined;

    while (true) {
      const url = buildSyncUrl(
        config.relayUrl,
        `/api/sync/batches?after=${lastSeq}&limit=${this.pullLimit}`,
      );

      let response: Response;
      try {
        response = await this.fetchFn(url, {
          method: 'GET',
          headers: {
            Authorization: `Bearer ${config.syncToken}`,
          },
        });
      } catch {
        await this.logSafeError(
          'sync',
          'sync pull network request failed',
          'sync.pull',
        );
        return { addedCount, fatalIssue: 'network' };
      }

      if (response.status === 401 || response.status === 403) {
        await this.logSafeError(
          'security',
          `sync relay rejected credentials (status ${response.status})`,
          'sync.pull',
        );
        return { addedCount, fatalIssue: 'auth_failed' };
      }

      if (!response.ok) {
        await this.logSafeError(
          'sync',
          `sync pull rejected by relay (status ${response.status})`,
          'sync.pull',
        );
        return { addedCount, fatalIssue: 'network' };
      }

      let rawBody: unknown;
      try {
        rawBody = await response.json();
      } catch {
        await this.logSafeError(
          'sync',
          'sync pull returned unreadable response',
          'sync.pull',
        );
        return { addedCount, fatalIssue: 'network' };
      }

      if (!isValidPullResponse(rawBody)) {
        await this.logSafeError(
          'sync',
          'sync pull returned unexpected payload shape',
          'sync.pull',
        );
        return { addedCount, fatalIssue: 'network' };
      }

      const prevSeq = lastSeq;

      for (const batch of rawBody.batches) {
        const batchId = batch.batch_id.toLowerCase();
        if (await this.storage.hasSeenBatch(batchId)) {
          continue;
        }

        if (batch.v > SYNC_FORMAT_VERSION) {
          await this.saveDeferred(batch);
          nonFatalIssue = nonFatalIssue ?? 'newer_format';
          await this.logSafeError(
            'sync',
            `deferred sync batch with unsupported format version ${batch.v}`,
            'sync.pull',
          );
          continue;
        }

        if (!hasValidSyncKey(config.syncKey)) {
          await this.saveDeferred(batch);
          nonFatalIssue = 'missing_key';
          await this.logSafeError(
            'security',
            'deferred sync batch awaiting recovery key',
            'sync.pull',
          );
          continue;
        }

        try {
          const ops = await decryptOpBatch(
            {
              v: batch.v,
              kv: batch.kv,
              batch_id: batchId,
              blob: batch.blob,
            },
            config.syncKey,
          );
          await this.storage.appendOps(ops, false);
          const applied = this.store.applyRemoteOps(ops);
          addedCount += applied.addedCount;
          await this.storage.markBatchSeen(batchId);
        } catch (err) {
          await this.saveDeferred(batch);
          if (isSafeError(err) && err.kind === 'security') {
            nonFatalIssue = 'missing_key';
            await this.logSafeError(
              'security',
              'deferred sync batch that failed authentication',
              'sync.pull',
            );
          } else {
            nonFatalIssue = nonFatalIssue ?? 'newer_format';
            await this.logSafeError(
              'sync',
              'deferred incompatible sync batch',
              'sync.pull',
            );
          }
        }
      }

      const maxBatchSeq = rawBody.batches.reduce(
        (acc, b) => (b.seq > acc ? b.seq : acc),
        prevSeq,
      );
      const nextSeq = Math.max(prevSeq, rawBody.last_seq, maxBatchSeq);
      if (nextSeq > lastSeq) {
        lastSeq = nextSeq;
        await this.storage.setMeta(META_LAST_SEQ, String(lastSeq));
      }

      if (!rawBody.has_more || rawBody.batches.length === 0 || nextSeq === prevSeq) {
        break;
      }
    }

    return { addedCount, nonFatalIssue };
  }

  private async saveDeferred(batch: RemoteBatchItem): Promise<void> {
    const record: DeferredBatchRecord = {
      batch_id: batch.batch_id.toLowerCase(),
      v: batch.v,
      kv: batch.kv,
      blob: batch.blob,
      received_at: new Date().toISOString(),
    };
    await this.storage.saveDeferredBatch(record);
  }
}
