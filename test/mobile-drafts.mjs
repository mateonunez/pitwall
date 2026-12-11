import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createDraftStore } from '../mobile/drafts.mjs';

function storage() {
  const items = new Map();
  return {
    getItem: (key) => items.get(key) ?? null,
    setItem: (key, value) => items.set(key, value),
  };
}

test('the app can reopen a draft and keep uncertain delivery blocked', () => {
  const browser = { localStorage: storage(), sessionStorage: storage() };
  createDraftStore(false, browser).save('first', 'old draft', true);
  const app = createDraftStore(true, browser);
  assert.deepEqual(app.get('first'), { text: 'old draft', uncertain: true });
  assert.equal(createDraftStore(true, { ...browser, sessionStorage: storage() }).get('first').text, 'old draft');
  app.save('first', 'edited draft');
  app.save('second', 'another lane');

  const reopened = createDraftStore(true, { ...browser, sessionStorage: storage() });
  assert.deepEqual(reopened.get('first'), { text: 'edited draft', uncertain: true });
  assert.deepEqual(reopened.get('second'), { text: 'another lane', uncertain: false });
  reopened.save('first', '');
  assert.equal(createDraftStore(true, { ...browser, sessionStorage: storage() }).get('first'), undefined);
});

test('browser tabs keep their own drafts and retain at most 16 lanes', () => {
  const browser = { localStorage: storage(), sessionStorage: storage() };
  createDraftStore(true, browser).save('app', 'native draft');
  const tab = createDraftStore(false, browser);
  assert.equal(tab.get('app'), undefined);
  for (let lane = 0; lane < 17; lane += 1) tab.save(String(lane), `draft ${lane}`);

  assert.equal(createDraftStore(false, browser).get('0'), undefined);
  assert.equal(createDraftStore(false, browser).get('16').text, 'draft 16');
  assert.equal(createDraftStore(false, { ...browser, sessionStorage: storage() }).get('16'), undefined);
});

test('an uncertain insertion keeps its receipt in the same lane after reopening', () => {
  const browser = { localStorage: storage(), sessionStorage: storage() };
  const request = '5704a458-f8b9-4247-b0b9-4bf8a2c6fc75';
  const client = createDraftStore(true, browser);
  client.save('first', 'pending draft', true, request);
  client.save('second', 'another lane');

  const reopened = createDraftStore(true, { ...browser, sessionStorage: storage() });
  assert.deepEqual(reopened.get('first'), { text: 'pending draft', uncertain: true, request });
  assert.equal(reopened.get('second').request, undefined);
  reopened.save('first', 'pending draft', false);
  assert.deepEqual(createDraftStore(true, browser).get('first'), { text: 'pending draft', uncertain: false });
});

test('a reload can check that reply drafts made it to browser storage', () => {
  const sessionStorage = storage();
  const write = sessionStorage.setItem;
  sessionStorage.setItem = () => { throw new Error('Storage unavailable'); };
  const browser = { sessionStorage };
  const tab = createDraftStore(false, browser);
  assert.equal(tab.flush(), true);
  tab.save('first', 'unsaved reply');
  assert.equal(tab.flush(), false);
  assert.equal(tab.get('first').text, 'unsaved reply');
  sessionStorage.setItem = write;
  assert.equal(tab.flush(), true);
  assert.equal(createDraftStore(false, browser).get('first').text, 'unsaved reply');
});
