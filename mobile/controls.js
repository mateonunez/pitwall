export async function laneAction(action, payload, isCurrent = () => true, beforeSend) {
  const session = await fetch('/api/control', { signal: AbortSignal.timeout(6000) });
  if (!session.ok) throw new Error('Control unavailable');
  const { token } = await session.json();
  if (!isCurrent()) return null;
  beforeSend?.();
  return fetch(`/api/lane/${action}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Pitwall-Control': token },
    body: JSON.stringify(payload),
    signal: AbortSignal.timeout(6000),
  });
}
