import { laneAction } from './controls.js';
import { element, laneKey, laneLabel, laneRow, laneStateLabel, timeLabel, usageCards } from './components.js';
import { emptyLanesMessage, findLanes, keyboardIsOpen, laneContext, laneFilters, laneGroups, lanesInGroup, sourceNotice } from './design.mjs';
import {
  controlledRequest,
  controlling,
  embeddedTerminal as embedded,
  interruptedInputNotice,
  prepareTerminalReload,
  selectTerminalDraft,
  startControl,
  stopControl,
  streamTimeout,
} from './terminal.js';
import {
  clearHistory,
  openHistorySearch,
  resetHistorySearch,
  showTerminalScreen,
  updateHistory,
} from './terminal-history.js';
import { configureNotifications } from './notifications.js';
import { createReceiptStore } from './agent-receipts.mjs';
import { projectLaunch, showAgentChoices } from './agent-launch.js';
import { reviewQueue } from './review.js';

const byId = (id) => document.getElementById(id);
const uiBuild = document.querySelector('meta[name="pitwall-ui"]')?.content;
const uiUpdates = [...document.querySelectorAll('[data-ui-update]')];
for (const [name, { label }] of Object.entries(laneGroups)) {
  byId(`${name}-title`).prepend(document.createTextNode(`${label} `));
}
const terminal = byId('terminal');
const controlButton = byId('terminal-control');
const nextRequestButton = byId('terminal-next-request');
const reviewButton = byId('terminal-review');
const terminalFavorite = byId('terminal-favorite');
const terminalBookmark = byId('terminal-bookmark');
const bookmarksButton = byId('bookmarks-open');
const workspaceMore = byId('workspace-more');
const compactWorkspace = matchMedia('(max-width: 37rem)');
workspaceMore.open = !compactWorkspace.matches;
compactWorkspace.addEventListener('change', ({ matches }) => { workspaceMore.open = !matches; });
document.addEventListener('pointerdown', (event) => {
  if (compactWorkspace.matches && workspaceMore.open &&
      !workspaceMore.contains(event.target) && !event.target.closest('dialog[open]')) {
    workspaceMore.open = false;
  }
});
workspaceMore.addEventListener('keydown', (event) => {
  if (!compactWorkspace.matches || !workspaceMore.open || event.key !== 'Escape') return;
  event.preventDefault();
  workspaceMore.open = false;
  workspaceMore.querySelector('summary').focus();
});
byId('usage-link').addEventListener('click', () => {
  if (compactWorkspace.matches) workspaceMore.open = false;
});
const laneSwitcher = byId('lane-switcher');
const switchLaneButton = byId('terminal-switch');
const switchSearch = byId('lane-switch-search');
const switchOptions = byId('lane-switch-options');
const terminalLanes = byId('terminal-lanes');
const laneSearch = byId('search');
const workspaceSelect = byId('workspace-filter');
const recovery = byId('recovery');
const recoveryButton = byId('recovery-open');
const recoverySearch = byId('recovery-search');
const recoveryRows = byId('recovery-rows');
const savedDate = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'medium' });
const newAgent = byId('new-agent');
const newAgentButton = byId('terminal-new');
const query = new URLSearchParams(location.search);
const embeddedRecovery = query.get('view') === 'recovery' && Boolean(window.ReactNativeWebView);
const embeddedLaunch = query.get('view') === 'launch' && Boolean(window.ReactNativeWebView);
const embeddedReview = query.get('view') === 'review' && Boolean(window.ReactNativeWebView);
let requestedLane = query.get('lane');
const requestedConversation = query.get('conversation');
const alertRequest = query.get('request');
const alertReview = query.get('review');
const attentionLink = alertRequest !== null || (query.get('filter') === 'attention' && !query.has('mode'));
const alertLink = attentionLink || alertReview !== null;
let latest;
let loading = false;
const filters = [...byId('filters').querySelectorAll('button')];
for (const item of filters) item.textContent = laneFilters[item.dataset.filter];
let filter = filters.find((button) => button.dataset.filter === query.get('filter'))?.dataset.filter || 'all';
let workspaceFilter = '';
let events;
let workspacePoll;
let workspaceEventAt = -Infinity;
let workspaceFrame = 0;
let checkedAt;
let terminalEvents;
let terminalLane;
const requestChangedNotice = 'Request changed · Enable input to continue';
let terminalNotice = '';
let requestFlow = false;
let reviewJob;
let reviewed;
let staleReview;
let reviewNotice = '';
const pendingFavorites = new Set();
const receipts = createReceiptStore(embedded || embeddedRecovery || embeddedLaunch);

function previewConversationMatches(lane, conversation) {
  // A local terminal link can be created before the first Codex event supplies an ID.
  return (lane.conversation ?? '') === conversation || (lane.backend === 'pty' && conversation === '');
}

const launchAgent = projectLaunch(receipts, {
  embedded: embeddedLaunch,
  async openTerminal({ terminal: target, conversation, state }, commit, { preview }) {
    if (embeddedLaunch) {
      if (commit()) window.ReactNativeWebView.postMessage(`open-launch-terminal:${target}:${conversation ?? ''}`);
      return;
    }
    await refresh();
    const lane = latest?.lanes.find((item) => item.terminal === target
      && (state === 'setup' || previewConversationMatches(item, conversation)));
    if (!lane) throw new Error('Agent no longer available');
    if (commit()) openTerminal(lane, { preview });
  },
});
const review = reviewQueue({
  openTerminal(lane) {
    if (embeddedReview) window.ReactNativeWebView.postMessage(`open-review-terminal:${lane.terminal}:${lane.conversation ?? ''}`);
    else openTerminal(lane, { preview: true });
  },
  embedded: embeddedReview,
  refresh,
});
let takeoverLane;
let takeoverJob;

function pressed(button, value) {
  button.setAttribute('aria-pressed', String(value));
}

function replaceText(node, value) {
  if (node.textContent !== value) node.textContent = value;
}

function showUiUpdate(build) {
  if (!uiBuild || !build) return;
  const available = uiBuild !== build;
  for (const notice of uiUpdates) {
    if (notice.hidden !== available) continue;
    notice.hidden = !available;
    replaceText(notice.firstElementChild, available ? 'Update available' : '');
  }
}

function otherTerminals() {
  if (!terminalLane) return [];
  return latest.lanes.filter((lane) => lane.terminal && lane.terminal !== terminalLane.terminal);
}

function lanePickerRow(lane, select) {
  const item = element('li');
  const button = element('button', '', 'control');
  button.type = 'button';
  button.dataset.terminal = lane.terminal;
  const copy = element('span', '', 'lane-copy');
  copy.append(element('strong', lane.name), element('span', laneContext(lane), 'lane-meta'));
  button.append(copy, laneStateLabel(lane));
  button.addEventListener('click', () => select(lane.terminal));
  item.append(button);
  return item;
}

function showTerminalLanes() {
  const focused = terminalLanes.contains(document.activeElement) && document.activeElement.dataset.terminal;
  const lanes = latest.lanes.filter((lane) => lane.terminal);
  terminalLanes.replaceChildren(...lanes.map((lane) => {
    const item = lanePickerRow(lane, (id) => {
      const current = otherTerminals().find((candidate) => candidate.terminal === id);
      if (current) openTerminal(current, { focusInput: false, preview: true });
    });
    if (lane.terminal === terminalLane?.terminal) item.firstElementChild.setAttribute('aria-current', 'true');
    return item;
  }));
  if (focused) {
    const next = [...terminalLanes.querySelectorAll('button')].find((button) => button.dataset.terminal === focused);
    (next || byId('terminal-close')).focus({ preventScroll: true });
  }
}

function showSwitchOptions() {
  const others = otherTerminals();
  switchLaneButton.disabled = !others.length;
  if (!laneSwitcher.open) return;
  const focused = document.activeElement?.dataset.terminal;
  const rows = findLanes(others, switchSearch.value);
  rows.sort((a, b) => Number(b.urgent) - Number(a.urgent) || Number(b.favorite) - Number(a.favorite));
  switchOptions.replaceChildren(...rows.map((lane) => lanePickerRow(lane, (id) => {
    const selected = otherTerminals().find((item) => item.terminal === id);
    if (!selected) return;
    laneSwitcher.close();
    openTerminal(selected, { focusInput: false, preview: true });
    switchLaneButton.focus({ preventScroll: true });
  })));
  byId('lane-switch-empty').hidden = rows.length > 0;
  if (focused) {
    const restored = Array.from(switchOptions.querySelectorAll('button')).find(
      (button) => button.dataset.terminal === focused,
    );
    (restored || switchSearch).focus({ preventScroll: true });
  }
}

function viewFocus() {
  const active = document.activeElement;
  const lane = active.closest('.lane');
  return lane ? [lane.dataset.lane, active.dataset.action] : null;
}

function focusLane(key, action) {
  const row = [...document.querySelectorAll('.lane')].find((item) => item.dataset.lane === key);
  const target = row?.querySelector(`[data-action="${action}"]`);
  (target || (byId('list-controls').hidden ? byId('refresh') : byId('search'))).focus({ preventScroll: true });
}

function showWorkspaceOptions() {
  const names = new Set(latest.lanes.map((lane) => lane.project || lane.workspace));
  const focused = document.activeElement === workspaceSelect;
  workspaceSelect.hidden = names.size < 2 && !workspaceFilter;
  if (focused && workspaceSelect.hidden) laneSearch.focus();
  if (workspaceFilter) names.add(workspaceFilter);
  const choices = ['', ...[...names].sort((a, b) => a.localeCompare(b))];
  if (
    choices.length === workspaceSelect.options.length &&
    choices.every((name, index) => workspaceSelect.options[index].value === name)
  )
    return;
  workspaceSelect.replaceChildren(...choices.map((name) => new Option(name || 'All workspaces', name)));
  workspaceSelect.value = workspaceFilter;
}

function displayLanes() {
  const focused = viewFocus();
  const expanded = new Set(
    [...document.querySelectorAll('.lane details[open]')].map((item) => item.closest('.lane').dataset.lane),
  );
  const workspace = workspaceFilter
    ? latest.lanes.filter((lane) => (lane.project || lane.workspace) === workspaceFilter)
    : latest.lanes;
  const matches = findLanes(workspace, laneSearch.value, filter);
  let visible = 0;
  for (const name of Object.keys(laneGroups)) {
    const lanes = lanesInGroup(matches, name, filter);
    visible += lanes.length;
    byId(`${name}-section`).hidden = !lanes.length;
    replaceText(byId(`${name}-count`), String(lanes.length));
    byId(name).replaceChildren(
      ...lanes.map((lane) =>
        laneRow(
          lane,
          expanded,
          openTerminal,
          latest.control && lane.terminal ? setFavorite : null,
          pendingFavorites.has(lane.terminal),
          launchAgent.resume,
        ),
      ),
    );
  }
  byId('list-controls').hidden = !latest.lanes.length;
  byId('empty').hidden = visible > 0;
  replaceText(byId('empty'), emptyLanesMessage(latest.lanes, filter));
  if (focused && !terminal.open) focusLane(...focused);
}

function showTerminalHeading() {
  terminalFavorite.hidden = !terminalLane || !latest.control;
  newAgentButton.hidden = !terminalLane || !latest.control || terminalLane.backend === "pty";
  terminalBookmark.hidden = !terminalLane?.conversation || !latest.bookmarks || terminalLane.backend === "pty";
  if (!terminalLane) return;
  replaceText(byId('terminal-title'), terminalLane.name);
  replaceText(byId('terminal-context'), laneContext(terminalLane));
  switchLaneButton.setAttribute('aria-label', `${terminalLane.name}, switch lane`);
  pressed(terminalFavorite, terminalLane.favorite);
  terminalFavorite.setAttribute('aria-disabled', String(pendingFavorites.has(terminalLane.terminal)));
}

async function agentRequest(target, action, payload, isCurrent, name = '') {
  if (!receipts.get(target)) {
    const request = crypto.randomUUID();
    try {
      return await laneAction(action, { ...payload, request }, isCurrent, () => {
        receipts.save(target, { request, name });
      });
    } catch (error) {
      if (!receipts.get(target)) throw error;
    }
  }
  if (!isCurrent()) return null;
  return laneAction('request-status', { request: receipts.get(target).request }, isCurrent);
}

function offerRequestStatus(button, label, notice, detail, dismiss) {
  button.textContent = 'Check status';
  button.setAttribute('aria-label', label);
  button.disabled = false;
  if (dismiss) dismiss.hidden = false;
  replaceText(notice, detail);
}

async function setFavorite(lane) {
  if (pendingFavorites.has(lane.terminal)) return;
  const notice = byId(terminal.open ? 'terminal-feedback' : 'lane-action-status');
  pendingFavorites.add(lane.terminal);
  replaceText(notice, '');
  displayLanes();
  showTerminalHeading();
  try {
    const response = await laneAction('favorite', { lane: lane.terminal, conversation: lane.conversation ?? '', favorite: !lane.favorite });
    if (!response.ok) throw new Error('Favorite unavailable');
    await refresh();
  } catch {
    replaceText(notice, 'Could not change favorite. Refresh and try again.');
  } finally {
    pendingFavorites.delete(lane.terminal);
    displayLanes();
    showTerminalHeading();
  }
}

function waitingLanes() {
  return latest.lanes
    .filter((lane) => lane.state === 'asking' && lane.terminal)
    .sort((a, b) => Number(b.urgent) - Number(a.urgent) || (a.since ?? Infinity) - (b.since ?? Infinity));
}

function showTerminalActivity() {
  const panel = byId('terminal-request');
  const prompt = byId('terminal-request-question');
  const canReview = latest?.control && terminalLane?.review && terminalLane.review !== reviewed;
  const showRequest = terminalLane && requestFlow;
  const waiting = showRequest ? waitingLanes() : [];
  const position = waiting.findIndex((lane) => lane.terminal === terminalLane.terminal);
  const label = reviewNotice || (canReview ? laneLabel(terminalLane) : '');
  const nextHidden = !showRequest || waiting.length <= Number(position >= 0);
  if (
    (nextHidden && document.activeElement === nextRequestButton) ||
    (!canReview && document.activeElement === reviewButton)
  ) {
    byId('terminal-close').focus({ preventScroll: true });
  }
  panel.hidden = !terminalLane || !(label || showRequest);
  replaceText(
    byId('terminal-request-position'),
    label || (position < 0 ? 'Request cleared' : `Request ${position + 1} of ${waiting.length}`),
  );
  replaceText(prompt, position < 0 ? '' : terminalLane.question || 'Waiting for your response in the terminal.');
  prompt.hidden = !prompt.textContent;
  nextRequestButton.hidden = nextHidden;
  reviewButton.hidden = !canReview;
  const reviewDisabled = Boolean(reviewJob || (canReview && terminalLane.review === staleReview));
  reviewButton.setAttribute('aria-disabled', String(reviewDisabled));
  placeTerminalActions();
}

function display(snapshot, fresh = false) {
  const activeLane = terminalLane && snapshot.lanes.find((lane) => lane.terminal === terminalLane.terminal);
  if (terminalLane && !activeLane) {
    terminalEvents?.close();
    terminalEvents = undefined;
    terminalLane = undefined;
    clearTakeover();
    if (laneSwitcher.open) laneSwitcher.close();
    switchLaneButton.disabled = true;
    reviewJob = undefined;
    stopControl();
    selectTerminalDraft();
    controlButton.hidden = true;
    clearHistory();
    terminalStatus('offline', 'This terminal is no longer available');
  } else if (terminalLane && latest?.control !== snapshot.control) {
    controlButton.hidden = !snapshot.control;
    if (!snapshot.control && controlling()) previewTerminal();
  }
  const lanesChanged =
    !latest || latest.control !== snapshot.control || JSON.stringify(latest.lanes) !== JSON.stringify(snapshot.lanes);
  const usageChanged = !latest || JSON.stringify(latest.usage) !== JSON.stringify(snapshot.usage);
  latest = snapshot;
  review.update(snapshot, workspaceFilter);
  recoveryButton.hidden = !snapshot.control;
  bookmarksButton.hidden = !snapshot.bookmarks;
  byId('launch-open').hidden = !snapshot.control;
  if (activeLane) {
    const changedConversation = (activeLane.conversation ?? '') !== (terminalLane.conversation ?? '');
    const firstConversation = activeLane.backend === 'pty' && !terminalLane.conversation && activeLane.conversation;
    if (activeLane.state === 'asking' && terminalLane.state !== 'asking') reviewNotice = '';
    if (reviewed && activeLane.review && activeLane.review !== reviewed) reviewNotice = '';
    terminalLane = activeLane;
    if (changedConversation) {
      if (!embedded) history.replaceState(history.state, '', privateTerminalLink(activeLane, location.href));
      terminalEvents?.close();
      terminalEvents = undefined;
      clearTakeover();
      reviewJob = undefined;
      reviewed = undefined;
      staleReview = undefined;
      reviewNotice = '';
      requestFlow = false;
      previewTerminal(interruptedInputNotice() || (firstConversation ? '' : 'Agent session changed · Enable input to continue'));
      clearHistory();
      selectTerminalDraft(activeLane.terminal, activeLane.conversation);
    }
    const request = controlledRequest();
    const waitingForAnswer = activeLane.state === 'asking';
    if ((request && (!waitingForAnswer || activeLane.request !== request)) ||
      (activeLane.backend === "pty" && controlling() && waitingForAnswer && !request)) {
      previewTerminal(interruptedInputNotice() || (waitingForAnswer ? requestChangedNotice : ''));
    } else if (!waitingForAnswer && terminalNotice === requestChangedNotice) {
      terminalEvents?.close();
      terminalEvents = undefined;
      previewTerminal('');
    }
    requestFlow ||= activeLane.state === 'asking';
  }
  showTerminalHeading();
  showTerminalActivity();
  configureNotifications(snapshot.push);
  replaceText(byId('workspace'), snapshot.workspace);
  const total = snapshot.lanes.length + (snapshot.lanes.length === 1 ? ' lane' : ' lanes');
  const notice = sourceNotice(snapshot.sources);
  replaceText(byId('lane-total'), notice ? total + ' · ' + notice : total);
  byId('lane-total').hidden = false;
  byId('dashboard').hidden = false;
  if (lanesChanged) {
    showWorkspaceOptions();
    displayLanes();
    showSwitchOptions();
    if (terminal.open) showTerminalLanes();
  }
  const linkedLane = requestedLane && snapshot.lanes.find((item) =>
    item.terminal === requestedLane && (requestedConversation === null || (item.conversation ?? '') === requestedConversation ||
      (query.get('mode') === 'preview' && !alertLink && previewConversationMatches(item, requestedConversation))));
  if (requestedLane && (fresh || (linkedLane && !alertLink))) {
    const lane = linkedLane;
    requestedLane = null;
    if (alertReview !== null && (!lane?.unread || lane.state === 'failed' || lane.review !== alertReview)) {
      clearTerminalLink();
      replaceText(byId('lane-action-status'), 'This unread result is no longer available.');
    } else if (attentionLink && (lane?.state !== 'asking' || (alertRequest && lane.request !== alertRequest))) {
      clearTerminalLink();
      replaceText(byId('lane-action-status'), 'This request has already cleared or changed.');
    } else if (lane && !terminal.open) {
      openTerminal(lane, { focusInput: false, preview: alertReview !== null || query.get('mode') === 'preview' });
    } else if (embedded) window.ReactNativeWebView.postMessage('close-terminal');
    else if (!lane) replaceText(byId('lane-action-status'), 'The linked terminal is no longer available.');
  }
  if (usageChanged) {
    byId('usage').replaceChildren(...usageCards(snapshot.usage));
    byId('limits').hidden = !snapshot.usage.length;
    byId('usage-link').hidden = !snapshot.usage.length;
  }
}

function receiveSnapshot(snapshot, fresh = false) {
  showUiUpdate(snapshot.uiBuild);
  checkedAt = snapshot.updatedAt;
  if (!latest || latest.epoch !== snapshot.epoch || latest.revision !== snapshot.revision ||
      (fresh && requestedLane))
    display(snapshot, fresh);
}

function status(state, detail) {
  byId('connection').dataset.state = state === 'polling' ? 'live' : state;
  replaceText(byId('status'), detail || { live: 'Live', polling: 'Polling', offline: 'Offline' }[state]);
  const time = byId('status-time');
  time.hidden = !latest;
  if (latest) {
    time.dateTime = new Date(checkedAt * 1000).toISOString();
    replaceText(time, timeLabel(checkedAt));
    time.title = `Last updated ${time.textContent}`;
  }
}

function workspaceStreamIsFresh() {
  return performance.now() - workspaceEventAt < streamTimeout;
}

function stopWorkspacePoll() {
  clearTimeout(workspacePoll);
  workspacePoll = undefined;
}

function scheduleWorkspacePoll(delay) {
  if (workspacePoll !== undefined || document.hidden || !navigator.onLine) return;
  workspacePoll = setTimeout(async () => {
    workspacePoll = undefined;
    if (document.hidden || !navigator.onLine) return;
    if (workspaceStreamIsFresh()) {
      scheduleWorkspacePoll(workspaceEventAt + streamTimeout - performance.now());
      return;
    }
    await refresh({ recent: true });
    if (!workspaceStreamIsFresh()) scheduleWorkspacePoll(8000);
  }, delay);
}

function workspaceLive() {
  workspaceEventAt = performance.now();
  status('live');
  stopWorkspacePoll();
  scheduleWorkspacePoll(streamTimeout);
}

function terminalStatus(state, label) {
  byId('terminal-connection').dataset.state = state;
  replaceText(byId('terminal-status'), label);
}

function closeStreams() {
  stopWorkspacePoll();
  workspaceEventAt = -Infinity;
  events?.close();
  terminalEvents?.close();
  if (controlling() && terminal.open) {
    terminalNotice = interruptedInputNotice();
    terminalStatus('pending', terminalNotice || 'Paused · Read only');
  }
  showTerminalScreen(stopControl());
  events = undefined;
  terminalEvents = undefined;
}

function connect() {
  if (document.hidden) return;
  if (!navigator.onLine) {
    status('offline');
    return;
  }
  if (events && events.readyState !== EventSource.CLOSED) return;
  const stream = new EventSource('/api/events?heartbeat=1');
  let epoch;
  events = stream;
  scheduleWorkspacePoll(latest ? streamTimeout : 1200);
  stream.onmessage = (event) => {
    if (events !== stream) return;
    const snapshot = JSON.parse(event.data);
    epoch = snapshot.epoch;
    if (latest && latest.epoch !== epoch) {
      workspaceEventAt = -Infinity;
      refresh();
      return;
    }
    workspaceFrame += 1;
    if (!latest || snapshot.revision >= latest.revision) receiveSnapshot(snapshot);
    workspaceLive();
    if (requestedLane && alertLink) refresh();
  };
  stream.addEventListener('heartbeat', (event) => {
    if (events !== stream) return;
    const [revision, timestamp] = JSON.parse(event.data);
    if (!latest || latest.epoch !== epoch) return;
    if (revision === latest.revision) checkedAt = timestamp;
    workspaceLive();
  });
  stream.addEventListener('reconnect', () => {
    if (events !== stream) return;
    stream.close();
    events = undefined;
    connect();
  });
  stream.onerror = () => {
    if (events !== stream) return;
    if (workspaceStreamIsFresh()) stopWorkspacePoll();
    workspaceEventAt = -Infinity;
    scheduleWorkspacePoll(1200);
  };
  if (terminalLane) connectTerminal();
}

function connectTerminal() {
  if (!terminal.open || !terminalLane || document.hidden || !navigator.onLine || terminalEvents || controlling())
    return;
  const previewTarget = new URLSearchParams({ lane: terminalLane.terminal, conversation: terminalLane.conversation ?? '' });
  const abort = new AbortController();
  let stream;
  let retryStreamAt = -Infinity;
  let retry;
  let polling = false;
  let liveFrames = 0;
  let liveAt = -Infinity;
  let usedPoll = false;
  const connection = {
    close() {
      abort.abort();
      cancelRetry();
      stream?.close();
    },
  };
  terminalEvents = connection;

  function cancelRetry() {
    clearTimeout(retry);
    retry = undefined;
  }

  function scheduleRetry(delay) {
    if (retry === undefined && !polling && !abort.signal.aborted) retry = setTimeout(poll, delay);
  }

  async function poll() {
    retry = undefined;
    const remaining = liveAt + streamTimeout - performance.now();
    if (remaining > 0) {
      scheduleRetry(remaining);
      return;
    }
    polling = true;
    const before = liveFrames;
    try {
      const response = await fetch(`/api/terminal/preview?${previewTarget}`, {
        signal: AbortSignal.any([abort.signal, AbortSignal.timeout(6000)]),
      });
      if (!response.ok) throw new Error('Terminal preview unavailable');
      const { output } = await response.json();
      if (abort.signal.aborted || liveFrames !== before) return;
      updateHistory(output);
      usedPoll = true;
      terminalStatus('live', terminalNotice ? `Polling · ${terminalNotice}` : 'Polling · Read only');
      if (stream.readyState === EventSource.CLOSED && performance.now() >= retryStreamAt) openStream();
    } catch {
      if (!abort.signal.aborted && liveFrames === before) terminalStatus('pending', terminalNotice || 'Reconnecting preview');
    } finally {
      polling = false;
      scheduleRetry(liveFrames === before ? 4000 : Math.max(0, liveAt + streamTimeout - performance.now()));
    }
  }

  function previewLive() {
    liveFrames += 1;
    liveAt = performance.now();
    cancelRetry();
    scheduleRetry(streamTimeout);
    terminalStatus('live', terminalNotice ? `Read only · ${terminalNotice}` : 'Live · Read only');
  }
  function openStream() {
    stream?.close();
    const source = new EventSource(`/api/terminal?${previewTarget}&heartbeat=1`);
    stream = source;
    retryStreamAt = performance.now() + 8000;
    const isCurrent = () => terminalEvents === connection && stream === source;
    source.onmessage = (event) => {
      if (!isCurrent()) return;
      usedPoll = false;
      updateHistory(JSON.parse(event.data).output);
      previewLive();
    };
    source.addEventListener('heartbeat', () => {
      if (!isCurrent()) return;
      // Reopen for a full frame when a poll advanced beyond this stream.
      if (usedPoll) openStream();
      else previewLive();
    });
    source.addEventListener('reconnect', () => {
      if (isCurrent()) openStream();
    });
    source.onerror = () => {
      if (!isCurrent()) return;
      liveAt = -Infinity;
      cancelRetry();
      if (!polling && !usedPoll) terminalStatus('pending', terminalNotice || 'Reconnecting preview');
      scheduleRetry(usedPoll ? 4000 : 1200);
    };
  }
  openStream();
  scheduleRetry(2500);
}

function previewTerminal(notice = interruptedInputNotice()) {
  showTerminalScreen(stopControl());
  terminalNotice = notice;
  terminalStatus('pending', notice || 'Connecting preview');
  connectTerminal();
}

function clearTakeover() {
  takeoverLane = undefined;
  takeoverJob = undefined;
  controlButton.removeAttribute('aria-busy');
}

async function takeOver(lane) {
  if (takeoverJob || !navigator.onLine || document.hidden) return;
  const job = { lane: lane.terminal, conversation: lane.conversation ?? '' };
  takeoverJob = job;
  controlButton.setAttribute('aria-busy', 'true');
  const isCurrent = () => takeoverJob === job && !document.hidden && latest.control;
  try {
    const response = await laneAction('takeover', job, isCurrent);
    if (!response || !isCurrent()) return;
    if (!response.ok) throw new Error('Control unavailable');
    enableInput(true);
  } catch {
    if (isCurrent()) terminalStatus('live', 'Could not take control. Try again.');
  } finally {
    if (takeoverJob === job) {
      takeoverJob = undefined;
      controlButton.removeAttribute('aria-busy');
    }
  }
}

function enableInput(focusInput) {
  if (!terminalLane || !latest.control || document.hidden) return;
  if (!navigator.onLine) {
    terminalStatus('offline', 'Offline');
    return;
  }
  terminalEvents?.close();
  terminalEvents = undefined;
  terminalNotice = '';
  clearTakeover();
  resetHistorySearch();
  startControl(terminalLane, {
    report: terminalStatus,
    unavailable(notice, busy) {
      previewTerminal(notice);
      if (busy) {
        takeoverLane = terminalLane?.terminal;
        controlButton.textContent = 'Take over';
        controlButton.title = 'Take control from another browser';
      }
      if (terminal.open) controlButton.focus({ preventScroll: true });
    },
    focusInput,
  });
}

function openTerminal(lane, { focusInput = true, preview = false } = {}) {
  const online = navigator.onLine;
  stopControl();
  terminalEvents?.close();
  terminalEvents = undefined;
  terminalNotice = '';
  clearHistory();
  clearTakeover();
  terminalLane = lane;
  selectTerminalDraft(lane.terminal, lane.conversation);
  if (!embedded) history.replaceState(history.state, '', privateTerminalLink(lane, location.href));
  requestFlow = lane.state === 'asking';
  reviewJob = undefined;
  reviewed = undefined;
  staleReview = undefined;
  reviewNotice = '';
  controlButton.hidden = !latest.control;
  terminal.dataset.trigger = laneKey(lane);
  showTerminalHeading();
  terminalStatus(online ? 'pending' : 'offline', online ? 'Connecting' : 'Offline');
  showTerminalActivity();
  showSwitchOptions();
  showTerminalLanes();
  if (!terminal.open) terminal.showModal();
  if (latest.control && !preview && online) enableInput(focusInput);
  else connectTerminal();
}

async function refresh({ recent = false } = {}) {
  if (loading) return;
  loading = true;
  const framesAtStart = workspaceFrame;
  byId('refresh').setAttribute('aria-busy', 'true');
  try {
    const response = await fetch(recent ? '/api/snapshot?recent=1' : '/api/snapshot', {
      signal: AbortSignal.timeout(6000),
    });
    if (response.status === 429) {
      if (!workspaceStreamIsFresh()) status('pending', latest ? 'Busy · Last update' : 'Waiting for Mac');
      return;
    }
    if (response.status === 503) {
      const { workspaceStatus, uiBuild: build } = await response.json();
      showUiUpdate(build);
      const detail = {
        'tmux-unavailable': 'tmux unavailable',
        'pitwall-not-loaded': 'Pitwall not loaded in tmux',
        'codex-unavailable': 'Codex App Server unavailable',
      }[workspaceStatus];
      if (!workspaceStreamIsFresh()) status('offline', detail);
      return;
    }
    if (!response.ok) throw new Error('Workspace unavailable');
    const snapshot = await response.json();
    const newer = !latest || (snapshot.epoch === latest.epoch
      ? snapshot.revision >= latest.revision
      : workspaceFrame === framesAtStart);
    if (newer) receiveSnapshot(snapshot, true);
    else if (requestedLane) display(latest, true);
    status(workspaceStreamIsFresh() ? 'live' : 'polling');
    connect();
  } catch {
    if (!workspaceStreamIsFresh()) status('offline');
  } finally {
    loading = false;
    byId('refresh').removeAttribute('aria-busy');
  }
}

byId('refresh').addEventListener('click', refresh);
terminalFavorite.addEventListener('click', () => {
  if (terminalLane && latest.control) setFavorite(terminalLane);
});
function privateTerminalLink(lane, base = location.origin) {
  const link = new URL(base);
  link.searchParams.delete('request');
  link.searchParams.delete('review');
  link.searchParams.set('lane', lane.terminal);
  link.searchParams.set('conversation', lane.conversation ?? '');
  link.searchParams.set('mode', 'preview');
  return link.href;
}

for (const notice of uiUpdates) {
  notice.querySelector('button').addEventListener('click', () => {
    const blocked = prepareTerminalReload();
    if (blocked) {
      replaceText(notice.firstElementChild, blocked);
      return;
    }
    if (terminalLane) history.replaceState(history.state, '', privateTerminalLink(terminalLane, location.href));
    location.reload();
  });
}

function clearTerminalLink() {
  const url = new URL(location.href);
  url.searchParams.delete('lane');
  url.searchParams.delete('conversation');
  url.searchParams.delete('mode');
  url.searchParams.delete('request');
  url.searchParams.delete('review');
  history.replaceState(history.state, '', url.href);
}

byId('terminal-link').addEventListener('click', async () => {
  if (!terminalLane) return;
  const notice = byId('terminal-feedback');
  try {
    await navigator.clipboard.writeText(privateTerminalLink(terminalLane));
    replaceText(notice, 'Private link copied.');
  } catch {
    replaceText(notice, 'Could not copy the link.');
  }
});
const share = byId('terminal-share');
share.hidden = typeof navigator.share !== 'function';
share.addEventListener('click', async () => {
  if (!terminalLane) return;
  try {
    await navigator.share({ title: 'Pitwall', url: privateTerminalLink(terminalLane) });
  } catch (error) {
    if (error.name !== 'AbortError') replaceText(byId('terminal-feedback'), 'Could not share the link. Copy it instead.');
  }
});
function filterRecovery() {
  const terms = recoverySearch.value.trim().toLowerCase().split(/\s+/);
  let visible = 0;
  for (const row of recoveryRows.children) {
    row.hidden = !terms.every((term) => row.dataset.find.includes(term));
    if (!row.hidden) visible += 1;
  }
  recoverySearch.disabled = !recoveryRows.children.length;
  recoverySearch.parentElement.hidden = recoverySearch.disabled;
  recoveryRows.hidden = visible === 0;
  byId('recovery-empty').hidden = visible > 0 || !recoveryRows.children.length;
}
recoverySearch.addEventListener('input', filterRecovery);
let recoveryRequest;
recovery.addEventListener('close', () => {
  if (recovery.open) return;
  recoveryRequest?.abort();
  if (embeddedRecovery) window.ReactNativeWebView.postMessage('close-recovery');
});

function recoveryRow(target, lane, pending, isCurrent) {
  const name = lane?.name ?? pending.name;
  const notice = byId('recovery-status');
  const row = element('li', '', 'lane saved-lane');
  const copy = element('div', '', 'lane-copy');
  const context = lane ? [laneContext(lane), lane.available === false ? 'Unavailable' : ''].filter(Boolean).join(' · ')
    : pending.dispatched ? 'Resume requested' : 'Pending resume';
  const metadata = element('span', context, 'lane-meta');
  row.dataset.find = `${name} ${context}`.toLowerCase();
  copy.append(element('strong', name), metadata);
  const date = new Date(lane?.updatedAt * 1000);
  if (Number.isFinite(date.getTime())) {
    const time = element('time', savedDate.format(date), 'metadata');
    time.dateTime = date.toISOString();
    copy.append(time);
  }
  const resume = element('button', pending?.dispatched ? 'Check lane' : pending ? 'Check status' : 'Resume', 'control');
  const dismiss = element('button', 'Clear check', 'control');
  resume.type = dismiss.type = 'button';
  resume.disabled = lane?.available === false && !pending;
  resume.setAttribute('aria-label', pending?.dispatched ? `Check lane for ${name}`
    : pending ? `Check resume status for ${name}` : `Resume ${name}`);
  dismiss.setAttribute('aria-label', `Clear resume status check for ${name}`);
  dismiss.hidden = true;
  const unknown = (detail) => offerRequestStatus(resume, `Check resume status for ${name}`, notice, detail, dismiss);
  dismiss.addEventListener('click', () => {
    const dispatched = receipts.get(target)?.dispatched;
    receipts.save(target);
    if (dispatched) {
      openRecovery();
      return;
    }
    replaceText(notice, 'Check the workspace before resuming again.');
    if (lane) {
      const replacement = recoveryRow(target, lane, undefined, isCurrent);
      row.replaceWith(replacement);
      replacement.querySelector('button').focus();
    } else {
      row.remove();
      filterRecovery();
      (recoveryRows.querySelector('button:not(:disabled)') ?? recovery.querySelector('[autofocus]'))?.focus();
    }
  });
  const clickIsCurrent = () => isCurrent() && row.isConnected;
  let terminalTarget;
  resume.addEventListener('click', async () => {
    if (resume.disabled || (!lane && !receipts.get(target))) return;
    resume.disabled = true;
    dismiss.hidden = true;
    const entry = receipts.get(target);
    if (entry?.dispatched) {
      try {
        const progressURL = target.startsWith('restore:pty:')
          ? `/api/launch/progress?request=${entry.request}`
          : `/api/recovery/progress?key=${target.slice('restore:'.length)}`;
        const response = await fetch(progressURL, { signal: AbortSignal.timeout(6000) });
        if (!response.ok) throw new Error('Lane status unavailable');
        const progress = await response.json();
        if (!clickIsCurrent()) return;
        if (progress.state === 'ready') {
          if (terminalTarget === progress.terminal) {
            receipts.save(target);
            if (embeddedRecovery) window.ReactNativeWebView.postMessage(`open-recovery-terminal:${terminalTarget}:${progress.conversation ?? ''}`);
            else location.assign(privateTerminalLink({ terminal: terminalTarget, conversation: progress.conversation }));
            return;
          }
          terminalTarget = progress.terminal;
          if (!lane) metadata.remove();
          resume.classList.add('control-primary');
          resume.textContent = 'Open terminal';
          resume.setAttribute('aria-label', `Open terminal for ${name}`);
          replaceText(notice, 'The agent reconnected. Its terminal is ready.');
        } else {
          terminalTarget = undefined;
          resume.classList.remove('control-primary');
          resume.textContent = 'Check lane';
          resume.setAttribute('aria-label', `Check lane for ${name}`);
          dismiss.hidden = progress.state === 'starting';
          replaceText(notice, progress.state === 'starting' ? 'Waiting for the agent to reconnect.'
            : 'Pitwall could not confirm the reconnect. Check the workspace or clear this check to refresh saved agents.');
        }
      } catch {
        if (clickIsCurrent()) replaceText(notice, 'Could not check the lane. Try again.');
      } finally {
        if (clickIsCurrent()) resume.disabled = false;
      }
      return;
    }
    try {
      const result = await agentRequest(target, 'restore', { saved: lane?.id }, clickIsCurrent, name);
      if (!result || !clickIsCurrent()) return;
      if (result.ok) {
        receipts.save(target, { ...receipts.get(target), dispatched: true });
        if (!lane) replaceText(metadata, 'Resume requested');
        resume.textContent = 'Check lane';
        resume.setAttribute('aria-label', `Check lane for ${name}`);
        resume.disabled = false;
        replaceText(notice, 'Resume requested. Check when the lane is ready.');
        if (!embeddedRecovery) refresh();
      } else {
        const detail = await result.text();
        if (!clickIsCurrent()) return;
        if (result.status === 409) {
          receipts.save(target);
          replaceText(notice, detail);
        } else unknown(detail);
      }
    } catch {
      if (!clickIsCurrent()) return;
      if (receipts.get(target)) unknown('Could not confirm the resume yet. Check the workspace before retrying.');
      else {
        resume.disabled = false;
        replaceText(notice, 'Could not reach Pitwall. Try again.');
      }
    }
  });
  const actions = element('div', '', 'page-actions');
  actions.append(resume, dismiss);
  row.append(copy, actions);
  return row;
}

async function openRecovery() {
  recoveryRequest?.abort();
  const request = new AbortController();
  recoveryRequest = request;
  const isCurrent = () => recovery.open && !request.signal.aborted;
  const notice = byId('recovery-status');
  recoveryRows.replaceChildren();
  recoverySearch.value = '';
  filterRecovery();
  replaceText(notice, 'Loading saved agents…');
  if (!recovery.open) recovery.showModal();
  else byId('recovery-title').focus();
  byId('recovery-retry').hidden = true;
  let saved = [];
  let unavailable = '';
  try {
    const response = await fetch('/api/recovery', { signal: AbortSignal.any([request.signal, AbortSignal.timeout(6000)]) });
    if (response.ok) saved = await response.json();
    else if (response.status === 404) unavailable = 'Enable control on the Mac to resume saved agents.';
    else throw new Error('Saved agents unavailable');
  } catch {
    unavailable = 'Could not load saved agents.';
  }
  if (!isCurrent()) return;
  const pending = new Map(receipts.restores());
  for (const lane of saved) {
    const target = `restore:${lane.backend === 'pty' ? 'pty:' : ''}${lane.receiptKey}`;
    recoveryRows.append(recoveryRow(target, lane, pending.get(target), isCurrent));
    pending.delete(target);
  }
  for (const [target, entry] of pending) {
    recoveryRows.append(recoveryRow(target, undefined, entry, isCurrent));
  }
  filterRecovery();
  byId('recovery-retry').hidden = !unavailable;
  replaceText(notice, unavailable || (recoveryRows.children.length ? '' : 'No saved agents to resume.'));
}
recoveryButton.addEventListener('click', openRecovery);
byId('recovery-retry').querySelector('button').addEventListener('click', openRecovery);

const bookmarks = byId('bookmarks');
const bookmarkForm = byId('bookmark-form');
const bookmarkName = byId('bookmark-name');
const bookmarkSave = byId('bookmark-save');
const bookmarkList = byId('bookmark-list');
const bookmarkStatus = byId('bookmarks-status');
const bookmarkConfirm = byId('bookmark-confirm');
const bookmarkEdit = byId('bookmark-edit');
const newName = byId('bookmark-new-name');
const bookmarkSubmit = byId('bookmark-resume');
let bookmarkView;

function bookmarkListView(view) {
  bookmarkEdit.hidden = bookmarkConfirm.hidden = true;
  bookmarkForm.hidden = bookmarkList.hidden = false;
  replaceText(bookmarkStatus, '');
  view.trigger?.focus();
}

function confirmBookmark(view, action) {
  view.action = action;
  bookmarkList.hidden = bookmarkForm.hidden = bookmarkEdit.hidden = true;
  bookmarkConfirm.hidden = false;
  const deleting = action === 'delete';
  replaceText(bookmarkSubmit, deleting ? 'Delete bookmark' : 'Resume bookmark');
  replaceText(bookmarkStatus, deleting
    ? 'Delete “' + view.selected + '”? Conversations and running agents will stay intact.'
    : 'Resume ' + view.selected + '? Already running conversations stay open.');
  byId('bookmark-cancel').focus();
}

async function loadBookmarks(view, success = '') {
  try {
    const response = await fetch('/api/bookmarks?revisions=1', { signal: AbortSignal.timeout(6000) });
    if (!response.ok) throw new Error('Bookmarks unavailable');
    const names = Object.entries(await response.json());
    if (bookmarkView !== view) return;
    bookmarkList.replaceChildren(...names.map(([name, revision]) => {
      const row = element('li', '', 'lane saved-lane');
      const copy = element('div', '', 'lane-copy');
      const button = element('button', 'Resume', 'control');
      button.type = 'button';
      button.setAttribute('aria-label', `Resume ${name}`);
      const edit = element('button', '⋯', 'control control-icon control-quiet');
      edit.type = 'button';
      edit.setAttribute('aria-label', 'Edit bookmark ' + name);
      for (const trigger of [button, edit]) {
        trigger.addEventListener('click', () => {
          if (view.busy) return;
          Object.assign(view, { selected: name, revision, trigger });
          if (trigger === button) return confirmBookmark(view, 'resume');
          bookmarkList.hidden = bookmarkForm.hidden = true;
          bookmarkEdit.hidden = false;
          replaceText(bookmarkStatus, '');
          newName.value = name;
          newName.focus();
          newName.select();
        });
      }
      copy.append(element('strong', name));
      row.append(copy, button, edit);
      return row;
    }));
    bookmarkList.hidden = !names.length;
    replaceText(bookmarkStatus, success || (names.length ? '' : 'No bookmarks yet.'));
  } catch {
    if (bookmarkView === view) replaceText(bookmarkStatus, success || 'Could not load bookmarks. Reopen to retry.');
  }
}

function showBookmarks(lane) {
  const view = { lane };
  bookmarkView = view;
  const title = byId('bookmarks-title');
  replaceText(title, lane ? `Bookmark ${lane.name}` : 'Bookmarks');
  replaceText(bookmarkSave, lane ? 'Bookmark this lane' : 'Bookmark all lanes');
  bookmarkName.value = '';
  bookmarkEdit.hidden = true;
  bookmarkForm.hidden = false;
  bookmarkConfirm.hidden = true;
  bookmarkList.hidden = true;
  bookmarkList.replaceChildren();
  replaceText(bookmarkStatus, lane ? '' : 'Loading bookmarks…');
  if (compactWorkspace.matches) workspaceMore.open = false;
  bookmarks.showModal();
  if (lane) bookmarkName.focus();
  if (!lane) loadBookmarks(view);
}

async function useBookmark(action, name, button) {
  const view = bookmarkView;
  if (!view || view.busy) return;
  if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(name)) {
    replaceText(bookmarkStatus, 'Use letters, numbers, periods, underscores or dashes.');
    (action === 'rename' ? newName : bookmarkName).focus();
    return;
  }
  view.busy = true;
  button.disabled = true;
  const details = view.lane ? { lane: view.lane.terminal, conversation: view.lane.conversation } : {};
  const isCurrent = () => bookmarkView === view && bookmarks.open;
  if (action !== 'save') details.revision = view.revision;
  if (action === 'rename') {
    details.target = name;
    name = view.selected;
  }
  replaceText(bookmarkStatus, action === 'resume' ? 'Resuming bookmark…' : 'Updating bookmarks…');
  try {
    const response = await laneAction('bookmark', { action, name, ...details }, isCurrent);
    if (!response?.ok) throw new Error('Bookmark action unavailable');
    const { message } = await response.json();
    if (!isCurrent()) return;
    if (action !== 'save') bookmarkListView(view);
    replaceText(bookmarkStatus, message);
    if (action === 'resume') refresh();
    else if (!view.lane) {
      if (action === 'save') bookmarkName.value = '';
      await loadBookmarks(view, message);
      if (isCurrent()) (bookmarkList.querySelector('button') || bookmarkSave).focus();
    }
  } catch {
    if (isCurrent()) replaceText(bookmarkStatus, 'Could not confirm. Check the bookmarks or workspace before retrying.');
  } finally {
    button.disabled = false;
    view.busy = false;
  }
}

bookmarksButton.addEventListener('click', () => showBookmarks());
terminalBookmark.addEventListener('click', () => showBookmarks(terminalLane));
bookmarks.addEventListener('close', () => { bookmarkView = undefined; });
bookmarkForm.addEventListener('submit', (event) => {
  event.preventDefault();
  useBookmark('save', bookmarkName.value.trim(), bookmarkSave);
});
bookmarkEdit.addEventListener('submit', (event) => {
  event.preventDefault();
  useBookmark('rename', newName.value.trim(), byId('bookmark-rename'));
});
byId('bookmark-delete').addEventListener('click', () => {
  if (!bookmarkView.busy) confirmBookmark(bookmarkView, 'delete');
});
bookmarkConfirm.addEventListener('submit', (event) => {
  event.preventDefault();
  useBookmark(bookmarkView.action, bookmarkView.selected, bookmarkSubmit);
});
for (const cancel of ['bookmark-back', 'bookmark-cancel']) {
  byId(cancel).addEventListener('click', () => {
    if (!bookmarkView.busy) bookmarkListView(bookmarkView);
  });
}

let newAgentLane;
let newAgentDialog;
const newAgentKind = byId('new-agent-kind');
const newAgentSubmit = byId('new-agent-form').querySelector('button[type="submit"]');
const newAgentDismiss = byId('new-agent-dismiss');
const newAgentNotice = byId('new-agent-status');

function resetStart() {
  newAgentKind.disabled = !newAgentKind.options.length;
  newAgentSubmit.disabled = !newAgentKind.options.length;
  newAgentSubmit.textContent = 'Start agent';
  newAgentSubmit.removeAttribute('aria-label');
  newAgentDismiss.hidden = true;
}

newAgentButton.addEventListener('click', () => {
  if (!terminalLane || !latest.control) return;
  newAgentLane = terminalLane;
  newAgentDialog = {};
  byId('terminal-display').open = false;
  replaceText(byId('new-agent-target'), terminalLane.name);
  replaceText(newAgentNotice, '');
  resetStart();
  const currentDialog = newAgentDialog;
  if (receipts.get(`start:${terminalLane.terminal}`)) {
    newAgentKind.disabled = true;
    offerRequestStatus(newAgentSubmit, 'Check start status', newAgentNotice, 'Check the previous start request.');
  }
  newAgent.showModal();
  loadLaneAgents(currentDialog);
});
async function loadLaneAgents(currentDialog) {
  const pending = receipts.get(`start:${newAgentLane.terminal}`);
  const checking = 'Finding agents on the Mac…';
  if (!pending) {
    newAgentKind.disabled = newAgentSubmit.disabled = true;
    if (!newAgentNotice.textContent) replaceText(newAgentNotice, checking);
  }
  try {
    const response = await fetch('/api/agents', { signal: AbortSignal.timeout(6000) });
    if (!response.ok) throw new Error('Agent discovery unavailable');
    const { agents } = await response.json();
    if (!newAgent.open || newAgentDialog !== currentDialog) return;
    showAgentChoices(newAgentKind, agents);
    if (!receipts.get(`start:${newAgentLane.terminal}`)) {
      newAgentKind.disabled = newAgentSubmit.disabled = !agents.length;
      if (!agents.length) replaceText(newAgentNotice, 'No supported agents found on the Mac.');
      else if (newAgentNotice.textContent === checking) replaceText(newAgentNotice, '');
    }
  } catch {
    if (newAgent.open && newAgentDialog === currentDialog) replaceText(newAgentNotice, 'Could not discover agents on the Mac.');
  }
}
newAgentDismiss.addEventListener('click', () => {
  if (!newAgentLane) return;
  receipts.save(`start:${newAgentLane.terminal}`);
  resetStart();
  replaceText(newAgentNotice, 'Check the workspace before starting again.');
  newAgentKind.focus();
  if (!newAgentKind.options.length) loadLaneAgents(newAgentDialog);
});
byId('new-agent-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const button = event.submitter;
  const lane = newAgentLane;
  if (!button || button.disabled || !lane || lane.terminal !== terminalLane?.terminal) return;
  const target = `start:${lane.terminal}`;
  const dialog = newAgentDialog;
  const isCurrent = () => newAgent.open && newAgentDialog === dialog && terminalLane?.terminal === lane.terminal;
  const unknown = (detail) => offerRequestStatus(button, 'Check start status', newAgentNotice, detail, newAgentDismiss);
  button.disabled = true;
  newAgentKind.disabled = true;
  newAgentDismiss.hidden = true;
  try {
    const response = await agentRequest(target, 'start', { lane: lane.terminal, conversation: lane.conversation ?? '', agent: newAgentKind.value }, isCurrent);
    if (!response || !isCurrent()) return;
    if (!response.ok) {
      const detail = await response.text();
      if (!isCurrent()) return;
      if (response.status === 409) {
        receipts.save(target);
        resetStart();
        replaceText(newAgentNotice, detail);
      } else unknown(detail);
      return;
    }
    receipts.save(target);
    button.textContent = 'Requested';
    button.setAttribute('aria-label', 'Start requested');
    replaceText(newAgentNotice, 'New tab created. Its lane will appear when the agent starts.');
    refresh();
  } catch {
    if (!isCurrent()) return;
    if (receipts.get(target)) unknown('Could not confirm the start yet. Check the workspace before retrying.');
    else {
      resetStart();
      replaceText(newAgentNotice, 'Could not reach Pitwall. Try again.');
    }
  }
});
newAgent.addEventListener('close', () => {
  if (newAgent.open) return;
  newAgentLane = undefined;
  if (terminal.open) byId('terminal-display').querySelector('summary').focus();
});
switchLaneButton.addEventListener('click', () => {
  switchSearch.value = '';
  laneSwitcher.showModal();
  showSwitchOptions();
  switchSearch.focus();
});
switchSearch.addEventListener('input', showSwitchOptions);
switchSearch.addEventListener('keydown', (event) => {
  if (event.key !== 'ArrowDown') return;
  const first = switchOptions.querySelector('button');
  if (!first) return;
  event.preventDefault();
  first.focus();
});
byId('lane-switch-form').addEventListener('submit', (event) => {
  event.preventDefault();
  switchOptions.querySelector('button')?.click();
});
laneSearch.addEventListener('input', displayLanes);
workspaceSelect.addEventListener('change', () => {
  workspaceFilter = workspaceSelect.value;
  showWorkspaceOptions();
  displayLanes();
  review.update(latest, workspaceFilter);
});
byId('dashboard').addEventListener('keydown', (event) => {
  if (event.isComposing || event.altKey || event.metaKey || event.shiftKey) return;
  const target = event.target;
  if (target !== laneSearch && !target.closest('.lane')) return;
  const key = event.key.toLowerCase();
  const down = event.ctrlKey ? ['j', 'n'].includes(key) : key === 'arrowdown';
  const up = event.ctrlKey ? ['k', 'e'].includes(key) : key === 'arrowup';
  if (!down && !up) return;
  const stops = [...document.querySelectorAll('.lane')]
    .map((lane) => lane.querySelector('.lane-terminal') || lane.querySelector('summary'))
    .filter(Boolean);
  if (!stops.length) return;
  const row = target.closest('.lane');
  const index = row ? stops.findIndex((stop) => row.contains(stop)) : -1;
  const next = index < 0 && up ? stops.at(-1) : stops[Math.min(stops.length - 1, index + (down ? 1 : -1))];
  event.preventDefault();
  (next || laneSearch).focus();
});
for (const item of filters) pressed(item, item.dataset.filter === filter);
byId('filters').addEventListener('click', (event) => {
  const button = event.target.closest('button[data-filter]');
  if (!button) return;
  filter = button.dataset.filter;
  for (const item of filters) pressed(item, item === button);
  displayLanes();
});
document.addEventListener('keydown', (event) => {
  if (
    event.key !== '/' ||
    event.metaKey ||
    event.ctrlKey ||
    event.altKey ||
    terminal.open ||
    byId('alerts').open ||
    byId('list-controls').hidden ||
    byId('agent-workspace').hidden
  )
    return;
  if (event.target.closest('input, textarea, select, [contenteditable]')) return;
  event.preventDefault();
  byId('search').focus();
});
terminal.addEventListener('close', () => {
  if (terminal.open) return;
  if (laneSwitcher.open) laneSwitcher.close();
  if (newAgent.open) newAgent.close();
  terminalEvents?.close();
  terminalEvents = undefined;
  terminalLane = undefined;
  clearTakeover();
  reviewJob = undefined;
  stopControl();
  clearHistory();
  if (embedded) window.ReactNativeWebView.postMessage('close-terminal');
  else {
    clearTerminalLink();
    if (!review.returnFromTerminal()) focusLane(terminal.dataset.trigger, 'terminal');
  }
});
terminal.addEventListener('cancel', (event) => {
  if (controlling() && byId('terminal-interactive').contains(document.activeElement)) event.preventDefault();
});
terminal.addEventListener(
  'keydown',
  (event) => {
    if (event.key !== 'Escape' || !event.shiftKey || event.isComposing) return;
    event.preventDefault();
    event.stopPropagation();
    terminal.close();
  },
  { capture: true },
);
controlButton.addEventListener('click', () => {
  if (controlling()) previewTerminal();
  else if (terminalLane && takeoverLane === terminalLane.terminal) takeOver(terminalLane);
  else enableInput(true);
});
reviewButton.addEventListener('click', async () => {
  if (!terminalLane?.review || reviewButton.hidden || reviewButton.getAttribute('aria-disabled') === 'true') return;
  const job = terminalLane;
  reviewJob = job;
  reviewed = undefined;
  reviewNotice = '';
  showTerminalActivity();
  try {
    const response = await laneAction('review', { lane: job.terminal, conversation: job.conversation ?? '', review: job.review }, () => reviewJob === job);
    if (!response || reviewJob !== job) return;
    if (response.ok) {
      reviewed = job.review;
      if (!terminalLane.review || terminalLane.review === job.review) reviewNotice = 'Marked as read';
    } else if (response.status === 409) {
      staleReview = job.review;
      reviewNotice = 'Result changed. Check the latest output.';
    } else throw new Error('Review unavailable');
  } catch {
    if (reviewJob === job) reviewNotice = 'Could not confirm. Check the latest status.';
  } finally {
    if (reviewJob === job) {
      reviewJob = undefined;
      showTerminalActivity();
      refresh();
    }
  }
});
nextRequestButton.addEventListener('click', () => {
  const waiting = waitingLanes();
  const position = waiting.findIndex((lane) => lane.terminal === terminalLane?.terminal);
  const next = waiting[(position + 1) % waiting.length];
  if (next && next.terminal !== terminalLane?.terminal) {
    openTerminal(next, { focusInput: false, preview: !controlling() });
  }
});
terminal.addEventListener('findoutput', () => {
  if (!terminalLane) return;
  if (controlling()) previewTerminal();
  openHistorySearch();
});
function placeTerminalActions() {
  const menu = byId('terminal-view-menu');
  const tools = byId('terminal-tools');
  const update = byId('terminal-update');
  const activity = byId('terminal-request');
  const keyboard = terminal.hasAttribute('data-keyboard-open');
  const compactActivity = keyboard && terminalLane?.state !== 'asking';
  if ((tools.parentElement === menu) !== keyboard) {
    if (keyboard) menu.prepend(tools);
    else terminal.querySelector('.terminal-header').after(tools);
  }
  if ((update.parentElement === menu) !== keyboard) {
    if (keyboard) menu.prepend(update);
    else tools.prepend(update);
  }
  if ((activity.parentElement === menu) !== compactActivity) {
    if (compactActivity) update.after(activity);
    else terminal.querySelector('.terminal-findbar').before(activity);
  }
}

function resizeForKeyboard() {
  const { height, offsetTop, scale } = window.visualViewport;
  document.documentElement.style.setProperty('--visible-height', `${height}px`);
  terminal.style.setProperty('--visible-top', `${offsetTop}px`);
  const compactTerminal = matchMedia('(max-width: 40rem), (max-height: 34rem) and (pointer: coarse)').matches;
  terminal.toggleAttribute('data-keyboard-open', compactTerminal && keyboardIsOpen(innerHeight, height, scale));
  placeTerminalActions();
}
window.visualViewport?.addEventListener('resize', resizeForKeyboard);
window.visualViewport?.addEventListener('scroll', resizeForKeyboard);
if (window.visualViewport) resizeForKeyboard();
if (embeddedRecovery) {
  document.body.dataset.view = 'recovery';
  const close = recovery.querySelector('[autofocus]');
  close.closest('form').hidden = true;
  close.removeAttribute('autofocus');
  byId('recovery-title').setAttribute('autofocus', '');
  openRecovery();
} else if (embeddedLaunch) {
  document.body.dataset.view = 'launch';
  launchAgent.open();
} else {
  if (query.get('view') === 'review') {
    if (embeddedReview) document.body.dataset.view = 'review';
    review.open();
  }
  window.addEventListener('online', connect);
  window.addEventListener('offline', () => {
    closeStreams();
    status('offline');
    if (terminalLane) terminalStatus('offline', `Offline · ${terminalNotice || 'Last terminal output'}`);
  });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) closeStreams();
    else connect();
  });
  window.addEventListener('pagehide', closeStreams);
  window.addEventListener('pageshow', connect);
  if (requestedLane) refresh().finally(connect);
  else connect();
}
