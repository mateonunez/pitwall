self.addEventListener('push', (event) => {
  let path = '/?filter=attention';
  let tag = 'pitwall-attention';
  let title = 'Pitwall';
  let body = 'An agent needs your attention.';
  try {
    const message = event.data.json();
    const url = new URL(message.path, self.location.origin);
    if (message.tag === 'pitwall-test') {
      tag = 'pitwall-test';
      title = 'Pitwall test';
      body = 'The Mac sent a test alert.';
    } else if (message.tag === 'pitwall-completion') {
      tag = 'pitwall-completion';
      body = 'A favorite lane has a result to review.';
    }
    if (url.origin === self.location.origin && url.pathname === '/') path = url.pathname + url.search;
  } catch {
    // Older payloads open the attention list.
  }
  event.waitUntil(
    self.registration.showNotification(title, {
      body,
      icon: '/icon.png',
      tag,
      data: { path },
    }),
  );
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  event.waitUntil(self.clients.openWindow(event.notification.data.path));
});
