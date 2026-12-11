import assert from 'node:assert/strict';
import { setImmediate } from 'node:timers/promises';
import { test } from 'node:test';
import { watchWorkspace } from '../apps/iphone/workspace.mjs';

const origin = 'https://pitwall.example.test';
const fresh = { lanes: [{ state: 'working' }] };

test('a stalled response body clears the request and retries', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const fetch = t.mock.method(globalThis, 'fetch', async (url, { signal }) => {
    assert.equal(url, `${origin}/api/snapshot?recent=1`);
    return {
      ok: true,
      json: () => fetch.mock.callCount() > 1 ? fresh : new Promise((_, reject) => {
        signal.addEventListener('abort', () => reject(signal.reason), { once: true });
      }),
    };
  });
  const updates = [];
  const workspace = watchWorkspace(origin, (snapshot) => updates.push(snapshot));
  workspace.start();
  await setImmediate();
  t.mock.timers.tick(6000);
  await setImmediate();
  assert.deepEqual(updates, [null]);
  t.mock.timers.tick(4000);
  await setImmediate();
  assert.deepEqual(updates, [null, fresh]);
  workspace.stop();
});

test('returning to the foreground ignores a previous response and starts a single poll', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  let finishOld;
  const fetch = t.mock.method(globalThis, 'fetch', async () => ({
    ok: true,
    json: () => fetch.mock.callCount() > 1 ? fresh : new Promise((resolve) => { finishOld = resolve; }),
  }));
  const updates = [];
  const workspace = watchWorkspace(origin, (snapshot) => updates.push(snapshot));
  workspace.start();
  await setImmediate();
  workspace.stop();
  workspace.start();
  workspace.start();
  await setImmediate();
  finishOld({ lanes: [{ state: 'idle' }] });
  await setImmediate();
  assert.deepEqual(updates, [fresh]);
  assert.equal(fetch.mock.callCount(), 2);
  workspace.stop();
  t.mock.timers.tick(10000);
  assert.equal(fetch.mock.callCount(), 2);
});
