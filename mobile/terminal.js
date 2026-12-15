import { fitTerminalCells } from './design.mjs';
import { createDraftStore } from './drafts.mjs';
import { laneAction } from './controls.js';

const byId = (id) => document.getElementById(id);
const controlButton = byId('terminal-control');
const keyBar = byId('terminal-keys');
const screen = byId('terminal-screen');
const viewer = byId('terminal-interactive');
const dialog = byId('terminal');
const display = byId('terminal-display');
const displayButton = display.querySelector('summary');
const fitButton = byId('terminal-fit');
const feedback = byId('terminal-feedback');
const output = byId('terminal-output');
const viewport = byId('terminal-viewport');
const composer = byId('terminal-compose');
const draft = byId('terminal-compose-text');
const draftHint = byId('terminal-compose-hint');
const draftStatus = byId('terminal-compose-status');
const insert = byId('terminal-compose-insert');
const reply = byId('terminal-reply');
const checked = byId('terminal-compose-checked');
const checkDelivery = byId('terminal-compose-check-delivery');
const recoverDraft = byId('terminal-compose-recover');
const encoder = new TextEncoder();
const measure = document.createElement('canvas').getContext('2d');
const esc = '\x1b';
const compact = matchMedia('(max-width: 40rem) and (pointer: coarse)').matches;
const minSize = 9;
const maxSize = 22;
export const streamTimeout = 6500;
const deliveryUncertain = 'Delivery uncertain · Check the terminal before retrying';
let fontSize = compact ? 12 : 13;
let fit = false;

const specialKeys = {
  Escape: esc,
  Tab: '\t',
  Enter: '\r',
  Up: 'A',
  Down: 'B',
  Right: 'C',
  Left: 'D',
};

let session;
let inserting = false;
let draftTarget;
let olderDraftTarget;
export const embeddedTerminal = new URLSearchParams(location.search).get('view') === 'terminal' && Boolean(window.ReactNativeWebView);
const drafts = createDraftStore(embeddedTerminal ||
  (new URLSearchParams(location.search).get('view') === 'launch' && Boolean(window.ReactNativeWebView)));
const checking = new Set();
let unconfirmedRequest;

export function saveLaunchDraft(request, text) {
  drafts.save(`launch:${request}`, text);
}

export function moveLaunchDraft(request, { terminal, conversation }) {
  const text = drafts.get(`launch:${request}`)?.text;
  const key = conversation ? `${terminal}/${conversation}` : terminal;
  if (text && drafts.get(key)) return false;
  if (text) drafts.save(key, text);
  saveLaunchDraft(request, '');
  return true;
}

function saveDraft(uncertain, request) {
  if (draftTarget) drafts.save(draftTarget, draft.value, uncertain, request);
}

export function selectTerminalDraft(target, conversation = '') {
  const key = target && conversation ? `${target}/${conversation}` : target;
  if (key === draftTarget) return;
  saveDraft();
  if (composer.open) composer.close();
  draftTarget = key;
  olderDraftTarget = conversation ? target : undefined;
  draft.value = drafts.get(key)?.text || '';
  reply.hidden = !target;
}

function updateSize() {
  let size = fontSize;
  const { terminal, frame } = session ?? {};
  if (terminal && frame && !frame.pty && fit && measure) {
    const style = getComputedStyle(viewer);
    const width = viewer.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    // tmux still owns the character grid. Fit changes only how large those cells are drawn here.
    while (size > minSize) {
      measure.font = `${size}px ${terminal.options.fontFamily}`;
      if (Math.ceil(measure.measureText('M').width) * frame.cols <= width) break;
      size -= 1;
    }
  }
  if (terminal && terminal.options.fontSize !== size) terminal.options.fontSize = size;
  viewport.style.setProperty('--terminal-text-size', `${fontSize}px`);
  fitButton.setAttribute('aria-pressed', String(fit));
  byId('terminal-size').value = `${size} px`;
  byId('terminal-smaller').disabled = size === minSize;
  byId('terminal-larger').disabled = size === maxSize;
  session?.fitGrid?.();
}

function revealCaret() {
  const frame = session?.frame;
  const grid = screen.querySelector('.xterm-screen')?.getBoundingClientRect();
  if (!frame?.cursor || !grid?.width || !grid.height) return;
  const view = viewer.getBoundingClientRect();
  const cellWidth = grid.width / frame.cols;
  const cellHeight = grid.height / frame.rows;
  const x = grid.left + frame.x * cellWidth;
  const y = grid.top + frame.y * cellHeight;
  const right = view.left + viewer.clientWidth - 8;
  const bottom = view.top + viewer.clientHeight - 8;
  if (x < view.left + 8) viewer.scrollLeft += x - view.left - 8;
  else if (x + cellWidth > right) viewer.scrollLeft += x + cellWidth - right;
  if (y < view.top + 8) viewer.scrollTop += y - view.top - 8;
  else if (y + cellHeight > bottom) viewer.scrollTop += y + cellHeight - bottom;
}

export function controlledRequest() {
  return session?.request;
}

export function controlling() {
  return Boolean(session);
}

export function interruptedInputNotice() {
  return session?.busy ? deliveryUncertain : '';
}

export function prepareTerminalReload() {
  if (session?.busy || session?.pendingBytes) return 'Wait for terminal input to finish, then reload.';
  if (!drafts.flush()) return 'Could not save your reply drafts. Leave this page open.';
  return '';
}

function show(enabled) {
  viewer.hidden = !enabled;
  keyBar.hidden = !enabled;
  keyBar.disabled = true;
  viewport.hidden = enabled;
  fitButton.hidden = !enabled;
  byId('terminal-wrap').hidden = enabled;
  byId('terminal-follow').hidden = enabled;
  controlButton.textContent = enabled ? 'Read only' : 'Enable input';
  controlButton.title = enabled ? 'Switch to read-only output' : 'Enable typing in this lane';
  updateSize();
}

export function stopControl() {
  if (!session) return;
  const previous = session;
  session = undefined;
  inserting = false;
  if (composer.open) updateDraft();
  if (previous.frame?.stream && previous.token) {
    fetch('/api/terminal/release', {
      method: 'POST',
      keepalive: true,
      headers: { 'Content-Type': 'application/json', 'X-Pitwall-Control': previous.token },
      body: JSON.stringify({ lane: previous.lane, stream: previous.frame.stream }),
    }).catch(() => {});
  }
  previous.stream?.close();
  previous.terminal?.dispose();
  previous.abort.abort();
  clearTimeout(previous.timer);
  clearTimeout(previous.watchdog);
  clearTimeout(previous.resizeTimer);
  byId('terminal-ctrl').setAttribute('aria-pressed', 'false');
  screen.replaceChildren();
  show(false);
  // biome-ignore lint/suspicious/noControlCharactersInRegex: tmux supplies only SGR escapes after server filtering.
  return previous.frame?.screen.replace(/\x1b\[[0-9;:]*m/g, '');
}

export async function startControl(lane, { report, unavailable, focusInput }) {
  if (session) return;
  const current = {
    request: lane.state === 'asking' ? lane.request : undefined,
    lane: lane.terminal,
    abort: new AbortController(),
    batches: [],
    pendingBytes: 0,
    busy: false,
    report,
  };
  session = current;
  const initialFocus = document.activeElement;
  let focusWhenReady = focusInput && matchMedia('(pointer: fine)').matches;
  show(true);
  report('pending', 'Connecting terminal');

  const failed = (message, busy = false) => {
    if (session !== current) return;
    unavailable(interruptedInputNotice() || message, busy);
  };

  function watchStream() {
    clearTimeout(current.watchdog);
    current.watchdog = setTimeout(() => {
      failed(current.ready ? 'Input connection stalled' : 'Input connection timed out');
    }, streamTimeout);
  }

  current.fitGrid = () => {
    clearTimeout(current.resizeTimer);
    if (!current.frame?.pty || !current.ready || document.hidden) return;
    current.resizeTimer = setTimeout(async () => {
      if (session !== current || current.resizing || document.hidden) return;
      const { frame, terminal } = current;
      const grid = screen.querySelector('.xterm-screen')?.getBoundingClientRect();
      if (!grid?.width || !grid.height) return;
      const style = getComputedStyle(viewer);
      const width = viewer.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
      const height = viewer.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
      if (width <= 0 || height <= 0) return;
      const cols = Math.max(24, Math.min(180, fitTerminalCells(width, grid.width, terminal.cols)));
      const rows = Math.max(8, Math.min(64, fitTerminalCells(height, grid.height, terminal.rows)));
      if (cols === frame.cols && rows === frame.rows) return;
      const size = `${cols}x${rows}`;
      if (current.lastSize === size) return;
      current.lastSize = size;
      current.resizing = true;
      try {
        const response = await fetch('/api/terminal/resize', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-Pitwall-Control': current.token },
          body: JSON.stringify({ lane: lane.terminal, stream: frame.stream, cols, rows }),
          signal: AbortSignal.any([current.abort.signal, AbortSignal.timeout(3000)]),
        });
        if (!response.ok) current.lastSize = undefined;
      } catch {
        current.lastSize = undefined;
      } finally {
        current.resizing = false;
      }
    }, 140);
  };

  function send() {
    if (session !== current || current.busy || !current.ready) return;
    const batch = current.batches.shift();
    if (!batch) return;
    current.pendingBytes -= batch.bytes;
    current.busy = true;
    if (batch.onDispatch) batch.onDispatch();
    fetch(batch.literal ? '/api/terminal/text' : '/api/terminal/input', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Pitwall-Control': current.token },
      body: JSON.stringify({
        lane: lane.terminal,
        stream: current.frame.stream,
        sequence: current.sequence++,
        input: batch.input,
        request: batch.request,
      }),
      signal: AbortSignal.any([current.abort.signal, AbortSignal.timeout(6000)]),
    })
      .then((response) => {
        if (response.status !== 204) throw new Error('Terminal input was not acknowledged');
        if (session !== current) return;
        batch.delivered?.();
        current.busy = false;
        send();
      })
      .catch(() => failed(deliveryUncertain));
  }

  function queue(input, literal = false, delivered, onDispatch, request) {
    if (session !== current || !current.ready || document.hidden) return false;
    const bytes = encoder.encode(input).length;
    if (!bytes || current.pendingBytes + bytes > 1024) return false;
    const previous = current.batches.at(-1);
    if (previous && !previous.literal && !literal) {
      previous.input += input;
      previous.bytes += bytes;
    } else {
      current.batches.push({ input, literal, bytes, delivered, onDispatch, request });
    }
    current.pendingBytes += bytes;
    current.revealCaret = true;
    report('live', 'Live · Interactive');
    clearTimeout(current.timer);
    if (literal || input.includes('\r') || input === esc || input === '\x03') send();
    else current.timer = setTimeout(send, 22);
    return true;
  }

  current.insert = (text, delivered, onDispatch, request) => queue(text, true, delivered, onDispatch, request);
  current.type = (data) => {
    const ctrl = byId('terminal-ctrl');
    if (ctrl.getAttribute('aria-pressed') === 'true') {
      ctrl.setAttribute('aria-pressed', 'false');
      if (/^[a-z]$/i.test(data)) data = String.fromCharCode(data.toUpperCase().charCodeAt(0) - 64);
    }
    if (current.ready && !queue(data)) report('live', 'Input queue is full');
  };

  watchStream();
  try {
    const [library, response] = await Promise.all([
      import('/vendor/xterm.js'),
      fetch('/api/control', { signal: AbortSignal.any([current.abort.signal, AbortSignal.timeout(6000)]) }),
    ]);
    if (!response.ok) throw new Error('Terminal control unavailable');
    current.token = (await response.json()).token;
    if (session !== current) return;

    const style = getComputedStyle(viewer);
    const terminal = new library.Terminal({
      cols: 2,
      rows: 1,
      fontFamily: style.getPropertyValue('--mono'),
      fontSize,
      scrollback: 0,
      cursorStyle: 'block',
      allowTransparency: false,
      theme: {
        background: style.getPropertyValue('--terminal-bg').trim(),
        foreground: style.getPropertyValue('--terminal-ink').trim(),
      },
    });
    current.terminal = terminal;
    current.sequence = 1;
    terminal.open(screen);
    terminal.textarea.setAttribute('aria-label', 'Terminal keyboard');
    terminal.attachCustomKeyEventHandler((event) => {
      if (!current.suppressHeldEnter || event.type !== 'keydown') return true;
      if (event.key === 'Enter' && event.repeat) return false;
      current.suppressHeldEnter = false;
      return true;
    });
    terminal.onData(current.type);

    const query = new URLSearchParams({ lane: lane.terminal, conversation: lane.conversation ?? '', heartbeat: '1' });
    if (current.request) query.set('request', current.request);
    const stream = new EventSource(`/api/terminal/frame?${query}`);
    current.stream = stream;
    watchStream();
    stream.onmessage = ({ data }) => {
      if (session !== current || current.stream !== stream) return;
      const frame = JSON.parse(data);
      watchStream();
      const resized = current.frame?.cols !== frame.cols;
      current.frame = frame;
      fitButton.hidden = Boolean(frame.pty);
      current.cursorKeys = frame.cursorKeys;
      if (resized) updateSize();
      terminal.resize(frame.cols, frame.rows);
      const screenText = frame.pty ? frame.screen : frame.screen.replaceAll('\n', '\r\n');
      const reveal = !current.ready || current.revealCaret;
      current.revealCaret = false;
      terminal.write(
        `${esc}[?25l${esc}[?7${frame.pty ? "h" : "l"}${esc}[0m${esc}[2J${esc}[H${screenText}` +
          `${esc}[0m${esc}[?7h${esc}[${frame.y + 1};${frame.x + 1}H` +
          `${esc}[?1${frame.cursorKeys ? 'h' : 'l'}${esc}${frame.keypad ? '=' : '>'}` +
          `${esc}[?2004${frame.bracketedPaste ? 'h' : 'l'}${esc}[?25${frame.cursor ? 'h' : 'l'}`,
        () => {
          if (session !== current) return;
          if (reveal) revealCaret();
          current.fitGrid();
        },
      );
      if (!current.ready) {
        current.ready = true;
        keyBar.disabled = false;
        if (composer.open) updateDraft();
        report('live', 'Live · Interactive');
        send();
        if (focusWhenReady && document.activeElement === initialFocus) terminal.focus();
        focusWhenReady = false;
      }
    };
    stream.onerror = () => {
      if (current.stream === stream) failed('Input disconnected');
    };
    stream.addEventListener('heartbeat', () => {
      if (session === current && current.ready) watchStream();
    });
    stream.addEventListener('busy', () => failed('Another browser is controlling this lane', true));
    stream.addEventListener('revoked', () => failed('Another browser took control'));
  } catch {
    failed('Input unavailable');
  }
}

function changeTextSize(delta) {
  fontSize = (session?.terminal?.options.fontSize ?? fontSize) + delta;
  fit = false;
  updateSize();
}

byId('terminal-smaller').addEventListener('click', () => changeTextSize(-1));
byId('terminal-larger').addEventListener('click', () => changeTextSize(1));
fitButton.addEventListener('click', () => {
  fit = !fit;
  updateSize();
});
new ResizeObserver(() => {
  if ((fit || session?.frame?.pty) && session?.frame) updateSize();
  if (session?.terminal?.textarea === document.activeElement) requestAnimationFrame(revealCaret);
}).observe(viewer);

byId('terminal-expand').addEventListener('click', ({ currentTarget }) => {
  const expanded = dialog.dataset.expanded !== 'true';
  dialog.dataset.expanded = String(expanded);
  currentTarget.setAttribute('aria-pressed', String(expanded));
  currentTarget.textContent = expanded ? 'Restore size' : 'Expand';
});
byId('terminal-copy').addEventListener('click', async () => {
  const selection = session?.terminal?.getSelection() || '';
  // biome-ignore lint/suspicious/noControlCharactersInRegex: strip the tmux color escapes before copying text.
  const frame = session?.frame?.screen.replace(/\x1b\[[0-9;:]*m/g, '');
  const text = selection || (session ? frame : output.textContent);
  if (!text?.trim()) {
    feedback.textContent = 'No output to copy.';
    return;
  }
  try {
    await navigator.clipboard.writeText(text);
    if (display.open) feedback.textContent = 'Copied.';
  } catch {
    if (display.open) feedback.textContent = 'Clipboard unavailable.';
  }
});
byId('terminal-find').addEventListener('click', () => {
  display.open = false;
  dialog.dispatchEvent(new Event('findoutput'));
});
display.addEventListener('toggle', () => {
  if (!display.open) feedback.textContent = '';
});
dialog.addEventListener('pointerdown', (event) => {
  if (display.open && !display.contains(event.target)) display.open = false;
});
dialog.addEventListener('close', () => {
  if (dialog.open) return;
  display.open = false;
  selectTerminalDraft();
});
dialog.addEventListener(
  'keydown',
  (event) => {
    if (event.altKey && event.shiftKey && event.code === 'KeyV') {
      event.preventDefault();
      event.stopPropagation();
      display.open = !display.open;
      displayButton.focus();
    } else if (draftTarget && event.altKey && event.shiftKey && event.code === 'KeyC') {
      event.preventDefault();
      event.stopPropagation();
      openComposer();
    } else if (display.open && event.key === 'Escape' && !event.shiftKey && display.contains(event.target)) {
      event.preventDefault();
      event.stopPropagation();
      display.open = false;
      displayButton.focus();
    }
  },
  { capture: true },
);

function textIssue(text) {
  // biome-ignore lint/suspicious/noControlCharactersInRegex: reject escape and control bytes when pasting terminal text.
  if (/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]/.test(text)) return 'Text contains control characters.';
  if (encoder.encode(text).length > 1024) return 'Text exceeds 1 KB.';
  if (session?.ready && /[\t\r\n]/.test(text) && !session.frame?.bracketedPaste) {
    return 'This terminal accepts one line at a time.';
  }
  return '';
}

function updateDraft() {
  const issue = textIssue(draft.value);
  const { uncertain, request } = drafts.get(draftTarget) ?? {};
  const inCheck = checking.has(request);
  draft.readOnly = inserting || Boolean(uncertain);
  draftHint.hidden = Boolean(uncertain);
  checkDelivery.hidden = !request || inserting;
  checkDelivery.setAttribute('aria-disabled', String(inCheck));
  checked.hidden = !uncertain || inserting || inCheck || Boolean(request && request !== unconfirmedRequest);
  recoverDraft.hidden = Boolean(draft.value) || !drafts.get(olderDraftTarget);
  insert.hidden = Boolean(uncertain) && !inserting;
  insert.disabled = !session?.ready || inserting || uncertain || !draft.value || Boolean(issue);
  if (inserting) draftStatus.textContent = 'Inserting…';
  else if (inCheck) draftStatus.textContent = 'Checking insertion…';
  else if (uncertain) draftStatus.textContent = request && request !== unconfirmedRequest
    ? 'Delivery uncertain. Check whether Pitwall inserted the draft.'
    : 'Delivery uncertain. Check the terminal before inserting again.';
  else draftStatus.textContent = issue || (session?.ready ? '' : 'Enable input to insert.');
}

function openComposer() {
  if (!draftTarget || composer.open) return;
  display.open = false;
  byId('terminal-compose-target').textContent = byId('terminal-title').textContent;
  updateDraft();
  composer.returnValue = '';
  composer.showModal();
  (checkDelivery.hidden ? draft : checkDelivery).focus();
}

reply.addEventListener('click', openComposer);
draft.addEventListener('input', () => {
  saveDraft();
  updateDraft();
});
recoverDraft.addEventListener('click', () => {
  const previous = drafts.get(olderDraftTarget);
  if (!previous || !draftTarget || draft.value) return;
  draft.value = previous.text;
  saveDraft(previous.uncertain, previous.request);
  drafts.save(olderDraftTarget, '');
  updateDraft();
  (checkDelivery.hidden ? draft : checkDelivery).focus();
});
checked.addEventListener('click', () => {
  if (checking.has(drafts.get(draftTarget)?.request)) return;
  saveDraft(false);
  draft.focus();
  updateDraft();
});
checkDelivery.addEventListener('click', async () => {
  const target = draftTarget;
  const { request } = drafts.get(target) ?? {};
  if (!request || checking.has(request)) return;
  checking.add(request);
  updateDraft();
  let inserted = false;
  let notice = 'Could not check the insertion. Try again.';
  try {
    const response = await laneAction('request-status', { request, kind: 'text' });
    inserted = response.status === 204;
    if (!inserted && [404, 409, 503].includes(response.status)) {
      notice = 'Pitwall could not confirm the insertion. Check the terminal before retrying.';
    }
  } catch {
    // Keep the draft and its receipt available for another check.
  } finally {
    checking.delete(request);
  }
  if (drafts.get(target)?.request !== request) return;
  if (inserted) drafts.save(target, '');
  else unconfirmedRequest = request;
  if (draftTarget !== target) return;
  if (inserted) {
    draft.value = '';
    notice = session?.ready ? 'Text inserted. Press Enter in the terminal to send it.'
      : 'Text inserted. Enable input in the terminal to send it.';
    if (composer.open) byId('terminal-compose-close').focus({ preventScroll: true });
  }
  updateDraft();
  draftStatus.textContent = notice;
});
byId('terminal-compose-close').addEventListener('click', () => composer.close());
composer.addEventListener('close', () => {
  if (!dialog.open) return;
  if (session?.terminal && composer.returnValue === 'inserted') {
    session.suppressHeldEnter = true;
    if (matchMedia('(pointer: fine)').matches) session.terminal.focus();
    else viewer.focus({ preventScroll: true });
  } else {
    reply.focus({ preventScroll: true });
  }
});
byId('terminal-compose-form').addEventListener('submit', (event) => {
  event.preventDefault();
  if (insert.disabled) return;
  const text = draft.value;
  const request = crypto.randomUUID();
  if (
    !session?.insert(
      text,
      () => {
        inserting = false;
        if (draft.value === text) draft.value = '';
        saveDraft(false);
        if (composer.open) composer.close('inserted');
      },
      () => saveDraft(true, request),
      request,
    )
  ) {
    draftStatus.textContent = 'Input is busy. Try again.';
    return;
  }
  inserting = true;
  updateDraft();
});

viewer.addEventListener(
  'paste',
  (event) => {
    const text = event.clipboardData?.getData('text/plain') || '';
    event.preventDefault();
    event.stopPropagation();
    if (!session?.ready || !text) return;
    const issue = textIssue(text);
    if (issue) session.report('live', issue);
    else if (!session.insert(text)) session.report('live', 'Input queue is full');
  },
  { capture: true },
);

keyBar.addEventListener('click', (event) => {
  const button = event.target.closest('button');
  if (!button || !session) return;
  const key = button.dataset.key;
  if (key === 'keyboard') {
    session.terminal?.focus();
    revealCaret();
  } else if (key === 'ctrl') {
    button.setAttribute('aria-pressed', String(button.getAttribute('aria-pressed') !== 'true'));
    if (session.terminal?.textarea === document.activeElement) session.terminal.focus();
  } else if (key) {
    const value = specialKeys[key];
    session.type(value.length === 1 && 'ABCD'.includes(value) ? esc + (session.cursorKeys ? 'O' : '[') + value : value);
  }
});
keyBar.addEventListener('pointerdown', (event) => {
  if (event.pointerType === 'touch' && document.activeElement === session?.terminal?.textarea) event.preventDefault();
});
updateSize();
