import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import {
  emptyLanesMessage, findLanes, fitTerminalCells, keyboardIsOpen, laneContext, laneFilters, lanePresentation, lanesInGroup, metrics, sourceNotice, themes,
} from '../mobile/design.mjs';

test('web and iPhone match the shared workspace counts', () => {
  const rows = JSON.parse(readFileSync(new URL('./fixtures/lane-states.json', import.meta.url)));
  const lanes = rows.map(({ window: name, display_state: state, monitoring, unread }) => ({ name, state, monitoring, unread }));
  const names = (filter) => findLanes(lanes, '', filter).map((lane) => lane.name);
  assert.deepEqual(names('attention'), ['question', 'error']);
  assert.deepEqual(names('active'), ['running', 'watch']);
  assert.deepEqual(names('review'), ['error', 'watch', 'result']);
});

function luminance(color) {
  const [red, green, blue] = color.slice(1).match(/.{2}/g).map((hex) => {
    const channel = Number.parseInt(hex, 16) / 255;
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
}

for (const [mode, theme] of Object.entries(themes)) {
  test(`${mode} workspace and action text keep a 4.5:1 contrast ratio`, () => {
    const check = (foreground, background) => {
      const [dark, light] = [luminance(theme[foreground]), luminance(theme[background])].sort((a, b) => a - b);
      assert((light + 0.05) / (dark + 0.05) >= 4.5, `${foreground} on ${background}`);
    };
    for (const token of ['foreground', 'muted', 'brandText', 'success', 'danger', 'review']) {
      for (const surface of ['background', 'surface', 'surfaceHover']) check(token, surface);
    }
    check('brandText', 'brandSoft');
    check('background', 'foreground');
  });
}

test('compact button sizes preserve a separate touch target', () => {
  assert(metrics.buttonSmall < metrics.button);
  assert(metrics.button < metrics.control && metrics.control >= 44);
});

test('a rounded terminal grid settles at a fixed width and still follows real resizes', () => {
  // WebKit measures the same font at 363 px for 49 columns and 371 px for 50.
  assert.equal(fitTerminalCells(370.5, 371, 50), 49);
  assert.equal(fitTerminalCells(370.5, 363, 49), 49);
  assert.equal(fitTerminalCells(372, 363, 49), 50);
  assert.equal(fitTerminalCells(740, 363, 49), 99);
  assert.equal(fitTerminalCells(300, 525, 35), 20);
});

test('terminal keyboard mode distinguishes the keyboard from browser chrome and pinch zoom', () => {
  assert.equal(keyboardIsOpen(844, 470, 1), true);
  assert.equal(keyboardIsOpen(844, 776, 1), false);
  assert.equal(keyboardIsOpen(844, 470, 1.5), false);
});

test('workspace groups keep favorites first and share lane labels and context', () => {
  const working = { state: 'working', agent: 'codex', project: 'Pitwall', workspace: 'Review' };
  const favorite = { state: 'monitoring', favorite: true, agent: 'hermes', workspace: 'Review' };
  const waiting = { state: 'asking', urgent: true, agent: 'claude', workspace: 'Review' };
  assert.deepEqual(lanesInGroup([working, favorite, waiting], 'active'), [favorite, working]);
  assert.deepEqual(lanePresentation(waiting), ['Urgent', 'warning']);
  assert.deepEqual(lanePresentation(favorite), ['Monitoring', 'success']);
  assert.equal(laneContext(working), 'Pitwall · Codex');
  assert.equal(laneContext(favorite), 'Review · Hermes');
});

test('workspace search combines lane text and the selected filter', () => {
  const active = { name: 'Docs', state: 'working', agent: 'hermes', project: 'Pitwall', workspace: 'Local' };
  const favorite = { name: 'Export', state: 'done', agent: 'codex', project: 'Pitwall', favorite: true };
  const waiting = { name: 'Design', state: 'asking', agent: 'claude', urgent: true };
  const failure = { name: 'Failed sync', state: 'failed', unread: true };
  const lanes = [active, favorite, waiting, failure];
  assert.deepEqual(Object.keys(laneFilters), ['all', 'attention', 'active', 'review', 'favorites']);
  assert.deepEqual(findLanes(lanes, '   HERMES  working   local  ', 'active'), [active]);
  assert.deepEqual(findLanes(lanes, 'workspace local working', 'active'), [active]);
  assert.deepEqual(findLanes(lanes, 'pitwall'), [active, favorite]);
  assert.deepEqual(findLanes(lanes, ' urgent claude ', 'attention'), [waiting]);
  assert.equal(laneFilters.review, 'Unread');
  assert.deepEqual(findLanes(lanes, '', 'review'), [favorite, failure]);
  assert.deepEqual(findLanes([{ ...failure, unread: false }], '', 'review'), []);
  assert.deepEqual(findLanes(lanes, 'pitwall', 'favorites'), [favorite]);
  assert.deepEqual(findLanes(lanes, 'hermes', 'favorites'), []);
  assert.equal(emptyLanesMessage([], 'favorites'), 'No agent lanes are available.');
  assert.equal(emptyLanesMessage([active], 'favorites'), 'No favorites yet.');
  assert.equal(emptyLanesMessage(lanes, 'favorites'), 'No lanes match this view.');
});

test('an unread result with a monitor stays active and appears under the Unread filter', () => {
  const monitored = { name: 'Build', state: 'monitoring', monitoring: true, unread: true };
  const failed = { name: 'Sync', state: 'failed', monitoring: true, unread: true };
  const acknowledged = { ...monitored, unread: false };
  assert.deepEqual(lanePresentation(monitored), ['Unread · Monitoring', 'success']);
  assert.deepEqual(lanePresentation(failed), ['Failed · Unread', 'danger']);
  const unread = findLanes([monitored, failed, acknowledged], '', 'review');
  assert.deepEqual(lanesInGroup(unread, 'review', 'review'), [monitored, failed]);
  assert.deepEqual(lanesInGroup(unread, 'active', 'review'), []);
  assert.deepEqual(findLanes([monitored, failed, acknowledged], '', 'attention'), [failed]);
  assert.deepEqual(lanesInGroup([monitored, failed, acknowledged], 'active'), [monitored, acknowledged]);
});

test('web and iPhone report partial terminal access and accept older snapshots', () => {
  assert.equal(sourceNotice(), '');
  assert.equal(sourceNotice({ tmux: 'available' }), '');
  assert.equal(sourceNotice({ tmux: 'available', 'local-pty': 'available' }), '');
  assert.equal(sourceNotice({ tmux: 'available', 'local-pty': 'unavailable' }), 'Local PTY unavailable');
  assert.equal(sourceNotice({ tmux: 'unavailable', 'local-pty': 'available' }), 'tmux unavailable');
});
