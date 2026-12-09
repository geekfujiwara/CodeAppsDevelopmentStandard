const CACHE = 'live-quiz-shell-v1';

async function precacheShell() {
  const cache = await caches.open(CACHE);
  const response = await fetch('/',{cache:'no-store'});
  await cache.put('/',response.clone());
  const html = await response.text();
  const resources = [...html.matchAll(/(?:src|href)="(\/assets\/[^"]+)"/g)]
    .map(match => match[1])
    .filter(path => !path.endsWith('/sw.js'));
  await Promise.all(resources.map(async path => {
    try {
      const current = await fetch(path,{cache:'no-store'});
      if (current.ok) await cache.put(path,current);
    } catch { /* Keep installation successful if a single static asset is unavailable. */ }
  }));
}

self.addEventListener('install',event => {
  event.waitUntil(precacheShell().then(() => self.skipWaiting()));
});

self.addEventListener('activate',event => {
  event.waitUntil((async () => {
    for (const name of await caches.keys()) {
      if (name.startsWith('live-quiz-shell-') && name !== CACHE) await caches.delete(name);
    }
    await self.clients.claim();
  })());
});

self.addEventListener('message',event => {
  if (event.data?.type !== 'PRECACHE_URLS' || !Array.isArray(event.data.urls)) return;
  const urls = event.data.urls.filter(url =>
    typeof url === 'string' && /^\/assets\/[a-z0-9_./-]+$/i.test(url) &&
    !url.endsWith('/sw.js'));
  event.waitUntil(caches.open(CACHE).then(cache => Promise.all(urls.map(async url => {
    if (await cache.match(url)) return;
    try {
      const response = await fetch(url,{cache:'no-store'});
      if (response.ok) await cache.put(url,response);
    } catch { /* A later request can populate the cache. */ }
  }))));
});

self.addEventListener('fetch',event => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== 'GET' || url.origin !== location.origin || url.pathname.startsWith('/api/')) return;
  if (request.mode === 'navigate') {
    event.respondWith((async () => {
      const cache = await caches.open(CACHE);
      try {
        const response = await fetch(request);
        if (response.ok) await cache.put('/',response.clone());
        return response;
      } catch {
        return await cache.match('/') ?? Response.error();
      }
    })());
    return;
  }
  if (!url.pathname.startsWith('/assets/') || url.pathname.endsWith('/sw.js')) return;
  event.respondWith((async () => {
    const cache = await caches.open(CACHE);
    const cached = await cache.match(request);
    if (cached) return cached;
    const response = await fetch(request);
    if (response.ok) await cache.put(request,response.clone());
    return response;
  })());
});
