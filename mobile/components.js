import { laneContext, lanePresentation } from './design.mjs';

const clock = new Intl.DateTimeFormat([], { hour: 'numeric', minute: '2-digit' });
const resetClock = new Intl.DateTimeFormat([], { weekday: 'short', hour: 'numeric', minute: '2-digit' });

export function element(tag, value = '', className = '') {
  const node = document.createElement(tag);
  node.textContent = value;
  node.className = className;
  return node;
}

export function timeLabel(seconds) {
  return clock.format(seconds * 1000);
}

export function laneKey(lane) {
  return lane.terminal || lane.conversation || [lane.workspace, lane.name, lane.agent].join('/');
}

export function laneLabel(lane) {
  return lanePresentation(lane)[0];
}

export function laneStateLabel(lane) {
  const [label, tone] = lanePresentation(lane);
  const state = element('span', '', 'lane-state');
  state.dataset.tone = tone;
  const mark = element('span', '', 'lane-marker');
  mark.setAttribute('aria-hidden', 'true');
  state.append(mark, element('span', label));
  return state;
}

export function laneRow(lane, expanded, openTerminal, favorite, pending, resume) {
  const row = element('li', '', 'lane');
  row.dataset.lane = laneKey(lane);
  const title = element('span', '', 'lane-copy');
  const name = element('strong', lane.name);
  if (lane.favorite) {
    const star = element('span', '★', 'lane-star');
    star.setAttribute('role', 'img');
    star.setAttribute('aria-label', 'Favorite');
    name.append(star);
  }
  title.append(name, element('span', laneContext(lane), 'lane-meta'));
  const state = laneStateLabel(lane);
  const metadata = [];
  if (lane.since) metadata.push(`Since ${timeLabel(lane.since)}`);
  if (lane.project && lane.project !== lane.workspace) metadata.push(`Current workspace: ${lane.workspace}`);
  if (lane.monitoring && lane.state !== 'monitoring') metadata.push('Background monitor active');

  if (metadata.length || lane.question || favorite) {
    const details = element('details', '', 'lane-disclosure');
    details.open = expanded.has(row.dataset.lane);
    const summary = element('summary', '', 'lane-row');
    summary.dataset.action = 'details';
    summary.append(title, state, element('span', '', 'chevron'));
    details.append(summary);
    if (lane.question) details.append(element('p', lane.question, 'lane-detail lane-question'));
    if (metadata.length) details.append(element('p', metadata.join(' · '), 'lane-detail'));
    if (favorite) {
      const actions = element('div', '', 'lane-detail');
      const button = element('button', 'Favorite', 'control');
      button.type = 'button';
      button.dataset.action = 'favorite';
      button.setAttribute('aria-label', `Favorite ${lane.name}`);
      button.setAttribute('aria-pressed', String(lane.favorite));
      button.setAttribute('aria-disabled', String(pending));
      button.addEventListener('click', () => favorite(lane));
      actions.append(button);
      details.append(actions);
    }
    row.append(details);
  } else {
    const line = element('div', '', 'lane-row');
    line.append(title, state);
    row.append(line);
  }

  if (lane.terminal) {
    row.classList.add('has-terminal');
    const button = element('button', '', 'control control-icon lane-terminal');
    button.type = 'button';
    button.dataset.action = 'terminal';
    const action = lane.state === 'asking' ? 'Open request' : 'Open terminal';
    button.setAttribute('aria-label', `${action} for ${lane.name}`);
    button.title = action;
    const icon = element('span', '❯_', 'terminal-glyph');
    icon.setAttribute('aria-hidden', 'true');
    button.append(icon);
    button.addEventListener('click', () => openTerminal(lane));
    row.append(button);
  } else if (lane.resume && resume) {
    row.classList.add('has-terminal');
    const button = element('button', 'Resume', 'control');
    button.type = 'button';
    button.dataset.action = 'resume';
    button.setAttribute('aria-label', `Resume ${lane.name}`);
    button.addEventListener('click', () => resume(lane));
    row.append(button);
  }

  return row;
}

export function usageCards(usage) {
  const providers = new Set(usage.map((quota) => quota.provider));
  return [...providers].map((provider) => {
    const card = element('section', '', 'quota-card');
    card.append(element('h3', provider, 'quota-title'));
    for (const quota of usage.filter((entry) => entry.provider === provider)) {
      const row = element('div', '', 'quota-window');
      const window = quota.window === '5h' ? '5 hours' : 'Weekly';
      const header = element('div', '', 'quota-row');
      const percent = element('strong', `${quota.percent}%`);
      header.append(element('span', window), percent);
      const bar = element('progress', '', 'quota-bar');
      bar.max = 100;
      bar.value = quota.percent;
      bar.setAttribute('aria-label', `${provider} ${window} used`);
      if (quota.percent >= 75) row.dataset.tone = 'warning';
      row.append(header, bar);
      if (quota.reset) row.append(element('small', `Resets ${resetClock.format(quota.reset * 1000)}`, 'metadata'));
      card.append(row);
    }
    return card;
  });
}
