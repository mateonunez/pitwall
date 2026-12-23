const key = 'pitwall.pending-agent-requests';
const limit = 128;

export function createReceiptStore(embedded, browser = window) {
  const storage = () => embedded ? browser.localStorage : browser.sessionStorage;
  const entries = new Map();
  try {
    const saved = JSON.parse(storage().getItem(key) ?? '[]');
    for (const pair of Array.isArray(saved) ? saved.slice(-limit) : []) {
      if (!Array.isArray(pair)) continue;
      const [target, entry] = pair;
      if (typeof target === 'string' && typeof entry?.request === 'string' && /^[a-f0-9-]{36}$/.test(entry.request)) {
        entries.set(target, { request: entry.request, name: typeof entry.name === 'string' ? entry.name : '' });
        if (entry.kind === 'restore') entries.get(target).kind = 'restore';
        if (entry.dispatched === true) entries.get(target).dispatched = true;
      }
    }
  } catch {
    // Keep requests in memory when browser storage is unavailable.
  }
  return {
    get: (target) => entries.get(target),
    restores: () => [...entries].filter(([target]) => target.startsWith('restore:')),
    save(target, entry) {
      entries.delete(target);
      if (entry) entries.set(target, entry);
      if (entries.size > limit) entries.delete(entries.keys().next().value);
      try {
        storage().setItem(key, JSON.stringify([...entries]));
      } catch {
        // The current page can still check its receipt.
      }
    },
  };
}
