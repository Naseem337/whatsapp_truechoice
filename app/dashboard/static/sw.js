// Service worker for the leads app. Pages always come from the network (leads change all the time);
// the stylesheet and icons are cached so the app opens instantly, and a friendly page shows when offline.
const BASE = "__BASE__";
const CACHE = "leads-v16";
const SHELL = [
  "/dash-static/app.css?v=15",
  "/dash-static/inbox.css?v=1",
  "/dash-static/app.js?v=6",
  "/dash-static/inbox.js?v=1",
  "/dash-static/inter.woff2",
  "/dash-static/icon-192.png",
];
const OFFLINE = `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Offline</title><body style="font:16px system-ui;display:grid;place-items:center;min-height:100vh;margin:0;text-align:center;padding:24px">
<div><h2>You are offline</h2><p>Please check your internet and try again.</p><button onclick="location.reload()" style="font:inherit;padding:12px 20px">Retry</button></div>`;

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== location.origin) return;
  if (url.pathname.startsWith("/dash-static/")) {
    event.respondWith(caches.match(request).then((hit) => hit || fetch(request)));
    return;
  }
  if (request.mode === "navigate" && url.pathname.startsWith(BASE)) {
    event.respondWith(fetch(request).catch(() => new Response(OFFLINE, {headers: {"Content-Type": "text/html"}})));
  }
});
