/**
 * Tiny zero-dependency Cloudflare Worker serving the static PWA bundle and
 * an opaque E2E-encrypted sync batch mailbox backed by D1 (`sync_batches`).
 *
 * Strictly enforces the AGENTS.md One Rule: never logs request payloads,
 * headers, tokens, or error bodies.
 */

export interface D1Result<T = Record<string, unknown>> {
  results: T[];
  success: boolean;
  meta?: Record<string, unknown>;
}

export interface D1PreparedStatement {
  bind(...values: unknown[]): D1PreparedStatement;
  first<T = Record<string, unknown>>(colName?: string): Promise<T | null>;
  all<T = Record<string, unknown>>(): Promise<D1Result<T>>;
  run<T = Record<string, unknown>>(): Promise<D1Result<T>>;
}

export interface D1Database {
  prepare(query: string): D1PreparedStatement;
}

export interface Fetcher {
  fetch(input: Request | string | URL, init?: RequestInit): Promise<Response>;
}

export interface Env {
  DB: D1Database;
  ASSETS?: Fetcher;
  SYNC_TOKEN: string;
}

export const MAX_BATCH_BODY_BYTES = 512 * 1024;
export const DEFAULT_PULL_LIMIT = 100;
export const MAX_PULL_LIMIT = 200;

const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const BASE64_PATTERN =
  /^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/;
const NON_NEGATIVE_INT_PATTERN = /^\d+$/;
const SIGNED_INT_PATTERN = /^-?\d+$/;
const BEARER_PATTERN = /^Bearer\s+(\S+)$/i;

const STATIC_CSP = [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data:",
  "font-src 'self'",
  "connect-src 'self' https:",
  "manifest-src 'self'",
  "worker-src 'self'",
  "frame-ancestors 'none'",
  "base-uri 'none'",
  "form-action 'none'",
  "object-src 'none'",
].join('; ');

const utf8Encoder = new TextEncoder();
const utf8Decoder = new TextDecoder('utf-8', { fatal: true });

interface SyncBatchRow {
  seq: number;
  batch_id: string;
  v: number;
  kv: number;
  blob: string;
  created_at: string;
}

interface ValidatedPostPayload {
  batch_id: string;
  v: number;
  kv: number;
  blob: string;
}

function applySecurityHeaders(headers: Headers, isApi: boolean): void {
  headers.set('X-Content-Type-Options', 'nosniff');
  headers.set('Referrer-Policy', 'no-referrer');
  headers.set('X-Frame-Options', 'DENY');
  if (isApi) {
    headers.set('Cache-Control', 'no-store');
  } else if (!headers.has('Content-Security-Policy')) {
    headers.set('Content-Security-Policy', STATIC_CSP);
  }
}

function jsonResponse(
  body: unknown,
  status = 200,
  extraHeaders?: Record<string, string>,
): Response {
  const headers = new Headers({
    'Content-Type': 'application/json; charset=utf-8',
  });
  if (extraHeaders) {
    for (const [key, value] of Object.entries(extraHeaders)) {
      headers.set(key, value);
    }
  }
  applySecurityHeaders(headers, true);
  return new Response(JSON.stringify(body), { status, headers });
}

function withStaticSecurityHeaders(response: Response): Response {
  const headers = new Headers(response.headers);
  applySecurityHeaders(headers, false);
  return new Response(response.body, {
    status: response.status,
    statusText: response.statusText,
    headers,
  });
}

async function sha256Bytes(value: string): Promise<Uint8Array> {
  const encoded = utf8Encoder.encode(value);
  const copy = new Uint8Array(encoded.byteLength);
  copy.set(encoded);
  const digest = await globalThis.crypto.subtle.digest('SHA-256', copy.buffer);
  return new Uint8Array(digest);
}

/**
 * Constant-time Bearer token check over SHA-256 digests so neither token bytes
 * nor token length can be inferred via timing side channels.
 */
async function isAuthorized(request: Request, env: Env): Promise<boolean> {
  const expectedToken = env.SYNC_TOKEN;
  if (typeof expectedToken !== 'string' || expectedToken.length === 0) {
    return false;
  }

  const header = request.headers.get('Authorization');
  if (!header) {
    return false;
  }
  const match = BEARER_PATTERN.exec(header.trim());
  if (!match || !match[1]) {
    return false;
  }

  const [providedDigest, expectedDigest] = await Promise.all([
    sha256Bytes(match[1]),
    sha256Bytes(expectedToken),
  ]);

  let diff = 0;
  for (let i = 0; i < expectedDigest.byteLength; i++) {
    diff |= providedDigest[i]! ^ expectedDigest[i]!;
  }
  return diff === 0;
}

async function readBodyWithLimit(
  request: Request,
  maxBytes: number,
): Promise<{ ok: true; text: string } | { ok: false; status: 400 | 413 }> {
  const contentLengthHeader = request.headers.get('Content-Length');
  if (contentLengthHeader !== null) {
    const trimmed = contentLengthHeader.trim();
    if (NON_NEGATIVE_INT_PATTERN.test(trimmed)) {
      const declared = Number(trimmed);
      if (declared > maxBytes) {
        return { ok: false, status: 413 };
      }
    }
  }

  if (!request.body) {
    const buf = await request.arrayBuffer();
    if (buf.byteLength > maxBytes) {
      return { ok: false, status: 413 };
    }
    try {
      return { ok: true, text: utf8Decoder.decode(new Uint8Array(buf)) };
    } catch {
      return { ok: false, status: 400 };
    }
  }

  const reader = request.body.getReader();
  const chunks: Uint8Array[] = [];
  let totalBytes = 0;

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      if (!value) continue;
      totalBytes += value.byteLength;
      if (totalBytes > maxBytes) {
        try {
          await reader.cancel();
        } catch {
          // Ignore stream cancel errors.
        }
        return { ok: false, status: 413 };
      }
      chunks.push(value);
    }
  } catch {
    return { ok: false, status: 400 };
  }

  const merged = new Uint8Array(totalBytes);
  let offset = 0;
  for (const chunk of chunks) {
    merged.set(chunk, offset);
    offset += chunk.byteLength;
  }

  try {
    return { ok: true, text: utf8Decoder.decode(merged) };
  } catch {
    return { ok: false, status: 400 };
  }
}

function validatePostPayload(value: unknown): ValidatedPostPayload | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    return null;
  }
  const rec = value as Record<string, unknown>;
  const { batch_id, v, kv, blob } = rec;

  if (typeof batch_id !== 'string' || !UUID_PATTERN.test(batch_id)) {
    return null;
  }
  if (typeof v !== 'number' || !Number.isInteger(v) || v <= 0) {
    return null;
  }
  if (typeof kv !== 'number' || !Number.isInteger(kv) || kv <= 0) {
    return null;
  }
  if (
    typeof blob !== 'string' ||
    blob.length === 0 ||
    blob.length % 4 !== 0 ||
    !BASE64_PATTERN.test(blob)
  ) {
    return null;
  }

  return {
    batch_id: batch_id.toLowerCase(),
    v,
    kv,
    blob,
  };
}

async function handlePostBatch(request: Request, env: Env): Promise<Response> {
  const bodyResult = await readBodyWithLimit(request, MAX_BATCH_BODY_BYTES);
  if (!bodyResult.ok) {
    return jsonResponse(
      {
        ok: false,
        error: bodyResult.status === 413 ? 'payload_too_large' : 'invalid_body',
      },
      bodyResult.status,
    );
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(bodyResult.text);
  } catch {
    return jsonResponse({ ok: false, error: 'invalid_json' }, 400);
  }

  const payload = validatePostPayload(parsed);
  if (!payload) {
    return jsonResponse({ ok: false, error: 'invalid_payload' }, 400);
  }

  const createdAt = new Date().toISOString();
  try {
    await env.DB.prepare(
      'INSERT OR IGNORE INTO sync_batches (batch_id, v, kv, blob, created_at) VALUES (?, ?, ?, ?, ?)',
    )
      .bind(payload.batch_id, payload.v, payload.kv, payload.blob, createdAt)
      .run();

    const row = await env.DB.prepare(
      'SELECT seq FROM sync_batches WHERE batch_id = ?',
    )
      .bind(payload.batch_id)
      .first<{ seq: number }>();

    if (!row || typeof row.seq !== 'number') {
      return jsonResponse({ ok: false, error: 'storage_error' }, 500);
    }

    return jsonResponse({
      ok: true,
      batch_id: payload.batch_id,
      seq: row.seq,
    });
  } catch {
    return jsonResponse({ ok: false, error: 'internal_error' }, 500);
  }
}

async function handleGetBatches(request: Request, env: Env): Promise<Response> {
  const url = new URL(request.url);
  const rawAfter = url.searchParams.get('after') ?? url.searchParams.get('since');
  let after = 0;
  if (rawAfter !== null) {
    if (!NON_NEGATIVE_INT_PATTERN.test(rawAfter)) {
      return jsonResponse({ ok: false, error: 'invalid_after' }, 400);
    }
    const parsedAfter = Number(rawAfter);
    if (!Number.isSafeInteger(parsedAfter) || parsedAfter < 0) {
      return jsonResponse({ ok: false, error: 'invalid_after' }, 400);
    }
    after = parsedAfter;
  }

  const rawLimit = url.searchParams.get('limit');
  let limit = DEFAULT_PULL_LIMIT;
  if (rawLimit !== null) {
    if (!SIGNED_INT_PATTERN.test(rawLimit)) {
      return jsonResponse({ ok: false, error: 'invalid_limit' }, 400);
    }
    const parsedLimit = Number(rawLimit);
    if (!Number.isSafeInteger(parsedLimit)) {
      return jsonResponse({ ok: false, error: 'invalid_limit' }, 400);
    }
    limit = Math.min(Math.max(parsedLimit, 1), MAX_PULL_LIMIT);
  }

  try {
    const queryResult = await env.DB.prepare(
      'SELECT seq, batch_id, v, kv, blob, created_at FROM sync_batches WHERE seq > ? ORDER BY seq ASC LIMIT ?',
    )
      .bind(after, limit + 1)
      .all<SyncBatchRow>();

    const allRows = queryResult.results ?? [];
    const hasMore = allRows.length > limit;
    const batches = hasMore ? allRows.slice(0, limit) : allRows;
    const lastSeq =
      batches.length > 0 ? batches[batches.length - 1]!.seq : after;

    return jsonResponse({
      batches,
      last_seq: lastSeq,
      has_more: hasMore,
    });
  } catch {
    return jsonResponse({ ok: false, error: 'internal_error' }, 500);
  }
}

export async function handleRequest(request: Request, env: Env): Promise<Response> {
  const url = new URL(request.url);
  const { pathname } = url;

  if (pathname === '/api/health') {
    if (request.method !== 'GET') {
      return jsonResponse(
        { ok: false, error: 'method_not_allowed' },
        405,
        { Allow: 'GET' },
      );
    }
    return jsonResponse({ ok: true }, 200);
  }

  if (pathname === '/api/sync/batches') {
    if (request.method !== 'GET' && request.method !== 'POST') {
      return jsonResponse(
        { ok: false, error: 'method_not_allowed' },
        405,
        { Allow: 'GET, POST' },
      );
    }

    if (!(await isAuthorized(request, env))) {
      return jsonResponse({ ok: false, error: 'unauthorized' }, 401);
    }

    if (request.method === 'POST') {
      return handlePostBatch(request, env);
    }
    return handleGetBatches(request, env);
  }

  if (pathname === '/api' || pathname.startsWith('/api/')) {
    return jsonResponse({ ok: false, error: 'not_found' }, 404);
  }

  if (env.ASSETS) {
    const assetResponse = await env.ASSETS.fetch(request);
    return withStaticSecurityHeaders(assetResponse);
  }

  const headers = new Headers({ 'Content-Type': 'text/plain; charset=utf-8' });
  applySecurityHeaders(headers, false);
  return new Response('Not Found', { status: 404, headers });
}

export default {
  fetch(request: Request, env: Env): Promise<Response> {
    return handleRequest(request, env);
  },
};
