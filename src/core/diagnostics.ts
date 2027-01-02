import { isSafeIdentifier } from './safe.js';
import type { MonoStore } from './tasks/store.js';
import { partitionTasks } from './tasks/views.js';

export type DoctorLevel = 'ok' | 'warn' | 'fail';

/** One safe diagnostic check result (contains static messages and counts only — zero private data). */
export interface DoctorCheck {
  level: DoctorLevel;
  message: string;
}

export interface SafeErrorLogEntry {
  at: string;
  kind: string;
  summary: string;
  where?: string;
}

/** Optional non-private runtime metadata surfaced in `MonoDoctor` and `MonoReport`. */
export interface DiagnosticsExtra {
  pendingOps?: number;
  deferredBatches?: number;
  syncState?: string;
  storageMode?: string;
  recentErrors?: readonly SafeErrorLogEntry[];
}

function padLevel(level: DoctorLevel): string {
  switch (level) {
    case 'ok':
      return 'ok  ';
    case 'warn':
      return 'warn';
    case 'fail':
      return 'FAIL';
  }
}

function formatCounts(counts: ReadonlyMap<string, number>): string {
  if (counts.size === 0) return 'none';
  return [...counts.keys()]
    .sort()
    .map((k) => `${k} ${counts.get(k)!}`)
    .join(', ');
}

function sanitizeSafeToken(value: string, fallback = 'unknown'): string {
  const trimmed = value.trim();
  if (/^[a-z0-9:._-]{1,40}$/i.test(trimmed)) {
    return trimmed;
  }
  return fallback;
}

/**
 * Non-private health diagnostics for a `MonoStore`.
 * Checks `replay == snapshot`, `one_open_task_per_series`, unique `tasks.num`,
 * remote clock-skew warnings, and optional sync queue counts.
 */
export const MonoDoctor = {
  check(store: MonoStore, extra?: DiagnosticsExtra): DoctorCheck[] {
    const checks: DoctorCheck[] = [];

    const allTasks = store.allTasks(true);

    // 1) Replay == snapshot soundness
    if (store.sound()) {
      checks.push({ level: 'ok', message: 'every task matches its op log' });
    } else {
      checks.push({
        level: 'fail',
        message: 'the task table and the op log disagree; restore a backup',
      });
    }

    // 2) `one_open_task_per_series`
    const openBySeries = new Map<string, number>();
    for (const task of allTasks) {
      if (task.status === 'open' && task.series !== null) {
        openBySeries.set(task.series, (openBySeries.get(task.series) ?? 0) + 1);
      }
    }
    let multiOpenSeries = 0;
    for (const count of openBySeries.values()) {
      if (count > 1) multiOpenSeries += 1;
    }
    if (multiOpenSeries > 0) {
      checks.push({
        level: 'fail',
        message: `${multiOpenSeries} repeating series have multiple open tasks`,
      });
    } else {
      checks.push({
        level: 'ok',
        message: 'every repeating series has at most one open task',
      });
    }

    // 3) Unique short numbers across all tasks (including void)
    const numCounts = new Map<number, number>();
    for (const task of allTasks) {
      numCounts.set(task.num, (numCounts.get(task.num) ?? 0) + 1);
    }
    let duplicateNums = 0;
    for (const count of numCounts.values()) {
      if (count > 1) duplicateNums += 1;
    }
    if (duplicateNums > 0) {
      checks.push({
        level: 'fail',
        message: `${duplicateNums} duplicate task short numbers found`,
      });
    } else {
      checks.push({
        level: 'ok',
        message: 'every task has a unique short number',
      });
    }

    // 4) Remote clock skew warnings
    const skewWarnings = store.clockSkewWarnings();
    if (skewWarnings.length === 0) {
      checks.push({ level: 'ok', message: 'no remote clock skew warnings' });
    } else {
      checks.push({
        level: 'warn',
        message: `${skewWarnings.length} remote clock skew warnings (>24h future HLC clamped)`,
      });
    }

    // 5) Optional sync queue / deferred batches
    if (
      extra &&
      (extra.pendingOps !== undefined ||
        extra.deferredBatches !== undefined ||
        extra.syncState !== undefined)
    ) {
      const pending = Math.max(0, Math.trunc(extra.pendingOps ?? 0));
      const deferred = Math.max(0, Math.trunc(extra.deferredBatches ?? 0));
      const state = extra.syncState ? sanitizeSafeToken(extra.syncState) : 'unknown';
      const level: DoctorLevel = deferred > 0 ? 'warn' : 'ok';
      checks.push({
        level,
        message: `sync (${state}): ${pending} pending ops, ${deferred} deferred batches`,
      });
    }

    return checks;
  },
} as const;

/**
 * Safe-to-paste diagnostic report containing ONLY counts, shapes, enum totals,
 * `[doctor]` checks, and safe error kinds — NEVER task text, tags, steps, or secrets.
 */
export const MonoReport = {
  version: '0.1.0',

  generate(store: MonoStore, extra?: DiagnosticsExtra): string {
    const today = store.getClock().today();
    const allTasks = store.allTasks(true);
    const nonVoid = allTasks.filter((t) => t.status !== 'void');
    const seenDays = store.seenDays();
    const placed = partitionTasks(nonVoid, today, seenDays);
    const ops = store.allOps();
    const settings = store.settings();

    const byStatus = new Map<string, number>();
    for (const t of allTasks) {
      byStatus.set(t.status, (byStatus.get(t.status) ?? 0) + 1);
    }

    const openTasks = allTasks.filter((t) => t.status === 'open');
    const openWithDeadline = openTasks.filter((t) => t.deadline !== null).length;
    const openWithRepeat = openTasks.filter((t) => t.repeat !== null).length;
    const openWithGolden = openTasks.filter((t) => t.golden).length;
    const openStepsCount = openTasks.reduce((acc, t) => acc + t.steps.length, 0);
    const distinctTagCount = store.allTags().length;

    const lengths = allTasks.map((t) => t.text.length).sort((a, b) => a - b);
    const lengthShape =
      lengths.length === 0
        ? 'none'
        : `${lengths[0]!}/${lengths[Math.floor(lengths.length / 2)]!}/${lengths[lengths.length - 1]!}`;

    const opsByKind = new Map<string, number>();
    const opsBySource = new Map<string, number>();
    const groups = new Set<string>();
    const undoneGrps = new Set<string>();
    const redoneGrps = new Set<string>();

    for (const op of ops) {
      opsByKind.set(op.op_kind, (opsByKind.get(op.op_kind) ?? 0) + 1);
      opsBySource.set(op.source, (opsBySource.get(op.source) ?? 0) + 1);
      groups.add(op.grp);
      if (op.op_kind === 'undo' && op.undoes_grp !== null) {
        undoneGrps.add(op.undoes_grp);
      }
      if (op.op_kind === 'redo' && op.undoes_grp !== null) {
        redoneGrps.add(op.undoes_grp);
      }
    }

    const storageMode = extra?.storageMode
      ? sanitizeSafeToken(extra.storageMode)
      : 'memory';
    const deviceTag = isSafeIdentifier(store.deviceId) ? store.deviceId : '<redacted>';
    const checks = MonoDoctor.check(store, extra);

    const lines: string[] = [
      'mono report: counts and shapes only. Safe to paste.',
      `mono ${MonoReport.version} | storage ${storageMode} | device ${deviceTag}`,
      `settings: full ${settings.full}, life ${settings.life}, soon ${settings.soon}, palette ${settings.palette}`,
      '',
      '[doctor]',
      ...checks.map((c) => `${padLevel(c.level)} ${c.message}`),
      '',
      '[tasks]',
      `by status: ${formatCounts(byStatus)}`,
      `open by place: today ${placed.today.length}, maybe ${placed.maybe.length}`,
      `open with a deadline: ${openWithDeadline}, with a repeat rule: ${openWithRepeat}, golden: ${openWithGolden}, steps on open tasks: ${openStepsCount}, distinct tags: ${distinctTagCount}`,
      `seen days recorded: ${seenDays.length}`,
      `text length min/median/max: ${lengthShape}`,
      `ops total: ${ops.length}`,
      `ops by kind: ${formatCounts(opsByKind)}`,
      `ops by source: ${formatCounts(opsBySource)}`,
      `groups: ${groups.size}, undone: ${undoneGrps.size}, put back by redo: ${redoneGrps.size}`,
      `sync: pending ops ${Math.max(0, Math.trunc(extra?.pendingOps ?? 0))}, deferred batches ${Math.max(0, Math.trunc(extra?.deferredBatches ?? 0))}, clock skew warnings ${store.clockSkewWarnings().length}`,
      '',
      '[recent errors]',
    ];

    const recent = extra?.recentErrors ?? [];
    if (recent.length === 0) {
      lines.push('none recorded');
    } else {
      for (const entry of recent.slice(-10)) {
        const at = sanitizeSafeToken(entry.at, 'unknown');
        const kind = sanitizeSafeToken(entry.kind, 'internal');
        const where = entry.where ? ` (${sanitizeSafeToken(entry.where)})` : '';
        lines.push(`${at} [${kind}]${where}`);
      }
    }

    return lines.join('\n');
  },
} as const;
