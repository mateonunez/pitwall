export function watchWorkspace(origin, receive) {
  let pending;
  let retry;

  async function poll() {
    retry = undefined;
    const request = new AbortController();
    pending = request;
    const deadline = setTimeout(() => request.abort(), 6000);
    try {
      const response = await fetch(`${origin}/api/snapshot?recent=1`, {
        headers: { Accept: 'application/json' },
        signal: request.signal,
      });
      if (!response.ok) throw new Error('Workspace unavailable');
      const snapshot = await response.json();
      if (pending === request) receive(request.signal.aborted ? null : snapshot);
    } catch {
      if (pending === request) receive(null);
    } finally {
      clearTimeout(deadline);
      if (pending === request) {
        pending = undefined;
        retry = setTimeout(poll, 4000);
      }
    }
  }

  return {
    start() {
      if (!pending && retry === undefined) poll();
    },
    stop() {
      clearTimeout(retry);
      retry = undefined;
      const request = pending;
      pending = undefined;
      request?.abort();
    },
  };
}
