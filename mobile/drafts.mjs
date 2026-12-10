const key = 'pitwall.terminal-drafts';
const limit = 16;

export function createDraftStore(embedded, browser = window) {
  const drafts = new Map();
  const storage = () => embedded ? browser.localStorage : browser.sessionStorage;

  function persist() {
    try {
      storage().setItem(key, JSON.stringify([...drafts]));
      return true;
    } catch {
      // The composer still works in memory when storage is unavailable.
      return false;
    }
  }

  try {
    const saved = storage().getItem(key);
    const previous = embedded && saved === null ? browser.sessionStorage.getItem(key) : null;
    const entries = JSON.parse(saved ?? previous ?? '[]');
    for (const pair of Array.isArray(entries) ? entries.slice(-limit) : []) {
      if (!Array.isArray(pair)) continue;
      const [target, entry] = pair;
      if (typeof target === 'string' && typeof entry?.text === 'string' && entry.text.length <= 4096) {
        const draft = { text: entry.text, uncertain: entry.uncertain === true };
        if (draft.uncertain && typeof entry.request === 'string' && /^[a-f0-9-]{36}$/.test(entry.request)) {
          draft.request = entry.request;
        }
        drafts.set(target, draft);
      }
    }
    if (previous !== null) persist();
  } catch {
    // Start with an empty composer if the stored JSON cannot be read.
  }

  return {
    get: (target) => drafts.get(target),
    flush: () => !drafts.size || persist(),
    save(target, text, uncertain = drafts.get(target)?.uncertain ?? false,
         request = uncertain ? drafts.get(target)?.request : undefined) {
      drafts.delete(target);
      if (text) drafts.set(target, uncertain && request ? { text, uncertain, request } : { text, uncertain });
      if (drafts.size > limit) drafts.delete(drafts.keys().next().value);
      persist();
    },
  };
}
