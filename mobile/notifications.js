const byId = (id) => document.getElementById(id);
const button = byId('notifications');
const dialog = byId('alerts');
const state = byId('notification-state');
const status = byId('notification-status');
const toggle = byId('notification-toggle');
const test = byId('notification-test');
const completion = byId('notification-completion');
const completionOption = byId('notification-completion-option');

let publicKey;
let device;
let busy = false;
let registration;
let openFromLink = new URLSearchParams(location.search).get('alerts') === '1';

function supported() {
  return 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
}

function worker() {
  registration ??= navigator.serviceWorker.register('/sw.js').then(() => navigator.serviceWorker.ready);
  return registration;
}

async function request(action, payload) {
  const session = await fetch('/api/control', { signal: AbortSignal.timeout(6000) });
  if (!session.ok) throw new Error('Alerts unavailable');
  const { token } = await session.json();
  const response = await fetch(`/api/push/${action}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Pitwall-Control': token },
    body: JSON.stringify(payload),
    signal: AbortSignal.timeout(9000),
  });
  if (!response.ok) throw new Error('Alerts unavailable');
  return response.status === 204 ? null : response.json();
}

function controls() {
  const allowed = supported() && Notification.permission !== 'denied';
  toggle.disabled = busy || !allowed;
  test.disabled = busy || !allowed || !device?.registered;
  completion.disabled = busy || !allowed || !device?.registered;
  completionOption.hidden = !device?.registered;
  toggle.textContent = device?.registered ? 'Disable alerts' : 'Enable alerts';
  toggle.classList.toggle('control-solid', !device?.registered);
}

function show(value) {
  device = value;
  completion.checked = Boolean(value?.favoriteCompletions);
  const enabled = value?.registered && Notification.permission === 'granted';
  button.dataset.enabled = String(Boolean(enabled));
  if (enabled) {
    const last = value.acceptedAt && new Date(value.acceptedAt * 1000).toLocaleString();
    state.textContent = last ? `Active on this device. Last accepted ${last}.` : 'Active on this device.';
  } else {
    state.textContent =
      Notification.permission === 'denied'
        ? 'Notifications are blocked in this device’s settings.'
        : 'Alerts are off on this device.';
  }
  controls();
}

async function checkDevice() {
  if (!supported()) {
    state.textContent = 'On iPhone, add Pitwall to the Home Screen, then open it from there to enable alerts.';
    return;
  }
  busy = true;
  controls();
  try {
    const subscription = await (await worker()).pushManager.getSubscription();
    show(subscription ? await request('status', { subscription }) : null);
  } catch {
    registration = undefined;
    state.textContent = 'Could not check this device. Reopen Alerts to try again.';
  } finally {
    busy = false;
    controls();
  }
}

function openAlerts() {
  if (dialog.open) return;
  status.textContent = '';
  state.textContent = 'Checking this device…';
  dialog.showModal();
  checkDevice();
}

export function configureNotifications(key) {
  if (!key || publicKey) return;
  publicKey = Uint8Array.from(atob(key.replaceAll('-', '+').replaceAll('_', '/')), (character) =>
    character.charCodeAt(0),
  );
  button.hidden = false;
  if (openFromLink) {
    openFromLink = false;
    openAlerts();
  }
}

button.addEventListener('click', openAlerts);
dialog.addEventListener('close', () => button.focus({ preventScroll: true }));

toggle.addEventListener('click', async () => {
  const enabled = !device?.registered;
  let created;
  busy = true;
  controls();
  status.textContent = '';
  try {
    if (enabled && (await Notification.requestPermission()) !== 'granted') {
      show(null);
      return;
    }
    const push = (await worker()).pushManager;
    let subscription = await push.getSubscription();
    if (enabled && subscription && device?.registered === false) {
      await subscription.unsubscribe();
      subscription = null;
    }
    if (enabled && !subscription) {
      subscription = await push.subscribe({ userVisibleOnly: true, applicationServerKey: publicKey });
      created = subscription;
    }
    if (subscription) {
      await request('subscription', { enabled, subscription });
      if (!enabled) await subscription.unsubscribe();
    }
    show(enabled ? { registered: true } : null);
  } catch {
    await created?.unsubscribe().catch(() => undefined);
    status.textContent = 'Could not change agent alerts. Try again.';
  } finally {
    busy = false;
    controls();
  }
});

completion.addEventListener('change', async () => {
  const favoriteCompletions = completion.checked;
  busy = true;
  controls();
  status.textContent = '';
  try {
    const subscription = await (await worker()).pushManager.getSubscription();
    if (!subscription) throw new Error('Device unavailable');
    show(await request('settings', { subscription, favoriteCompletions }));
    status.textContent = 'Alert preference saved for this device.';
  } catch {
    completion.checked = Boolean(device?.favoriteCompletions);
    status.textContent = 'Could not change this alert preference. Try again.';
  } finally {
    busy = false;
    controls();
  }
});

test.addEventListener('click', async () => {
  busy = true;
  controls();
  status.textContent = 'Sending test alert…';
  try {
    const subscription = await (await worker()).pushManager.getSubscription();
    const result = subscription ? await request('test', { subscription }) : { delivery: 'unregistered' };
    switch (result.delivery) {
      case 'accepted':
        show(result);
        status.textContent = 'The push service accepted the test. Check Notification Center for Pitwall test.';
        break;
      case 'expired':
      case 'unregistered':
        show({ registered: false });
        status.textContent = 'Enable alerts again to register this device.';
        break;
      case 'wait':
        status.textContent = 'Give the last test a few seconds to arrive.';
        break;
      default:
        status.textContent = 'The push service could not accept the test. Try again.';
    }
  } catch {
    status.textContent = 'The test could not be sent. Try again.';
  } finally {
    busy = false;
    controls();
  }
});
