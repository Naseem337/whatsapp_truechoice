// Service worker for the staff website: makes it installable as a phone app. Pages and data always come
// from the network (leads change all the time); hashed build files and icons are cached so it opens fast,
// and a friendly page shows when offline.
const CACHE = "tc-web-v1";
const OFFLINE = `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Offline</title><body style="font:16px system-ui;display:grid;place-items:center;min-height:100vh;margin:0;text-align:center;padding:24px">
<div><h2>You are offline</h2><p>Please check your internet and try again.</p><button onclick="location.reload()" style="font:inherit;padding:12px 20px">Retry</button></div>`;

self.addEventListener("install", () => self.skipWaiting());

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== location.origin || url.pathname.startsWith("/api/")) return;
  if (url.pathname.startsWith("/_next/static/") || /^\/icon-.*\.png$/.test(url.pathname)) {
    event.respondWith(caches.open(CACHE).then((cache) => cache.match(request).then((hit) =>
      hit || fetch(request).then((res) => { if (res.ok) cache.put(request, res.clone()); return res; }))));
    return;
  }
  if (request.mode === "navigate") {
    event.respondWith(fetch(request).catch(() => new Response(OFFLINE, { headers: { "Content-Type": "text/html" } })));
  }
});
