/**
 * Non-private error types enforcing the AGENTS.md One Rule:
 * errors, logs, diagnostics, and reports never carry user task text, tags,
 * steps, search queries, or raw exception messages.
 */

export type SafeErrorKind =
  | 'invalid_input'
  | 'not_found'
  | 'conflict'
  | 'storage'
  | 'migration'
  | 'transfer'
  | 'sync'
  | 'security'
  | 'internal';

export type SafeFact =
  | { readonly type: 'count'; readonly key: string; readonly value: number }
  | { readonly type: 'code'; readonly key: string; readonly value: number }
  | { readonly type: 'id'; readonly key: string; readonly value: string };

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const HEX_ID_PATTERN = /^[0-9a-f]{8,64}$/i;

/** Returns true if `value` is a non-private UUID or hex identifier. */
export function isSafeIdentifier(value: string): boolean {
  return UUID_PATTERN.test(value) || HEX_ID_PATTERN.test(value);
}

export function safeCount(key: string, value: number): SafeFact {
  return { type: 'count', key, value: Math.trunc(value) };
}

export function safeCode(key: string, value: number): SafeFact {
  return { type: 'code', key, value: Math.trunc(value) };
}

export function safeId(key: string, value: string): SafeFact {
  const normalized = isSafeIdentifier(value) ? value.toLowerCase() : '<redacted>';
  return { type: 'id', key, value: normalized };
}

export function safeLine(lineNumber: number): SafeFact {
  return safeCount('line', lineNumber);
}

export function safeTask(taskId: string): SafeFact {
  return safeId('task', taskId);
}

function formatFact(fact: SafeFact): string {
  return `${fact.key} ${fact.value}`;
}

export interface SafeErrorOptions {
  readonly kind?: SafeErrorKind;
  readonly facts?: readonly SafeFact[];
}

/**
 * Error guaranteed safe to surface in UI, logs, diagnostics, and reports.
 * Only static repository messages and numeric/UUID facts are stored.
 */
export class SafeError extends Error {
  readonly kind: SafeErrorKind;
  readonly safeMessage: string;
  readonly facts: readonly SafeFact[];

  constructor(message: string, options: SafeErrorOptions = {}) {
    const kind = options.kind ?? 'invalid_input';
    const facts = Object.freeze([...(options.facts ?? [])]);
    const description =
      facts.length === 0
        ? message
        : `${message} (${facts.map(formatFact).join(', ')})`;

    super(description);
    this.name = 'SafeError';
    this.kind = kind;
    this.safeMessage = message;
    this.facts = facts;
  }

  safeDescription(): string {
    return this.message;
  }

  toJSON(): { kind: SafeErrorKind; message: string; facts: readonly SafeFact[] } {
    return {
      kind: this.kind,
      message: this.safeMessage,
      facts: this.facts,
    };
  }
}

export function isSafeError(error: unknown): error is SafeError {
  return error instanceof SafeError;
}

/**
 * Wraps an unknown thrown value into a `SafeError` without copying the raw
 * error message (which could contain private user data).
 */
export function toSafeError(
  error: unknown,
  fallbackMessage = 'unexpected internal error',
  fallbackKind: SafeErrorKind = 'internal',
): SafeError {
  if (isSafeError(error)) {
    return error;
  }
  return new SafeError(fallbackMessage, { kind: fallbackKind });
}
