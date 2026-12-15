export const metrics = {
  control: 44,
  button: 36,
  buttonSmall: 32,
  buttonRadius: 8,
  radiusSm: 6,
  radius: 10,
  controlPadding: 12,
  signal: 7,
};

export function keyboardIsOpen(layoutHeight, visibleHeight, scale) {
  return scale === 1 && layoutHeight - visibleHeight >= 120;
}

export function fitTerminalCells(available, measured, cells) {
  const cell = measured / cells;
  const fit = Math.floor(available / cell);
  // xterm rounds the entire grid to pixels. Leave a pixel of slack before growing by one cell.
  return fit === cells + 1 && available - fit * cell < 1 ? cells : fit;
}

const common = {
  brand: '#f59e0b',
  terminalBg: '#0c0c0c',
  terminalInk: '#e8e7e1',
};

export const themes = {
  dark: {
    background: '#101010',
    surface: '#181817',
    surfaceHover: '#222220',
    foreground: '#f0efec',
    muted: '#a7a5a0',
    border: '#30302d',
    controlBorder: '#44433e',
    inputBorder: '#6d6a64',
    brandText: '#fbb852',
    brandSoft: '#2b2114',
    success: '#8bd1a2',
    danger: '#f4939e',
    review: '#c4b5e5',
    ...common,
  },
  light: {
    background: '#faf9f7',
    surface: '#ffffff',
    surfaceHover: '#f3f1ed',
    foreground: '#191816',
    muted: '#625f58',
    border: '#e2dfd8',
    controlBorder: '#cac5bb',
    inputBorder: '#8b857a',
    brandText: '#8c5100',
    brandSoft: '#f8ebd3',
    success: '#246846',
    danger: '#a3293d',
    review: '#664496',
    ...common,
  },
};

const laneStates = {
  asking: ['Waiting', 'warning'],
  failed: ['Failed', 'danger'],
  done: ['Unread', 'review'],
  working: ['Working', 'success'],
  live: ['Live', 'success'],
  gone: ['Ended', 'neutral'],
  monitoring: ['Monitoring', 'success'],
  draft: ['Draft', 'neutral'],
  idle: ['Idle', 'neutral'],
};

export const laneGroups = {
  attention: { label: 'Needs you', states: ['asking', 'failed'] },
  review: { label: 'Unread', states: ['done'] },
  active: { label: 'Active', states: ['working', 'monitoring', 'live'] },
  drafts: { label: 'Drafts', states: ['draft'] },
  idle: { label: 'Idle', states: ['idle'] },
  ended: { label: 'Ended', states: ['gone'] },
};

export const laneFilters = {
  all: 'All',
  attention: laneGroups.attention.label,
  active: laneGroups.active.label,
  review: laneGroups.review.label,
  favorites: 'Favorites',
};

export function findLanes(lanes, query, filter = 'all') {
  const terms = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const states = filter === 'review' ? null : laneGroups[filter]?.states;
  return lanes.filter((lane) => {
    if ((states && !states.includes(lane.state)) || (filter === 'favorites' && !lane.favorite)) return false;
    if (filter === 'review' && !(lane.unread ?? (lane.state === 'done' || lane.state === 'failed'))) return false;
    if (!terms.length) return true;
    const workspace = lane.workspace && `Workspace ${lane.workspace}`;
    const text = [lane.name, laneContext(lane), workspace, lanePresentation(lane)[0]].join(' ').toLowerCase();
    return terms.every((term) => text.includes(term));
  });
}

export function sourceNotice(sources) {
  if (sources?.tmux === 'unavailable') return 'tmux unavailable';
  if (sources?.['local-pty'] === 'unavailable') return 'Local PTY unavailable';
  return '';
}

export function emptyLanesMessage(lanes, filter) {
  if (!lanes.length) return 'No agent lanes are available.';
  if (filter === 'favorites' && !lanes.some((lane) => lane.favorite)) return 'No favorites yet.';
  return 'No lanes match this view.';
}

export function lanesInGroup(lanes, group, filter = 'all') {
  if (filter === 'review' && group !== 'review') return [];
  const matches = filter === 'review' ? [...lanes] : lanes.filter((lane) => laneGroups[group].states.includes(lane.state));
  return matches.sort((a, b) => Number(Boolean(b.favorite)) - Number(Boolean(a.favorite)));
}

export function lanePresentation(lane) {
  if (lane.urgent) return ['Urgent', 'warning'];
  if ((lane.unread && lane.state === 'monitoring') || (lane.state === 'done' && lane.monitoring)) {
    return ['Unread · Monitoring', 'success'];
  }
  if (lane.unread && lane.state === 'failed') return ['Failed · Unread', 'danger'];
  return laneStates[lane.state] ?? [lane.state, 'neutral'];
}

export function laneContext(lane) {
  const agent = { claude: 'Claude', codex: 'Codex', hermes: 'Hermes' }[lane.agent] || lane.agent;
  const location = lane.project || lane.workspace;
  return [location, agent, lane.backend === 'pty' ? 'Local PTY' : ''].filter(Boolean).join(' · ');
}
