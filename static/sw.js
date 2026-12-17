// Network-first for everything: the app is small and its data is live, so a
// cached copy is only a fallback when the server can't be reached. This also
// means a deploy shows up on the next load, without bumping CACHE.
const CACHE = "gammu-smsd-gui-v2";
const ASSETS = ["/", "/static/style.css", "/static/app.js", "/static/manifest.json", "/static/icon.svg"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(ASSETS)));
  self.skipWaiting();
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

// One notification for each SMS (push.py, new_sms() in app.py). Android counts
// them for the badge on the app icon; app.js closes them after reading.
self.addEventListener("push", (e) => {
  const sms = e.data?.json();
  e.waitUntil(self.registration.showNotification(sms?.title || "SMS", {
    body: sms?.text || "New SMS",
    tag: sms ? `sms-${sms.id}` : "sms",
    data: sms && { id: sms.id, number: sms.number },
    icon: "/static/icon-192.png",
  }));
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const id = e.notification.data?.id;
  e.waitUntil((async () => {
    const [win] = await self.clients.matchAll({ type: "window" });
    if (!win) return self.clients.openWindow(id ? `/#sms-${id}` : "/");
    if (id) win.postMessage({ openSms: id });
    return win.focus();
  })());
});

self.addEventListener("fetch", (e) => {
  if (e.request.method !== "GET") return;
  const url = new URL(e.request.url);
  if (url.origin !== location.origin) return;
  e.respondWith(
    fetch(e.request)
      .then((res) => {
        if (url.pathname.startsWith("/api/")) return res;
        if (res.ok) {
          const copy = res.clone();
          caches.open(CACHE).then((c) => c.put(e.request, copy));
          return res;
        }
        // The proxy answers 502-504 while the server restarts: show the
        // cached page, which then waits for the server (app.js, api()).
        if (res.status >= 502 && res.status <= 504) {
          return caches.match(e.request).then((cached) => cached || res);
        }
        return res;
      })
      .catch(() => caches.match(e.request))
  );
});
