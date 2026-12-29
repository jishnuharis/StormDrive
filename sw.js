// Keeps a copy of the app itself, so offline files can be reached without a connection.
// The network is always tried first. Nothing from /api, /stream, /download or /zip is ever stored.
const CACHE = "stormdrive-shell-v1";
const TELEGRAM = "https://telegram.org/js/telegram-web-app.js";
const SHELL = ["/", "/app.js", "/app.css", "/pdf.min.mjs", "/pdf.worker.min.mjs", "/fonts/code.woff2",
  "/fonts/inter-400.woff2", "/fonts/inter-600.woff2", "/fonts/inter-700.woff2"];

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE);
    await cache.addAll(SHELL);
    try { await cache.put(TELEGRAM, await fetch(TELEGRAM, { mode: "no-cors" })); } catch (e) { /* kept on the next visit */ }
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

self.addEventListener("fetch", (event) => {
  const request = event.request, url = new URL(request.url);
  const own = url.origin === self.location.origin && SHELL.includes(url.pathname);
  if (request.method !== "GET" || !(own || url.href === TELEGRAM)) return;
  const key = own ? url.pathname : TELEGRAM;
  event.respondWith((async () => {
    const cache = await caches.open(CACHE);
    try {
      const response = await fetch(request);
      if (response.ok || response.type === "opaque") event.waitUntil(cache.put(key, response.clone()));
      return response;
    } catch (e) {
      const saved = await cache.match(key);
      if (saved) return saved;
      throw e;
    }
  })());
});
