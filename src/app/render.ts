/**
 * XSS-safe DOM rendering for mono's Mac & iPhone PWA.
 * Every user string (task text, steps, tags, search queries, audit entries)
 * is inserted strictly via `textContent` / `setAttribute` — never `innerHTML`.
 */

import { type LocalDay, dayParts, diffDays } from '../core/clock.js';
import type { DoctorCheck } from '../core/diagnostics.js';
import {
  type Palette,
  SETTING_STOPS,
  type SettingKey,
  type Settings,
  type Task,
  type TaskRow,
} from '../core/tasks/model.js';
import { readDue, readLine } from '../core/tasks/line.js';
import { shortPhraseRepeat } from '../core/tasks/repeat.js';
import type { MonoStore } from '../core/tasks/store.js';
import {
  type AuditPage,
  type BubbleSection,
  type CalDay,
  type CalWeek,
  type CalendarGrid,
  buildAuditLog,
  buildBubbledUp,
  buildCalendar,
  buildDayView,
  buildRemarks,
  partitionTasks,
  sayDay,
  sayIn,
  sayLong,
  taskRows,
} from '../core/tasks/views.js';
import type { SyncStatus } from '../storage/sync.js';
import { type CommandSpec, matchCommands } from './keyboard.js';

// MARK: - Safe DOM Helpers

type Child = Node | string | number | null | undefined | false;

export function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  props?: Record<string, string | boolean | null | undefined>,
  ...kids: Array<Child | Child[]>
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (props) {
    for (const [key, value] of Object.entries(props)) {
      if (value == null || value === false) continue;
      if (key === 'class') {
        node.className = String(value);
      } else if (key === 'text') {
        node.textContent = String(value);
      } else if (value === true) {
        node.setAttribute(key, '');
      } else {
        node.setAttribute(key, value);
      }
    }
  }
  appendKids(node, kids);
  return node;
}

function svgEl(
  tag: string,
  attrs?: Record<string, string | number>,
  ...kids: Node[]
): SVGElement {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  if (attrs) {
    for (const [key, value] of Object.entries(attrs)) {
      node.setAttribute(key, String(value));
    }
  }
  for (const kid of kids) {
    node.appendChild(kid);
  }
  return node;
}

function appendKids(parent: Node, kids: Array<Child | Child[]>): void {
  for (const kid of kids) {
    if (kid == null || kid === false) continue;
    if (Array.isArray(kid)) {
      appendKids(parent, kid);
    } else if (kid instanceof Node) {
      parent.appendChild(kid);
    } else {
      parent.appendChild(document.createTextNode(String(kid)));
    }
  }
}

export function fill(node: Element | null, ...kids: Array<Child | Child[]>): void {
  if (!node) return;
  node.replaceChildren();
  appendKids(node, kids);
}

function plural(n: number, word: string): string {
  return `${n} ${word}${n === 1 ? '' : 's'}`;
}

function formatHHMM(date: Date): string {
  const h = String(date.getHours()).padStart(2, '0');
  const m = String(date.getMinutes()).padStart(2, '0');
  return `${h}:${m}`;
}

// MARK: - Command Bar Constants & Types

export type BarModeKind = 'new' | 'find' | 'keys' | 'due' | 'step' | 'edit';

export interface BarModeState {
  kind: BarModeKind;
  key: string | null;
  taskId: string | null;
  stepId: string | null;
  label: string;
  wasFind: string;
}

export const BAR_IDLE_PLACEHOLDER = 'Find or add a task…';

export const BAR_PLACEHOLDERS: Readonly<Record<BarModeKind, string>> = {
  new: 'Goes to Maybe, or: Book flights >12 mar #travel',
  find: 'words, #tags, * for golden tickets, or > for commands',
  keys: '> search shortcuts & actions (Enter runs)',
  edit: 'The line',
  due: 'fri, +3, 12 jan, 20260315, maybe, clear',
  step: 'A step',
};

const BAR_TITLES: Readonly<Record<'edit' | 'due' | 'step', string>> = {
  edit: 'Edit',
  due: 'Deadline',
  step: 'A step of',
};

const SYNTAX_PARTS = [
  { id: 'text', token: 'Renew the passport', role: 'task', cls: 'syn-text' },
  { id: 'tag', token: '#personal', role: 'tag', cls: 'syn-tag' },
  { id: 'hard', token: '>12 mar', role: 'deadline', cls: 'syn-hard' },
  { id: 'every', token: 'every year', role: 'repeat', cls: 'syn-every' },
] as const;

const SYNTAX_NOTES = [
  { id: 'prefix', head: 'PREFIX', body: '- text adds a step · x text logs done today', onlyNew: true },
  { id: 'place', head: 'PLACE', body: 'default is Maybe · add >today to put straight into Today', onlyNew: false },
  { id: 'days', head: 'DATES', body: 'today · tomorrow · fri · +3 · 2w · 12 jan · 20260315 · eom', onlyNew: false },
  {
    id: 'repeat',
    head: 'REPEAT',
    body: 'every day · every week · every 2 weeks · every fri · every month on the 15th · every year',
    onlyNew: false,
  },
] as const;

interface DialSpec {
  readonly key: Exclude<SettingKey, 'palette'>;
  readonly name: string;
  readonly unit: string;
  readonly shortUnit: string;
  readonly stops: readonly number[];
}

const DIALS: readonly DialSpec[] = [
  {
    key: 'full',
    name: "Today's focus",
    unit: 'soft limit',
    shortUnit: '',
    stops: SETTING_STOPS.full.stops,
  },
  {
    key: 'life',
    name: 'Drift to Maybe',
    unit: 'opened days',
    shortUnit: 'd',
    stops: SETTING_STOPS.life.stops,
  },
  {
    key: 'soon',
    name: 'Bubble deadlines',
    unit: 'days ahead',
    shortUnit: 'd',
    stops: SETTING_STOPS.soon.stops,
  },
];

// MARK: - Shell & DOM References

export interface AppShellRefs {
  root: HTMLElement;
  demoBanner: HTMLElement;
  topBar: HTMLElement;
  syncPill: HTMLButtonElement;
  sayBar: HTMLElement;
  sayForm: HTMLFormElement;
  sayBox: HTMLInputElement;
  sayPanel: HTMLElement;
  sayHead: HTMLElement;
  sayReads: HTMLElement;
  sayLiveHints: HTMLElement;
  saySyntax: HTMLElement;
  desk: HTMLElement;
  left: HTMLElement;
  stream: HTMLElement;
  right: HTMLElement;
  logView: HTMLElement;
  mobileDock: HTMLElement;
  toast: HTMLElement;
  settingsDialog: HTMLDialogElement;
  quickCaptureDialog: HTMLDialogElement;
}

export function mountAppShell(root: HTMLElement, isDemo: boolean): AppShellRefs {
  const demoBanner = el(
    'div',
    { id: 'demo-banner', class: 'demo-banner', hidden: !isDemo },
    el('strong', { text: 'Demo mode' }),
    el('span', { text: 'invented data · sync disabled' }),
    el('button', {
      type: 'button',
      class: 'btn',
      'data-variant': 'outline',
      'data-size': 'xs',
      'data-do': 'reset-demo',
      text: 'Reset demo',
    }),
  );

  const syncPill = el(
    'button',
    {
      id: 'sync-pill',
      type: 'button',
      class: 'sync-pill',
      'data-state': 'disabled',
      'data-do': 'settings',
      title: 'Sync status & settings',
    },
    el('span', { class: 'sync-dot', 'aria-hidden': 'true' }),
    el('span', { class: 'sync-label', text: isDemo ? 'demo' : 'local' }),
  );

  const sayBox = el('input', {
    id: 'say-box',
    class: 'input',
    name: 'line',
    type: 'text',
    placeholder: BAR_IDLE_PLACEHOLDER,
    autocomplete: 'off',
    spellcheck: 'false',
    'aria-label': 'Find, or write a line',
  });

  const sayForm = el(
    'form',
    { id: 'say-form', autocomplete: 'off' },
    sayBox,
    el(
      'span',
      { class: 'say-hints', 'aria-hidden': 'true' },
      el('kbd', { class: 'kbd', text: '/' }),
      ' find ',
      el('kbd', { class: 'kbd', text: 'n' }),
      ' new ',
      el('kbd', { class: 'kbd', text: '>' }),
      ' keys',
    ),
    el('button', {
      type: 'button',
      class: 'btn mobile-new',
      'data-size': 'sm',
      'data-do': 'quick-capture',
      text: '+ New',
    }),
  );

  const sayHead = el('div', { id: 'say-head' });
  const sayReads = el('div', { id: 'say-reads', role: 'status' });
  const sayLiveHints = el('div', { id: 'say-live-hints', hidden: true });
  const saySyntax = el('div', { id: 'say-syntax', hidden: true });

  const sayPanel = el(
    'div',
    { id: 'say-panel', class: 'card', hidden: true },
    sayHead,
    sayReads,
    sayLiveHints,
    saySyntax,
  );

  const sayBar = el('div', { id: 'say', class: 'say' }, sayForm, sayPanel);

  const topBar = el(
    'header',
    { class: 'bar' },
    el(
      'div',
      { class: 'brand' },
      el('button', { type: 'button', class: 'name', 'data-do': 'home', text: 'mono' }),
      syncPill,
    ),
    sayBar,
    el(
      'div',
      { class: 'tools' },
      el('button', {
        type: 'button',
        class: 'btn mobile-cal-btn',
        'data-variant': 'ghost',
        'data-size': 'sm',
        'data-do': 'mobile-cal',
        text: 'cal',
      }),
      el(
        'button',
        { type: 'button', class: 'btn', 'data-variant': 'ghost', 'data-size': 'sm', 'data-do': 'keys' },
        el('kbd', { class: 'kbd', text: '?' }),
        ' keys',
      ),
      el(
        'button',
        { type: 'button', class: 'btn', 'data-variant': 'ghost', 'data-size': 'sm', 'data-do': 'settings' },
        el('kbd', { class: 'kbd', text: '.' }),
        ' settings',
      ),
      el(
        'button',
        { type: 'button', class: 'btn', 'data-variant': 'ghost', 'data-size': 'sm', 'data-do': 'log' },
        el('kbd', { class: 'kbd', text: 'L' }),
        ' log',
      ),
    ),
  );

  const left = el('aside', { id: 'left', 'aria-label': 'Bubbled up' });
  const stream = el('main', { id: 'stream', tabindex: '-1' });
  const right = el('aside', { id: 'right', 'aria-label': 'The days' });
  const desk = el('div', { id: 'desk', class: 'desk' }, left, stream, right);

  const logView = el('div', { id: 'log-view', hidden: true });

  const mobileDock = el(
    'nav',
    { id: 'mobile-dock', class: 'mobile-dock', 'aria-label': 'Task actions' },
    el('button', { type: 'button', class: 'dock-btn', 'data-dock-place': '1', 'data-do': 'today', text: 'Today' }),
    el('button', { type: 'button', class: 'dock-btn', 'data-dock-golden': '1', 'data-do': 'golden', text: '★ Gold' }),
    el('button', { type: 'button', class: 'dock-btn', 'data-do': 'due', text: 'Date' }),
    el('button', { type: 'button', class: 'dock-btn', 'data-do': 'step', text: 'Step' }),
    el('button', { type: 'button', class: 'dock-btn', 'data-do': 'edit', text: 'Edit' }),
  );

  const toast = el('div', { id: 'toast', class: 'mono-toast', role: 'status', hidden: true });

  const settingsDialog = el('dialog', {
    id: 'settings',
    class: 'mono-dialog',
    'aria-labelledby': 'settings-title',
  });

  const quickCaptureDialog = el('dialog', {
    id: 'quick-capture',
    class: 'mono-dialog qc-dialog',
    'aria-labelledby': 'qc-title',
  });

  fill(
    root,
    demoBanner,
    topBar,
    desk,
    logView,
    mobileDock,
    toast,
    settingsDialog,
    quickCaptureDialog,
  );

  return {
    root,
    demoBanner,
    topBar,
    syncPill,
    sayBar,
    sayForm,
    sayBox,
    sayPanel,
    sayHead,
    sayReads,
    sayLiveHints,
    saySyntax,
    desk,
    left,
    stream,
    right,
    logView,
    mobileDock,
    toast,
    settingsDialog,
    quickCaptureDialog,
  };
}

// MARK: - Palette & Passive Sync Indicator

export function applyPalette(palette: Palette): void {
  document.documentElement.setAttribute('data-palette', palette);
  const themeMeta = document.querySelector('meta[name="theme-color"]');
  if (themeMeta) {
    themeMeta.setAttribute('content', palette === 'gruvbox' ? '#282828' : '#2e3440');
  }
}

export function renderSyncIndicator(
  pill: HTMLButtonElement,
  status: SyncStatus,
  isDemo: boolean,
): void {
  const labelEl = pill.querySelector('.sync-label');
  if (isDemo) {
    pill.dataset.state = 'disabled';
    if (labelEl) labelEl.textContent = 'demo';
    pill.title = 'Demo mode (sync disabled)';
    return;
  }

  pill.dataset.state = status.state;
  let text = 'local';
  let title = 'Local only (configure sync in Settings)';

  switch (status.state) {
    case 'disabled':
      text = 'local';
      title = 'Sync not configured — click to open Settings';
      break;
    case 'syncing':
      text = 'syncing…';
      title = 'Syncing encrypted batches…';
      break;
    case 'offline':
      text = status.pendingCount > 0 ? `offline (${status.pendingCount})` : 'offline';
      title = 'Offline — changes are saved locally and will sync on reconnect';
      break;
    case 'error':
      text = status.issue === 'missing_key'
        ? 'key needed'
        : status.issue === 'auth_failed'
          ? 'auth error'
          : status.issue === 'newer_format'
            ? 'update app'
            : 'sync error';
      title = `Sync issue (${status.issue ?? 'unknown'}) — click to open Settings`;
      break;
    case 'idle':
      if (status.deferredCount > 0) {
        text = `deferred (${status.deferredCount})`;
        title = `${status.deferredCount} deferred encrypted batch(es) waiting`;
      } else if (status.pendingCount > 0) {
        text = `pending (${status.pendingCount})`;
        title = `${status.pendingCount} local op(s) queued to sync`;
      } else {
        text = 'synced';
        title = status.lastSyncAt
          ? `Encrypted sync up to date (${status.lastSyncAt})`
          : 'Encrypted sync ready';
      }
      break;
  }

  if (labelEl) labelEl.textContent = text;
  pill.title = title;
}

// MARK: - Desk Rendering (Bubbled Up + Stream + 3-Week Calendar)

export interface DeskRenderState {
  store: MonoStore;
  query: string;
  pick: LocalDay | null;
  span: number;
  ghost: LocalDay | null;
  openSteps: ReadonlySet<string>;
}

export function renderDesk(refs: AppShellRefs, state: DeskRenderState): void {
  const { store, query, pick, span, ghost, openSteps } = state;
  const today = store.getClock().today();
  const settings = store.settings();
  const allTasks = store.allTasks(false);
  const seenDays = store.seenDays();
  const movedCounts = store.movedCounts();

  applyPalette(settings.palette);

  // 1) Left rail: Bubbled up
  const bubbles = buildBubbledUp(allTasks, today, seenDays, settings, query);
  fill(refs.left, renderBubbledUp(bubbles, query));

  // 2) Centre stream: Day view OR Today / Done today / Maybe / Past
  fill(
    refs.stream,
    renderStreamSheet({
      allTasks,
      today,
      seenDays,
      movedCounts,
      settings,
      query,
      pick,
      openSteps,
    }),
  );

  // 3) Right rail: 3-week calendar
  const cal = buildCalendar(allTasks, today, { span, pick, query });
  fill(refs.right, renderCalendar(cal, ghost));
}

function bubbleKind(title: string): { kind: string; short: string } {
  if (title === 'Deadlines') return { kind: 'hard', short: 'Deadline' };
  if (title === 'Leaving for maybe') return { kind: 'leaving', short: 'Leaving' };
  if (title === 'Went to maybe by itself') return { kind: 'gone', short: 'To maybe' };
  return { kind: 'came', short: 'Today' };
}

function renderBubbledUp(sections: readonly BubbleSection[], query: string): HTMLElement {
  const kids: Child[] = [el('h2', { text: 'Bubbled up' })];

  if (sections.length === 0) {
    kids.push(
      el('p', {
        class: 'quiet-note',
        text: query ? 'Nothing among what is showing.' : 'Nothing is pressing.',
      }),
    );
  } else {
    const groups = sections.map((sec) => {
      const { kind, short } = bubbleKind(sec.title);
      return el(
        'section',
        { class: 'up-group', 'data-kind': kind },
        el('h3', {}, el('span', { class: 'dot', 'aria-hidden': 'true' }), sec.title),
        el(
          'ul',
          {},
          sec.items.map((item) =>
            el(
              'li',
              {},
              el(
                'button',
                {
                  type: 'button',
                  class: 'up-item',
                  'data-kind': kind,
                  'data-jump': `t:${item.task.id}`,
                },
                el(
                  'span',
                  { class: 'up-top' },
                  el('em', { class: 'up-kind', text: short }),
                  el('b', { text: item.says }),
                ),
                el(
                  'span',
                  { class: 'up-title' },
                  el('em', { class: 'bnum', text: String(item.task.num) }),
                  ' ',
                  item.task.text,
                ),
              ),
            ),
          ),
        ),
      );
    });
    kids.push(el('div', { class: 'up-groups' }, groups));
  }

  return el('div', { id: 'bubbled' }, kids);
}

function renderTaskItem(
  row: TaskRow,
  opts: {
    hero: boolean;
    today: LocalDay;
    settings: Settings;
    pick: LocalDay | null;
    openSteps: ReadonlySet<string>;
  },
): HTMLElement {
  const t = row.task;
  const isDone = t.status !== 'open';
  const leftSteps = t.steps.filter((s) => !s.done);
  const doneSteps = t.steps.length - leftSteps.length;
  const pctSteps = t.steps.length > 0 ? Math.floor((doneSteps * 100) / t.steps.length) : 0;
  const remarks = buildRemarks(row, opts.today, opts.settings, opts.pick);
  const showSteps = opts.hero || opts.openSteps.has(t.id);

  const liClasses = ['task'];
  if (opts.hero) liClasses.push('first', 'card');
  if (t.golden && !isDone) liClasses.push('golden');

  const rowClasses = ['row'];
  if (opts.hero) rowClasses.push('hero');
  if (t.golden && !isDone) rowClasses.push('golden-row');
  if (isDone) rowClasses.push('done');

  const buildProgress = (): HTMLElement => {
    const bar = el('span');
    bar.style.width = `${pctSteps}%`;
    return el('span', { class: 'mini-progress', 'aria-hidden': 'true' }, bar);
  };

  const remarkNodes = remarks.map((r) =>
    el('span', { class: `remark ${r.kind}`, text: r.text }),
  );
  const tagNodes = t.tags.map((tag) =>
    el('button', {
      type: 'button',
      class: 'badge tag',
      'data-variant': 'secondary',
      'data-tag': tag,
      text: `#${tag}`,
    }),
  );

  const metaNodes: Child[] = [];
  if (t.steps.length > 0) {
    if (opts.hero) {
      metaNodes.push(
        el(
          'span',
          { class: 'step-pill' },
          buildProgress(),
          el('span', { text: `${doneSteps}/${t.steps.length} steps` }),
        ),
      );
    } else {
      metaNodes.push(
        el(
          'button',
          {
            type: 'button',
            class: 'fold',
            'data-do': 'fold',
            'aria-expanded': String(showSteps),
          },
          buildProgress(),
          el('span', { text: `${doneSteps}/${t.steps.length}` }),
        ),
      );
    }
  }
  metaNodes.push(...remarkNodes, ...tagNodes);

  const textLine = el(
    'p',
    { class: 'text' },
    t.golden && !isDone && !opts.hero
      ? el('span', { class: 'golden-star', title: 'Golden ticket', 'aria-label': 'Golden ticket', text: '★ ' })
      : null,
    el('span', { class: 'ink', text: t.text }),
  );

  const bodyKids: Child[] = [textLine];
  if (!opts.hero && t.steps.length > 0 && leftSteps.length > 0 && !isDone) {
    bodyKids.push(el('p', { class: 'next-line', text: `next: ${leftSteps[0]!.text}` }));
  }
  if (opts.hero) {
    bodyKids.push(el('p', { class: 'meta' }, metaNodes));
  }

  const rowEl = el(
    'div',
    {
      class: rowClasses.join(' '),
      'data-row': '1',
      'data-id': t.id,
      'data-key': `t:${t.id}`,
      'data-num': String(t.num),
      'data-done': isDone ? '1' : '0',
      'data-golden': t.golden && !isDone ? '1' : '0',
      'data-place': row.place,
      'data-age': String(row.age),
      'data-due': t.deadline ?? '',
      tabindex: '0',
    },
    el('span', { class: 'num', title: `Task ${t.num}`, text: String(t.num) }),
    el('button', {
      type: 'button',
      class: 'tick',
      'data-do': 'done',
      'aria-pressed': String(isDone),
      'aria-label': isDone ? 'Reopen' : 'Mark done',
    }),
    el('div', { class: 'body' }, bodyKids),
    opts.hero ? null : el('p', { class: 'meta' }, metaNodes),
  );

  const stepsEl =
    t.steps.length > 0
      ? el(
          'ol',
          { class: 'steps', hidden: !showSteps },
          t.steps.map((s) =>
            el(
              'li',
              {
                class: s.done ? 'row step done' : 'row step',
                'data-key': `s:${t.id}:${s.id}`,
                'data-task-id': t.id,
                'data-step-id': s.id,
                'data-done': s.done ? '1' : '0',
                tabindex: '0',
              },
              el('button', {
                type: 'button',
                class: 'tick',
                'data-do': 'done',
                'aria-pressed': String(s.done),
                'aria-label': s.done ? 'Untick' : 'Tick',
              }),
              el('p', { class: 'text' }, el('span', { class: 'ink', text: s.text })),
            ),
          ),
        )
      : null;

  return el(
    'li',
    {
      class: liClasses.join(' '),
      'data-task-id': t.id,
      'data-num': String(t.num),
    },
    opts.hero
      ? el('p', {
          class: t.golden ? 'eyebrow is-golden' : 'eyebrow',
          text: t.golden ? '★ Golden ticket' : 'Up next',
        })
      : null,
    rowEl,
    stepsEl,
  );
}

function renderStreamSheet(opts: {
  allTasks: readonly Task[];
  today: LocalDay;
  seenDays: readonly LocalDay[];
  movedCounts: ReadonlyMap<string, number>;
  settings: Settings;
  query: string;
  pick: LocalDay | null;
  openSteps: ReadonlySet<string>;
}): HTMLElement {
  const { allTasks, today, seenDays, movedCounts, settings, query, pick, openSteps } = opts;
  const kids: Child[] = [];

  if (pick !== null) {
    const dv = buildDayView(allTasks, pick, query);
    const deadlineRows = taskRows(dv.deadlines, today, seenDays, movedCounts);
    const doneRows = taskRows(dv.done, today, seenDays, movedCounts);
    const totalShown = deadlineRows.length + doneRows.length;

    if (query) {
      kids.push(renderQueryBanner(query, totalShown));
    }

    const sectionKids: Child[] = [
      el(
        'h2',
        { class: 'dayhead' },
        el('span', { class: 'd', text: sayLong(pick) }),
        el('span', { class: 'rel', text: sayIn(pick, today) }),
        el('span', { class: 'n', text: totalShown > 0 ? plural(totalShown, 'line') : '' }),
      ),
      el(
        'p',
        { class: 'found' },
        el('span', { text: 'One day, from the map on the right.' }),
        el(
          'button',
          { type: 'button', class: 'btn', 'data-variant': 'ghost', 'data-size': 'xs', 'data-do': 'home' },
          el('kbd', { class: 'kbd', text: 'g' }),
          ' back to today',
        ),
        el(
          'span',
          { class: 'quiet' },
          el('kbd', { class: 'kbd', text: '[' }),
          ' ',
          el('kbd', { class: 'kbd', text: ']' }),
          ' previous / next day',
        ),
      ),
    ];

    if (totalShown === 0) {
      sectionKids.push(el('p', { class: 'quiet-note', text: 'Nothing on this day.' }));
    }
    if (deadlineRows.length > 0) {
      sectionKids.push(
        el('h3', { class: 'subhead', text: 'Deadlines on this day' }),
        el(
          'ol',
          { class: 'rows' },
          deadlineRows.map((row) => renderTaskItem(row, { hero: false, today, settings, pick, openSteps })),
        ),
      );
    }
    if (doneRows.length > 0) {
      sectionKids.push(
        el('h3', { class: 'subhead', text: 'Done' }),
        el(
          'ol',
          { class: 'rows' },
          doneRows.map((row) => renderTaskItem(row, { hero: false, today, settings, pick, openSteps })),
        ),
      );
    }

    kids.push(el('section', { class: 'place place-today', id: 'day' }, sectionKids));
    return el('div', { class: query ? 'daybook finding' : 'daybook' }, kids);
  }

  // Normal Today + Done today + Maybe (+ Past when searching)
  const placed = partitionTasks(allTasks, today, seenDays, query);
  const todayRows = taskRows(placed.today, today, seenDays, movedCounts);
  const doneTodayRows = taskRows(placed.doneToday, today, seenDays, movedCounts);
  const maybeRows = taskRows(placed.maybe, today, seenDays, movedCounts);
  const pastRows = taskRows(placed.past, today, seenDays, movedCounts);
  const totalShown = todayRows.length + doneTodayRows.length + maybeRows.length + pastRows.length;

  if (query) {
    kids.push(renderQueryBanner(query, totalShown));
  }

  const openCount = todayRows.length;
  const doneCount = doneTodayRows.length;
  const much = openCount > settings.full;
  let countSummary = `${openCount} / ${settings.full}`;
  if (much) countSummary += ' · over focus';
  if (doneCount > 0) countSummary += ` · ${doneCount} done`;

  const todayKids: Child[] = [
    el(
      'h2',
      { class: 'dayhead' },
      el('span', { class: 'd', text: 'Today' }),
      el('span', { class: 'rel', text: sayLong(today) }),
      el('span', { class: much ? 'n much' : 'n', text: countSummary }),
    ),
  ];

  if (todayRows.length > 0) {
    todayKids.push(
      el(
        'ol',
        { class: 'rows' },
        todayRows.map((row, idx) =>
          renderTaskItem(row, { hero: idx === 0, today, settings, pick: null, openSteps }),
        ),
      ),
    );
  } else {
    todayKids.push(
      query
        ? el('p', { class: 'clear', text: 'Nothing in Today fits.' })
        : el(
            'p',
            { class: 'clear' },
            'Nothing in Today yet. Press ',
            el('kbd', { class: 'kbd', text: 't' }),
            ' on a task in Maybe to plan your day.',
          ),
    );
  }

  if (doneTodayRows.length > 0) {
    todayKids.push(
      el('h3', { class: 'subhead', text: 'Done today' }),
      el(
        'ol',
        { class: 'rows' },
        doneTodayRows.map((row) =>
          renderTaskItem(row, { hero: false, today, settings, pick: null, openSteps }),
        ),
      ),
    );
  }

  kids.push(el('section', { class: 'place place-today', id: 'today' }, todayKids));

  if (!query || maybeRows.length > 0) {
    const maybeKids: Child[] = [
      el(
        'h3',
        { class: 'dayhead' },
        el('span', { class: 'd', text: 'Maybe' }),
        el(
          'span',
          { class: 'rel' },
          'everything else · ',
          el('kbd', { class: 'kbd', text: 't' }),
          ' pulls into Today · ',
          el('kbd', { class: 'kbd', text: 'T' }),
          ' golden ticket',
        ),
        el('span', { class: 'n', text: maybeRows.length > 0 ? plural(maybeRows.length, 'line') : '' }),
      ),
    ];

    if (maybeRows.length > 0) {
      maybeKids.push(
        el(
          'ol',
          { class: 'rows' },
          maybeRows.map((row) =>
            renderTaskItem(row, { hero: false, today, settings, pick: null, openSteps }),
          ),
        ),
      );
    } else {
      maybeKids.push(el('p', { class: 'quiet-note', text: 'Nothing is waiting here.' }));
    }

    kids.push(el('section', { class: 'place maybe', id: 'maybe' }, maybeKids));
  }

  if (pastRows.length > 0) {
    kids.push(
      el(
        'section',
        { class: 'place past', id: 'past' },
        el(
          'h3',
          { class: 'dayhead' },
          el('span', { class: 'd', text: 'Done earlier' }),
          el('span', { class: 'rel', text: 'shown because it was found' }),
          el('span', { class: 'n', text: plural(pastRows.length, 'line') }),
        ),
        el(
          'ol',
          { class: 'rows' },
          pastRows.map((row) =>
            renderTaskItem(row, { hero: false, today, settings, pick: null, openSteps }),
          ),
        ),
      ),
    );
  }

  return el('div', { class: query ? 'daybook finding' : 'daybook' }, kids);
}

function renderQueryBanner(query: string, totalShown: number): HTMLElement {
  return el(
    'p',
    { class: 'found' },
    el('span', {}, 'Showing only ', el('b', { text: query }), ` · ${plural(totalShown, 'line')}`),
    el(
      'button',
      { type: 'button', class: 'btn', 'data-variant': 'ghost', 'data-size': 'xs', 'data-do': 'clear' },
      el('kbd', { class: 'kbd', text: 'Esc' }),
      ' show everything',
    ),
  );
}

function renderThinWeek(week: CalWeek, ghost: LocalDay | null): HTMLElement[] {
  const heading = el(
    'p',
    { class: week.isCurrent ? 'wk now' : 'wk' },
    el('b', { text: week.title }),
    ` ${week.rangeText}`,
  );
  const cells = week.days.map((c: CalDay) => {
    const cls = ['cell', `l${c.level}`];
    if (c.isToday) cls.push('is-today');
    if (c.picked) cls.push('picked');
    if (ghost && c.iso === ghost) cls.push('ghost');
    return el('button', {
      type: 'button',
      class: cls.join(' '),
      'data-pick': c.iso,
      'aria-label': c.label,
      title: c.label,
      text: c.hardCount > 0 ? '◆' : '',
    });
  });
  return [heading, el('div', { class: 'days thin' }, cells)];
}

function renderTallWeek(week: CalWeek, ghost: LocalDay | null): HTMLElement[] {
  const heading = el(
    'p',
    { class: week.isCurrent ? 'wk now' : 'wk' },
    el('b', { text: week.title }),
    ` ${week.rangeText}`,
  );
  const cells = week.days.map((c: CalDay) => {
    const cls = ['cell', 'col'];
    if (c.isToday) cls.push('is-today');
    if (c.picked) cls.push('picked');
    if (ghost && c.iso === ghost) cls.push('ghost');

    const restBar = el('i', { class: 'rest' });
    restBar.style.flexGrow = String(c.restGrow);
    const openBar = el('i', { class: 'open' });
    openBar.style.flexGrow = String(c.openCount);
    const doneBar = el('i', { class: 'done' });
    doneBar.style.flexGrow = String(c.doneCount);

    return el(
      'button',
      {
        type: 'button',
        class: cls.join(' '),
        'data-pick': c.iso,
        'aria-label': c.label,
        title: c.label,
      },
      el('span', { class: 'date', text: String(c.number) }),
      el('span', { class: 'mark', text: c.hardCount > 0 ? '◆' : '' }),
      el('span', { class: 'fill' }, restBar, openBar, doneBar),
    );
  });
  return [heading, el('div', { class: 'days tall' }, cells)];
}

function renderCalendar(cal: CalendarGrid, ghost: LocalDay | null): HTMLElement {
  return el(
    'div',
    { id: 'cal' },
    el(
      'div',
      { class: 'cal-head' },
      el('span', { class: 'mon', text: 'Days' }),
      el('button', {
        type: 'button',
        class: 'btn cal-nav',
        'data-variant': 'ghost',
        'data-size': 'xs',
        'data-do': 'earlier',
        'aria-label': 'A week earlier',
        text: '‹',
      }),
      el('button', {
        type: 'button',
        class: 'btn cal-nav',
        'data-variant': 'outline',
        'data-size': 'xs',
        'data-do': 'home',
        text: 'today',
      }),
      el('button', {
        type: 'button',
        class: 'btn cal-nav',
        'data-variant': 'ghost',
        'data-size': 'xs',
        'data-do': 'later',
        'aria-label': 'A week later',
        text: '›',
      }),
    ),
    el(
      'div',
      { class: 'days names' },
      cal.weekdayLetters.map((letter) => el('span', { class: 'wd', text: letter })),
    ),
    ...renderThinWeek(cal.prevWeek, ghost),
    ...renderTallWeek(cal.tallWeek, ghost),
    ...renderThinWeek(cal.nextWeek, ghost),
    el(
      'p',
      { class: 'legend' },
      el('span', {}, el('i', { class: 'swatch done' }), 'done'),
      el('span', {}, el('i', { class: 'swatch open' }), 'open'),
      el('span', {}, el('i', { class: 'swatch-mark', text: '◆' }), 'deadline'),
    ),
  );
}

// MARK: - Live Parsing Chips (Shared by Command Bar & Mobile Quick Capture)

export type ChipItem = readonly [text: string, kind: 'chip' | 'chip red' | 'quiet' | 'bad'];

export function computeLineChips(opts: {
  raw: string;
  isNew: boolean;
  today: LocalDay;
  soon: number;
  defaultTags: readonly string[];
  contextTask: Task | null;
}): { chips: ChipItem[]; ghost: LocalDay | null } {
  const { raw, isNew, today, soon, defaultTags, contextTask } = opts;
  const v = raw.trim();
  if (!v) {
    return {
      chips: isNew
        ? [['Goes to Maybe. Add >today for Today, or >date for a deadline.', 'quiet']]
        : [['An empty line removes the task.', 'bad']],
      ghost: null,
    };
  }

  if (isNew && /^-\s+\S/.test(v)) {
    return {
      chips: contextTask
        ? [['a step of', 'quiet'], [`${contextTask.num} ${contextTask.text}`, 'chip']]
        : [['There is no task to give a step to.', 'bad']],
      ghost: null,
    };
  }

  const logged = isNew && /^x\s+\S/i.test(v);
  const parsed = readLine(logged ? v.replace(/^x\s+/i, '') : v, today);
  const ghost = !logged && parsed.deadline ? parsed.deadline : null;
  const arrived = Boolean(parsed.deadline && parsed.deadline <= today);
  const inToday = !logged && (parsed.in_today || arrived);
  const placeChip = logged ? 'done today' : inToday ? 'today' : 'maybe';
  const shownTags = parsed.tags.length > 0 ? parsed.tags : isNew ? [...defaultTags] : [];

  const chips: ChipItem[] = [];
  if (parsed.text) {
    chips.push([placeChip, 'chip']);
  } else {
    chips.push([isNew ? 'A line needs some words.' : 'An empty line removes the task.', 'bad']);
  }

  if (parsed.deadline) {
    const delta = diffDays(today, parsed.deadline);
    const dlLabel =
      delta < 0
        ? `deadline passed ${sayIn(parsed.deadline, today)}`
        : `deadline ${sayDay(parsed.deadline, today)}`;
    chips.push([dlLabel, delta <= soon ? 'chip red' : 'chip']);
  }

  if (parsed.repeat) {
    chips.push([shortPhraseRepeat(parsed.repeat), 'chip']);
  }

  for (const tag of shownTags) {
    chips.push([`#${tag}`, 'chip']);
  }
  for (const bad of parsed.unread) {
    chips.push([`did not read ${bad}`, 'bad']);
  }

  return { chips, ghost };
}

export function computeDueChips(opts: {
  raw: string;
  today: LocalDay;
  soon: number;
  allTasks: readonly Task[];
  excludeTaskId: string | null;
}): { chips: ChipItem[]; ghost: LocalDay | null } {
  const { raw, today, soon, allTasks, excludeTaskId } = opts;
  const v = raw.trim();
  if (!v) {
    return {
      chips: [
        [
          'Set deadline: fri, +3, 12 jan, 20260315, sat every week. Type maybe to unplan, clear to remove deadline.',
          'quiet',
        ],
      ],
      ghost: null,
    };
  }
  const parsed = readDue(v, today);
  if (!parsed) {
    return { chips: [[`Not a day yet: ${v}`, 'quiet']], ghost: null };
  }
  if (parsed.maybe) {
    return {
      chips: [
        ['maybe', 'chip'],
        ['moves out of Today (keeps any deadline).', 'quiet'],
      ],
      ghost: null,
    };
  }
  if (parsed.clear) {
    return {
      chips: [
        ['no deadline', 'chip'],
        ['removes the deadline from this task.', 'quiet'],
      ],
      ghost: null,
    };
  }
  const targetDay = parsed.day ?? today;
  const delta = diffDays(today, targetDay);
  const alreadyDue = allTasks.filter(
    (t) => t.status === 'open' && t.deadline === targetDay && t.id !== excludeTaskId,
  ).length;
  const chips: ChipItem[] = [
    [`deadline ${sayLong(targetDay)}`, delta <= soon ? 'chip red' : 'chip'],
    [sayIn(targetDay, today), 'quiet'],
    [alreadyDue > 0 ? `${alreadyDue} already due then` : 'nothing else due then', 'quiet'],
  ];
  if (parsed.repeat) {
    chips.push([shortPhraseRepeat(parsed.repeat), 'chip']);
  }
  return { chips, ghost: targetDay };
}

export function renderChipNodes(chips: readonly ChipItem[]): HTMLElement[] {
  return chips.map(([text, kind]) => {
    if (kind === 'chip red') {
      return el('span', { class: 'badge', 'data-variant': 'destructive', text });
    }
    if (kind === 'chip') {
      return el('span', { class: 'badge', 'data-variant': 'secondary', text });
    }
    return el('span', { class: kind, text });
  });
}

// MARK: - Command Bar Panel Rendering (6 Modes)

export function renderCommandBarPanel(opts: {
  refs: AppShellRefs;
  mode: BarModeState;
  rawValue: string;
  selectionStart: number;
  today: LocalDay;
  allTags: readonly string[];
  chips: readonly ChipItem[];
  cmdIdx: number;
}): void {
  const { refs, mode, rawValue, selectionStart, today, allTags, chips, cmdIdx } = opts;

  const tabBtn = (kind: 'new' | 'find', key: string, word: string): HTMLElement =>
    el(
      'button',
      {
        type: 'button',
        class: 'btn',
        'data-variant': mode.kind === kind ? 'primary' : 'ghost',
        'data-size': 'xs',
        'data-say': kind,
        'aria-pressed': String(mode.kind === kind),
      },
      el('kbd', { class: 'kbd', text: key }),
      ` ${word}`,
    );

  const headLeft: Child[] = mode.taskId
    ? [
        el('span', {
          class: 'about',
          text: `${mode.stepId ? 'Edit a step of' : BAR_TITLES[mode.kind as 'edit' | 'due' | 'step']} · ${mode.label}`,
        }),
      ]
    : [
        tabBtn('new', 'n', 'new line'),
        tabBtn('find', '/', 'find'),
        ...(mode.kind === 'keys'
          ? [
              el('span', { class: 'badge', 'data-variant': 'secondary', text: '> commands' }),
              el('span', { class: 'quiet', text: '↑↓ pick · Enter runs' }),
            ]
          : [el('span', { class: 'quiet', text: 'Tab switches · > commands' })]),
      ];

  fill(
    refs.sayHead,
    headLeft,
    el('span', { class: 'gap' }),
    el(
      'button',
      {
        type: 'button',
        class: 'btn',
        'data-variant': 'ghost',
        'data-size': 'sm',
        'data-say-close': '1',
      },
      el('kbd', { class: 'kbd', text: 'Esc' }),
      ' close',
    ),
  );

  if (mode.kind === 'keys') {
    refs.sayLiveHints.hidden = true;
    refs.saySyntax.hidden = true;
    renderKeysPalette(refs.sayReads, rawValue, cmdIdx);
    return;
  }

  refs.sayReads.classList.remove('cmd-view');
  fill(refs.sayReads, renderChipNodes(chips));

  const isTaskLine = mode.kind === 'new' || (mode.kind === 'edit' && !mode.stepId);
  if (!isTaskLine) {
    refs.sayLiveHints.hidden = true;
    refs.saySyntax.hidden = true;
    return;
  }

  const isNew = mode.kind === 'new';
  renderLiveHints(refs.sayLiveHints, rawValue, selectionStart, isNew, today, allTags);
  renderSyntaxBox(refs.saySyntax, rawValue, selectionStart, isNew, today, allTags);
}

function renderKeysPalette(container: HTMLElement, rawValue: string, cmdIdx: number): void {
  const q = rawValue.replace(/^>\s*/, '').trim();
  const list = matchCommands(q);
  const clampedIdx = cmdIdx >= list.length ? (list.length > 0 ? list.length - 1 : -1) : cmdIdx;
  const filtering = q.length > 0;

  container.classList.add('cmd-view');
  if (list.length === 0) {
    fill(container, el('div', { class: 'cmd-empty', text: `No shortcut matches “${q}”.` }));
    return;
  }

  const rows = list.map((cmd: CommandSpec, idx: number) => {
    const active = idx === clampedIdx;
    return el(
      'button',
      {
        type: 'button',
        class: active ? 'cmd-row active' : 'cmd-row',
        role: 'option',
        'aria-selected': String(active),
        'data-cmd': cmd.id,
      },
      el(
        'span',
        { class: 'cmd-main' },
        el('span', { class: 'cmd-title', text: cmd.title }),
        el('span', { class: 'cmd-detail', text: cmd.detail }),
      ),
      el(
        'span',
        { class: 'cmd-keys' },
        cmd.keys.map((k) => el('kbd', { class: 'kbd', text: k })),
        active ? el('span', { class: 'cmd-run', text: 'Enter ↵' }) : null,
      ),
    );
  });

  fill(
    container,
    el(
      'div',
      {
        class: filtering ? 'cmd-list' : 'cmd-list two-col',
        role: 'listbox',
        'aria-label': 'Shortcuts and commands',
      },
      rows,
    ),
  );

  const activeRow = container.querySelector('.cmd-row.active');
  if (activeRow) activeRow.scrollIntoView({ block: 'nearest' });
}

function renderLiveHints(
  container: HTMLElement,
  raw: string,
  selectionStart: number,
  isNew: boolean,
  today: LocalDay,
  allTags: readonly string[],
): void {
  const trimmed = raw.trim();
  const before = raw.slice(0, selectionStart);

  const hintBtn = (insert: string, label?: string, replace?: string): HTMLElement =>
    el('button', {
      type: 'button',
      class: 'hint-chip',
      'data-insert': insert,
      'data-replace': replace ?? null,
      text: label ?? insert,
    });

  let m = /(?:^|\s)[>!]([^\s]*)$/.exec(before);
  if (m && !readDue(m[1] ?? '', today)) {
    const prefix = before.slice(before.length - (m[1]?.length ?? 0) - 1);
    fill(
      container,
      el('span', { text: 'date / place:' }),
      ['today', 'tomorrow', 'fri', '+3', '2w', '12 jan', 'eom', 'maybe'].map((d) =>
        hintBtn(`>${d}`, d, prefix),
      ),
    );
    container.hidden = false;
    return;
  }

  m = /(?:^|\s)#([\p{L}\p{N}_-]*)$/u.exec(before);
  if (m) {
    const part = (m[1] ?? '').toLowerCase();
    const exact = part.length > 0 && allTags.some((t) => t.toLowerCase() === part);
    const matches = exact
      ? []
      : allTags.filter((t) => !part || t.toLowerCase().startsWith(part));
    if (matches.length > 0) {
      const prefix = `#${m[1] ?? ''}`;
      fill(
        container,
        el('span', { text: 'tags:' }),
        matches.slice(0, 8).map((t) => hintBtn(`#${t}`, `#${t}`, prefix)),
      );
      container.hidden = false;
      return;
    }
  }

  const everyMatch = /(?:^|\s)(every(?:\s+[^\s>!]*)?)$/i.exec(before);
  if (everyMatch && !readLine(trimmed, today).repeat) {
    const prefix = everyMatch[1]!;
    fill(
      container,
      el('span', { text: 'repeat:' }),
      [
        'every day',
        'every week',
        'every 2 weeks',
        'every fri',
        'every month on the 15th',
        'every year',
      ].map((p) => hintBtn(p, p, prefix)),
    );
    container.hidden = false;
    return;
  }

  if (isNew && /^-\s/.test(trimmed)) {
    container.hidden = true;
    return;
  }

  const parsed = trimmed
    ? readLine(isNew ? trimmed.replace(/^x\s+/i, '') : trimmed, today)
    : { deadline: null, in_today: false, repeat: null, tags: [] as string[] };

  const chips: HTMLElement[] = [];
  if (!parsed.in_today && !(parsed.deadline && parsed.deadline <= today)) {
    chips.push(hintBtn('>today'));
  }
  if (!parsed.deadline) chips.push(hintBtn('>fri'));
  if (!parsed.repeat) chips.push(hintBtn('every week'));

  const unusedTags = allTags.filter((t) => !parsed.tags.includes(t));
  if (unusedTags.length > 0) {
    for (const t of unusedTags.slice(0, 3)) chips.push(hintBtn(`#${t}`));
  } else {
    chips.push(hintBtn('#tag'));
  }
  if (isNew && !trimmed) {
    chips.push(hintBtn('- ', '- step'), hintBtn('x ', 'x done'));
  }

  fill(
    container,
    el('span', { text: isNew && !trimmed ? 'Try:' : 'Add:' }),
    chips,
    el('span', { class: 'hint-gap' }),
    el('span', { text: isNew ? 'Enter adds' : 'Enter saves · empty removes' }),
  );
  container.hidden = false;
}

function renderSyntaxBox(
  container: HTMLElement,
  raw: string,
  selectionStart: number,
  isNew: boolean,
  today: LocalDay,
  allTags: readonly string[],
): void {
  const trimmed = raw.trim();
  const before = raw.slice(0, selectionStart);

  let focus: { part: string | null; note: string | null } | null = null;
  const dateMatch = /(?:^|\s)[>!]([^\s]*)$/.exec(before);
  const tagMatch = /(?:^|\s)#([\p{L}\p{N}_-]*)$/u.exec(before);
  if (dateMatch && !readDue(dateMatch[1] ?? '', today)) {
    focus = { part: 'hard', note: 'days' };
  } else if (tagMatch) {
    const part = (tagMatch[1] ?? '').toLowerCase();
    if (!part || !allTags.some((t) => t.toLowerCase() === part)) {
      focus = { part: 'tag', note: null };
    }
  } else if (/(?:^|\s)every(?:\s+[^\s>!]*)?$/i.test(before) && !readLine(trimmed, today).repeat) {
    focus = { part: 'every', note: 'repeat' };
  } else if (isNew && /^(?:-\s|x\s)/i.test(trimmed)) {
    focus = { part: null, note: 'prefix' };
  }

  const lineNodes = SYNTAX_PARTS.map((p) => {
    const cls: string[] = ['syn-part', p.cls];
    if (focus) cls.push(focus.part === p.id ? 'match' : 'dim');
    return el(
      'div',
      { class: cls.join(' ') },
      el('span', { class: 'syn-tok', text: p.token }),
      el('span', { class: 'syn-role', text: p.role }),
    );
  });

  const noteNodes = SYNTAX_NOTES.filter((n) => isNew || !n.onlyNew).map((n) => {
    const cls: string[] = ['syn-note'];
    if (focus) cls.push(focus.note === n.id ? 'match' : 'dim');
    return el(
      'div',
      { class: cls.join(' ') },
      el('span', { class: 'syn-label', text: n.head }),
      el('span', { text: n.body }),
    );
  });

  const synopsis = isNew
    ? '[x | -] <text> [#tag ...] [>date | >today] [every <rule>]'
    : '<text> [#tag ...] [>date | >today] [every <rule>]';

  fill(
    container,
    el(
      'div',
      { class: 'syn-box', 'data-syntax': '1' },
      el(
        'div',
        { class: 'syn-synopsis' },
        el('span', { class: 'syn-label', text: 'LINE SYNTAX' }),
        el('code', { text: synopsis }),
      ),
      el('div', { class: 'syn-line' }, lineNodes),
      el('div', { class: 'syn-notes' }, noteNodes),
    ),
  );
  container.hidden = false;
}

// MARK: - Mobile Quick Capture Modal

export function renderQuickCaptureModal(
  dialog: HTMLDialogElement,
  opts: {
    value: string;
    chips: readonly ChipItem[];
    allTags: readonly string[];
  },
): void {
  const tokens: Array<{ insert: string; label: string }> = [
    { insert: '>today', label: '>today' },
    { insert: '>tom', label: '>tom' },
    { insert: '>fri', label: '>fri' },
    { insert: 'every week', label: 'every week' },
    ...opts.allTags.slice(0, 4).map((t) => ({ insert: `#${t}`, label: `#${t}` })),
    ...(opts.allTags.length === 0 ? [{ insert: '#tag', label: '#tag' }] : []),
    { insert: '- ', label: '- step' },
    { insert: 'x ', label: 'x done' },
  ];

  const input = el('input', {
    id: 'qc-input',
    class: 'input qc-input',
    type: 'text',
    value: opts.value,
    placeholder: 'Add to Maybe, or: Book flights >12 mar #travel',
    autocomplete: 'off',
    spellcheck: 'false',
    'aria-label': 'Quick capture task',
  });

  const panel = el(
    'div',
    { class: 'dlg-panel' },
    el(
      'header',
      { class: 'dlg-head' },
      el('h2', { id: 'qc-title', text: 'Quick Capture' }),
      el('button', {
        type: 'button',
        class: 'btn',
        'data-variant': 'ghost',
        'data-size': 'sm',
        'data-close': '1',
        text: 'Close',
      }),
    ),
    el(
      'form',
      { id: 'qc-form', autocomplete: 'off' },
      input,
    ),
    el('div', { id: 'qc-chips', class: 'qc-chips', role: 'status' }, renderChipNodes(opts.chips)),
    el(
      'div',
      { class: 'token-strip', 'aria-label': 'Syntax tokens' },
      tokens.map((tok) =>
        el('button', {
          type: 'button',
          class: 'token-pill',
          'data-qc-token': tok.insert,
          text: tok.label,
        }),
      ),
    ),
    el(
      'div',
      { class: 'qc-footer' },
      el('span', { class: 'quiet', text: 'Enter adds · stays open for next' }),
      el('button', {
        type: 'submit',
        form: 'qc-form',
        class: 'btn',
        'data-size': 'sm',
        text: 'Add task',
      }),
    ),
  );

  fill(dialog, panel);
}

export function updateQuickCaptureChips(
  dialog: HTMLDialogElement,
  chips: readonly ChipItem[],
): void {
  const chipsEl = dialog.querySelector('#qc-chips');
  if (chipsEl) fill(chipsEl, renderChipNodes(chips));
}

// MARK: - Settings Dialog

export interface SettingsRenderState {
  settings: Settings;
  isDemo: boolean;
  syncStatus: SyncStatus;
  relayUrl: string;
  syncToken: string;
  recoveryKeyPhrase: string;
  doctorChecks: readonly DoctorCheck[];
  feedback?: { text: string; isError?: boolean } | null;
}

function buildDialSvg(): SVGElement {
  return svgEl(
    'svg',
    { class: 'dial-svg', viewBox: '0 0 120 74', 'aria-hidden': 'true' },
    svgEl('path', { class: 'dial-track', d: 'M 18.2 44.4 A 44 44 0 0 1 101.8 44.4' }),
    svgEl('path', { class: 'dial-arc', d: 'M 18.2 44.4 A 44 44 0 0 1 101.8 44.4' }),
    svgEl('circle', { class: 'dial-tick', cx: '18.2', cy: '44.4', r: '2.6' }),
    svgEl('circle', { class: 'dial-tick', cx: '42.1', cy: '17.8', r: '2.6' }),
    svgEl('circle', { class: 'dial-tick', cx: '77.9', cy: '17.8', r: '2.6' }),
    svgEl('circle', { class: 'dial-tick', cx: '101.8', cy: '44.4', r: '2.6' }),
    svgEl('g', { class: 'dial-needle' }, svgEl('line', { x1: '60', y1: '58', x2: '60', y2: '21' })),
    svgEl('circle', { class: 'dial-pivot', cx: '60', cy: '58', r: '4' }),
  );
}

function buildSyncSummaryKids(syncStatus: SyncStatus): Child[] {
  const syncStateBadge = el('span', {
    class: 'badge',
    'data-variant':
      syncStatus.state === 'error'
        ? 'destructive'
        : syncStatus.state === 'offline'
          ? 'gold'
          : 'secondary',
    text: syncStatus.issue ? `${syncStatus.state} (${syncStatus.issue})` : syncStatus.state,
  });

  return [
    syncStateBadge,
    el('span', {
      class: 'quiet',
      text: `${syncStatus.pendingCount} pending · ${syncStatus.deferredCount} deferred`,
    }),
    syncStatus.lastSyncAt
      ? el('span', { class: 'quiet', text: `last: ${syncStatus.lastSyncAt}` })
      : null,
  ];
}

/**
 * Updates only the `.sync-summary` strip inside an already-open Settings dialog,
 * preserving unsaved Relay URL / Token / Recovery Key inputs and focus.
 */
export function updateSettingsSyncSummary(
  dialog: HTMLDialogElement,
  syncStatus: SyncStatus,
): void {
  if (!dialog.open) return;
  const summary = dialog.querySelector('.sync-summary');
  if (summary) {
    fill(summary, buildSyncSummaryKids(syncStatus));
  }
}

export function renderSettingsModal(
  dialog: HTMLDialogElement,
  state: SettingsRenderState,
): void {
  const {
    settings,
    isDemo,
    syncStatus,
    relayUrl,
    syncToken,
    recoveryKeyPhrase,
    doctorChecks,
    feedback,
  } = state;

  const dialCards = DIALS.map((item) => {
    const cur = settings[item.key];
    const idx = Math.max(0, item.stops.indexOf(cur));
    return el(
      'div',
      {
        class: 'dial-card',
        'data-dial': item.key,
        'data-idx': String(idx),
        'data-stops': item.stops.join(','),
        'data-short': item.shortUnit,
      },
      el(
        'div',
        { class: 'dial-head' },
        el('span', { class: 'dial-name', text: item.name }),
        el('span', { class: 'dial-unit', text: item.unit }),
      ),
      el(
        'button',
        {
          type: 'button',
          class: 'dial-face',
          'data-dial-step': item.key,
          'aria-label': `${item.name}: ${cur}${item.shortUnit}. Click to turn dial.`,
        },
        buildDialSvg(),
        el('span', { class: 'dial-value', text: `${cur}${item.shortUnit}` }),
      ),
      el(
        'div',
        { class: 'dial-stops', role: 'radiogroup', 'aria-label': item.name },
        item.stops.map((stop) =>
          el('button', {
            type: 'button',
            class: stop === cur ? 'dial-stop active' : 'dial-stop',
            role: 'radio',
            'aria-checked': String(stop === cur),
            'data-set': item.key,
            'data-val': String(stop),
            text: `${stop}${item.shortUnit}`,
          }),
        ),
      ),
    );
  });

  const palettePick = el(
    'div',
    { class: 'palette-pick', role: 'radiogroup', 'aria-label': 'Palette' },
    el(
      'button',
      {
        type: 'button',
        class: settings.palette === 'nord' ? 'palette-card active' : 'palette-card',
        role: 'radio',
        'aria-checked': String(settings.palette === 'nord'),
        'data-set': 'palette',
        'data-val': 'nord',
      },
      el('span', { class: 'palette-swatches nord', 'aria-hidden': 'true' }, el('i'), el('i'), el('i')),
      el(
        'span',
        { class: 'palette-meta' },
        el('strong', { text: 'Nord' }),
        el('span', { text: 'cool · polar night' }),
      ),
    ),
    el(
      'button',
      {
        type: 'button',
        class: settings.palette === 'gruvbox' ? 'palette-card active' : 'palette-card',
        role: 'radio',
        'aria-checked': String(settings.palette === 'gruvbox'),
        'data-set': 'palette',
        'data-val': 'gruvbox',
      },
      el('span', { class: 'palette-swatches gruvbox', 'aria-hidden': 'true' }, el('i'), el('i'), el('i')),
      el(
        'span',
        { class: 'palette-meta' },
        el('strong', { text: 'Gruvbox' }),
        el('span', { text: 'warm · hrmnjt.dev' }),
      ),
    ),
  );

  // Sync section
  const syncSectionKids: Child[] = [];
  if (isDemo) {
    syncSectionKids.push(
      el('p', {
        class: 'quiet',
        text: 'Sync is disabled in Demo Mode so invented tasks never talk to Cloudflare.',
      }),
    );
  } else {
    syncSectionKids.push(
      el('div', { class: 'sync-summary' }, buildSyncSummaryKids(syncStatus)),
      el(
        'div',
        { class: 'field-row' },
        el('label', { for: 'sync-relay-url', text: 'Sync Relay URL (leave blank for same origin)' }),
        el('input', {
          id: 'sync-relay-url',
          class: 'input',
          type: 'url',
          value: relayUrl,
          placeholder: 'same origin (recommended) or https://mono.example.com',
          autocomplete: 'off',
          spellcheck: 'false',
        }),
      ),
      el(
        'div',
        { class: 'field-row' },
        el('label', { for: 'sync-token', text: 'Bearer Sync Token (wrangler secret SYNC_TOKEN)' }),
        el('input', {
          id: 'sync-token',
          class: 'input',
          type: 'password',
          value: syncToken,
          placeholder: 'Paste your SYNC_TOKEN',
          autocomplete: 'off',
          spellcheck: 'false',
        }),
      ),
      el(
        'div',
        { class: 'field-row' },
        el('label', {
          for: 'sync-recovery-key',
          text: 'End-to-End Recovery Key (AES-256-GCM · MONO-1-…)',
        }),
        recoveryKeyPhrase
          ? el('div', { class: 'key-display', text: recoveryKeyPhrase })
          : null,
        el(
          'div',
          { class: 'field-inline' },
          el('input', {
            id: 'sync-recovery-key',
            class: 'input',
            type: 'text',
            value: recoveryKeyPhrase,
            placeholder: 'MONO-1-XXXX-XXXX-…',
            autocomplete: 'off',
            spellcheck: 'false',
          }),
          el('button', {
            type: 'button',
            class: 'btn',
            'data-variant': 'outline',
            'data-size': 'sm',
            'data-do': 'sync-gen-key',
            text: 'Generate key',
          }),
          recoveryKeyPhrase
            ? el('button', {
                type: 'button',
                class: 'btn',
                'data-variant': 'outline',
                'data-size': 'sm',
                'data-do': 'sync-copy-key',
                text: 'Copy key',
              })
            : null,
        ),
      ),
      el(
        'div',
        { class: 'settings-actions' },
        el('button', {
          type: 'button',
          class: 'btn',
          'data-size': 'sm',
          'data-do': 'sync-save',
          text: 'Save & Sync',
        }),
        el('button', {
          type: 'button',
          class: 'btn',
          'data-variant': 'outline',
          'data-size': 'sm',
          'data-do': 'sync-now',
          text: 'Sync now',
        }),
        el('button', {
          type: 'button',
          class: 'btn',
          'data-variant': 'outline',
          'data-size': 'sm',
          'data-do': 'sync-resync',
          text: 'Full resync',
        }),
        el('button', {
          type: 'button',
          class: 'btn',
          'data-variant': 'destructive',
          'data-size': 'sm',
          'data-do': 'sync-disconnect',
          text: 'Disconnect',
        }),
      ),
    );
  }

  // Backup & Diagnostics
  const restoreInput = el('input', {
    id: 'restore-file-input',
    type: 'file',
    accept: 'application/json,.json',
    hidden: true,
  });

  const doctorList = el(
    'ul',
    { class: 'doctor-list' },
    doctorChecks.map((chk) =>
      el(
        'li',
        {},
        el('span', {
          class: chk.level === 'ok' ? 'doctor-ok' : 'doctor-bad',
          text: chk.level === 'ok' ? '[ok]' : chk.level === 'warn' ? '[warn]' : '[fail]',
        }),
        el('span', { text: chk.message }),
      ),
    ),
  );

  const panel = el(
    'div',
    { class: 'dlg-panel' },
    el(
      'header',
      { class: 'dlg-head' },
      el('h2', { id: 'settings-title', text: 'Settings' }),
      el(
        'button',
        { type: 'button', class: 'btn', 'data-variant': 'ghost', 'data-size': 'sm', 'data-close': '1' },
        el('kbd', { class: 'kbd', text: 'Esc' }),
        ' close',
      ),
    ),
    el(
      'section',
      { class: 'dlg-body' },
      feedback
        ? el('p', {
            class: feedback.isError ? 'settings-msg is-err' : 'settings-msg',
            role: 'status',
            text: feedback.text,
          })
        : null,
      el('h3', { text: 'Dials' }),
      el('div', { id: 'set-list', class: 'dial-grid' }, dialCards),
      el('h3', { text: 'Palette' }),
      palettePick,
      el('h3', { text: 'Encrypted Sync (Cloudflare Worker + D1)' }),
      el('div', { class: 'settings-box' }, syncSectionKids),
      el('h3', { text: 'Backup & Diagnostics' }),
      el(
        'div',
        { class: 'settings-box' },
        el(
          'div',
          { class: 'settings-actions' },
          el('button', {
            type: 'button',
            class: 'btn',
            'data-variant': 'outline',
            'data-size': 'sm',
            'data-do': 'backup-export',
            text: 'Download JSON backup (v2)',
          }),
          el('button', {
            type: 'button',
            class: 'btn',
            'data-variant': 'outline',
            'data-size': 'sm',
            'data-do': 'backup-restore-pick',
            text: 'Restore JSON backup',
          }),
          el('button', {
            type: 'button',
            class: 'btn',
            'data-variant': 'outline',
            'data-size': 'sm',
            'data-do': 'copy-report',
            text: 'Copy Diagnostic Report',
          }),
          restoreInput,
        ),
        doctorList,
        el('p', {
          class: 'small',
          text: 'Diagnostic reports contain only counts, shapes, and check results — never task text, tags, steps, or keys.',
        }),
      ),
      el(
        'div',
        { class: 'again' },
        el('button', {
          type: 'button',
          class: 'btn',
          'data-variant': 'outline',
          'data-size': 'sm',
          'data-do': 'defaults',
          text: 'Put settings back to defaults',
        }),
      ),
    ),
  );

  fill(dialog, panel);
}

// MARK: - Audit Log View

const AUDIT_FOLD_THRESHOLD = 6;

export function renderAuditLogView(
  container: HTMLElement,
  store: MonoStore,
  beforeHlc: string | null,
): void {
  const today = store.getClock().today();
  const todayYear = dayParts(today).year;
  const page: AuditPage = buildAuditLog(store, { beforeHlc, limit: 200 });

  const header = el(
    'header',
    { class: 'subbar' },
    el(
      'div',
      { class: 'subbar-inner' },
      el('button', {
        type: 'button',
        class: 'btn',
        'data-variant': 'ghost',
        'data-size': 'sm',
        'data-do': 'log-back',
        text: '← mono',
      }),
      el('h1', { text: 'Audit log' }),
    ),
  );

  const mainKids: Child[] = [];

  if (page.days.length === 0) {
    mainKids.push(
      el('p', {
        class: 'quiet',
        text: page.beforeHlc ? 'Nothing earlier than this.' : 'Nothing has changed yet.',
      }),
    );
  } else {
    for (const dayBucket of page.days) {
      const yr = dayParts(dayBucket.day).year;
      const heading = yr !== todayYear ? `${sayLong(dayBucket.day)} ${yr}` : sayLong(dayBucket.day);

      const groupNodes = dayBucket.groups.map((grp) => {
        const entryNodes = grp.entries.map((entry) =>
          el(
            'li',
            {},
            el('span', { class: 'did', text: entry.did }),
            el('span', { class: 'num', text: entry.num > 0 ? String(entry.num) : '' }),
            entry.gone
              ? el('span', { class: 'task-name is-gone', text: entry.text })
              : el('button', {
                  type: 'button',
                  class: 'task-name',
                  'data-log-jump': entry.taskId,
                  text: entry.text,
                }),
            entry.fields.map((f) =>
              el(
                'span',
                { class: 'diff' },
                `${f.label}: `,
                f.before !== null ? [el('del', { text: f.before }), ' → '] : null,
                el('ins', { text: f.after }),
              ),
            ),
          ),
        );

        const entriesList = el('ol', { class: 'entries' }, entryNodes);
        const bodyNode =
          grp.entries.length > AUDIT_FOLD_THRESHOLD
            ? el('details', {}, el('summary', { text: `Show all ${grp.entries.length}` }), entriesList)
            : entriesList;

        return el(
          'li',
          { class: 'group', 'data-log-row': '1', tabindex: '0' },
          el(
            'p',
            { class: 'group-head' },
            el('span', { class: 'when', text: formatHHMM(grp.at) }),
            el('span', { class: 'by', text: grp.by }),
            grp.entries.length > 1
              ? el('span', {
                  class: 'badge',
                  'data-variant': 'secondary',
                  text: `${grp.entries.length} changes`,
                })
              : null,
            grp.undone
              ? el('span', {
                  class: 'badge undone',
                  'data-variant': 'destructive',
                  text: 'undone since',
                })
              : null,
          ),
          bodyNode,
        );
      });

      mainKids.push(
        el(
          'section',
          {},
          el('h2', { class: 'log-day', text: heading }),
          el('ol', { class: 'groups' }, groupNodes),
        ),
      );
    }
  }

  mainKids.push(
    el(
      'p',
      { class: 'quiet log-note' },
      'Every change to a task is kept, and none is ever removed. Automatic moves to Maybe are logged here too, and undo skips them so ',
      el('kbd', { class: 'kbd', text: 'u' }),
      ' reverses your own last decision.',
    ),
  );

  if (page.earlierHlc || page.beforeHlc) {
    mainKids.push(
      el(
        'nav',
        { class: 'weeks', 'aria-label': 'Other parts of the log' },
        page.earlierHlc
          ? el('button', {
              type: 'button',
              class: 'btn',
              'data-variant': 'outline',
              'data-size': 'sm',
              'data-log-before': page.earlierHlc,
              text: 'Earlier changes',
            })
          : null,
        page.beforeHlc
          ? el('button', {
              type: 'button',
              class: 'btn',
              'data-variant': 'ghost',
              'data-size': 'sm',
              'data-log-latest': '1',
              text: 'The latest changes',
            })
          : null,
      ),
    );
  }

  fill(container, header, el('main', { class: 'submain log' }, mainKids));
}

// MARK: - Toast

export function renderToast(
  toastEl: HTMLElement,
  message: string | null,
  canUndo: boolean,
): void {
  if (!message) {
    toastEl.hidden = true;
    fill(toastEl);
    return;
  }
  const undoBtn = canUndo
    ? el(
        'button',
        { type: 'button', class: 'btn', 'data-variant': 'ghost', 'data-size': 'xs', 'data-do': 'undo' },
        el('kbd', { class: 'kbd', text: 'u' }),
        ' undo',
      )
    : null;
  fill(toastEl, el('span', { text: message }), undoBtn);
  toastEl.hidden = false;
}
