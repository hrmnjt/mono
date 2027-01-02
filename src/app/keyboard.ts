/**
 * Full Vim keyboard engine + Mac shortcuts (⌘K, ⌘Z, ⇧⌘Z) for mono.
 * Ignores active text inputs and native browser modifier chords so typing,
 * copy/paste, reload, and tab navigation are never hijacked.
 */

export type ActionId =
  | 'down'
  | 'up'
  | 'back'
  | 'on'
  | 'home'
  | 'maybe'
  | 'open'
  | 'shut'
  | 'today'
  | 'park'
  | 'due'
  | 'done'
  | 'reopen'
  | 'golden'
  | 'new'
  | 'step'
  | 'edit'
  | 'find'
  | 'keys'
  | 'undo'
  | 'redo'
  | 'settings'
  | 'log'
  | 'escape';

export interface CommandSpec {
  readonly id: Exclude<ActionId, 'escape' | 'reopen'>;
  readonly group: 'Decide' | 'Write' | 'Move' | 'See';
  readonly keys: readonly string[];
  readonly title: string;
  readonly detail: string;
  readonly terms: string;
}

export const COMMANDS: readonly CommandSpec[] = [
  {
    id: 'done',
    group: 'Decide',
    keys: ['d', 'Space'],
    title: 'Done / reopen / tick step',
    detail: 'toggle focused line or step',
    terms: 'complete finish check tick close reopen toggle',
  },
  {
    id: 'today',
    group: 'Decide',
    keys: ['t'],
    title: 'Pull to Today / still today',
    detail: 'plan for Today or reset age',
    terms: 'plan focus fresh reset age unpark restore bubble',
  },
  {
    id: 'park',
    group: 'Decide',
    keys: ['M'],
    title: 'Send back to Maybe',
    detail: 'unplan from Today (keeps deadline)',
    terms: 'maybe park unplan defer postpone later',
  },
  {
    id: 'due',
    group: 'Decide',
    keys: ['p'],
    title: 'Set or clear deadline',
    detail: 'date, repeat, clear, or maybe',
    terms: 'deadline date schedule reschedule defer postpone maybe clear',
  },
  {
    id: 'golden',
    group: 'Decide',
    keys: ['T'],
    title: 'Toggle Golden Ticket',
    detail: 'highlight gold & float to top',
    terms: 'golden ticket star pin priority focus top highlight',
  },
  {
    id: 'new',
    group: 'Write',
    keys: ['n'],
    title: 'New line',
    detail: 'add to Maybe (or >today)',
    terms: 'add create task insert capture',
  },
  {
    id: 'step',
    group: 'Write',
    keys: ['s'],
    title: 'Add a step',
    detail: 'checklist step on focused task',
    terms: 'subtask checklist child item todo',
  },
  {
    id: 'edit',
    group: 'Write',
    keys: ['i', '↵'],
    title: 'Edit or remove line',
    detail: 'empty line removes',
    terms: 'delete remove rename change update drop',
  },
  {
    id: 'undo',
    group: 'Write',
    keys: ['u', '⌘Z'],
    title: 'Undo',
    detail: 'reverse last task change',
    terms: 'revert back cancel',
  },
  {
    id: 'redo',
    group: 'Write',
    keys: ['U', '⇧⌘Z'],
    title: 'Redo',
    detail: 'reapply undone change',
    terms: 'again forward',
  },
  {
    id: 'down',
    group: 'Move',
    keys: ['j', '↓'],
    title: 'Move down',
    detail: 'next row',
    terms: 'next cursor',
  },
  {
    id: 'up',
    group: 'Move',
    keys: ['k', '↑'],
    title: 'Move up',
    detail: 'previous row',
    terms: 'prev previous cursor',
  },
  {
    id: 'home',
    group: 'Move',
    keys: ['g'],
    title: 'Go to Today',
    detail: 'jump to Today or leave day view',
    terms: 'top start today home',
  },
  {
    id: 'maybe',
    group: 'Move',
    keys: ['m'],
    title: 'Go to Maybe',
    detail: 'jump to Maybe pool',
    terms: 'someday backlog later',
  },
  {
    id: 'back',
    group: 'Move',
    keys: ['['],
    title: 'Previous place or day',
    detail: 'previous section or day',
    terms: 'prev section calendar',
  },
  {
    id: 'on',
    group: 'Move',
    keys: [']'],
    title: 'Next place or day',
    detail: 'next section or day',
    terms: 'next section calendar',
  },
  {
    id: 'open',
    group: 'Move',
    keys: ['l', '→'],
    title: 'Open steps',
    detail: 'expand focused task steps',
    terms: 'expand unfold subtask checklist',
  },
  {
    id: 'shut',
    group: 'Move',
    keys: ['h', '←'],
    title: 'Close steps',
    detail: 'collapse focused task steps',
    terms: 'collapse fold subtask checklist',
  },
  {
    id: 'find',
    group: 'See',
    keys: ['/'],
    title: 'Find',
    detail: 'words, #tags, * golden, or task number',
    terms: 'search filter tag lookup golden',
  },
  {
    id: 'settings',
    group: 'See',
    keys: ['.'],
    title: 'Settings',
    detail: 'dials, palette, sync, backups & diagnostics',
    terms: 'preferences theme palette nord gruvbox dial days sync backup recovery key',
  },
  {
    id: 'log',
    group: 'See',
    keys: ['L'],
    title: 'Audit log',
    detail: 'full change history',
    terms: 'history changes audit activity',
  },
];

export function matchCommands(raw: string): CommandSpec[] {
  const q = raw.trim();
  const low = q.toLowerCase();
  const tokens = low.split(/\s+/).filter(Boolean);
  if (!tokens.length) return [...COMMANDS];

  const scored: Array<{ cmd: CommandSpec; score: number; idx: number }> = [];
  for (let i = 0; i < COMMANDS.length; i++) {
    const cmd = COMMANDS[i]!;
    const exactKey = q.length === 1 && cmd.keys.includes(q);
    const hay = `${cmd.title} ${cmd.detail} ${cmd.group} ${cmd.terms} ${cmd.keys.join(' ')}`.toLowerCase();
    if (!exactKey && !tokens.every((t) => hay.includes(t))) continue;
    let score = 20;
    if (exactKey) score = 100;
    else if (cmd.title.toLowerCase().startsWith(low)) score = 80;
    else if (cmd.title.toLowerCase().includes(low)) score = 60;
    else if (cmd.keys.some((k) => k.toLowerCase() === low)) score = 50;
    scored.push({ cmd, score, idx: i });
  }
  scored.sort((a, b) => b.score - a.score || a.idx - b.idx);
  return scored.map((s) => s.cmd);
}

const DESK_KEYS: Readonly<Record<string, ActionId>> = {
  j: 'down',
  ArrowDown: 'down',
  k: 'up',
  ArrowUp: 'up',
  '[': 'back',
  ']': 'on',
  g: 'home',
  m: 'maybe',
  M: 'park',
  l: 'open',
  ArrowRight: 'open',
  h: 'shut',
  ArrowLeft: 'shut',
  t: 'today',
  T: 'golden',
  p: 'due',
  d: 'done',
  ' ': 'done',
  r: 'reopen',
  n: 'new',
  s: 'step',
  i: 'edit',
  Enter: 'edit',
  u: 'undo',
  U: 'redo',
  '/': 'find',
  '?': 'keys',
  '>': 'keys',
  '.': 'settings',
  L: 'log',
};

const REPEATABLE_KEYS = new Set(['j', 'k', 'ArrowDown', 'ArrowUp']);

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof Element)) return false;
  if (target.closest('input, textarea, select')) return true;
  return (target as HTMLElement).isContentEditable === true;
}

export interface KeyboardContext {
  isInLogView(): boolean;
  isSettingsOpen(): boolean;
  isQuickCaptureOpen(): boolean;
  isBarOpen(): boolean;
  closeSettings(): void;
  closeQuickCapture(): void;
  onAction(action: ActionId): void;
  onLogKey(key: 'down' | 'up' | 'undo' | 'redo' | 'home'): void;
}

/**
 * Installs the global keydown handler and returns a teardown function.
 */
export function attachKeyboard(ctx: KeyboardContext): () => void {
  const onKeyDown = (e: KeyboardEvent): void => {
    const editable = isEditableTarget(e.target);

    // Mac / desktop modifier shortcuts (never hijack native text editing!)
    if (e.metaKey || e.ctrlKey) {
      if (e.altKey) return;
      const lower = e.key.toLowerCase();

      // ⌘K / Ctrl+K opens or toggles command palette (unless a modal dialog is open)
      if (lower === 'k' && !e.shiftKey) {
        if (ctx.isSettingsOpen() || ctx.isQuickCaptureOpen()) return;
        e.preventDefault();
        ctx.onAction('keys');
        return;
      }

      // ⌘Z / ⇧⌘Z for undo/redo only when NOT editing text in an input/textarea
      if (lower === 'z' && !editable && !ctx.isSettingsOpen() && !ctx.isQuickCaptureOpen()) {
        e.preventDefault();
        if (ctx.isInLogView()) {
          ctx.onLogKey(e.shiftKey ? 'redo' : 'undo');
        } else {
          ctx.onAction(e.shiftKey ? 'redo' : 'undo');
        }
        return;
      }

      return;
    }

    if (e.altKey) return;

    // Dialog open handling
    if (ctx.isSettingsOpen()) {
      if (e.key === '.' && !editable) {
        e.preventDefault();
        ctx.closeSettings();
      } else if (e.key === 'Escape') {
        e.preventDefault();
        ctx.closeSettings();
      }
      return;
    }

    if (ctx.isQuickCaptureOpen()) {
      if (e.key === 'Escape') {
        e.preventDefault();
        ctx.closeQuickCapture();
      }
      return;
    }

    // Never hijack active text inputs (the command bar handles its own Enter/Esc/Tab)
    if (editable) return;

    // Audit log subview navigation
    if (ctx.isInLogView()) {
      if (e.key === 'Escape' || e.key === 'g' || e.key === 'L') {
        e.preventDefault();
        ctx.onLogKey('home');
      } else if (e.key === 'j' || e.key === 'ArrowDown') {
        e.preventDefault();
        ctx.onLogKey('down');
      } else if (e.key === 'k' || e.key === 'ArrowUp') {
        e.preventDefault();
        ctx.onLogKey('up');
      } else if (e.key === 'u') {
        e.preventDefault();
        ctx.onLogKey('undo');
      } else if (e.key === 'U') {
        e.preventDefault();
        ctx.onLogKey('redo');
      }
      return;
    }

    const el = e.target instanceof Element ? e.target : null;
    if (el && el.closest('button, a') && (e.key === ' ' || e.key === 'Enter')) {
      return;
    }

    if (e.key === 'Escape') {
      e.preventDefault();
      ctx.onAction('escape');
      return;
    }

    if (e.repeat && !REPEATABLE_KEYS.has(e.key)) return;

    const action = DESK_KEYS[e.key];
    if (!action) return;
    e.preventDefault();
    ctx.onAction(action);
  };

  document.addEventListener('keydown', onKeyDown);
  return () => document.removeEventListener('keydown', onKeyDown);
}
