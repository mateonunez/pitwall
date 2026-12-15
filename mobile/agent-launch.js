import { laneAction } from './controls.js';
import { saveLaunchDraft, moveLaunchDraft } from './terminal.js';

const byId = (id) => document.getElementById(id);
const pendingKey = 'start:projects';

export function showAgentChoices(select, agents) {
  select.replaceChildren(...agents.map(({ id, label }) => new Option(label, id)));
}

function showLaunchAgents(container, agents) {
  const options = agents.map(({ id, label }, index) => {
    const option = document.createElement('label');
    option.className = 'agent-option';
    const radio = document.createElement('input');
    radio.type = 'radio';
    radio.name = 'launch-agent';
    radio.value = id;
    radio.checked = index === 0;
    radio.className = 'sr-only';
    const button = document.createElement('span');
    button.className = 'control';
    const signal = document.createElement('span');
    signal.className = 'signal';
    signal.setAttribute('aria-hidden', 'true');
    button.append(signal, label);
    option.append(radio, button);
    return option;
  });
  container.replaceChildren(...options);
}

export function projectLaunch(receipts, { embedded, openTerminal }) {
  const panel = byId('launch');
  const trigger = byId('launch-open');
  const fields = byId('launch-fields');
  const picker = byId('launch-picker');
  const projectPath = byId('launch-project-path');
  const agents = byId('launch-agent');
  const runtime = byId('launch-runtime');
  const runtimeField = byId('launch-runtime-field');
  const prompt = byId('launch-prompt');
  const promptLabel = byId('launch-prompt-label');
  const submit = byId('launch-submit');
  const clear = byId('launch-clear');
  const status = byId('launch-status');
  const feedback = byId('launch-feedback');
  let dialog;
  let unmount;
  let choices = [];
  let projectId = '';
  let ready;
  let recovery;
  let returnFocus;
  let agentChoices = {};

  const startLabel = () => runtime.value === 'pty' && prompt.value.trim() ? 'Start with prompt' : 'Start agent';

  function showRuntime() {
    showLaunchAgents(agents, agentChoices[runtime.value] ?? []);
    promptLabel.textContent = runtime.value === 'pty' ? 'First prompt' : 'Prompt draft';
    submit.textContent = startLabel();
  }

  function offer(label, detail, { canClear = false, usable = true, tone = '' } = {}) {
    submit.textContent = label;
    submit.disabled = !usable;
    clear.hidden = !canClear;
    feedback.dataset.tone = tone;
    status.textContent = detail;
    if (usable && tone && (document.activeElement === panel || document.activeElement === document.body)) {
      submit.focus({ preventScroll: true });
    }
  }

  async function load(current) {
    ready = undefined;
    fields.hidden = true;
    projectPath.hidden = true;
    offer('Start agent', 'Finding projects and agents…', { usable: false, tone: 'busy' });
    try {
      const [response, { mountProjectPicker }] = await Promise.all([
        fetch('/api/launch', { signal: AbortSignal.timeout(6000) }),
        import('./vendor/project-picker.js'),
      ]);
      if (!response.ok) throw new Error('Discovery unavailable');
      const discovery = await response.json();
      if (!current()) return;
      choices = discovery.projects.sort((a, b) => a.name.localeCompare(b.name) || a.folder.localeCompare(b.folder));
      agentChoices = { tmux: discovery.agents, pty: discovery.localAgents ?? [] };
      const runtimes = [
        ['tmux', 'tmux'],
        ['pty', 'Local PTY'],
      ].filter(([value]) => agentChoices[value].length);
      runtime.replaceChildren(...runtimes.map(([value, label]) => new Option(label, value)));
      runtimeField.hidden = !agentChoices.pty.length;
      showRuntime();
      if (!choices.length || !runtimes.length) {
        offer('Start agent', !choices.length ? 'No projects available in this workspace.' : 'No supported agents found on the Mac.', { usable: false });
        return;
      }
      fields.hidden = false;
      offer(startLabel(), '', { usable: false });
      unmount?.();
      unmount = mountProjectPicker(picker, choices, (project) => {
        projectId = project?.id ?? '';
        projectPath.hidden = !project;
        projectPath.textContent = project?.folder ?? '';
        submit.disabled = !project;
      });
    } catch {
      if (current()) offer('Retry discovery', 'Could not load projects and agents.', { tone: 'error' });
    }
  }

  async function check(entry, current, dispatched = false) {
    fields.hidden = true;
    offer('Checking…', `Checking ${entry.name}.`, { usable: false, tone: 'busy' });
    let waiting = false;
    try {
      const result = dispatched || entry.dispatched ? null
        : await laneAction('request-status', { request: entry.request, kind: entry.kind ?? 'start' }, current);
      if (!current()) return;
      if (result?.status === 409) {
        const detail = await result.text();
        if (!current()) return;
        receipts.save(pendingKey);
        saveLaunchDraft(entry.request, '');
        recovery = undefined;
        await load(current);
        if (current()) status.textContent = detail;
        return;
      }
      for (let attempt = 0; attempt < 4 && current(); attempt += 1) {
        const response = await fetch(`/api/launch/progress?request=${entry.request}`, {
          signal: AbortSignal.timeout(6000),
        });
        if (!response.ok) throw new Error('Start unavailable');
        const progress = await response.json();
        if (!current()) return;
        waiting = progress.state === 'starting';
        if (progress.state === 'ready' || progress.state === 'setup') {
          ready = progress;
          offer('Open terminal', progress.state === 'setup' ? `Continue setup in the ${entry.name} terminal.`
            : `${entry.name} is ready.`, { tone: 'ready' });
          return;
        }
        if (progress.state === 'ended') {
          offer('Check start', `${entry.name} exited before the terminal could open.`, { canClear: true, tone: 'error' });
          return;
        }
        if (progress.state === 'unconfirmed' && !entry.dispatched && !dispatched && !result?.ok) break;
        if (attempt < 3) await new Promise((resolve) => setTimeout(resolve, 750));
      }
    } catch {
      waiting = false;
    }
    if (current()) {
      offer('Check start', waiting ? `Waiting for the agent in ${entry.name}.`
        : `Could not confirm the start in ${entry.name}.`, { canClear: true, tone: waiting ? 'busy' : 'error' });
    }
  }

  const isCurrent = (id) => () => panel.open && dialog === id;
  function open(lane) {
    if (panel.open) return;
    dialog = {};
    projectId = '';
    ready = undefined;
    recovery = lane;
    returnFocus = document.activeElement;
    panel.showModal();
    byId('launch-title').focus();
    const entry = receipts.get(pendingKey);
    if (entry) {
      fields.hidden = true;
      offer('Check start', `Check the pending start for ${entry.name}.`, { canClear: true });
    } else if (recovery) {
      fields.hidden = true;
      offer('Resume agent', `Resume the saved Codex conversation for ${recovery.name}.`);
    } else load(isCurrent(dialog));
  }

  trigger.addEventListener('click', () => open());
  runtime.addEventListener('change', showRuntime);
  prompt.addEventListener('input', () => { if (!fields.hidden) submit.textContent = startLabel(); });
  panel.addEventListener('close', () => {
    unmount?.();
    unmount = undefined;
    if (embedded) window.ReactNativeWebView.postMessage('close-launch');
    else if (!byId('terminal').open) (returnFocus?.isConnected ? returnFocus : trigger).focus();
  });
  clear.addEventListener('click', () => {
    const entry = receipts.get(pendingKey);
    if (entry) saveLaunchDraft(entry.request, '');
    receipts.save(pendingKey);
    projectId = '';
    recovery = undefined;
    const current = isCurrent(dialog);
    load(current).then(() => {
      if (current() && !fields.hidden) status.textContent = 'Check the workspace before starting again.';
    });
  });
  byId('launch-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    const current = isCurrent(dialog);
    const pending = receipts.get(pendingKey);
    if (ready && pending) {
      submit.disabled = true;
      try {
        await openTerminal(ready, () => {
          if (!moveLaunchDraft(pending.request, ready)) {
            offer('Open terminal', 'This terminal already has a draft. Open it from the workspace to review it.');
            return false;
          }
          receipts.save(pendingKey);
          prompt.value = '';
          if (!embedded) panel.close();
          return true;
        }, { preview: pending.kind === 'restore' });
      } catch {
        if (current()) offer('Open terminal', 'The agent changed or is no longer available.');
      }
      return;
    }
    if (pending) {
      await check(pending, current);
      return;
    }
    const project = recovery || choices.find((item) => item.id === projectId);
    if (!recovery && (fields.hidden || !project)) {
      await load(current);
      return;
    }
    const entry = { request: crypto.randomUUID(), name: project.name, kind: recovery ? 'restore' : 'start' };
    const agent = agents.querySelector('input:checked')?.value;
    if (!recovery && !agent) return;
    const text = recovery ? '' : prompt.value;
    const backend = runtime.value;
    const firstPrompt = backend === 'pty' && text.trim() ? text : '';
    const action = recovery ? 'resume-local' : 'start';
    const target = recovery
      ? { lane: recovery.resume, conversation: recovery.conversation }
      : { project: project.id, agent, backend, ...(firstPrompt ? { prompt: firstPrompt } : {}) };
    fields.hidden = true;
    offer('Starting…', `Starting the agent in ${project.name}.`, { usable: false, tone: 'busy' });
    try {
      const response = await laneAction(action, { ...target, request: entry.request }, current, () => {
        receipts.save(pendingKey, entry);
        if (backend === 'tmux' && text) saveLaunchDraft(entry.request, text);
      });
      if (!response || !current()) return;
      if (response.status === 409 || response.status === 400) {
        receipts.save(pendingKey);
        saveLaunchDraft(entry.request, '');
        const detail = await response.text();
        if (current()) {
          fields.hidden = Boolean(recovery);
          offer(recovery ? 'Resume agent' : startLabel(), detail, { tone: 'error' });
        }
        return;
      }
      if (response.ok) {
        entry.dispatched = true;
        receipts.save(pendingKey, entry);
      }
      await check(entry, current, response.ok);
    } catch {
      if (!current()) return;
      if (receipts.get(pendingKey)) await check(entry, current);
      else {
        fields.hidden = Boolean(recovery);
        offer(recovery ? 'Resume agent' : startLabel(), 'Could not reach Pitwall. Try again.', { tone: 'error' });
      }
    }
  });
  return { open, resume: open };
}
