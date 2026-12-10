const byId = (id) => document.getElementById(id);
const bar = byId('terminal-findbar');
const query = byId('terminal-find-query');
const status = byId('terminal-find-status');
const prev = byId('terminal-find-prev');
const next = byId('terminal-find-next');
const output = byId('terminal-output');
const viewport = byId('terminal-viewport');
const follow = byId('terminal-follow');
const wrap = byId('terminal-wrap');

let text = '';
let latest = null;
let following = true;
let followedHeight = 0;
let followedViewport = 0;
let matches = [];
let selected = 0;

function render(reveal = false) {
  const part = bar.hidden ? '' : query.value;
  const scroll = viewport.scrollTop;
  const index = matches[selected];
  if (!part || index === undefined) {
    if (output.textContent !== text || output.firstElementChild) output.textContent = text;
  } else {
    const marker = document.createElement('mark');
    marker.textContent = text.slice(index, index + part.length);
    output.replaceChildren(text.slice(0, index), marker, text.slice(index + part.length));
    if (reveal) marker.scrollIntoView({ block: 'center', inline: 'nearest' });
  }
  if (!reveal && part) viewport.scrollTop = scroll;
  const label = !part ? '' : matches.length ? `${selected + 1} of ${matches.length}` : 'No matches';
  if (status.textContent !== label) status.textContent = label;
  prev.disabled = next.disabled = matches.length < 2;
}

function search(reveal) {
  const part = bar.hidden ? '' : query.value;
  const regex = part && new RegExp(part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi');
  matches = regex ? Array.from(text.matchAll(regex), (match) => match.index) : [];
  selected = Math.min(selected, Math.max(0, matches.length - 1));
  render(reveal);
}

function updateFollow() {
  const pending = !following && latest !== null && latest !== text;
  const label = following ? 'Pause' : pending ? 'New output' : 'Follow';
  if (follow.textContent !== label) follow.textContent = label;
  follow.dataset.newOutput = String(pending);
}

function followOutput() {
  followedHeight = viewport.scrollHeight;
  followedViewport = viewport.clientHeight;
  viewport.scrollTop = followedHeight;
}

export function updateHistory(value) {
  const firstFrame = latest === null;
  latest = value;
  if (following || firstFrame) {
    if (text !== value) {
      text = value;
      search(false);
    }
    if (following) followOutput();
  }
  updateFollow();
}

export function clearHistory() {
  latest = null;
  following = true;
  text = '';
  resetHistorySearch();
  updateFollow();
}

export function showTerminalScreen(value) {
  if (value === undefined) return;
  following = true;
  updateHistory(value);
}

export function openHistorySearch() {
  following = false;
  updateFollow();
  bar.hidden = false;
  query.focus();
  search(true);
}

export function resetHistorySearch() {
  bar.hidden = true;
  query.value = '';
  selected = 0;
  search(false);
}

function step(direction) {
  if (!matches.length) return;
  selected = (selected + direction + matches.length) % matches.length;
  render(true);
}

function closeSearch() {
  resetHistorySearch();
  viewport.focus({ preventScroll: true });
}

query.addEventListener('input', () => {
  selected = 0;
  search(true);
});
bar.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && !event.shiftKey) {
    event.preventDefault();
    event.stopPropagation();
    closeSearch();
  } else if (event.target === query && event.key === 'Enter' && !event.isComposing) {
    event.preventDefault();
    step(event.shiftKey ? -1 : 1);
  }
});
prev.addEventListener('click', () => step(-1));
next.addEventListener('click', () => step(1));
byId('terminal-find-close').addEventListener('click', closeSearch);
follow.addEventListener('click', () => {
  following = !following;
  if (following) {
    resetHistorySearch();
    if (latest !== null) updateHistory(latest);
  }
  updateFollow();
});
viewport.addEventListener('scroll', () => {
  if (!following || viewport.scrollHeight - viewport.scrollTop - viewport.clientHeight <= 24) return;
  if (viewport.scrollHeight !== followedHeight || viewport.clientHeight !== followedViewport) {
    followOutput();
    return;
  }
  following = false;
  updateFollow();
});
function setWrap(wrapped) {
  wrap.setAttribute('aria-pressed', String(wrapped));
  viewport.dataset.wrap = String(wrapped);
  if (following) followOutput();
}
wrap.addEventListener('click', () => setWrap(wrap.getAttribute('aria-pressed') !== 'true'));
setWrap(matchMedia('(max-width: 40rem)').matches);
