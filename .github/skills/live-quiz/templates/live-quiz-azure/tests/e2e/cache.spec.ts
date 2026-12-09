import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { expect, test } from '@playwright/test';
import { localConfiguration, startServer } from '../../apps/api/src/index.js';

test('compact state reuses encrypted IndexedDB data and the authenticated shell survives an offline reload',async ({browser}) => {
  const directory = await mkdtemp(join(tmpdir(),'live-quiz-cache-'));
  const context = await browser.newContext({locale:'ja-JP',reducedMotion:'reduce'});
  let server: Awaited<ReturnType<typeof startServer>> | undefined;
  try {
    server = await startServer(localConfiguration(0,directory));
    const address = server.server.address();
    if (!address || typeof address === 'string') throw new Error('cache test server did not start');
    const origin = `http://127.0.0.1:${address.port}`;
    const page = await context.newPage();
    let packRequests = 0;
    const currentRequests: string[] = [];
    await page.route('**/api/config',route => route.fulfill({json:{
      local:true,webClientId:'',apiClientId:'',scope:'',realtime:'signalr',
    }}));
    page.on('request',request => {
      const url = new URL(request.url());
      if (url.pathname === '/api/quiz/current') currentRequests.push(url.search);
      if (url.pathname === '/api/quiz/current/cache') packRequests++;
    });
    await page.goto(`${origin}/?localUser=player-1`);
    await page.getByRole('button',{name:'始める'}).click();
    await expect(page.getByRole('heading',{name:'クイズの開始を待っています'})).toBeVisible();
    const admin = {'X-LiveQuiz-Local-User':'admin-1'};
    expect((await page.request.post(`${origin}/api/admin/quiz`,{headers:admin})).status()).toBe(200);
    expect((await page.request.post(`${origin}/api/admin/quiz/start`,{headers:admin})).status()).toBe(200);
    await expect(page.locator('button.choice')).toHaveCount(3,{timeout:12_000});
    await expect.poll(() => packRequests).toBe(1);
    await expect.poll(async () => page.evaluate(async () => {
      const database = await new Promise<IDBDatabase>((resolve,reject) => {
        const request = indexedDB.open('live-quiz-local-cache');
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
      });
      const records = await new Promise<unknown[]>((resolve,reject) => {
        const request = database.transaction('question-packs').objectStore('question-packs').getAll();
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
      });
      database.close();
      return records.length;
    })).toBe(1);
    await expect.poll(async () => page.evaluate(async () => {
      const cache = await caches.open('live-quiz-shell-v1');
      return (await cache.keys()).map(request => new URL(request.url).pathname);
    })).toEqual(expect.arrayContaining([expect.stringMatching(/^\/assets\/index-.*\.js$/)]));
    const cachedPaths = await page.evaluate(async () =>
      (await (await caches.open('live-quiz-shell-v1')).keys()).map(request => new URL(request.url).pathname));
    expect(cachedPaths.every(path => !path.includes('answer-'))).toBe(true);
    expect(cachedPaths.some(path => path.startsWith('/api/'))).toBe(false);
    const worker = await page.request.get(`${origin}/assets/sw.js`);
    expect(worker.headers()['service-worker-allowed']).toBe('/');
    expect((await page.request.get(origin)).headers()['content-security-policy']).toContain("worker-src 'self'");
    await page.reload();
    await expect(page.locator('button.choice')).toHaveCount(3,{timeout:12_000});
    expect(packRequests).toBe(1);
    expect(currentRequests.length).toBeGreaterThan(0);
    expect(currentRequests.every(search => new URLSearchParams(search).get('compact') === '1')).toBe(true);

    await context.setOffline(true);
    await page.reload({waitUntil:'domcontentloaded'});
    await expect(page.locator('.brand')).toContainText('${APP_SHORT_NAME}');
    await expect(page.getByRole('heading',{name:'${APP_DISPLAY_NAME}'})).toBeVisible();
    await context.setOffline(false);
    await page.reload();
    await expect(page.locator('button.choice')).toHaveCount(3,{timeout:12_000});
    expect(packRequests).toBe(1);
    await page.evaluate(async () => {
      const registrations = await navigator.serviceWorker.getRegistrations();
      await Promise.all(registrations.map(registration => registration.unregister()));
    });
    await page.close();
  } finally {
    await context.setOffline(false);
    await context.close();
    await server?.close();
    await rm(directory,{force:true,recursive:true});
  }
});
