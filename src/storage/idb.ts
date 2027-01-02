import { compareHLC } from '../core/hlc.js';
import type { Op } from '../core/op.js';
import { SafeError } from '../core/safe.js';

export const DEFAULT_DB_NAME = 'mono';
export const DB_SCHEMA_VERSION = 1;
export const MAX_ERROR_LOG_ENTRIES = 200;

export const STORE_NAMES = {
  ops: 'ops',
  pendingOps: 'pending_ops',
  seenBatches: 'seen_batches',
  deferredBatches: 'deferred_batches',
  meta: 'meta',
  errorLog: 'error_log',
} as const;

export interface DeferredBatchRecord {
  batch_id: string;
  v: number;
  kv: number;
  blob: string;
  received_at: string;
}

export interface ErrorLogEntry {
  at: string;
  kind: string;
  summary: string;
  where?: string;
}

export interface StorageBackend {
  loadAllOps(): Promise<Op[]>;
  appendOps(ops: Op[], queueForSync: boolean): Promise<void>;
  getPendingOpHlcs(): Promise<string[]>;
  markOpsSynced(hlcs: string[]): Promise<void>;
  requeueAllOps(): Promise<void>;
  getMeta(key: string): Promise<string | null>;
  setMeta(key: string, value: string | null): Promise<void>;
  hasSeenBatch(batchId: string): Promise<boolean>;
  markBatchSeen(batchId: string): Promise<void>;
  clearSeenBatches(): Promise<void>;
  saveDeferredBatch(batch: DeferredBatchRecord): Promise<void>;
  listDeferredBatches(): Promise<DeferredBatchRecord[]>;
  removeDeferredBatch(batchId: string): Promise<void>;
  appendErrorLog(entry: ErrorLogEntry): Promise<void>;
  getRecentErrors(limit?: number): Promise<ErrorLogEntry[]>;
  clearAll(): Promise<void>;
}

interface PendingOpRow {
  hlc: string;
}

interface SeenBatchRow {
  batch_id: string;
  seen_at: string;
}

interface MetaRow {
  key: string;
  value: string;
}

interface StoredErrorLogRow extends ErrorLogEntry {
  id?: number;
}

function cloneOp(op: Op): Op {
  return {
    hlc: op.hlc,
    grp: op.grp,
    entity_type: op.entity_type,
    entity_id: op.entity_id,
    op_kind: op.op_kind,
    field: op.field,
    payload: op.payload,
    prev_payload: op.prev_payload,
    source: op.source,
    undoes_grp: op.undoes_grp,
    device_id: op.device_id,
  };
}

function cloneDeferredBatch(batch: DeferredBatchRecord): DeferredBatchRecord {
  return {
    batch_id: batch.batch_id.toLowerCase(),
    v: batch.v,
    kv: batch.kv,
    blob: batch.blob,
    received_at: batch.received_at,
  };
}

function cloneErrorEntry(entry: ErrorLogEntry): ErrorLogEntry {
  const out: ErrorLogEntry = {
    at: entry.at,
    kind: entry.kind,
    summary: entry.summary,
  };
  if (entry.where !== undefined) {
    out.where = entry.where;
  }
  return out;
}

function compareDeferredBatches(a: DeferredBatchRecord, b: DeferredBatchRecord): number {
  if (a.received_at < b.received_at) return -1;
  if (a.received_at > b.received_at) return 1;
  if (a.batch_id < b.batch_id) return -1;
  if (a.batch_id > b.batch_id) return 1;
  return 0;
}

function clampErrorLimit(limit?: number): number {
  if (limit === undefined) return MAX_ERROR_LOG_ENTRIES;
  const n = Math.trunc(limit);
  if (!Number.isFinite(n) || n <= 0) return 0;
  return Math.min(n, MAX_ERROR_LOG_ENTRIES);
}

// MARK: - In-Memory Storage Backend (Demo Mode & Node/Vitest)

export class MemoryStorageBackend implements StorageBackend {
  private readonly ops = new Map<string, Op>();
  private readonly pendingOps = new Set<string>();
  private readonly seenBatches = new Set<string>();
  private readonly deferredBatches = new Map<string, DeferredBatchRecord>();
  private readonly meta = new Map<string, string>();
  private readonly errorLog: ErrorLogEntry[] = [];

  async loadAllOps(): Promise<Op[]> {
    const list = Array.from(this.ops.values(), cloneOp);
    list.sort((a, b) => compareHLC(a.hlc, b.hlc));
    return list;
  }

  async appendOps(ops: Op[], queueForSync: boolean): Promise<void> {
    if (ops.length === 0) return;
    for (const op of ops) {
      if (this.ops.has(op.hlc)) {
        continue;
      }
      this.ops.set(op.hlc, cloneOp(op));
      if (queueForSync) {
        this.pendingOps.add(op.hlc);
      }
    }
  }

  async getPendingOpHlcs(): Promise<string[]> {
    return Array.from(this.pendingOps).sort(compareHLC);
  }

  async markOpsSynced(hlcs: string[]): Promise<void> {
    for (const hlc of hlcs) {
      this.pendingOps.delete(hlc);
    }
  }

  async requeueAllOps(): Promise<void> {
    for (const hlc of this.ops.keys()) {
      this.pendingOps.add(hlc);
    }
  }

  async getMeta(key: string): Promise<string | null> {
    return this.meta.get(key) ?? null;
  }

  async setMeta(key: string, value: string | null): Promise<void> {
    if (value === null) {
      this.meta.delete(key);
    } else {
      this.meta.set(key, value);
    }
  }

  async hasSeenBatch(batchId: string): Promise<boolean> {
    return this.seenBatches.has(batchId.toLowerCase());
  }

  async markBatchSeen(batchId: string): Promise<void> {
    this.seenBatches.add(batchId.toLowerCase());
  }

  async clearSeenBatches(): Promise<void> {
    this.seenBatches.clear();
  }

  async saveDeferredBatch(batch: DeferredBatchRecord): Promise<void> {
    const normalized = cloneDeferredBatch(batch);
    this.deferredBatches.set(normalized.batch_id, normalized);
  }

  async listDeferredBatches(): Promise<DeferredBatchRecord[]> {
    const list = Array.from(this.deferredBatches.values(), cloneDeferredBatch);
    list.sort(compareDeferredBatches);
    return list;
  }

  async removeDeferredBatch(batchId: string): Promise<void> {
    this.deferredBatches.delete(batchId.toLowerCase());
  }

  async appendErrorLog(entry: ErrorLogEntry): Promise<void> {
    this.errorLog.push(cloneErrorEntry(entry));
    if (this.errorLog.length > MAX_ERROR_LOG_ENTRIES) {
      this.errorLog.splice(0, this.errorLog.length - MAX_ERROR_LOG_ENTRIES);
    }
  }

  async getRecentErrors(limit?: number): Promise<ErrorLogEntry[]> {
    const max = clampErrorLimit(limit);
    if (max === 0) return [];
    const slice = this.errorLog.slice(-max);
    slice.reverse();
    return slice.map(cloneErrorEntry);
  }

  async clearAll(): Promise<void> {
    this.ops.clear();
    this.pendingOps.clear();
    this.seenBatches.clear();
    this.deferredBatches.clear();
    this.meta.clear();
    this.errorLog.length = 0;
  }
}

// MARK: - Native Browser IndexedDB Backend

function requestToPromise<T>(request: IDBRequest<T>, fallbackMessage: string): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(new SafeError(fallbackMessage, { kind: 'storage' }));
  });
}

function transactionDone(tx: IDBTransaction, fallbackMessage: string): Promise<void> {
  return new Promise<void>((resolve, reject) => {
    tx.oncomplete = () => resolve();
    tx.onabort = () => reject(new SafeError(fallbackMessage, { kind: 'storage' }));
    tx.onerror = () => reject(new SafeError(fallbackMessage, { kind: 'storage' }));
  });
}

function openDatabase(dbName: string): Promise<IDBDatabase> {
  return new Promise<IDBDatabase>((resolve, reject) => {
    if (typeof globalThis.indexedDB === 'undefined') {
      reject(new SafeError('IndexedDB is unavailable', { kind: 'storage' }));
      return;
    }

    let request: IDBOpenDBRequest;
    try {
      request = globalThis.indexedDB.open(dbName, DB_SCHEMA_VERSION);
    } catch {
      reject(new SafeError('could not open local storage', { kind: 'storage' }));
      return;
    }

    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(STORE_NAMES.ops)) {
        db.createObjectStore(STORE_NAMES.ops, { keyPath: 'hlc' });
      }
      if (!db.objectStoreNames.contains(STORE_NAMES.pendingOps)) {
        db.createObjectStore(STORE_NAMES.pendingOps, { keyPath: 'hlc' });
      }
      if (!db.objectStoreNames.contains(STORE_NAMES.seenBatches)) {
        db.createObjectStore(STORE_NAMES.seenBatches, { keyPath: 'batch_id' });
      }
      if (!db.objectStoreNames.contains(STORE_NAMES.deferredBatches)) {
        db.createObjectStore(STORE_NAMES.deferredBatches, { keyPath: 'batch_id' });
      }
      if (!db.objectStoreNames.contains(STORE_NAMES.meta)) {
        db.createObjectStore(STORE_NAMES.meta, { keyPath: 'key' });
      }
      if (!db.objectStoreNames.contains(STORE_NAMES.errorLog)) {
        db.createObjectStore(STORE_NAMES.errorLog, {
          keyPath: 'id',
          autoIncrement: true,
        });
      }
    };

    request.onsuccess = () => {
      const db = request.result;
      db.onversionchange = () => {
        db.close();
      };
      resolve(db);
    };

    request.onerror = () => {
      reject(new SafeError('could not open local storage', { kind: 'storage' }));
    };

    request.onblocked = () => {
      reject(new SafeError('local storage upgrade is blocked by another tab', { kind: 'storage' }));
    };
  });
}

export class IndexedDBBackend implements StorageBackend {
  private readonly db: IDBDatabase;

  constructor(db: IDBDatabase) {
    this.db = db;
  }

  static async open(dbName = DEFAULT_DB_NAME): Promise<IndexedDBBackend> {
    const db = await openDatabase(dbName);
    return new IndexedDBBackend(db);
  }

  close(): void {
    this.db.close();
  }

  async loadAllOps(): Promise<Op[]> {
    const tx = this.db.transaction([STORE_NAMES.ops], 'readonly');
    const store = tx.objectStore(STORE_NAMES.ops);
    const rows = await requestToPromise<Op[]>(
      store.getAll() as IDBRequest<Op[]>,
      'could not read local ops',
    );
    const list = rows.map(cloneOp);
    list.sort((a, b) => compareHLC(a.hlc, b.hlc));
    return list;
  }

  async appendOps(ops: Op[], queueForSync: boolean): Promise<void> {
    if (ops.length === 0) return;

    const tx = this.db.transaction(
      [STORE_NAMES.ops, STORE_NAMES.pendingOps],
      'readwrite',
    );
    const opsStore = tx.objectStore(STORE_NAMES.ops);
    const pendingStore = tx.objectStore(STORE_NAMES.pendingOps);
    const done = transactionDone(tx, 'could not save local ops');

    const seenInBatch = new Set<string>();
    for (const op of ops) {
      if (seenInBatch.has(op.hlc)) {
        continue;
      }
      seenInBatch.add(op.hlc);

      const copy = cloneOp(op);
      const existsReq = opsStore.getKey(copy.hlc);
      existsReq.onsuccess = () => {
        if (existsReq.result === undefined) {
          opsStore.put(copy);
          if (queueForSync) {
            const pendingRow: PendingOpRow = { hlc: copy.hlc };
            pendingStore.put(pendingRow);
          }
        }
      };
    }

    await done;
  }

  async getPendingOpHlcs(): Promise<string[]> {
    const tx = this.db.transaction([STORE_NAMES.pendingOps], 'readonly');
    const store = tx.objectStore(STORE_NAMES.pendingOps);
    const keys = await requestToPromise<IDBValidKey[]>(
      store.getAllKeys(),
      'could not read pending ops',
    );
    const hlcs = keys.map((k) => String(k));
    hlcs.sort(compareHLC);
    return hlcs;
  }

  async markOpsSynced(hlcs: string[]): Promise<void> {
    if (hlcs.length === 0) return;
    const tx = this.db.transaction([STORE_NAMES.pendingOps], 'readwrite');
    const store = tx.objectStore(STORE_NAMES.pendingOps);
    const done = transactionDone(tx, 'could not mark ops synced');
    for (const hlc of hlcs) {
      store.delete(hlc);
    }
    await done;
  }

  async requeueAllOps(): Promise<void> {
    const tx = this.db.transaction(
      [STORE_NAMES.ops, STORE_NAMES.pendingOps],
      'readwrite',
    );
    const opsStore = tx.objectStore(STORE_NAMES.ops);
    const pendingStore = tx.objectStore(STORE_NAMES.pendingOps);
    const done = transactionDone(tx, 'could not requeue local ops');

    const keysReq = opsStore.getAllKeys();
    keysReq.onsuccess = () => {
      for (const key of keysReq.result) {
        const pendingRow: PendingOpRow = { hlc: String(key) };
        pendingStore.put(pendingRow);
      }
    };

    await done;
  }

  async getMeta(key: string): Promise<string | null> {
    const tx = this.db.transaction([STORE_NAMES.meta], 'readonly');
    const store = tx.objectStore(STORE_NAMES.meta);
    const row = await requestToPromise<MetaRow | undefined>(
      store.get(key) as IDBRequest<MetaRow | undefined>,
      'could not read local metadata',
    );
    return row ? row.value : null;
  }

  async setMeta(key: string, value: string | null): Promise<void> {
    const tx = this.db.transaction([STORE_NAMES.meta], 'readwrite');
    const store = tx.objectStore(STORE_NAMES.meta);
    const done = transactionDone(tx, 'could not write local metadata');
    if (value === null) {
      store.delete(key);
    } else {
      const row: MetaRow = { key, value };
      store.put(row);
    }
    await done;
  }

  async hasSeenBatch(batchId: string): Promise<boolean> {
    const tx = this.db.transaction([STORE_NAMES.seenBatches], 'readonly');
    const store = tx.objectStore(STORE_NAMES.seenBatches);
    const key = await requestToPromise<IDBValidKey | undefined>(
      store.getKey(batchId.toLowerCase()),
      'could not check seen sync batches',
    );
    return key !== undefined;
  }

  async markBatchSeen(batchId: string): Promise<void> {
    const tx = this.db.transaction([STORE_NAMES.seenBatches], 'readwrite');
    const store = tx.objectStore(STORE_NAMES.seenBatches);
    const done = transactionDone(tx, 'could not mark sync batch seen');
    const row: SeenBatchRow = {
      batch_id: batchId.toLowerCase(),
      seen_at: new Date().toISOString(),
    };
    store.put(row);
    await done;
  }

  async clearSeenBatches(): Promise<void> {
    const tx = this.db.transaction([STORE_NAMES.seenBatches], 'readwrite');
    const store = tx.objectStore(STORE_NAMES.seenBatches);
    const done = transactionDone(tx, 'could not clear seen sync batches');
    store.clear();
    await done;
  }

  async saveDeferredBatch(batch: DeferredBatchRecord): Promise<void> {
    const tx = this.db.transaction([STORE_NAMES.deferredBatches], 'readwrite');
    const store = tx.objectStore(STORE_NAMES.deferredBatches);
    const done = transactionDone(tx, 'could not save deferred sync batch');
    store.put(cloneDeferredBatch(batch));
    await done;
  }

  async listDeferredBatches(): Promise<DeferredBatchRecord[]> {
    const tx = this.db.transaction([STORE_NAMES.deferredBatches], 'readonly');
    const store = tx.objectStore(STORE_NAMES.deferredBatches);
    const rows = await requestToPromise<DeferredBatchRecord[]>(
      store.getAll() as IDBRequest<DeferredBatchRecord[]>,
      'could not read deferred sync batches',
    );
    const list = rows.map(cloneDeferredBatch);
    list.sort(compareDeferredBatches);
    return list;
  }

  async removeDeferredBatch(batchId: string): Promise<void> {
    const tx = this.db.transaction([STORE_NAMES.deferredBatches], 'readwrite');
    const store = tx.objectStore(STORE_NAMES.deferredBatches);
    const done = transactionDone(tx, 'could not remove deferred sync batch');
    store.delete(batchId.toLowerCase());
    await done;
  }

  async appendErrorLog(entry: ErrorLogEntry): Promise<void> {
    const tx = this.db.transaction([STORE_NAMES.errorLog], 'readwrite');
    const store = tx.objectStore(STORE_NAMES.errorLog);
    const done = transactionDone(tx, 'could not write error log');

    const row: StoredErrorLogRow = cloneErrorEntry(entry);
    store.add(row);

    const keysReq = store.getAllKeys();
    keysReq.onsuccess = () => {
      const keys = keysReq.result;
      const excess = keys.length - MAX_ERROR_LOG_ENTRIES;
      if (excess > 0) {
        for (let i = 0; i < excess; i++) {
          store.delete(keys[i]!);
        }
      }
    };

    await done;
  }

  async getRecentErrors(limit?: number): Promise<ErrorLogEntry[]> {
    const max = clampErrorLimit(limit);
    if (max === 0) return [];

    const tx = this.db.transaction([STORE_NAMES.errorLog], 'readonly');
    const store = tx.objectStore(STORE_NAMES.errorLog);
    const rows = await requestToPromise<StoredErrorLogRow[]>(
      store.getAll() as IDBRequest<StoredErrorLogRow[]>,
      'could not read error log',
    );
    const slice = rows.slice(-max);
    slice.reverse();
    return slice.map(cloneErrorEntry);
  }

  async clearAll(): Promise<void> {
    const allStores = Object.values(STORE_NAMES);
    const tx = this.db.transaction(allStores, 'readwrite');
    const done = transactionDone(tx, 'could not clear local storage');
    for (const name of allStores) {
      tx.objectStore(name).clear();
    }
    await done;
  }
}

/**
 * Opens persistent browser IndexedDB storage when available, falling back to
 * `MemoryStorageBackend` in non-browser environments (Node/Vitest).
 */
export async function openMonoStorage(
  dbName = DEFAULT_DB_NAME,
): Promise<StorageBackend> {
  if (typeof globalThis.indexedDB === 'undefined') {
    return new MemoryStorageBackend();
  }
  return IndexedDBBackend.open(dbName);
}

/** Requests durable browser storage so Safari does not evict IndexedDB data. */
export async function requestPersistentStorage(): Promise<boolean> {
  try {
    const storageApi = globalThis.navigator?.storage;
    if (!storageApi || typeof storageApi.persist !== 'function') {
      return false;
    }
    return await storageApi.persist();
  } catch {
    return false;
  }
}
