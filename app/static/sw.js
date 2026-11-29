// Service worker de RecuerdaDoc: recibe las notificaciones push aunque la app esté cerrada.
const CACHE = "recuerdadoc-v6";
const SHELL = ["/", "/static/app.css", "/static/app.js", "/static/alarm.js", "/static/guard.js", "/static/icons/icon-192.png"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

// Red primero; si no hay conexión, se muestra la última versión guardada. La API nunca se cachea.
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.pathname.startsWith("/api/")) return;
  e.respondWith(
    fetch(e.request)
      .then((res) => {
        const copy = res.clone();
        caches.open(CACHE).then((c) => c.put(e.request, copy));
        return res;
      })
      .catch(() => caches.match(e.request).then((r) => r || caches.match("/")))
  );
});

self.addEventListener("push", (e) => {
  let data = {};
  try { data = e.data ? e.data.json() : {}; } catch (_) { data = { title: "RecuerdaDoc", body: e.data && e.data.text() }; }
  const options = {
    body: data.body || "",
    tag: data.tag,
    renotify: true,
    requireInteraction: true,
    icon: "/static/icons/icon-192.png",
    badge: "/static/icons/badge-96.png",
    data,
    actions: data.actions || [],
    vibrate: [200, 100, 200, 100, 400], // "ta-ta-taaa" suave (solo Android)
    silent: false,
  };
  e.waitUntil(
    self.registration.showNotification(data.title || "RecuerdaDoc", options).then(() =>
      self.clients.matchAll({ type: "window" }).then((cs) => cs.forEach((c) => c.postMessage({ type: "refresh" })))
    )
  );
});

self.addEventListener("notificationclick", (e) => {
  const data = e.notification.data || {};
  e.notification.close();
  const path = { taken: "tomada", snooze: "posponer" }[e.action];
  if (path && data.dose_id && data.token) {
    // Botón de la notificación (Android / ordenador): se confirma sin abrir la app.
    e.waitUntil(
      fetch(`/api/dosis/${data.dose_id}/${path}?t=${encodeURIComponent(data.token)}`, { method: "POST" })
        .then(() => self.clients.matchAll({ type: "window" }))
        .then((cs) => cs.forEach((c) => c.postMessage({ type: "refresh" })))
    );
    return;
  }
  const target = data.url || "/";
  e.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((cs) => {
      for (const c of cs) {
        if ("focus" in c) { c.navigate(target); return c.focus(); }
      }
      return self.clients.openWindow(target);
    })
  );
});
