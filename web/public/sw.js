// DomainRadar Service Worker (nur in Produktion registriert).
//
// Strategie: Die App ist online-only (Live-Daten vom Server). Der Worker hält
// nur die App-Shell (HTML, Icons, gehashte Bundles) vor, damit ein Offline-
// Reload keine weiße Seite zeigt und die Oberfläche die Offline-Meldung
// rendern kann. API-, Export- und Feed-Antworten werden NIE gecacht.
//
// Bei Änderungen an der Shell (index.html, Icons, sw.js) CACHE_VERSION erhöhen.
const CACHE_VERSION = "domainradar-shell-v1";
const SHELL_URLS = [
  "/",
  "/index.html",
  "/manifest.webmanifest",
  "/favicon.svg",
  "/favicon-32.png",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
  "/icons/icon-maskable-512.png",
  "/icons/apple-touch-icon-180.png",
];

function isApiRequest(url) {
  return (
    url.pathname.startsWith("/api/") ||
    url.pathname.startsWith("/export/") ||
    url.pathname === "/feed.xml"
  );
}

async function precacheShell() {
  const cache = await caches.open(CACHE_VERSION);
  await cache.addAll(SHELL_URLS);
  // Vite-Bundles tragen Content-Hashes, die erst beim Build entstehen.
  // Deshalb die in index.html referenzierten /assets/-Dateien mit vorcachen,
  // damit ein Offline-Reload direkt nach dem ersten Besuch klappt.
  try {
    const res = await fetch("/index.html", { cache: "no-store" });
    if (res.ok) {
      const html = await res.text();
      const urls = [];
      for (const match of html.matchAll(/(?:src|href)="([^"]+)"/g)) {
        const ref = match[1];
        if (!ref || ref.startsWith("data:") || ref.startsWith("http")) continue;
        const url = new URL(ref, self.location.origin);
        if (url.origin === self.location.origin && url.pathname.startsWith("/assets/")) {
          urls.push(url.pathname);
        }
      }
      await cache.addAll([...new Set(urls)]);
    }
  } catch (err) {
    // Precache der Bundles ist Best-Effort; die Shell allein reicht für die Meldung.
  }
}

self.addEventListener("install", (event) => {
  event.waitUntil(precacheShell().then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(keys.filter((key) => key !== CACHE_VERSION).map((key) => caches.delete(key))),
      )
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  // API, Exporte und RSS-Feed nie cachen (Auth-/personenbezogene Daten).
  if (isApiRequest(url)) return;

  if (request.mode === "navigate") {
    // Network-first für Navigation: frische index.html; offline gecachte Shell.
    event.respondWith(
      fetch(request)
        .then((response) => {
          if (response.ok) {
            const copy = response.clone();
            caches.open(CACHE_VERSION).then((cache) => cache.put("/index.html", copy));
          }
          return response;
        })
        .catch(() => caches.match("/index.html")),
    );
    return;
  }

  if (url.pathname.startsWith("/assets/")) {
    // Gehashte Assets sind unveränderlich: cache-first, danach Netz + ablegen.
    event.respondWith(
      caches.match(request).then((hit) => {
        if (hit) return hit;
        return fetch(request).then((response) => {
          if (response.ok) {
            const copy = response.clone();
            caches.open(CACHE_VERSION).then((cache) => cache.put(request, copy));
          }
          return response;
        });
      }),
    );
    return;
  }

  // Statische Dateien (Manifest, Icons, Favicon): stale-while-revalidate.
  event.respondWith(
    caches.match(request).then((hit) => {
      const network = fetch(request)
        .then((response) => {
          if (response.ok) {
            const copy = response.clone();
            caches.open(CACHE_VERSION).then((cache) => cache.put(request, copy));
          }
          return response;
        })
        .catch(() => hit);
      return hit || network;
    }),
  );
});
