import { randomUUID } from 'node:crypto';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { expect, test as base } from '@playwright/test';
import { localConfiguration, startServer } from '../../apps/api/src/index.js';
import { seedQuestions } from '../../data/questions.js';
import { BLANK, LANGS } from '../../packages/quiz-core/src/types.js';
import { translate } from '../../packages/quiz-core/src/engine.js';
import { tFor } from '../../apps/web/src/i18n.js';

const test = base.extend<{origin:string}>({
  origin:async ({},use) => {
    const directory = await mkdtemp(join(tmpdir(),'live-quiz-learning-'));
    let service: Awaited<ReturnType<typeof startServer>> | undefined;
    try {
      service = await startServer(localConfiguration(0,directory));
      const address = service.server.address();
      if (!address || typeof address === 'string') throw new Error('test server not ready');
      await use(`http://127.0.0.1:${address.port}`);
    } finally {
      try { await service?.close(); }
      finally { await rm(directory,{force:true,recursive:true}); }
    }
  },
});
test.use({locale:'ja-JP',reducedMotion:'reduce'});

test('all learning diagrams and references render without clipped text in five languages',async ({origin,page}) => {
  await page.setViewportSize({width:360,height:800});
  await page.goto(`${origin}/manage/questions?localUser=admin-1&scoutTheme=light`);
  const chooser = page.locator('.editor-grid select').first();
  const language = page.locator('header select');
  const picture = page.locator('figure.diagram');
  const readSizes = () => picture.locator('.diagram-label, .diagram-sub').evaluateAll(spans => spans.map(span => {
    const box = span.closest('foreignObject')!.getBoundingClientRect();
    const range = document.createRange();
    range.selectNodeContents(span);
    const lines = [...range.getClientRects()];
    return {
      text:span.textContent, wrapped:new Set(lines.map(line => Math.round(line.top))).size > 1,
      fits:lines.length > 0 && lines.every(line => line.left >= box.left-1 && line.right <= box.right+1 &&
        line.top >= box.top-1 && line.bottom <= box.bottom+1),
    };
  }));
  for (const lang of LANGS) {
    await language.selectOption(lang);
    await expect(page.locator('html')).toHaveAttribute('lang',lang);
    const t = tFor(lang);
    await expect(page.getByRole('heading',{name:t('editor')})).toBeVisible();
    await expect(page.getByRole('button',{name:t('save'),exact:true})).toBeVisible();
    await expect(page.getByRole('heading',{name:t('preview')})).toBeVisible();
    for (const [index,question] of seedQuestions.entries()) {
      await chooser.selectOption({index});
      const localized = translate(question,lang);
      const correct = localized.choices.find(choice => choice.key === question.answer)!;
      const prompt = page.locator('.reveal .prompt');
      const [before,after] = localized.prompt.split(BLANK);
      await expect(prompt).toContainText(before.trim());
      await expect(prompt).toContainText(after.trim());
      await expect(prompt).toContainText(correct.text);
      for (const choice of localized.choices) {
        await expect(page.locator('.distribution')).toContainText(choice.text);
      }
      await expect(page.locator('.reveal-layout')).toContainText(localized.explanation.oneLine);
      await expect(page.locator('.reveal-layout')).toContainText(localized.explanation.why);
      if (localized.diagram) {
        const diagram = localized.diagram;
        await expect(picture).toHaveAttribute('data-layout',diagram.type);
        const expected = [diagram.center,...diagram.nodes,diagram.footer].flatMap(node => node ? [node.label] : []);
        await expect(picture.locator('.diagram-label')).toHaveText(expected);
        await expect.poll(async () => (await readSizes()).filter(size => !size.fits).map(size => size.text),
          {message:`Q${index+1} in ${lang} has clipped SVG labels`,timeout:4_000}).toEqual([]);
        if (lang === 'ja' && index === 9) expect((await readSizes()).some(size => size.text.length > 0)).toBe(true);
      } else {
        await expect(picture).toHaveCount(0);
        await expect(page.locator('.reveal-gallery img')).toHaveCount(2);
        await expect(page.locator('.reveal-gallery img')).toHaveCount(localized.revealImages!.length);
        for (const image of localized.revealImages ?? []) {
          await expect(page.getByAltText(image.alt)).toBeVisible();
        }
      }
      const links = page.locator('.citations a');
      await expect(links).toHaveCount(localized.citations?.length ?? 0);
      for (const [i,citation] of (localized.citations ?? []).entries()) {
        await expect(links.nth(i)).toHaveAttribute('href',citation.url);
      }
    }
  }
  await page.setViewportSize({width:1600,height:900});
  await chooser.selectOption({index:4});
  const columns = await picture.locator('.diagram-card').evaluateAll(cards => cards.map(card => card.getBoundingClientRect().top));
  expect(new Set(columns).size).toBe(1);
});

test('the realtime cap advertises retry delay and a tab can replace its own stream',async ({origin}) => {
  const controllers: AbortController[] = [];
  const ids = Array.from({length:6},() => randomUUID());
  const open = (id: string) => {
    const abort = new AbortController();
    controllers.push(abort);
    return fetch(`${origin}/api/realtime?lang=ja&client=${id}`,{
      headers:{'X-LiveQuiz-Local-User':'player-1'},signal:abort.signal,
    });
  };
  try {
    const streams = await Promise.all(ids.map(open));
    expect(streams.map(response => response.status)).toEqual(Array(6).fill(200));
    const rejected = await open(randomUUID());
    expect(rejected.status).toBe(429);
    expect(Number(rejected.headers.get('Retry-After'))).toBeGreaterThanOrEqual(15);
    await rejected.body?.cancel();
    const previous = streams[0].body!.getReader();
    expect((await previous.read()).done).toBe(false);
    expect((await open(ids[0])).status).toBe(200);
    for (let chunk = await previous.read(); !chunk.done; chunk = await previous.read()) {
      // Drain any last heartbeat; the replaced connection must reach EOF.
    }
    previous.releaseLock();
  } finally { controllers.forEach(controller => controller.abort()); }
});

test('after a 429 the page polls and honors Retry-After even when changing languages',async ({origin,page}) => {
  let streams = 0;
  let polls = 0;
  await page.clock.install();
  await page.route(url => url.pathname === '/api/realtime',async route => {
    if (++streams === 1) {
      await route.fulfill({status:429,headers:{'Retry-After':'20'},json:{code:'rate_limited'}});
    } else await route.continue();
  });
  await page.route(url => url.pathname === '/api/quiz/current',async route => {
    polls++;
    await route.continue();
  });
  try {
    await page.goto(`${origin}/?localUser=player-1`);
    const start = page.getByRole('button',{name:'始める'});
    await expect(start).toBeVisible();
    expect(streams).toBe(0);
    await Promise.all([
      page.waitForResponse(response => response.url().includes('/api/realtime?') && response.status() === 429),
      start.click(),
    ]);
    await expect(page.getByText('再接続しています…')).toBeVisible();
    await page.clock.runFor(8_000);
    await expect.poll(() => polls).toBeGreaterThanOrEqual(2);
    await page.getByRole('combobox',{name:'表示言語'}).selectOption('en');
    await page.clock.runFor(8_000);
    expect(streams).toBe(1);
    await page.clock.runFor(5_500);
    await expect.poll(() => streams).toBeGreaterThanOrEqual(2);
    await expect(page.getByText('Reconnecting…')).toHaveCount(0);
  } finally { await page.close(); }
});
