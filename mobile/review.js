import { element } from './components.js';
import { laneAction } from './controls.js';
import { laneContext } from './design.mjs';

const byId = (id) => document.getElementById(id);
const keyOf = (lane) => `${lane.terminal}/${lane.conversation || ''}/${lane.result.id}`;
const date = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });
const changes = { '?': 'Untracked', A: 'Added', M: 'Modified', T: 'Type changed', D: 'Deleted', U: 'Conflict' };

function description(lane, detail = false) {
  const completed = lane.result.completedAt ? date.format(lane.result.completedAt * 1000) : '';
  const context = laneContext(detail ? lane : { agent: lane.agent });
  const outcome = lane.result.outcome === 'failed' ? 'Failed' : detail ? 'Completed' : '';
  return [context, completed, outcome].filter(Boolean).join(' · ');
}

function changeLabel(change) {
  if (/^(DD|AU|UD|UA|DU|AA|UU)$/.test(change)) return changes.U;
  return changes[change[0]] || 'Changed';
}

export function reviewQueue({ openTerminal, embedded, refresh }) {
  const panel = byId('review-queue');
  const workspace = byId('agent-workspace');
  const trigger = byId('review-open');
  const projects = byId('review-projects');
  const detail = byId('review-detail');
  const headline = byId('review-detail-title');
  const status = byId('review-detail-status');
  const evidenceStatus = byId('review-changes-status');
  const projectionPanel = byId('review-projection');
  const projectionViewer = byId('review-projection-viewer');
  const projectionEmpty = byId('review-projection-empty');
  const projectionAttach = byId('review-projection-attach');
  const projectionFile = byId('review-projection-file');
  const importStatus = byId('review-projection-import-status');
  const resultActions = byId('review-result-actions');
  const repositoryField = byId('review-repository');
  const repositorySelect = byId('review-repository-select');
  const repositoryChoices = new Map();
  const changeViews = byId('review-change-views');
  const commitView = byId('review-commit-view');
  const workingView = byId('review-working-view');
  const automaticStatus = byId('review-automatic-status');
  let showChanges;
  const files = byId('review-files');
  const diff = byId('review-diff');
  const diffStatus = byId('review-diff-status');
  const mark = byId('review-mark');
  const terminal = byId('review-terminal');
  const pending = byId('review-pending');
  const completed = byId('review-completed');
  let candidates = [];
  let selected;
  let evidence;
  let example = false;
  let patch;
  let ready = false;
  let busy = false;
  let canMark = false;
  let showReviewed = false;
  let listVersion = '';

  function currentResult() {
    return selected && candidates.find((lane) => keyOf(lane) === keyOf(selected));
  }

  function showSelection() {
    for (const button of projects.querySelectorAll('button')) {
      if (selected && button.dataset.result === keyOf(selected)) button.setAttribute('aria-current', 'true');
      else button.removeAttribute('aria-current');
    }
    byId('review-placeholder').hidden = Boolean(selected) || example || !projects.childElementCount;
  }

  function renderList() {
    if (!ready) return;
    const visible = candidates.filter((lane) => Boolean(lane.result.reviewedAt) === showReviewed);
    const version = JSON.stringify([showReviewed, ...visible.map((lane) => [keyOf(lane), lane.name, laneContext(lane), lane.result])]);
    if (version === listVersion) return;
    listVersion = version;
    const focus = document.activeElement?.dataset.result;
    const groups = new Map();
    for (const lane of visible) {
      const name = lane.project || lane.workspace;
      if (!groups.has(name)) groups.set(name, []);
      groups.get(name).push(lane);
    }
    projects.replaceChildren(...Array.from(groups, ([name, lanes]) => {
      const section = element('section', '', 'review-project');
      const rows = element('ul', '', 'lanes');
      section.append(element('h2', name, 'section-title'), rows);
      for (const lane of lanes) {
        const row = element('li');
        const button = element('button', '', 'control review-row');
        button.type = 'button';
        button.dataset.result = keyOf(lane);
        button.append(element('strong', lane.name), element('span', description(lane), 'metadata'));
        button.addEventListener('click', () => openResult(lane));
        row.append(button);
        rows.append(row);
      }
      return section;
    }));
    const empty = byId('review-queue-empty');
    empty.hidden = Boolean(visible.length);
    empty.textContent = showReviewed ? 'No reviewed results in this workspace.' : 'No results to review in this workspace.';
    showSelection();
    if (focus) focusResult(focus);
  }

  function focusResult(key) {
    const target = Array.from(projects.querySelectorAll('button')).find((button) => button.dataset.result === key);
    (target || (showReviewed ? completed : pending)).focus();
  }

  function clearPatch() {
    patch?.abort();
    diff.hidden = true;
    diff.textContent = '';
    diffStatus.textContent = '';
  }

  function hideProjection() {
    projectionPanel.hidden = true;
    projectionViewer.hidden = true;
    projectionViewer.removeAttribute('src');
  }

  function showList(returnFocus = false) {
    const key = selected && keyOf(selected);
    evidence?.abort();
    clearPatch();
    selected = undefined;
    example = false;
    busy = false;
    detail.hidden = true;
    showChanges = undefined;
    hideProjection();
    renderList();
    showSelection();
    if (returnFocus) focusResult(key);
  }

  function showActions() {
    const current = currentResult();
    projectionAttach.hidden = !canMark || !current;
    terminal.disabled = !current;
    mark.hidden = !canMark || !current;
    const needsReview = canMark && current && !current.result.reviewedAt;
    mark.classList.toggle('control-solid', Boolean(needsReview));
    terminal.classList.toggle('control-solid', !needsReview);
    mark.setAttribute('aria-disabled', String(!current || busy || Boolean(current.result.reviewedAt)));
    mark.textContent = current?.result.reviewedAt ? 'Reviewed' : 'Mark reviewed';
    if (!current) {
      files.hidden = true;
      hideProjection();
      projectionEmpty.hidden = true;
      repositoryField.hidden = true;
      changeViews.hidden = true;
      automaticStatus.textContent = '';
      showChanges = undefined;
      evidenceStatus.textContent = '';
      clearPatch();
      status.textContent = 'This result has changed. Open the latest result from the queue.';
    }
  }

  function requestEvidence(lane, request, file, comparison, repository, automatic = false) {
    const params = new URLSearchParams({ lane: lane.terminal, result: lane.result.id, conversation: lane.conversation || '' });
    if (file !== undefined) params.set('file', file);
    if (comparison) params.set('comparison', comparison);
    if (repository) params.set('repository', repository);
    if (automatic) params.set('automatic', '1');
    return fetch(`/api/review?${params}`, { signal: AbortSignal.any([request.signal, AbortSignal.timeout(6000)]) });
  }

  async function showPatch(button, name, load) {
    const wasOpen = button.getAttribute('aria-expanded') === 'true';
    for (const row of files.querySelectorAll('button')) row.setAttribute('aria-expanded', 'false');
    clearPatch();
    if (wasOpen) return;
    button.setAttribute('aria-expanded', 'true');
    button.after(diffStatus, diff);
    const request = new AbortController();
    patch = request;
    diffStatus.textContent = 'Loading diff…';
    try {
      const data = await load(request);
      if (request.signal.aborted) return;
      diff.replaceChildren(...data.diff.split(/(?<=\n)/).map((line) => {
        if (line.startsWith('+++ ') || line.startsWith('--- ') || line.startsWith('@@')) {
          return element('span', line, 'review-diff-header');
        }
        if (line.startsWith('+')) return element('span', line, 'review-diff-added');
        if (line.startsWith('-')) return element('span', line, 'review-diff-removed');
        return document.createTextNode(line);
      }));
      diff.hidden = !data.diff;
      diff.setAttribute('aria-label', `Diff for ${name}`);
      diffStatus.textContent = data.truncated ? 'Diff preview truncated.'
        : data.diff ? '' : 'No text diff available for this file.';
    } catch {
      if (request.signal.aborted) return;
      diffStatus.textContent = 'Could not load this diff. Select the file again to retry.';
      button.setAttribute('aria-expanded', 'false');
    }
  }

  function showProjection(projection, fileButtons) {
    projectionPanel.hidden = !projection;
    if (!projection) return;
    byId('review-projection-title').textContent = projection.title;
    byId('review-projection-revisions').textContent =
      `${projection.hasDocument === false ? 'Git' : 'Projections'} · ${projection.before.slice(0, 12)} → ${projection.after.slice(0, 12)}`;
    const sources = byId('review-projection-sources');
    projectionViewer.hidden = !projection.viewer;
    sources.hidden = projection.hasDocument === false;
    sources.open = !projection.viewer;
    sources.firstElementChild.hidden = !projection.viewer;
    if (projection.viewer) {
      const params = new URLSearchParams(example ? { example: 'projection' } : {
        lane: selected.terminal, result: selected.result.id, conversation: selected.conversation || '', comparison: projection.id,
        repository: repositorySelect.value,
      });
      projectionViewer.src = `/api/review/viewer?${params}`;
    }
    const list = byId('review-projection-changes');
    list.hidden = !projection.changes.length;
    list.replaceChildren(...projection.changes.map((change) => {
      const row = element('li', '', 'review-projection-row');
      const text = element('div');
      text.append(element('strong', change.label), element('span', change.kind, 'metadata'));
      const label = { added: 'Added', removed: 'Removed', modified: 'Changed' }[change.status] || 'Changed';
      row.append(text, element('span', label, 'review-file-status'));
      const name = change.files.find((source) => fileButtons.has(source));
      if (name) {
        const link = element('button', 'View diff', 'control control-quiet');
        link.type = 'button';
        link.setAttribute('aria-label', `View diff for ${name}`);
        link.addEventListener('click', () => {
          const file = fileButtons.get(name);
          file.focus();
          if (file.getAttribute('aria-expanded') !== 'true') file.click();
        });
        row.append(link);
      }
      return row;
    }));
    byId('review-projection-notice').textContent = projection.truncated ? 'Showing the first 60 projected items.'
      : projection.changes.length ? '' : 'No structural changes in this projection.';
  }

  function prepareDetail(title, meta, keepPicker = false) {
    evidence?.abort();
    clearPatch();
    detail.hidden = false;
    headline.textContent = title;
    byId('review-detail-meta').textContent = meta;
    status.textContent = '';
    importStatus.textContent = '';
    automaticStatus.textContent = '';
    changeViews.hidden = true;
    showChanges = undefined;
    projectionAttach.removeAttribute('aria-disabled');
    hideProjection();
    projectionEmpty.hidden = true;
    resultActions.hidden = example;
    if (!keepPicker) {
      repositoryField.hidden = true;
      repositorySelect.replaceChildren();
    }
    byId('review-changes-title').textContent = 'Working tree';
    files.hidden = true;
    files.after(diffStatus, diff);
    files.replaceChildren();
    evidenceStatus.textContent = 'Loading changes…';
    showSelection();
    if (!keepPicker) headline.focus();
    evidence = new AbortController();
    return evidence;
  }

  function renderEvidence(worktree, loadPatch) {
    const { count, projection, repositories = [], repository } = worktree;
    repositoryField.hidden = !repositories.length;
    if (repositories.length) {
      const placeholder = new Option('Choose a repository', '');
      repositorySelect.replaceChildren(placeholder, ...repositories.map(({ id, name }) => new Option(name, id)));
      repositorySelect.value = repository || '';
    }
    projectionEmpty.hidden = Boolean(projection) || !worktree.available;
    if (!worktree.available) {
      evidenceStatus.textContent = repositories.length ? 'Choose a repository under this lane’s context folder to inspect its current changes.'
        : worktree.reason === 'not-a-worktree'
          ? 'This lane’s folder is outside a Git working tree. Open the terminal to see the agent’s output.'
          : 'Could not read the working tree. Open the terminal to see the agent’s output.';
      return;
    }
    if (projection) byId('review-changes-title').textContent = 'Files changed';
    const scope = repository ? 'this repository' : 'this lane’s folder';
    const fileButtons = new Map();
    evidenceStatus.textContent = projection
      ? count > worktree.files.length ? `Showing ${worktree.files.length} of ${count} files.`
        : count ? '' : `No file changes in ${scope} between these commits.`
      : count
      ? `${count > worktree.files.length ? `Showing ${worktree.files.length} of ` : ''}${count} current ${count === 1 ? 'change' : 'changes'} in ${scope}. May include edits from other turns.`
      : `No uncommitted changes in ${scope}. Open the terminal to see the agent’s output.`;
    clearPatch();
    hideProjection();
    files.after(diffStatus, diff);
    if (!projection) byId('review-changes-title').textContent = 'Working tree';
    files.replaceChildren(...worktree.files.map(({ name, status: change, preview }) => {
      const item = element('li');
      const row = preview ? element('button', '', 'control review-file') : element('div', '', 'review-file');
      row.append(element('span', name), element('span', changeLabel(change), 'review-file-status'));
      if (preview) {
        row.type = 'button';
        row.setAttribute('aria-expanded', 'false');
        row.setAttribute('aria-controls', diff.id);
        fileButtons.set(name, row);
        row.addEventListener('click', () => showPatch(row, name, (request) => loadPatch(request, name, projection?.id)));
        row.append(element('span', 'Diff', 'review-file-action'));
      }
      item.append(row);
      return item;
    }));
    files.hidden = !worktree.files.length;
    showProjection(projection, fileButtons);
  }

  function clearExampleURL() {
    if (!example) return;
    const url = new URL(location.href);
    url.searchParams.delete('example');
    history.replaceState(history.state, '', url);
  }

  async function openExample() {
    selected = undefined;
    example = true;
    const request = prepareDetail('Pitwall Island', 'Example · GitHub Actions');
    try {
      const response = await fetch('/projection-example.json', {
        signal: AbortSignal.any([request.signal, AbortSignal.timeout(6000)]),
      });
      if (!response.ok) throw new Error('Example unavailable');
      const sample = await response.json();
      if (!request.signal.aborted) renderEvidence(sample, () => sample.patch);
    } catch {
      if (!request.signal.aborted) evidenceStatus.textContent = 'Could not load the example. Reload Pitwall to retry.';
    }
  }

  async function openResult(lane, repository = repositoryChoices.get(keyOf(lane)), keepPicker = false) {
    clearExampleURL();
    example = false;
    selected = lane;
    busy = false;
    const request = prepareDetail(lane.name, description(lane, true), keepPicker);
    showActions();
    try {
      const response = await requestEvidence(lane, request, undefined, '', repository);
      if (!response.ok) {
        if (response.status === 409 && repository && !request.signal.aborted && currentResult()) {
          repositoryChoices.delete(keyOf(lane));
          await openResult(lane, '', keepPicker);
          return;
        }
        throw new Error('Review unavailable');
      }
      const worktree = await response.json();
      if (request.signal.aborted || !currentResult()) return;
      const loadPatch = async (patchRequest, name, comparison) => {
        const response = await requestEvidence(lane, patchRequest, name, comparison, repository);
        if (!response.ok) throw new Error('Diff unavailable');
        return response.json();
      };
      renderEvidence(worktree, loadPatch);
      if (!worktree.available) return;
      automaticStatus.textContent = 'Checking commit history…';
      try {
        let automatic = await requestEvidence(lane, request, undefined, '', repository, true);
        if (automatic.status === 429) {
          await new Promise((resolve) => setTimeout(resolve, 750));
          if (request.signal.aborted || !currentResult()) return;
          automatic = await requestEvidence(lane, request, undefined, '', repository, true);
        }
        if (request.signal.aborted || !currentResult()) return;
        if (!automatic.ok) {
          automaticStatus.textContent = 'Could not load the commit comparison. Reopen this result to retry.';
          return;
        }
        const committed = await automatic.json();
        if (request.signal.aborted || !currentResult()) return;
        if (!committed.projection) {
          automaticStatus.textContent = 'No committed changes to compare in this folder.';
          return;
        }
        automaticStatus.textContent = '';
        commitView.textContent = committed.projection.source || 'Commit changes';
        changeViews.hidden = false;
        showChanges = (showCommitted) => {
          renderEvidence(showCommitted ? committed : worktree, loadPatch);
          commitView.setAttribute('aria-pressed', String(showCommitted));
          workingView.setAttribute('aria-pressed', String(!showCommitted));
        };
        if (files.contains(document.activeElement) || !diff.hidden || projectionEmpty.contains(document.activeElement)) {
          commitView.setAttribute('aria-pressed', 'false');
          workingView.setAttribute('aria-pressed', 'true');
        } else {
          showChanges(true);
        }
      } catch {
        if (!request.signal.aborted && currentResult()) automaticStatus.textContent = 'Could not load the commit comparison.';
      }
    } catch {
      if (!request.signal.aborted && currentResult()) evidenceStatus.textContent = 'Could not load changes. Open the terminal to see the agent’s output.';
    }
  }

  commitView.addEventListener('click', () => showChanges?.(true));
  workingView.addEventListener('click', () => showChanges?.(false));

  repositorySelect.addEventListener('change', () => {
    const lane = currentResult();
    if (!lane) return;
    if (repositoryChoices.size >= 24) repositoryChoices.delete(repositoryChoices.keys().next().value);
    repositoryChoices.set(keyOf(lane), repositorySelect.value);
    openResult(lane, repositorySelect.value, true);
  });

  projectionAttach.addEventListener('click', () => {
    if (projectionAttach.getAttribute('aria-disabled') !== 'true') projectionFile.click();
  });
  projectionFile.addEventListener('change', async () => {
    const file = projectionFile.files[0];
    projectionFile.value = '';
    const lane = currentResult();
    const view = evidence;
    if (!file || !lane || !canMark || projectionAttach.getAttribute('aria-disabled') === 'true') return;
    if (file.size > 1024 * 1024) {
      importStatus.textContent = 'Choose a Projections JSON file under 1 MiB.';
      return;
    }
    const isCurrent = () => !view.signal.aborted && Boolean(currentResult());
    projectionAttach.setAttribute('aria-disabled', 'true');
    importStatus.textContent = 'Attaching comparison…';
    try {
      const document = JSON.parse(await file.text());
      if (!isCurrent()) return;
      const response = await laneAction('review-projection', {
        lane: lane.terminal, result: lane.result.id, conversation: lane.conversation || '',
        repository: repositorySelect.value, document,
      }, isCurrent);
      if (!isCurrent() || !response) return;
      if (response.ok) {
        openResult(lane);
        return;
      }
      const error = await response.json().catch(() => ({}));
      if (!isCurrent()) return;
      importStatus.textContent = error.error || (response.status === 413 ? 'Choose a Projections JSON file under 1 MiB.'
        : 'Could not attach the comparison. Try again.');
    } catch (error) {
      if (isCurrent()) importStatus.textContent = error instanceof SyntaxError
        ? 'Choose a valid Projections JSON export.'
        : 'Could not confirm the attachment. Reopen this result to check.';
    } finally {
      if (isCurrent()) projectionAttach.removeAttribute('aria-disabled');
    }
  });

  mark.addEventListener('click', async () => {
    const lane = currentResult();
    if (!lane || busy || !canMark || lane.result.reviewedAt) return;
    busy = true;
    status.textContent = 'Saving review…';
    showActions();
    const isCurrent = () => !panel.hidden && selected && keyOf(selected) === keyOf(lane);
    try {
      const response = await laneAction('complete-review',
        { lane: lane.terminal, result: lane.result.id, conversation: lane.conversation || '' }, isCurrent);
      if (!response || !isCurrent()) return;
      status.textContent = response.ok ? 'Marked as reviewed.' : response.status === 409
        ? 'This result has changed. Check the latest result.'
        : 'Could not save the review. Try again.';
      await refresh();
    } catch {
      if (isCurrent()) status.textContent = 'Could not confirm the review. Try again.';
    } finally {
      if (isCurrent()) {
        busy = false;
        showActions();
      }
    }
  });
  terminal.addEventListener('click', () => {
    const lane = currentResult();
    if (lane) openTerminal(lane);
  });

  function selectQueue(reviewed) {
    if (showReviewed === reviewed) return;
    showReviewed = reviewed;
    pending.setAttribute('aria-pressed', String(!reviewed));
    completed.setAttribute('aria-pressed', String(reviewed));
    clearExampleURL();
    showList();
  }
  pending.addEventListener('click', () => selectQueue(false));
  completed.addEventListener('click', () => selectQueue(true));
  byId('review-back').addEventListener('click', () => {
    clearExampleURL();
    showList(true);
  });

  function reviewURL(opened) {
    const url = new URL(location.href);
    if (opened) url.searchParams.set('view', 'review');
    else {
      url.searchParams.delete('view');
      url.searchParams.delete('example');
    }
    return url;
  }

  function open() {
    if (!panel.hidden) return;
    panel.hidden = false;
    workspace.hidden = true;
    showList();
    if (new URLSearchParams(location.search).get('example') === 'projection') openExample();
    else byId('review-queue-title').focus();
  }

  function close() {
    if (panel.hidden) return;
    showList();
    panel.hidden = true;
    workspace.hidden = false;
    trigger.focus();
  }

  trigger.addEventListener('click', (event) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    history.pushState({ review: true }, '', reviewURL(true));
    open();
  });
  const exit = byId('review-exit');
  exit.hidden = embedded;
  exit.addEventListener('click', (event) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    if (history.state?.review) history.back();
    else {
      history.replaceState(null, '', reviewURL(false));
      close();
    }
  });
  window.addEventListener('popstate', () => {
    if (new URLSearchParams(location.search).get('view') === 'review') open();
    else if (!panel.hidden) {
      if (byId('terminal').open) byId('terminal').close();
      close();
    }
  });

  return {
    open,
    returnFromTerminal() {
      if (panel.hidden) return false;
      if (currentResult()) terminal.focus();
      else byId('review-queue-title').focus();
      return true;
    },
    update(snapshot, project) {
      ready = true;
      candidates = snapshot.lanes.filter((lane) => lane.result && lane.terminal && (!project || (lane.project || lane.workspace) === project))
        .sort((a, b) => (b.result.completedAt || 0) - (a.result.completedAt || 0));
      canMark = snapshot.control;
      const count = candidates.filter((lane) => !lane.result.reviewedAt).length;
      trigger.hidden = !snapshot.control && !candidates.length;
      trigger.textContent = count ? `Review ${count}` : 'Review';
      if (panel.hidden) return;
      if (selected) showActions();
      renderList();
    },
  };
}
