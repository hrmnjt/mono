import { describe, expect, it } from 'vitest';
import { FixedClock } from '../src/core/clock.js';
import { encryptOpBatch, generateSyncKey } from '../src/core/crypto.js';
import { MonoDoctor, MonoReport } from '../src/core/diagnostics.js';
import { uuidV4 } from '../src/core/hlc.js';
import {
  SafeError,
  safeCount,
  safeId,
  safeTask,
  toSafeError,
} from '../src/core/safe.js';
import {
  DEMO_REFERENCE_DAY,
  LEAK_MARKERS,
  LEAK_STEP_MARKER,
  LEAK_TAG_MARKER,
  LEAK_TEXT_MARKER,
  LEAK_VALUE_MARKER,
  seedDemoStore,
} from '../src/core/tasks/demo.js';

function assertNoLeakMarkers(output: string, context: string): void {
  const lower = output.toLowerCase();
  for (const marker of LEAK_MARKERS) {
    expect(lower, `leak marker "${marker}" found in ${context}`).not.toContain(marker);
  }
}

describe('One Rule privacy & canary leak tests (mzqleak*)', () => {
  const clock = new FixedClock(DEMO_REFERENCE_DAY, '2026-04-15T09:05:00Z');
  const store = seedDemoStore(clock);

  it('confirms all 4 canary leak markers are planted in the demo store', () => {
    const serializedStore = JSON.stringify(store.allTasks(true));
    expect(serializedStore).toContain(LEAK_TEXT_MARKER);
    expect(serializedStore).toContain(LEAK_TAG_MARKER);
    expect(serializedStore).toContain(LEAK_STEP_MARKER);
    expect(serializedStore).toContain(LEAK_VALUE_MARKER);
  });

  it('never leaks canary markers through SafeError, safeId, or toSafeError', () => {
    const rawDanger = `failed on ${LEAK_TEXT_MARKER} #${LEAK_TAG_MARKER} (${LEAK_STEP_MARKER}) ${LEAK_VALUE_MARKER}`;

    const wrapped = toSafeError(new Error(rawDanger));
    assertNoLeakMarkers(wrapped.message, 'toSafeError.message');
    assertNoLeakMarkers(wrapped.safeDescription(), 'toSafeError.safeDescription');
    assertNoLeakMarkers(JSON.stringify(wrapped.toJSON()), 'toSafeError.toJSON');

    const withFacts = new SafeError('operation rejected', {
      kind: 'invalid_input',
      facts: [
        safeCount('items', 4),
        safeId('task', rawDanger),
        safeTask(LEAK_TEXT_MARKER),
      ],
    });
    assertNoLeakMarkers(withFacts.safeDescription(), 'SafeError with redacted facts');
    expect(withFacts.safeDescription()).toContain('<redacted>');

    // Forced store errors with leak markers as inputs must never echo the input!
    const failingCalls: Array<() => unknown> = [
      () => store.findTask(LEAK_TEXT_MARKER),
      () => store.dueText(store.allTasks(false)[0]!.id, LEAK_VALUE_MARKER),
      () => store.getTask(LEAK_STEP_MARKER),
      () => store.addLine(`- ${LEAK_STEP_MARKER}`, { contextTaskId: null }),
    ];

    for (const call of failingCalls) {
      let caught: unknown = null;
      try {
        call();
      } catch (err) {
        caught = err;
      }
      expect(caught).toBeInstanceOf(SafeError);
      const safe = caught as SafeError;
      assertNoLeakMarkers(safe.message, 'forced store SafeError.message');
      assertNoLeakMarkers(JSON.stringify(safe.toJSON()), 'forced store SafeError.toJSON');
    }
  });

  it('never leaks canary markers in MonoDoctor or MonoReport', () => {
    const checks = MonoDoctor.check(store, {
      pendingOps: 5,
      deferredBatches: 1,
      syncState: 'idle',
      storageMode: 'indexeddb',
    });
    expect(checks.length).toBeGreaterThanOrEqual(4);
    assertNoLeakMarkers(JSON.stringify(checks), 'MonoDoctor.check');

    const report = MonoReport.generate(store, {
      pendingOps: 5,
      deferredBatches: 0,
      syncState: 'idle',
      storageMode: 'indexeddb',
      recentErrors: [
        {
          at: '2026-04-15T09:05:00Z',
          kind: 'invalid_input',
          summary: `should not echo ${LEAK_VALUE_MARKER}`,
          where: `bad ${LEAK_TEXT_MARKER}`,
        },
      ],
    });

    expect(report).toContain('mono report: counts and shapes only. Safe to paste.');
    expect(report).toContain('[doctor]');
    expect(report).toContain('[tasks]');
    expect(report).toContain('[recent errors]');
    assertNoLeakMarkers(report, 'MonoReport.generate');
  });

  it('never leaks canary markers in encrypted OpBatch envelopes', async () => {
    const key = generateSyncKey();
    const allOps = store.allOps();
    expect(JSON.stringify(allOps)).toContain(LEAK_TEXT_MARKER);
    expect(JSON.stringify(allOps)).toContain(LEAK_TAG_MARKER);
    expect(JSON.stringify(allOps)).toContain(LEAK_STEP_MARKER);
    expect(JSON.stringify(allOps)).toContain(LEAK_VALUE_MARKER);

    const envelope = await encryptOpBatch(allOps, uuidV4(), key);
    const wire = JSON.stringify(envelope);
    assertNoLeakMarkers(wire, 'encrypted OpBatch JSON');

    // Inspect decoded binary ciphertext as UTF-8 / Latin-1 too.
    const rawBlobText = Buffer.from(envelope.blob, 'base64').toString('latin1');
    assertNoLeakMarkers(rawBlobText, 'encrypted OpBatch raw bytes');
  });
});
