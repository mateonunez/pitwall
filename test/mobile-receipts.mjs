import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createReceiptStore } from '../mobile/agent-receipts.mjs';

function storage() {
  const items = new Map();
  return {
    getItem: (key) => items.get(key) ?? null,
    setItem: (key, value) => items.set(key, value),
  };
}

test('a reload can check an unresolved start or resume and forget an acknowledged receipt', () => {
  const browser = { localStorage: storage(), sessionStorage: storage() };
  const page = createReceiptStore(false, browser);
  const start = { request: '60c4046f-b1a3-4f3d-af91-a916864df6cc', name: '' };
  const resume = { request: '38df72e8-967a-465b-8adc-4c613b79f62f', name: 'Archived lane', dispatched: true };
  page.save('start:first', start);
  page.save('restore:archived', resume);

  const reloaded = createReceiptStore(false, browser);
  assert.deepEqual(reloaded.get('start:first'), start);
  assert.equal(reloaded.get('start:second'), undefined);
  assert.deepEqual(reloaded.restores(), [['restore:archived', resume]]);
  reloaded.save('start:first');
  reloaded.save('restore:archived');
  assert.equal(createReceiptStore(false, browser).get('start:first'), undefined);
  assert.deepEqual(createReceiptStore(false, browser).restores(), []);
});

test('a recreated native WebView keeps its own pending start and saved-agent checks', () => {
  const browser = { localStorage: storage(), sessionStorage: storage() };
  const start = { request: '60c4046f-b1a3-4f3d-af91-a916864df6cc', name: '' };
  const resume = { request: '38df72e8-967a-465b-8adc-4c613b79f62f', name: 'Archived lane' };
  createReceiptStore(false, browser).save('start:tab', start);
  const native = createReceiptStore(true, browser);
  native.save('start:app', start);
  native.save('restore:archived', resume);

  const newTab = { ...browser, sessionStorage: storage() };
  assert.equal(createReceiptStore(false, newTab).get('start:tab'), undefined);
  assert.deepEqual(createReceiptStore(false, newTab).restores(), []);
  const reopened = createReceiptStore(true, newTab);
  assert.equal(reopened.get('start:tab'), undefined);
  assert.deepEqual(reopened.get('start:app'), start);
  assert.deepEqual(reopened.restores(), [['restore:archived', resume]]);
});
