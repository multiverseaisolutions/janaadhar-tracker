// Offline copy of the JanAadhar tracker. Each file is fetched fresh when online and saved;
// with no internet the last saved copy is shown. Only this site's own files and the page fonts are kept.
const CACHE = "janaadhar-v1";
const CORE = ["./", "index.html", "public.json", "seats.json", "polls.json", "attention.json",
  "maps/UP.json", "maps/PB.json", "maps/LS.json", "manifest.webmanifest", "icons/icon-192.png"];
const FONTS = /^https:\/\/fonts\.(googleapis|gstatic)\.com\//;

self.addEventListener("install", e => {
  e.waitUntil(caches.open(CACHE).then(c => Promise.allSettled(CORE.map(u => c.add(new Request(u, { cache: "reload" }))))).then(() => self.skipWaiting()));
});
self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});

async function fresh(req) {
  const c = await caches.open(CACHE);
  try {
    const r = await fetch(req, { cache: "no-cache" });
    if (r.ok) c.put(req, r.clone());
    return r;
  } catch (err) {
    const hit = await c.match(req, { ignoreSearch: true }) || (req.mode === "navigate" ? await c.match("index.html") : null);
    if (hit) return hit;
    throw err;
  }
}
async function saved(req) {
  const c = await caches.open(CACHE);
  const hit = await c.match(req);
  if (hit) return hit;
  const r = await fetch(req);
  if (r.ok || r.type === "opaque") c.put(req, r.clone());
  return r;
}
self.addEventListener("fetch", e => {
  const req = e.request;
  if (req.method !== "GET") return;
  const u = new URL(req.url);
  if (u.origin === location.origin) e.respondWith(fresh(req));
  else if (FONTS.test(req.url)) e.respondWith(saved(req));
});
