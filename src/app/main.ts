/**
 * mono local-first PWA entry point.
 *
 * - In local dev (`import.meta.env.DEV`) or `?demo=1`, boots Demo Mode using
 *   `seedDemoStore()` + `MemoryStorageBackend` with sync strictly disabled.
 * - In production, boots IndexedDB (`openMonoStorage`), runs `openDay()`,
 *   restores saved E2E sync config (`SyncClient`), and registers `/sw.js`.
 * - Search, calendar picks, and view state live strictly in memory (never URLs).
 */

import { type LocalDay, SystemClock, addDays, tryParseDay } from '../core/clock.js';
import {
  formatRecoveryKey,
  generateSyncKey,
  parseRecoveryKey,
} from '../core/crypto.js';
import { type DiagnosticsExtra, MonoDoctor, MonoReport } from '../core/diagnostics.js';
import { randomDeviceId } from '../core/hlc.js';
import type { Op, OpSource } from '../core/op.js';
import { SafeError, isSafeError, toSafeError } from '../core/safe.js';
import { seedDemoStore } from '../core/tasks/demo.js';
import { readDue, writeLine } from '../core/tasks/line.js';
import type { Palette, SettingKey, Task } from '../core/tasks/model.js';
import { MonoStore } from '../core/tasks/store.js';
import { formatHumanDate } from '../core/tasks/views.js';
import {
  MemoryStorageBackend,
  type StorageBackend,
  openMonoStorage,
  requestPersistentStorage,
} from '../storage/idb.js';
import { SyncClient, type SyncConfig, type SyncStatus } from '../storage/sync.js';
import { type ActionId, COMMANDS, attachKeyboard, matchCommands } from './keyboard.js';
import {
  type AppShellRefs,
  BAR_IDLE_PLACEHOLDER,
  BAR_PLACEHOLDERS,
  type BarModeKind,
  type BarModeState,
  type ChipItem,
  computeDueChips,
  computeLineChips,
  mountAppShell,
  renderAuditLogView,
  renderCommandBarPanel,
  renderDesk,
  renderQuickCaptureModal,
  renderSettingsModal,
  renderSyncIndicator,
  renderToast,
  updateQuickCaptureChips,
  updateSettingsSyncSummary,
} from './render.js';

const META_DEVICE_ID = 'device.id';
const META_SYNC_RELAY_URL = 'sync.relay_url';
const META_SYNC_TOKEN = 'sync.token';
const META_SYNC_RECOVERY_KEY = 'sync.recovery_key';

const TOAST_MS = 7_000;

function detectOpSource(): OpSource {
  if (typeof navigator === 'undefined') return 'user:web';
  const ua = navigator.userAgent || '';
  if (/iPhone|iPad|iPod/i.test(ua)) return 'user:ios';
  if (/Macintosh|Mac OS X/i.test(ua)) return 'user:mac';
  return 'user:web';
}

function isDemoLaunch(): boolean {
  if (import.meta.env.DEV) return true;
  try {
    return new URLSearchParams(window.location.search).get('demo') === '1';
  } catch {
    return false;
  }
}

interface FocusedTarget {
  row: HTMLElement;
  taskId: string;
  stepId: string | null;
  isStep: boolean;
  isDone: boolean;
  place: string;
  golden: boolean;
}

class MonoApp {
  private readonly isDemo: boolean;
  private readonly opSource: OpSource;
  private readonly refs: AppShellRefs;
  private readonly storage: StorageBackend;
  private store: MonoStore;
  private syncClient: SyncClient | null = null;
  private syncStatus: SyncStatus = {
    state: 'disabled',
    lastSyncAt: null,
    pendingCount: 0,
    deferredCount: 0,
  };

  // Saved sync form values (in-memory mirror of local meta; never in URLs or logs)
  private savedRelayUrl = '';
  private savedSyncToken = '';
  private savedRecoveryKeyPhrase = '';

  // Strictly in-memory UI state (never reflected into location.search)
  private view: 'desk' | 'log' = 'desk';
  private logBeforeHlc: string | null = null;
  private logFocusIdx = 0;
  private query = '';
  private pick: LocalDay | null = null;
  private span = 0;
  private ghost: LocalDay | null = null;
  private cursor: string | null = null;
  private lastAddedTaskId: string | null = null;
  private lastOpenedDay: LocalDay;
  private readonly openSteps = new Set<string>();

  // Command bar state
  private barMode: BarModeState | null = null;
  private cmdIdx = -1;

  // Timers & RAF
  private toastTimer: ReturnType<typeof setTimeout> | null = null;
  private lightRaf = 0;

  // Settings feedback message
  private settingsFeedback: { text: string; isError?: boolean } | null = null;

  constructor(opts: {
    isDemo: boolean;
    refs: AppShellRefs;
    storage: StorageBackend;
    store: MonoStore;
    savedRelayUrl: string;
    savedSyncToken: string;
    savedRecoveryKeyPhrase: string;
    initialSyncConfig: SyncConfig | null;
  }) {
    this.isDemo = opts.isDemo;
    this.opSource = detectOpSource();
    this.refs = opts.refs;
    this.storage = opts.storage;
    this.store = opts.store;
    this.savedRelayUrl = opts.savedRelayUrl;
    this.savedSyncToken = opts.savedSyncToken;
    this.savedRecoveryKeyPhrase = opts.savedRecoveryKeyPhrase;
    this.lastOpenedDay = this.store.getClock().today();

    if (!this.isDemo) {
      this.initSyncClient(opts.initialSyncConfig, { start: false, syncNow: false });
    } else {
      renderSyncIndicator(this.refs.syncPill, this.syncStatus, this.isDemo);
    }

    this.bindEvents();
    this.rerenderDesk({ resetScroll: false });

    // Record today & run drift on launch
    const opened = this.store.openDay();
    if (opened.ops.length > 0) {
      this.persistOps(opened.ops);
      this.rerenderDesk({ stay: true });
    }

    if (this.syncClient) {
      this.syncClient.start();
      if (opts.initialSyncConfig) {
        void this.syncClient.syncNow();
      }
    }
  }

  private initSyncClient(
    config: SyncConfig | null,
    opts: { start: boolean; syncNow: boolean },
  ): void {
    if (this.isDemo) return;
    if (this.syncClient) {
      this.syncClient.stop();
    }
    this.syncClient = new SyncClient({
      store: this.store,
      storage: this.storage,
      config,
      onRemoteOps: () => {
        this.rerenderCurrentView({ stay: true });
      },
      onStatusChange: (status) => {
        this.syncStatus = status;
        renderSyncIndicator(this.refs.syncPill, status, this.isDemo);
        updateSettingsSyncSummary(this.refs.settingsDialog, status);
      },
    });
    this.syncStatus = this.syncClient.getStatus();
    renderSyncIndicator(this.refs.syncPill, this.syncStatus, this.isDemo);
    updateSettingsSyncSummary(this.refs.settingsDialog, this.syncStatus);
    if (opts.start) {
      this.syncClient.start();
    }
    if (opts.syncNow && config) {
      void this.syncClient.syncNow();
    }
  }

  // MARK: - Persistence & Safe Error Handling

  private persistOps(ops: Op[]): void {
    if (ops.length === 0) return;
    const task = this.syncClient
      ? this.syncClient.notifyLocalOps(ops)
      : this.storage.appendOps(ops, false);
    void task.catch((err: unknown) => {
      const safe = toSafeError(err, 'could not save changes locally', 'storage');
      void this.storage.appendErrorLog({
        at: new Date().toISOString(),
        kind: safe.kind,
        summary: safe.safeDescription(),
        where: 'app.persist',
      });
      this.showToast(safe.safeMessage, false);
    });
  }

  private handleSafeError(err: unknown, fallback = 'action could not be completed'): void {
    const safe = isSafeError(err) ? err : toSafeError(err, fallback, 'internal');
    void this.storage.appendErrorLog({
      at: new Date().toISOString(),
      kind: safe.kind,
      summary: safe.safeDescription(),
      where: 'app.action',
    });
    this.showToast(safe.safeMessage, false);
  }

  // MARK: - Rendering & Scroll-Lit Maybe (--lit)

  private rerenderCurrentView(opts?: {
    stay?: boolean;
    resetScroll?: boolean;
    jump?: string;
  }): void {
    if (this.view === 'log') {
      renderAuditLogView(this.refs.logView, this.store, this.logBeforeHlc);
      this.paintLogCursor();
    } else {
      this.rerenderDesk(opts);
    }
  }

  private rerenderDesk(opts?: {
    stay?: boolean;
    resetScroll?: boolean;
    jump?: string;
  }): void {
    const prevScroll = this.refs.stream.scrollTop;
    const prevRows = this.visibleRows();
    const prevIdx = prevRows.findIndex((r) => r.dataset.key === this.cursor);

    renderDesk(this.refs, {
      store: this.store,
      query: this.query,
      pick: this.pick,
      span: this.span,
      ghost: this.ghost,
      openSteps: this.openSteps,
    });

    if (opts?.resetScroll) {
      this.refs.stream.scrollTop = 0;
    } else {
      this.refs.stream.scrollTop = prevScroll;
    }

    if (opts?.jump) {
      const target = this.rowOf(opts.jump);
      if (target) {
        this.setCursor(opts.jump, false);
        target.scrollIntoView({ block: 'center' });
      } else {
        this.ensureCursor(0, false);
      }
    } else {
      this.ensureCursor(prevIdx >= 0 ? prevIdx : 0, false);
    }

    if (this.barMode && this.barMode.kind === 'find') {
      this.redrawCommandBar();
    }
    this.lightSoon();
  }

  private light = (): void => {
    this.lightRaf = 0;
    const st = this.refs.stream;
    const pageScroll = getComputedStyle(st).overflowY === 'visible';
    const box = pageScroll ? document.scrollingElement : st;
    if (!box) return;
    const high = pageScroll ? window.innerHeight : st.clientHeight;
    const at = box.scrollTop;
    const most = box.scrollHeight - high;
    const edge = pageScroll ? 0 : st.getBoundingClientRect().top;

    for (const place of st.querySelectorAll<HTMLElement>(
      '.daybook > .place:not(.place-today)',
    )) {
      const top = place.getBoundingClientRect().top - edge + at;
      const from = Math.max(0, top - 0.85 * high);
      const to = Math.min(Math.max(top - 0.3 * high, from + 0.25 * high), most);
      const lit = to <= from ? 1 : Math.min(Math.max((at - from) / (to - from), 0), 1);
      place.style.setProperty('--lit', lit.toFixed(3));
    }
  };

  private lightSoon = (): void => {
    if (!this.lightRaf) {
      this.lightRaf = requestAnimationFrame(this.light);
    }
  };

  private updateCalendarGhost(): void {
    const cal = this.refs.right.querySelector('#cal');
    if (!cal) return;
    for (const cell of cal.querySelectorAll<HTMLElement>('[data-pick]')) {
      cell.classList.toggle('ghost', Boolean(this.ghost && cell.dataset.pick === this.ghost));
    }
  }

  // MARK: - Focus Cursor & Mobile Dock

  private visibleRows(): HTMLElement[] {
    return Array.from(this.refs.stream.querySelectorAll<HTMLElement>('[data-key]')).filter(
      (r) => !r.hidden && !r.closest('[hidden]'),
    );
  }

  private rowOf(key: string | null): HTMLElement | null {
    if (!key) return null;
    const r = this.refs.stream.querySelector<HTMLElement>(
      `[data-key="${CSS.escape(key)}"]`,
    );
    if (!r || r.hidden || r.closest('[hidden]')) return null;
    return r;
  }

  private currentFocus(): FocusedTarget | null {
    const r = this.rowOf(this.cursor);
    if (!r) return null;
    const key = r.dataset.key ?? '';
    if (key.startsWith('s:')) {
      return {
        row: r,
        taskId: r.dataset.taskId ?? '',
        stepId: r.dataset.stepId ?? null,
        isStep: true,
        isDone: r.dataset.done === '1',
        place: '',
        golden: false,
      };
    }
    return {
      row: r,
      taskId: r.dataset.id ?? '',
      stepId: null,
      isStep: false,
      isDone: r.dataset.done === '1',
      place: r.dataset.place ?? '',
      golden: r.dataset.golden === '1',
    };
  }

  private setCursor(key: string | null, scroll: boolean): void {
    this.cursor = key;
    for (const el of this.refs.stream.querySelectorAll('.focus')) {
      el.classList.remove('focus');
    }
    const r = this.rowOf(key);
    if (r) {
      r.classList.add('focus');
      if (scroll) r.scrollIntoView({ block: 'nearest' });
    }
    this.syncMobileDock();
  }

  private ensureCursor(preferredIndex: number, scroll: boolean): void {
    const all = this.visibleRows();
    if (this.cursor && this.rowOf(this.cursor)) {
      this.setCursor(this.cursor, scroll);
      return;
    }
    if (preferredIndex >= 0 && all.length > 0) {
      const clamped = Math.min(preferredIndex, all.length - 1);
      this.setCursor(all[clamped]!.dataset.key ?? null, scroll);
      return;
    }
    this.setCursor(all.length > 0 ? (all[0]!.dataset.key ?? null) : null, scroll);
  }

  private syncMobileDock(): void {
    const dock = this.refs.mobileDock;
    const c = this.currentFocus();
    const openTask = Boolean(c && !c.isStep && !c.isDone);

    const placeBtn = dock.querySelector<HTMLButtonElement>('[data-dock-place]');
    if (placeBtn) {
      const inToday = Boolean(openTask && c?.place === 'today');
      placeBtn.dataset.do = inToday ? 'park' : 'today';
      placeBtn.textContent = inToday ? 'Maybe' : 'Today';
      placeBtn.disabled = !openTask;
    }

    const goldBtn = dock.querySelector<HTMLButtonElement>('[data-dock-golden]');
    if (goldBtn) {
      goldBtn.classList.toggle('is-active', Boolean(openTask && c?.golden));
      goldBtn.disabled = !openTask;
    }

    for (const btn of dock.querySelectorAll<HTMLButtonElement>(
      '[data-do="due"], [data-do="step"]',
    )) {
      btn.disabled = !openTask;
    }

    const editBtn = dock.querySelector<HTMLButtonElement>('[data-do="edit"]');
    if (editBtn) editBtn.disabled = !c;
  }

  // MARK: - Toast (7s Undo Toast)

  private showToast(message: string | null, canUndo: boolean): void {
    renderToast(this.refs.toast, message, canUndo);
    if (this.toastTimer !== null) {
      clearTimeout(this.toastTimer);
      this.toastTimer = null;
    }
    if (message) {
      this.toastTimer = setTimeout(() => {
        renderToast(this.refs.toast, null, false);
        this.toastTimer = null;
      }, TOAST_MS);
    }
  }

  // MARK: - Search Helpers (In-Memory Only)

  private defaultTagsFromQuery(): string[] {
    const allTags = this.store.allTags();
    const out: string[] = [];
    for (const token of this.query.toLowerCase().split(/\s+/).filter(Boolean)) {
      if (!token.startsWith('#') || token.length < 2) continue;
      const part = token.slice(1);
      const fits = allTags.includes(part)
        ? [part]
        : allTags.filter((t) => t.startsWith(part));
      if (fits.length === 1 && !out.includes(fits[0]!)) {
        out.push(fits[0]!);
      }
    }
    return out;
  }

  private computeFindChips(): ChipItem[] {
    const allTags = this.store.allTags();
    const tokens = this.query.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const words: string[] = [];
    const tagParts: string[] = [];
    let golden = false;

    for (const tok of tokens) {
      if (tok === '*' || tok === 'golden') golden = true;
      else if (tok.startsWith('#')) {
        if (tok.length > 1) tagParts.push(tok.slice(1));
      } else {
        words.push(tok);
      }
    }

    if (!golden && tagParts.length === 0 && words.length === 0) {
      return [
        ['Words, #tags, * for golden tickets, or a task number:', 'quiet'],
        ['* golden', 'chip'],
        ...allTags.map((t): ChipItem => [`#${t}`, 'chip']),
      ];
    }

    const chips: ChipItem[] = [];
    if (golden) chips.push(['★ golden tickets', 'chip']);
    for (const part of tagParts) {
      const fits = allTags.filter((t) => t.startsWith(part));
      chips.push(
        fits.length > 0
          ? [fits.map((t) => `#${t}`).join(' or '), 'chip']
          : [`No tag starts with #${part}.`, 'bad'],
      );
    }
    for (const w of words) {
      chips.push([`“${w}”`, 'chip']);
    }

    const shown = this.refs.stream.querySelectorAll('li.task').length;
    chips.push(
      [`${shown} ${shown === 1 ? 'line' : 'lines'}`, 'quiet'],
      ['Enter keeps it. Esc goes back.', 'quiet'],
    );
    return chips;
  }

  private setQuery(value: string): void {
    this.query = value.trim();
    this.rerenderDesk({ stay: false });
  }

  private toggleTagFilter(tag: string): void {
    const words = this.query.split(/\s+/).filter(Boolean);
    const token = `#${tag}`;
    const next = words.includes(token)
      ? words.filter((w) => w !== token)
      : [...words, token];
    const joined = next.join(' ');
    if (!this.barMode) {
      this.refs.sayBox.value = joined;
    }
    this.setQuery(joined);
  }

  // MARK: - Command Bar (6 Modes)

  private contextTaskForStep(): Task | null {
    if (this.lastAddedTaskId) {
      const t = this.store.getTaskIfPresent(this.lastAddedTaskId);
      if (t && t.status !== 'void') return t;
    }
    const c = this.currentFocus();
    if (c) {
      const t = this.store.getTaskIfPresent(c.taskId);
      if (t && t.status !== 'void') return t;
    }
    return null;
  }

  private redrawCommandBar(overrideChips?: readonly ChipItem[]): void {
    if (!this.barMode) return;
    const today = this.store.getClock().today();
    const settings = this.store.settings();
    const raw = this.refs.sayBox.value;
    let chips: readonly ChipItem[] = overrideChips ?? [];
    this.ghost = null;

    if (!overrideChips) {
      switch (this.barMode.kind) {
        case 'keys':
          chips = [];
          break;
        case 'find':
          chips = this.computeFindChips();
          break;
        case 'new': {
          const res = computeLineChips({
            raw,
            isNew: true,
            today,
            soon: settings.soon,
            defaultTags: this.defaultTagsFromQuery(),
            contextTask: this.contextTaskForStep(),
          });
          chips = res.chips;
          this.ghost = res.ghost;
          break;
        }
        case 'due': {
          const res = computeDueChips({
            raw,
            today,
            soon: settings.soon,
            allTasks: this.store.allTasks(false),
            excludeTaskId: this.barMode.taskId,
          });
          chips = res.chips;
          this.ghost = res.ghost;
          break;
        }
        case 'step':
          chips = [['Enter adds the step and waits for the next. Esc leaves.', 'quiet']];
          break;
        case 'edit':
          if (this.barMode.stepId) {
            chips = [['Enter saves. An empty line removes the step.', 'quiet']];
          } else {
            const res = computeLineChips({
              raw,
              isNew: false,
              today,
              soon: settings.soon,
              defaultTags: [],
              contextTask: null,
            });
            chips = res.chips;
            this.ghost = res.ghost;
          }
          break;
      }
    }

    const pos =
      document.activeElement === this.refs.sayBox && this.refs.sayBox.selectionStart !== null
        ? this.refs.sayBox.selectionStart
        : raw.length;

    renderCommandBarPanel({
      refs: this.refs,
      mode: this.barMode,
      rawValue: raw,
      selectionStart: pos,
      today,
      allTags: this.store.allTags(),
      chips,
      cmdIdx: this.cmdIdx,
    });
    this.updateCalendarGhost();
  }

  private startBar(kind: BarModeKind, initialValue?: string): void {
    const standalone = kind === 'new' || kind === 'find' || kind === 'keys';
    const c = this.currentFocus();
    let task: Task | null = null;
    let stepText = '';

    if (!standalone) {
      if (!c) return;
      if (kind !== 'edit' && c.isStep) {
        this.showToast(
          kind === 'due'
            ? 'A step has no day of its own. Its task has.'
            : 'A step has no steps of its own.',
          false,
        );
        return;
      }
      if (kind !== 'edit' && c.isDone) {
        this.showToast('That one is done. d reopens it.', false);
        return;
      }
      task = this.store.getTaskIfPresent(c.taskId);
      if (!task) return;
      if (c.isStep && c.stepId) {
        const s = task.steps.find((st) => st.id === c.stepId);
        stepText = s?.text ?? '';
      }
    }

    this.barMode = {
      kind,
      key: standalone ? null : this.cursor,
      taskId: standalone ? null : task!.id,
      stepId: standalone ? null : kind === 'edit' ? (c?.stepId ?? null) : null,
      label: standalone ? '' : `${task!.num} ${task!.text}`,
      wasFind: this.query,
    };
    this.ghost = null;
    this.cmdIdx = -1;

    if (kind === 'step' && task) {
      this.openSteps.add(task.id);
      this.rerenderDesk({ stay: true });
    }

    const today = this.store.getClock().today();
    const box = this.refs.sayBox;
    if (initialValue !== undefined) {
      box.value = initialValue;
    } else if (kind === 'find') {
      box.value = this.query;
    } else if (kind === 'keys') {
      box.value = '>';
    } else if (kind === 'edit' && task) {
      box.value = c?.isStep ? stepText : writeLine(task, today);
    } else {
      box.value = '';
    }

    if (kind === 'keys' && box.value.replace(/^>\s*/, '').trim()) {
      this.cmdIdx = 0;
    }

    box.placeholder = BAR_PLACEHOLDERS[kind];
    this.refs.sayPanel.hidden = false;
    this.refs.sayBar.classList.add('on');
    box.focus();

    const end =
      kind === 'edit' && task && !c?.isStep ? task.text.length : box.value.length;
    box.setSelectionRange(kind === 'find' ? 0 : end, end);
    this.redrawCommandBar();
  }

  private swapBar(nextKind: 'new' | 'find'): void {
    if (!this.barMode || this.barMode.taskId || this.barMode.kind === nextKind) {
      this.refs.sayBox.focus();
      return;
    }
    const words =
      this.barMode.kind === 'keys'
        ? this.refs.sayBox.value.replace(/^>\s*/, '')
        : this.refs.sayBox.value;
    if (this.barMode.kind === 'find') {
      const was = this.barMode.wasFind;
      this.barMode = null;
      this.setQuery(was);
    }
    this.startBar(nextKind, words);
    if (nextKind === 'find') {
      this.setQuery(words);
      this.redrawCommandBar();
    }
  }

  private leaveBar(): void {
    this.barMode = null;
    this.ghost = null;
    this.cmdIdx = -1;
    this.updateCalendarGhost();
    this.refs.sayReads.classList.remove('cmd-view');
    this.refs.sayLiveHints.hidden = true;
    this.refs.saySyntax.hidden = true;
    this.refs.sayPanel.hidden = true;
    this.refs.sayBar.classList.remove('on');
    this.refs.sayBox.placeholder = BAR_IDLE_PLACEHOLDER;
    this.refs.sayBox.value = this.query;
    this.refs.sayBox.blur();
  }

  private shutBar(): void {
    if (!this.barMode) return;
    const { kind, wasFind } = this.barMode;
    this.leaveBar();
    if (kind === 'find' && this.query !== wasFind) {
      this.setQuery(wasFind);
    }
  }

  private insertTokenIntoInput(
    input: HTMLInputElement,
    token: string,
    replacePrefix: string,
  ): void {
    const raw = input.value;
    const pos =
      document.activeElement === input && input.selectionStart !== null
        ? input.selectionStart
        : raw.length;
    const before = raw.slice(0, pos);
    const after = raw.slice(pos);

    let next: string;
    let nextPos: number;
    if (replacePrefix && before.endsWith(replacePrefix)) {
      const head = before.slice(0, before.length - replacePrefix.length) + token;
      const pad = token.endsWith(' ') || after.startsWith(' ') ? '' : ' ';
      next = head + pad + after;
      nextPos = head.length + pad.length;
    } else if (!raw.trim()) {
      const pad = token.endsWith(' ') ? '' : ' ';
      next = token + pad;
      nextPos = next.length;
    } else {
      const pad = token.endsWith(' ') ? '' : ' ';
      next = `${raw.replace(/\s+$/, '')} ${token}${pad}`;
      nextPos = next.length;
    }

    input.value = next;
    input.focus();
    input.setSelectionRange(nextPos, nextPos);
  }

  private submitBar(): void {
    if (!this.barMode) return;
    const value = this.refs.sayBox.value;
    const mode = this.barMode;

    if (mode.kind === 'keys') {
      const q = value.replace(/^>\s*/, '').trim();
      const list = matchCommands(q);
      const chosen = this.cmdIdx >= 0 ? list[this.cmdIdx] : list[0];
      if (chosen) {
        this.leaveBar();
        this.runAction(chosen.id);
      }
      return;
    }

    if (mode.kind === 'find') {
      this.query = value.trim();
      this.leaveBar();
      this.rerenderDesk({ stay: false });
      return;
    }

    if (mode.kind === 'new') {
      const trimmed = value.trim();
      if (!trimmed) return;
      const ctx = this.contextTaskForStep();
      if (/^-\s+\S/.test(trimmed) && !ctx) {
        this.redrawCommandBar([['There is no task to give a step to.', 'bad']]);
        return;
      }
      try {
        const res = this.store.addLine(trimmed, {
          source: this.opSource,
          defaultTags: this.defaultTagsFromQuery(),
          contextTaskId: ctx?.id ?? null,
        });
        this.persistOps(res.ops);
        if (res.kind === 'step') {
          this.openSteps.add(res.taskId);
          this.showToast(`Step added · ${res.text}`, true);
        } else {
          this.lastAddedTaskId = res.taskId;
          this.showToast(
            res.kind === 'done' ? `Logged done · ${res.text}` : `Added · ${res.text}`,
            true,
          );
        }
        this.refs.sayBox.value = '';
        this.rerenderDesk({ stay: true });
        this.redrawCommandBar([['Saved. Enter adds the next, Esc leaves.', 'quiet']]);
      } catch (err) {
        const safe = toSafeError(err, 'could not read that line');
        this.redrawCommandBar([[safe.safeMessage, 'bad']]);
      }
      return;
    }

    if (mode.kind === 'due' && mode.taskId) {
      const trimmed = value.trim();
      if (!trimmed) {
        this.leaveBar();
        return;
      }
      const today = this.store.getClock().today();
      if (!readDue(trimmed, today)) {
        this.redrawCommandBar([
          [
            `Did not read “${trimmed}”. Try fri, +3, 12 jan, 20260315, clear or maybe.`,
            'bad',
          ],
        ]);
        return;
      }
      try {
        const res = this.store.dueText(mode.taskId, trimmed, this.opSource);
        this.persistOps(res.ops);
        this.leaveBar();
        this.rerenderDesk({ stay: true });
        this.showToast(res.result || 'Deadline updated', res.ops.length > 0);
      } catch (err) {
        const safe = toSafeError(err, 'could not update deadline');
        this.redrawCommandBar([[safe.safeMessage, 'bad']]);
      }
      return;
    }

    if (mode.kind === 'step' && mode.taskId) {
      const trimmed = value.trim();
      if (!trimmed) {
        this.leaveBar();
        return;
      }
      try {
        const res = this.store.addStep(mode.taskId, trimmed, this.opSource);
        this.persistOps(res.ops);
        this.openSteps.add(mode.taskId);
        this.refs.sayBox.value = '';
        this.rerenderDesk({ stay: true });
        this.redrawCommandBar([
          [`Step added · ${trimmed}. Enter adds the next, Esc leaves.`, 'quiet'],
        ]);
        this.showToast('Step added', true);
      } catch (err) {
        const safe = toSafeError(err, 'could not add step');
        this.redrawCommandBar([[safe.safeMessage, 'bad']]);
      }
      return;
    }

    if (mode.kind === 'edit' && mode.taskId) {
      const taskId = mode.taskId;
      const stepId = mode.stepId;
      const trimmed = value.trim();
      this.leaveBar();
      try {
        if (stepId) {
          const res = this.store.editStep(taskId, stepId, trimmed, this.opSource);
          this.persistOps(res.ops);
          this.rerenderDesk({ stay: true });
          this.showToast(
            res.result === 'removed' ? 'Step removed' : 'Step saved',
            res.ops.length > 0,
          );
        } else {
          const res = this.store.editLine(taskId, trimmed, this.opSource);
          this.persistOps(res.ops);
          this.rerenderDesk({ stay: true });
          this.showToast(
            res.result === 'dropped' ? 'Dropped' : 'Saved',
            res.ops.length > 0,
          );
        }
      } catch (err) {
        this.handleSafeError(err, 'could not save edit');
      }
    }
  }

  // MARK: - Core Actions

  private moveCursor(delta: number): void {
    const all = this.visibleRows();
    if (all.length === 0) return;
    const i = all.findIndex((r) => r.dataset.key === this.cursor);
    const next = i < 0 ? 0 : Math.min(Math.max(i + delta, 0), all.length - 1);
    this.setCursor(all[next]!.dataset.key ?? null, true);
  }

  private hopSection(dir: number): void {
    const sections = Array.from(this.refs.stream.querySelectorAll<HTMLElement>('section')).filter(
      (s) =>
        Array.from(s.querySelectorAll<HTMLElement>('[data-key]')).some(
          (r) => !r.hidden && !r.closest('[hidden]'),
        ),
    );
    if (sections.length === 0) return;
    const here = sections.findIndex((s) => s.querySelector('.focus'));
    const idx = here < 0 ? 0 : Math.min(Math.max(here + dir, 0), sections.length - 1);
    const target = sections[idx]!;
    const first = Array.from(target.querySelectorAll<HTMLElement>('[data-key]')).find(
      (r) => !r.hidden && !r.closest('[hidden]'),
    );
    if (first) this.setCursor(first.dataset.key ?? null, false);
    target.scrollIntoView({ block: 'start' });
  }

  private goToSection(id: 'today' | 'maybe'): void {
    const section = this.refs.stream.querySelector<HTMLElement>(`#${id}`);
    const first =
      section &&
      Array.from(section.querySelectorAll<HTMLElement>('[data-key]')).find(
        (r) => !r.hidden && !r.closest('[hidden]'),
      );
    if (!first || !section) {
      this.showToast(id === 'maybe' ? 'Nothing in maybe.' : 'Nothing there.', false);
      return;
    }
    this.setCursor(first.dataset.key ?? null, false);
    section.scrollIntoView({ block: 'start' });
  }

  private pickDay(isoDay: LocalDay): void {
    const today = this.store.getClock().today();
    this.pick = isoDay === today ? null : isoDay;
    this.rerenderDesk({ resetScroll: true });
  }

  private jumpToTask(key: string): void {
    if (this.pick && !this.rowOf(key)) {
      this.pick = null;
      this.rerenderDesk({ jump: key });
      return;
    }
    const r = this.rowOf(key);
    if (!r) return;
    this.setCursor(key, false);
    r.scrollIntoView({ block: 'center' });
  }

  private runAction(action: ActionId): void {
    switch (action) {
      case 'down':
        this.moveCursor(1);
        return;
      case 'up':
        this.moveCursor(-1);
        return;
      case 'back':
        if (this.pick) this.pickDay(addDays(this.pick, -1));
        else this.hopSection(-1);
        return;
      case 'on':
        if (this.pick) this.pickDay(addDays(this.pick, 1));
        else this.hopSection(1);
        return;
      case 'home': {
        const changed = Boolean(this.pick || this.span !== 0);
        this.pick = null;
        this.span = 0;
        if (changed) {
          this.rerenderDesk({ resetScroll: true });
        } else {
          this.goToSection('today');
        }
        return;
      }
      case 'maybe':
        if (this.pick) {
          this.pick = null;
          this.rerenderDesk({ resetScroll: false });
        }
        this.goToSection('maybe');
        return;
      case 'open': {
        const c = this.currentFocus();
        if (!c || c.isStep) return;
        const t = this.store.getTaskIfPresent(c.taskId);
        if (!t || t.steps.length === 0) {
          this.showToast('No steps yet. s adds one.', false);
          return;
        }
        const firstStepKey = `s:${t.id}:${t.steps[0]!.id}`;
        if (this.rowOf(firstStepKey)) {
          this.setCursor(firstStepKey, true);
        } else {
          this.openSteps.add(t.id);
          this.rerenderDesk({ stay: true });
        }
        return;
      }
      case 'shut': {
        const c = this.currentFocus();
        if (!c) return;
        if (c.isStep) this.setCursor(`t:${c.taskId}`, false);
        this.openSteps.delete(c.taskId);
        this.rerenderDesk({ stay: true });
        return;
      }
      case 'done': {
        const c = this.currentFocus();
        if (!c) return;
        try {
          if (c.isStep && c.stepId) {
            const res = this.store.toggleStep(c.taskId, c.stepId, this.opSource);
            this.persistOps(res.ops);
            this.rerenderDesk({ stay: true });
            this.showToast(res.done ? 'Step ticked' : 'Step unticked', true);
          } else {
            const res = this.store.act(c.taskId, c.isDone ? 'reopen' : 'done', {
              source: this.opSource,
            });
            this.persistOps(res.ops);
            this.rerenderDesk({ stay: true });
            if (c.isDone) {
              this.showToast('Reopened', true);
            } else if (res.followingDay) {
              const today = this.store.getClock().today();
              this.showToast(
                `Done · next on ${formatHumanDate(res.followingDay, today)}`,
                true,
              );
            } else {
              this.showToast('Marked done', true);
            }
          }
        } catch (err) {
          this.handleSafeError(err);
        }
        return;
      }
      case 'reopen': {
        const c = this.currentFocus();
        if (c && !c.isStep && c.isDone) {
          this.runAction('done');
        }
        return;
      }
      case 'today': {
        const c = this.currentFocus();
        if (!c || c.isStep) return;
        if (c.isDone) {
          this.showToast('That one is done. d reopens it.', false);
          return;
        }
        try {
          const wasToday = c.place === 'today';
          const res = this.store.act(c.taskId, 'today', { source: this.opSource });
          this.persistOps(res.ops);
          this.rerenderDesk({ stay: true });
          this.showToast(
            wasToday ? 'Kept fresh in Today' : 'Pulled into Today',
            res.ops.length > 0,
          );
        } catch (err) {
          this.handleSafeError(err);
        }
        return;
      }
      case 'park': {
        const c = this.currentFocus();
        if (!c || c.isStep) return;
        if (c.isDone) {
          this.showToast('That one is done. d reopens it.', false);
          return;
        }
        try {
          const res = this.store.act(c.taskId, 'park', { source: this.opSource });
          this.persistOps(res.ops);
          this.rerenderDesk({ stay: true });
          this.showToast('Sent to Maybe', res.ops.length > 0);
        } catch (err) {
          this.handleSafeError(err);
        }
        return;
      }
      case 'golden': {
        const c = this.currentFocus();
        if (!c || c.isStep) return;
        if (c.isDone) {
          this.showToast('That one is done. d reopens it.', false);
          return;
        }
        try {
          const wasGolden = c.golden;
          const res = this.store.act(c.taskId, 'golden', { source: this.opSource });
          this.persistOps(res.ops);
          this.rerenderDesk({ stay: true });
          this.showToast(
            wasGolden ? 'Golden ticket removed' : '★ Golden ticket',
            res.ops.length > 0,
          );
        } catch (err) {
          this.handleSafeError(err);
        }
        return;
      }
      case 'new':
        this.startBar('new');
        return;
      case 'find':
        this.startBar('find');
        return;
      case 'due':
        this.startBar('due');
        return;
      case 'step':
        this.startBar('step');
        return;
      case 'edit':
        this.startBar('edit');
        return;
      case 'keys':
        if (this.barMode && this.barMode.kind === 'keys') this.shutBar();
        else this.startBar('keys', '>');
        return;
      case 'undo':
        this.performUndo();
        return;
      case 'redo':
        this.performRedo();
        return;
      case 'settings':
        void this.openSettingsModal();
        return;
      case 'log':
        this.openLogView();
        return;
      case 'escape':
        if (this.barMode) {
          this.shutBar();
        } else if (this.pick) {
          this.runAction('home');
        } else if (this.query) {
          this.refs.sayBox.value = '';
          this.setQuery('');
        }
        return;
    }
  }

  private performUndo(): void {
    try {
      const res = this.store.undo(this.opSource);
      if (!res.undone) {
        this.showToast('Nothing to undo.', false);
        return;
      }
      this.persistOps(res.ops);
      this.rerenderCurrentView({ stay: true });
      this.showToast('Undone · U redoes', false);
    } catch (err) {
      this.handleSafeError(err, 'could not undo');
    }
  }

  private performRedo(): void {
    try {
      const res = this.store.redo(this.opSource);
      if (!res.redone) {
        this.showToast('Nothing to redo.', false);
        return;
      }
      this.persistOps(res.ops);
      this.rerenderCurrentView({ stay: true });
      this.showToast('Redone', true);
    } catch (err) {
      this.handleSafeError(err, 'could not redo');
    }
  }

  // MARK: - Audit Log View

  private openLogView(beforeHlc: string | null = null): void {
    this.leaveBar();
    this.view = 'log';
    this.logBeforeHlc = beforeHlc;
    this.logFocusIdx = 0;
    document.body.classList.remove('app-page');
    document.body.classList.add('subpage');
    this.refs.topBar.hidden = true;
    this.refs.desk.hidden = true;
    this.refs.mobileDock.hidden = true;
    this.refs.logView.hidden = false;
    renderAuditLogView(this.refs.logView, this.store, this.logBeforeHlc);
    this.paintLogCursor();
    window.scrollTo(0, 0);
  }

  private closeLogView(jumpTaskId?: string): void {
    this.view = 'desk';
    document.body.classList.remove('subpage');
    document.body.classList.add('app-page');
    this.refs.logView.hidden = true;
    this.refs.topBar.hidden = false;
    this.refs.desk.hidden = false;
    this.refs.mobileDock.hidden = false;
    this.rerenderDesk(jumpTaskId ? { jump: `t:${jumpTaskId}` } : { stay: true });
  }

  private paintLogCursor(): void {
    const list = Array.from(
      this.refs.logView.querySelectorAll<HTMLElement>('[data-log-row]'),
    );
    if (list.length === 0) return;
    this.logFocusIdx = Math.max(0, Math.min(this.logFocusIdx, list.length - 1));
    list.forEach((row, i) => row.classList.toggle('focus', i === this.logFocusIdx));
    list[this.logFocusIdx]?.scrollIntoView({ block: 'nearest' });
  }

  // MARK: - Mobile Quick Capture Modal

  private openQuickCapture(): void {
    const today = this.store.getClock().today();
    const res = computeLineChips({
      raw: '',
      isNew: true,
      today,
      soon: this.store.settings().soon,
      defaultTags: this.defaultTagsFromQuery(),
      contextTask: this.contextTaskForStep(),
    });
    renderQuickCaptureModal(this.refs.quickCaptureDialog, {
      value: '',
      chips: res.chips,
      allTags: this.store.allTags(),
    });
    if (!this.refs.quickCaptureDialog.open) {
      this.refs.quickCaptureDialog.showModal();
    }
    const input = this.refs.quickCaptureDialog.querySelector<HTMLInputElement>('#qc-input');
    input?.focus();
  }

  private submitQuickCapture(): void {
    const input = this.refs.quickCaptureDialog.querySelector<HTMLInputElement>('#qc-input');
    if (!input) return;
    const trimmed = input.value.trim();
    if (!trimmed) return;
    const ctx = this.contextTaskForStep();
    if (/^-\s+\S/.test(trimmed) && !ctx) {
      updateQuickCaptureChips(this.refs.quickCaptureDialog, [
        ['There is no task to give a step to.', 'bad'],
      ]);
      return;
    }
    try {
      const res = this.store.addLine(trimmed, {
        source: this.opSource,
        defaultTags: this.defaultTagsFromQuery(),
        contextTaskId: ctx?.id ?? null,
      });
      this.persistOps(res.ops);
      if (res.kind === 'step') {
        this.openSteps.add(res.taskId);
        this.showToast(`Step added · ${res.text}`, true);
      } else {
        this.lastAddedTaskId = res.taskId;
        this.showToast(
          res.kind === 'done' ? `Logged done · ${res.text}` : `Added · ${res.text}`,
          true,
        );
      }
      input.value = '';
      this.rerenderDesk({ stay: true });
      updateQuickCaptureChips(this.refs.quickCaptureDialog, [
        ['Saved. Add another or close.', 'quiet'],
      ]);
      input.focus();
    } catch (err) {
      const safe = toSafeError(err, 'could not read that line');
      updateQuickCaptureChips(this.refs.quickCaptureDialog, [[safe.safeMessage, 'bad']]);
    }
  }

  // MARK: - Settings Modal (Dials, Palette, Sync, Backup, Diagnostics)

  private async buildDiagnosticsExtra(): Promise<DiagnosticsExtra> {
    const recentErrors = await this.storage.getRecentErrors(10);
    return {
      pendingOps: this.syncStatus.pendingCount,
      deferredBatches: this.syncStatus.deferredCount,
      syncState: this.isDemo ? 'demo' : this.syncStatus.state,
      storageMode: this.isDemo ? 'memory-demo' : 'indexeddb',
      recentErrors,
    };
  }

  private async refreshSettingsModal(): Promise<void> {
    const extra = await this.buildDiagnosticsExtra();
    const checks = MonoDoctor.check(this.store, extra);
    renderSettingsModal(this.refs.settingsDialog, {
      settings: this.store.settings(),
      isDemo: this.isDemo,
      syncStatus: this.syncStatus,
      relayUrl: this.savedRelayUrl,
      syncToken: this.savedSyncToken,
      recoveryKeyPhrase: this.savedRecoveryKeyPhrase,
      doctorChecks: checks,
      feedback: this.settingsFeedback,
    });
  }

  private async openSettingsModal(): Promise<void> {
    this.settingsFeedback = null;
    await this.refreshSettingsModal();
    if (!this.refs.settingsDialog.open) {
      this.refs.settingsDialog.showModal();
    }
  }

  private setSettingValue(key: SettingKey, rawValue: string): void {
    try {
      const val: number | Palette =
        key === 'palette'
          ? rawValue === 'gruvbox'
            ? 'gruvbox'
            : 'nord'
          : Number.parseInt(rawValue, 10);
      const res = this.store.setSetting(key, val, this.opSource);
      this.persistOps(res.ops);
      this.rerenderDesk({ stay: true });
      if (this.refs.settingsDialog.open) {
        void this.refreshSettingsModal();
      }
    } catch (err) {
      this.handleSafeError(err, 'could not update setting');
    }
  }

  private async saveSyncSettingsFromDialog(): Promise<void> {
    if (this.isDemo || !this.syncClient) return;
    const dlg = this.refs.settingsDialog;
    const relayInput = dlg.querySelector<HTMLInputElement>('#sync-relay-url');
    const tokenInput = dlg.querySelector<HTMLInputElement>('#sync-token');
    const keyInput = dlg.querySelector<HTMLInputElement>('#sync-recovery-key');

    const relayUrl = (relayInput?.value ?? '').trim();
    const syncToken = (tokenInput?.value ?? '').trim();
    const recoveryPhrase = (keyInput?.value ?? '').trim();

    if (!syncToken) {
      this.settingsFeedback = { text: 'Enter your Bearer Sync Token first.', isError: true };
      await this.refreshSettingsModal();
      return;
    }
    if (!recoveryPhrase) {
      this.settingsFeedback = {
        text: 'Generate or paste a MONO-1 Recovery Key first.',
        isError: true,
      };
      await this.refreshSettingsModal();
      return;
    }

    let syncKey: Uint8Array;
    try {
      syncKey = await parseRecoveryKey(recoveryPhrase);
    } catch (err) {
      const safe = toSafeError(err, 'invalid recovery key', 'invalid_input');
      this.settingsFeedback = { text: safe.safeMessage, isError: true };
      await this.refreshSettingsModal();
      return;
    }

    const normalizedPhrase = await formatRecoveryKey(syncKey);
    this.savedRelayUrl = relayUrl;
    this.savedSyncToken = syncToken;
    this.savedRecoveryKeyPhrase = normalizedPhrase;

    await Promise.all([
      this.storage.setMeta(META_SYNC_RELAY_URL, relayUrl || null),
      this.storage.setMeta(META_SYNC_TOKEN, syncToken),
      this.storage.setMeta(META_SYNC_RECOVERY_KEY, normalizedPhrase),
    ]);

    await this.syncClient.setConfig({ relayUrl, syncToken, syncKey });
    this.settingsFeedback = { text: 'Sync settings saved. Syncing…' };
    await this.refreshSettingsModal();
    await this.syncClient.syncNow();
    this.settingsFeedback = { text: 'Sync complete.' };
    await this.refreshSettingsModal();
  }

  private async disconnectSync(): Promise<void> {
    if (this.isDemo || !this.syncClient) return;
    this.savedRelayUrl = '';
    this.savedSyncToken = '';
    this.savedRecoveryKeyPhrase = '';
    await Promise.all([
      this.storage.setMeta(META_SYNC_RELAY_URL, null),
      this.storage.setMeta(META_SYNC_TOKEN, null),
      this.storage.setMeta(META_SYNC_RECOVERY_KEY, null),
    ]);
    await this.syncClient.setConfig(null);
    this.settingsFeedback = { text: 'Sync disconnected. Local data kept.' };
    await this.refreshSettingsModal();
  }

  private downloadBackupV2(): void {
    const snapshot = this.store.exportSnapshotV2();
    const json = JSON.stringify(snapshot, null, 2);
    const blob = new Blob([json], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const today = this.store.getClock().today();
    const a = document.createElement('a');
    a.href = url;
    a.download = `mono-backup-${today}.json`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    this.settingsFeedback = { text: 'Downloaded lossless JSON v2 backup.' };
    void this.refreshSettingsModal();
  }

  private async restoreBackupV2File(file: File): Promise<void> {
    try {
      const text = await file.text();
      let parsed: unknown;
      try {
        parsed = JSON.parse(text);
      } catch {
        throw new SafeError('backup file is not valid JSON', { kind: 'transfer' });
      }
      const restored = MonoStore.restoreSnapshotV2(parsed, {
        clock: this.store.getClock(),
        deviceId: this.store.deviceId,
      });

      const ops = restored.allOps();
      await this.storage.clearAll();
      await this.storage.setMeta(META_DEVICE_ID, this.store.deviceId);
      if (this.savedRelayUrl) {
        await this.storage.setMeta(META_SYNC_RELAY_URL, this.savedRelayUrl);
      }
      if (this.savedSyncToken) {
        await this.storage.setMeta(META_SYNC_TOKEN, this.savedSyncToken);
      }
      if (this.savedRecoveryKeyPhrase) {
        await this.storage.setMeta(META_SYNC_RECOVERY_KEY, this.savedRecoveryKeyPhrase);
      }
      await this.storage.appendOps(ops, !this.isDemo);

      // Rebind SyncClient to the restored store consistently
      this.store = restored;
      if (!this.isDemo) {
        const syncKey = this.savedRecoveryKeyPhrase
          ? await parseRecoveryKey(this.savedRecoveryKeyPhrase).catch(() => null)
          : null;
        const cfg: SyncConfig | null =
          syncKey && this.savedSyncToken
            ? {
                relayUrl: this.savedRelayUrl,
                syncToken: this.savedSyncToken,
                syncKey,
              }
            : null;
        this.initSyncClient(cfg, { start: true, syncNow: Boolean(cfg) });
      }

      this.rerenderDesk({ resetScroll: true });
      this.settingsFeedback = { text: `Restored ${ops.length} ops from JSON backup.` };
      await this.refreshSettingsModal();
    } catch (err) {
      const safe = toSafeError(err, 'could not restore backup file', 'transfer');
      this.settingsFeedback = { text: safe.safeMessage, isError: true };
      await this.refreshSettingsModal();
    }
  }

  private async copyDiagnosticReport(): Promise<void> {
    const extra = await this.buildDiagnosticsExtra();
    const report = MonoReport.generate(this.store, extra);
    try {
      await navigator.clipboard.writeText(report);
      this.settingsFeedback = { text: 'Diagnostic report copied to clipboard.' };
    } catch {
      this.settingsFeedback = {
        text: 'Clipboard unavailable in this browser context.',
        isError: true,
      };
    }
    await this.refreshSettingsModal();
  }

  private resetDemo(): void {
    if (!this.isDemo) return;
    this.store = seedDemoStore(new SystemClock());
    this.query = '';
    this.pick = null;
    this.span = 0;
    this.cursor = null;
    this.openSteps.clear();
    this.leaveBar();
    this.rerenderDesk({ resetScroll: true });
    this.showToast('Demo data reset.', false);
  }

  // MARK: - Event Binding

  private bindEvents(): void {
    // 1) Vim keyboard engine + Mac shortcuts
    attachKeyboard({
      isInLogView: () => this.view === 'log',
      isSettingsOpen: () => this.refs.settingsDialog.open,
      isQuickCaptureOpen: () => this.refs.quickCaptureDialog.open,
      isBarOpen: () => this.barMode !== null,
      closeSettings: () => this.refs.settingsDialog.close(),
      closeQuickCapture: () => this.refs.quickCaptureDialog.close(),
      onAction: (action) => this.runAction(action),
      onLogKey: (key) => {
        if (key === 'home') this.closeLogView();
        else if (key === 'down') {
          this.logFocusIdx++;
          this.paintLogCursor();
        } else if (key === 'up') {
          this.logFocusIdx--;
          this.paintLogCursor();
        } else if (key === 'undo') this.performUndo();
        else if (key === 'redo') this.performRedo();
      },
    });

    // 2) Scroll-lit Maybe (--lit) & day rollover on visibility
    this.refs.stream.addEventListener('scroll', this.lightSoon, { passive: true });
    window.addEventListener('scroll', this.lightSoon, { passive: true });
    window.addEventListener('resize', this.lightSoon);
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState !== 'visible') return;
      const nowToday = this.store.getClock().today();
      if (nowToday !== this.lastOpenedDay) {
        this.lastOpenedDay = nowToday;
        const opened = this.store.openDay(nowToday);
        if (opened.ops.length > 0) this.persistOps(opened.ops);
        this.rerenderCurrentView({ stay: true });
      }
    });

    // 3) Double-click on task/step text opens inline edit
    this.refs.stream.addEventListener('dblclick', (e) => {
      const target = e.target instanceof Element ? e.target : null;
      if (!target) return;
      const row = target.closest<HTMLElement>('[data-key]');
      if (row && target.closest('.text')) {
        this.setCursor(row.dataset.key ?? null, false);
        this.runAction('edit');
      }
    });

    // 4) Centred command bar listeners
    const { sayForm, sayBox, sayPanel, sayBar } = this.refs;
    sayForm.addEventListener('submit', (e) => {
      e.preventDefault();
      this.submitBar();
    });
    sayBox.addEventListener('focus', () => {
      if (!this.barMode) this.startBar('find');
    });
    sayBox.addEventListener('input', () => {
      if (!this.barMode) return;
      if (this.barMode.kind === 'find') {
        if (sayBox.value.startsWith('>')) {
          if (this.query !== this.barMode.wasFind) {
            this.setQuery(this.barMode.wasFind);
          }
          this.barMode.kind = 'keys';
          this.cmdIdx = sayBox.value.replace(/^>\s*/, '').trim() ? 0 : -1;
          sayBox.placeholder = BAR_PLACEHOLDERS.keys;
          this.redrawCommandBar();
          return;
        }
        this.setQuery(sayBox.value);
        this.redrawCommandBar();
        return;
      }
      if (this.barMode.kind === 'keys') {
        if (!sayBox.value.startsWith('>')) {
          this.barMode.kind = 'find';
          this.cmdIdx = -1;
          sayBox.placeholder = BAR_PLACEHOLDERS.find;
          this.setQuery(sayBox.value);
          this.redrawCommandBar();
          return;
        }
        this.cmdIdx = sayBox.value.replace(/^>\s*/, '').trim() ? 0 : -1;
        this.redrawCommandBar();
        return;
      }
      this.redrawCommandBar();
    });
    sayPanel.addEventListener('mousedown', (e) => {
      if (!(e.target instanceof Element && e.target.closest('button'))) {
        e.preventDefault();
      }
    });
    sayBox.addEventListener('keydown', (e) => {
      if (
        this.barMode &&
        this.barMode.kind === 'keys' &&
        (e.key === 'ArrowDown' || e.key === 'ArrowUp')
      ) {
        e.preventDefault();
        const q = sayBox.value.replace(/^>\s*/, '').trim();
        const list = matchCommands(q);
        if (list.length === 0) return;
        if (e.key === 'ArrowDown') {
          this.cmdIdx = this.cmdIdx < list.length - 1 ? this.cmdIdx + 1 : 0;
        } else {
          this.cmdIdx = this.cmdIdx > 0 ? this.cmdIdx - 1 : q ? list.length - 1 : -1;
        }
        this.redrawCommandBar();
        return;
      }
      if (e.key === 'Enter') {
        e.preventDefault();
        this.submitBar();
      } else if (e.key === 'Escape') {
        e.preventDefault();
        if (this.barMode && this.barMode.kind === 'keys' && sayBox.value.length > 1) {
          sayBox.value = '>';
          this.cmdIdx = -1;
          this.redrawCommandBar();
        } else {
          this.shutBar();
        }
      } else if (e.key === 'Tab') {
        e.preventDefault();
        if (this.barMode && !this.barMode.taskId) {
          this.swapBar(this.barMode.kind === 'new' ? 'find' : 'new');
        }
      }
    });
    document.addEventListener('pointerdown', (e) => {
      if (!this.barMode || !(e.target instanceof Element)) return;
      if (sayBar.contains(e.target)) return;
      if (this.barMode.kind === 'keys' && e.target.closest('[data-do="keys"]')) return;
      this.shutBar();
    });

    // 5) Quick Capture modal events
    this.refs.quickCaptureDialog.addEventListener('input', (e) => {
      const target = e.target;
      if (!(target instanceof HTMLInputElement) || target.id !== 'qc-input') return;
      const res = computeLineChips({
        raw: target.value,
        isNew: true,
        today: this.store.getClock().today(),
        soon: this.store.settings().soon,
        defaultTags: this.defaultTagsFromQuery(),
        contextTask: this.contextTaskForStep(),
      });
      updateQuickCaptureChips(this.refs.quickCaptureDialog, res.chips);
    });
    this.refs.quickCaptureDialog.addEventListener('submit', (e) => {
      e.preventDefault();
      this.submitQuickCapture();
    });
    this.refs.quickCaptureDialog.addEventListener('click', (e) => {
      const on = e.target instanceof Element ? e.target : null;
      if (!on) return;
      if (on === this.refs.quickCaptureDialog) {
        this.refs.quickCaptureDialog.close();
        return;
      }
      const tokBtn = on.closest<HTMLElement>('[data-qc-token]');
      if (tokBtn) {
        e.preventDefault();
        const input = this.refs.quickCaptureDialog.querySelector<HTMLInputElement>('#qc-input');
        if (input) {
          this.insertTokenIntoInput(input, tokBtn.dataset.qcToken ?? '', '');
          const res = computeLineChips({
            raw: input.value,
            isNew: true,
            today: this.store.getClock().today(),
            soon: this.store.settings().soon,
            defaultTags: this.defaultTagsFromQuery(),
            contextTask: this.contextTaskForStep(),
          });
          updateQuickCaptureChips(this.refs.quickCaptureDialog, res.chips);
        }
      }
    });

    // 6) Settings modal events (dials, palette, file restore, keyboard arrows)
    this.refs.settingsDialog.addEventListener('click', (e) => {
      const on = e.target instanceof Element ? e.target : null;
      if (!on) return;
      if (on === this.refs.settingsDialog) {
        this.refs.settingsDialog.close();
        return;
      }
      const setBtn = on.closest<HTMLElement>('[data-set][data-val]');
      if (setBtn) {
        e.preventDefault();
        this.setSettingValue(
          setBtn.dataset.set as SettingKey,
          setBtn.dataset.val ?? '',
        );
        return;
      }
      const faceBtn = on.closest<HTMLElement>('[data-dial-step]');
      if (faceBtn) {
        e.preventDefault();
        const key = faceBtn.dataset.dialStep as SettingKey;
        const card = faceBtn.closest<HTMLElement>('[data-dial]');
        const stops = (card?.dataset.stops ?? '').split(',').map(Number).filter(Number.isFinite);
        if (stops.length === 0) return;
        const cur = Number(card?.dataset.idx ?? 0);
        const next = (cur + 1) % stops.length;
        this.setSettingValue(key, String(stops[next]!));
      }
    });

    this.refs.settingsDialog.addEventListener('keydown', (e) => {
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
      const card =
        e.target instanceof Element ? e.target.closest<HTMLElement>('[data-dial]') : null;
      if (!card) return;
      e.preventDefault();
      const stops = (card.dataset.stops ?? '').split(',').map(Number).filter(Number.isFinite);
      const cur = Number(card.dataset.idx ?? 0);
      const step = e.key === 'ArrowRight' ? 1 : -1;
      const next = Math.max(0, Math.min(stops.length - 1, cur + step));
      if (next !== cur) {
        this.setSettingValue(card.dataset.dial as SettingKey, String(stops[next]!));
      }
    });

    this.refs.settingsDialog.addEventListener('change', (e) => {
      const target = e.target;
      if (!(target instanceof HTMLInputElement) || target.id !== 'restore-file-input') return;
      const file = target.files?.[0];
      target.value = '';
      if (file) {
        void this.restoreBackupV2File(file);
      }
    });

    // 7) Global delegated clicks
    document.addEventListener('click', (e) => {
      const on = e.target instanceof Element ? e.target : null;
      if (!on) return;

      const row = on.closest<HTMLElement>('[data-key]');
      if (row && row.dataset.key && row.dataset.key !== this.cursor) {
        this.setCursor(row.dataset.key, false);
      }

      const closeEl = on.closest('[data-close]');
      if (closeEl) {
        closeEl.closest('dialog')?.close();
        return;
      }

      const doer = on.closest<HTMLElement>('[data-do]');
      if (doer) {
        e.preventDefault();
        const op = doer.dataset.do ?? '';
        if (e.detail > 1 && op === 'done') return;
        this.handleDoClick(op);
        return;
      }

      const jump = on.closest<HTMLElement>('[data-jump]');
      if (jump && jump.dataset.jump) {
        e.preventDefault();
        this.jumpToTask(jump.dataset.jump);
        return;
      }

      const pickEl = on.closest<HTMLElement>('[data-pick]');
      if (pickEl && pickEl.dataset.pick) {
        e.preventDefault();
        const parsed = tryParseDay(pickEl.dataset.pick);
        if (parsed) this.pickDay(parsed);
        return;
      }

      const tagEl = on.closest<HTMLElement>('[data-tag]');
      if (tagEl && tagEl.dataset.tag) {
        e.preventDefault();
        this.toggleTagFilter(tagEl.dataset.tag);
        return;
      }

      const sayEl = on.closest<HTMLElement>('[data-say]');
      if (sayEl && (sayEl.dataset.say === 'new' || sayEl.dataset.say === 'find')) {
        e.preventDefault();
        this.swapBar(sayEl.dataset.say);
        return;
      }

      const closeSayEl = on.closest('[data-say-close]');
      if (closeSayEl) {
        e.preventDefault();
        this.shutBar();
        return;
      }

      const cmdEl = on.closest<HTMLElement>('[data-cmd]');
      if (cmdEl && cmdEl.dataset.cmd) {
        e.preventDefault();
        const cmd = COMMANDS.find((c) => c.id === cmdEl.dataset.cmd);
        if (cmd) {
          this.leaveBar();
          this.runAction(cmd.id);
        }
        return;
      }

      const hintEl = on.closest<HTMLElement>('[data-insert]');
      if (hintEl && this.barMode) {
        e.preventDefault();
        this.insertTokenIntoInput(
          this.refs.sayBox,
          hintEl.dataset.insert ?? '',
          hintEl.dataset.replace ?? '',
        );
        this.redrawCommandBar();
        return;
      }

      const logBefore = on.closest<HTMLElement>('[data-log-before]');
      if (logBefore && logBefore.dataset.logBefore) {
        e.preventDefault();
        this.openLogView(logBefore.dataset.logBefore);
        return;
      }

      const logLatest = on.closest('[data-log-latest]');
      if (logLatest) {
        e.preventDefault();
        this.openLogView(null);
        return;
      }

      const logJump = on.closest<HTMLElement>('[data-log-jump]');
      if (logJump && logJump.dataset.logJump) {
        e.preventDefault();
        this.closeLogView(logJump.dataset.logJump);
      }
    });
  }

  private handleDoClick(op: string): void {
    switch (op) {
      case 'earlier':
        this.span -= 1;
        this.rerenderDesk({ stay: true });
        return;
      case 'later':
        this.span += 1;
        this.rerenderDesk({ stay: true });
        return;
      case 'clear':
        this.refs.sayBox.value = '';
        this.setQuery('');
        return;
      case 'fold': {
        const c = this.currentFocus();
        if (!c) return;
        if (this.openSteps.has(c.taskId)) this.openSteps.delete(c.taskId);
        else this.openSteps.add(c.taskId);
        if (c.isStep) this.setCursor(`t:${c.taskId}`, false);
        this.rerenderDesk({ stay: true });
        return;
      }
      case 'quick-capture':
        this.openQuickCapture();
        return;
      case 'mobile-cal':
        this.refs.right.scrollIntoView({ behavior: 'smooth', block: 'start' });
        return;
      case 'log-back':
        this.closeLogView();
        return;
      case 'reset-demo':
        this.resetDemo();
        return;
      case 'defaults': {
        const res = this.store.resetSettings(this.opSource);
        this.persistOps(res.ops);
        this.rerenderDesk({ stay: true });
        this.settingsFeedback = { text: 'Settings restored to defaults.' };
        void this.refreshSettingsModal();
        return;
      }
      case 'sync-gen-key': {
        void (async () => {
          const dlg = this.refs.settingsDialog;
          const relayInput = dlg.querySelector<HTMLInputElement>('#sync-relay-url');
          const tokenInput = dlg.querySelector<HTMLInputElement>('#sync-token');
          if (relayInput) this.savedRelayUrl = relayInput.value.trim();
          if (tokenInput) this.savedSyncToken = tokenInput.value.trim();

          const phrase = await formatRecoveryKey(generateSyncKey());
          this.savedRecoveryKeyPhrase = phrase;
          this.settingsFeedback = {
            text: 'Generated new Recovery Key. Save it offline, then click Save & Sync.',
          };
          await this.refreshSettingsModal();
        })();
        return;
      }
      case 'sync-copy-key': {
        const input = this.refs.settingsDialog.querySelector<HTMLInputElement>(
          '#sync-recovery-key',
        );
        const phrase = (input?.value ?? this.savedRecoveryKeyPhrase).trim();
        if (!phrase) return;
        void navigator.clipboard
          .writeText(phrase)
          .then(() => {
            this.settingsFeedback = { text: 'Recovery Key copied to clipboard.' };
            return this.refreshSettingsModal();
          })
          .catch(() => {
            this.settingsFeedback = { text: 'Could not access clipboard.', isError: true };
            return this.refreshSettingsModal();
          });
        return;
      }
      case 'sync-save':
        void this.saveSyncSettingsFromDialog();
        return;
      case 'sync-now':
        if (this.syncClient) {
          void this.syncClient.syncNow().then(() => {
            this.settingsFeedback = { text: 'Sync checked.' };
            return this.refreshSettingsModal();
          });
        }
        return;
      case 'sync-resync':
        if (this.syncClient) {
          void this.syncClient.resetCursorAndResync().then(() => {
            this.rerenderCurrentView({ stay: true });
            this.settingsFeedback = { text: 'Full resync from sequence 0 complete.' };
            return this.refreshSettingsModal();
          });
        }
        return;
      case 'sync-disconnect':
        void this.disconnectSync();
        return;
      case 'backup-export':
        this.downloadBackupV2();
        return;
      case 'backup-restore-pick': {
        const fileInput = this.refs.settingsDialog.querySelector<HTMLInputElement>(
          '#restore-file-input',
        );
        fileInput?.click();
        return;
      }
      case 'copy-report':
        void this.copyDiagnosticReport();
        return;
      default:
        this.runAction(op as ActionId);
    }
  }
}

// MARK: - Bootstrap

async function bootstrap(): Promise<void> {
  const root = document.getElementById('app');
  if (!root) return;

  const isDemo = isDemoLaunch();
  const refs = mountAppShell(root, isDemo);

  if (isDemo) {
    const storage = new MemoryStorageBackend();
    const store = seedDemoStore(new SystemClock());
    await storage.appendOps(store.allOps(), false);
    new MonoApp({
      isDemo: true,
      refs,
      storage,
      store,
      savedRelayUrl: '',
      savedSyncToken: '',
      savedRecoveryKeyPhrase: '',
      initialSyncConfig: null,
    });
    return;
  }

  // Production local-first IndexedDB + optional E2EE Sync + offline Service Worker
  void requestPersistentStorage();

  const storage = await openMonoStorage('mono');
  let deviceId = await storage.getMeta(META_DEVICE_ID);
  if (!deviceId) {
    deviceId = randomDeviceId();
    await storage.setMeta(META_DEVICE_ID, deviceId);
  }

  const [initialOps, relayUrlMeta, tokenMeta, keyMeta] = await Promise.all([
    storage.loadAllOps(),
    storage.getMeta(META_SYNC_RELAY_URL),
    storage.getMeta(META_SYNC_TOKEN),
    storage.getMeta(META_SYNC_RECOVERY_KEY),
  ]);

  const store = new MonoStore({
    clock: new SystemClock(),
    deviceId,
    initialOps,
  });

  const savedRelayUrl = relayUrlMeta ?? '';
  const savedSyncToken = tokenMeta ?? '';
  const savedRecoveryKeyPhrase = keyMeta ?? '';

  let initialSyncConfig: SyncConfig | null = null;
  if (savedSyncToken && savedRecoveryKeyPhrase) {
    try {
      const syncKey = await parseRecoveryKey(savedRecoveryKeyPhrase);
      initialSyncConfig = {
        relayUrl: savedRelayUrl,
        syncToken: savedSyncToken,
        syncKey,
      };
    } catch {
      // Stored key could not be parsed; user can re-enter in Settings.
      initialSyncConfig = null;
    }
  }

  new MonoApp({
    isDemo: false,
    refs,
    storage,
    store,
    savedRelayUrl,
    savedSyncToken,
    savedRecoveryKeyPhrase,
    initialSyncConfig,
  });

  // Register offline Service Worker in production builds
  if ('serviceWorker' in navigator && !import.meta.env.DEV) {
    void navigator.serviceWorker.register('/sw.js').catch(() => undefined);
  }
}

void bootstrap();
