/* Kainos Table service worker — the shell is offline, the table is live.
 *
 * The app shell (html/js/css/manifest/icons) is cache-first so the PWA
 * opens instantly, even on first cold install. EVERYTHING stateful
 * (campaigns, dice, combat, the rulebook) is a live GET the worker never
 * touches: a D&D table is the server, and a cached roll is a lie.
 */
const SHELL_CACHE = "kainos-table-shell-v1";
const SHELL = [
  "/",
  "/app.js",
  "/styles.css",
  "/manifest.json",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
  "/icons/icon-maskable-512.png",
];

self.addEventListener("install", (ev) => {
  ev.waitUntil(
    caches
      .open(SHELL_CACHE)
      .then((c) => c.addAll(SHELL))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (ev) => {
  ev.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(keys.filter((k) => k !== SHELL_CACHE).map((k) => caches.delete(k)))
      )
      .then(() => self.clients.claim())
  );
});

// "Is this the table (API)?": any of the JSON endpoints.
const API = ["/campaigns", "/health", "/editions", "/rules"];
function isTable(url) {
  const p = url.pathname;
  return API.some((a) => p === a || p.startsWith(a + "/"));
}

self.addEventListener("fetch", (ev) => {
  const url = new URL(ev.request.url);
  if (ev.request.method !== "GET" || url.origin !== self.location.origin) return;
  if (isTable(url)) return; // live only — never cache a roll

  ev.respondWith(
    caches.match(ev.request).then(
      (hit) =>
        hit ||
        fetch(ev.request)
          .then((res) => {
            if (res.ok) {
              const copy = res.clone();
              caches.open(SHELL_CACHE).then((c) => c.put(ev.request, copy));
            }
            return res;
          })
          .catch(() => caches.match("/")) // offline navigation -> last shell
    )
  );
});
