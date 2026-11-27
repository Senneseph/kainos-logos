// Service worker for the agenda PWA (S1c).
//
// - shell: cache-first (installable; the Pixi can open it offline and
//   show the last known state).
// - /api: network-first with a stale fallback (a decision that fails
//   while offline is simply retried on the next refresh — the service
//   is the only writer, so there is nothing to reconcile locally).
//
// Idle-maximized: the worker only wakes on fetch/navigation. No
// periodic sync, no push — the 30s poll on the page is the heartbeat.

const SHELL_VERSION = "agenda-1";
const API_VERSION = "agenda-api-1";
const SHELL = ["/", "/index.html", "/app.js", "/manifest.webmanifest"];

self.addEventListener("install", (e) => {
  e.waitUntil(
    caches
      .open(SHELL_VERSION)
      .then((c) => c.addAll(SHELL))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== SHELL_VERSION && k !== API_VERSION).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (e) => {
  if (e.request.method !== "GET") return;
  const url = new URL(e.request.url);
  if (url.origin !== self.location.origin) return;

  if (url.pathname.startsWith("/api/")) {
    e.respondWith(
      fetch(e.request)
        .then((r) => {
          const copy = r.clone();
          caches.open(API_VERSION).then((c) => c.put(e.request, copy).catch(() => {}));
          return r;
        })
        .catch(() =>
          caches.match(e.request).then((m) => m || new Response(JSON.stringify({ offline: true }), { status: 503, headers: { "Content-Type": "application/json" } })),
        ),
    );
    return;
  }

  // shell: cache-first, background-revalidate
  e.respondWith(
    caches.match(e.request).then(
      (m) =>
        m ||
        fetch(e.request).then((r) => {
          const copy = r.clone();
          caches.open(SHELL_VERSION).then((c) => c.put(e.request, copy).catch(() => {}));
          return r;
        }),
    ),
  );
});
