// App-shell service worker — network-first for the shell files (so any
// update to app.js/style.css/index.html reaches installed phones on the
// very next load), falling back to the cache only when offline. The
// old cache-first strategy here was the reason phones kept running a
// stale app.js indefinitely — cache-first never re-checks the network
// once a file is cached, no matter how many times the server file
// changes. Bumping CACHE_NAME also forces this update itself through.
const CACHE_NAME = "iris-shell-v3";
const SHELL_FILES = ["/", "/style.css", "/app.js", "/manifest.json",
                      "/icons/icon-192.png", "/icons/icon-512.png",
                      "/icons/icon-192-maskable.png", "/icons/icon-512-maskable.png",
                      "/icons/apple-touch-icon.png", "/icons/favicon-32.png"];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) =>
      cache.addAll(SHELL_FILES.map((url) => new Request(url, { cache: "reload" })))
    )
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  // Never cache API calls — they need to be live.
  if (url.pathname.startsWith("/api/")) return;

  event.respondWith(
    fetch(event.request)
      .then((response) => {
        // Keep the offline cache fresh with whatever we just got live.
        const copy = response.clone();
        caches.open(CACHE_NAME).then((cache) => cache.put(event.request, copy));
        return response;
      })
      .catch(() =>
        // Offline (or server unreachable) — fall back to whatever we
        // have cached, so the app shell still opens.
        caches.match(event.request)
      )
  );
});