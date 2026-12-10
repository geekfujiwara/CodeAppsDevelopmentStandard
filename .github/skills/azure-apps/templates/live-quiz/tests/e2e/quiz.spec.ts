import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { expect, test } from '@playwright/test';
import type { BrowserContext, Page } from '@playwright/test';
import { localConfiguration, startServer } from '../../apps/api/src/index.js';
import { seedQuestions } from '../../data/questions.js';
import type { Board, PublicState, Results } from '../../packages/quiz-core/src/types.js';

test('sign-in remains generic and the background honors reduced motion',async ({browser}) => {
  const directory = await mkdtemp(join(tmpdir(),'live-quiz-appearance-'));
  const server = await startServer(localConfiguration(0,directory));
  const context = await browser.newContext({locale:'ja-JP',colorScheme:'light',reducedMotion:'no-preference'});
  try {
    const address = server.server.address();
    if (!address || typeof address === 'string') throw new Error('test server not ready');
    const page = await context.newPage();
    await page.route('**/api/me',route => route.fulfill({status:401,json:{code:'sign_in_required'}}));
    await page.goto(`http://127.0.0.1:${address.port}/`);
    await expect(page.getByRole('button',{name:'Microsoft Entra でサインイン'})).toBeVisible();
    await expect(page.getByRole('heading',{name:'${APP_DISPLAY_NAME}'})).toBeVisible();
    const backdropMotion = () => page.locator('.app-shell').evaluate(shell => getComputedStyle(shell,'::before').animationName);
    await expect.poll(backdropMotion).not.toBe('none');
    await page.emulateMedia({reducedMotion:'reduce'});
    await expect.poll(backdropMotion).toBe('none');
  } finally {
    await context.close();
    await server.close();
    await rm(directory,{force:true,recursive:true});
  }
});

test('participants complete a full generic quiz, review it, and export results',async ({browser}) => {
  const directory = await mkdtemp(join(tmpdir(),'live-quiz-e2e-'));
  const contexts: BrowserContext[] = [];
  let server: Awaited<ReturnType<typeof startServer>> | undefined;
  try {
    server = await startServer(localConfiguration(0,directory));
    const address = server.server.address();
    if (!address || typeof address === 'string') throw new Error('test server not ready');
    const origin = `http://127.0.0.1:${address.port}`;
    const open = async (id: string, path = '/', viewport?: {width:number;height:number}) => {
      const context = await browser.newContext({baseURL:origin,locale:'ja-JP',reducedMotion:'reduce',
        viewport,extraHTTPHeaders:{'X-LiveQuiz-Local-User':id}});
      contexts.push(context);
      const page = await context.newPage();
      await page.goto(`${path}?localUser=${id}`);
      return page;
    };
    const [admin,one,two,three,projector] = await Promise.all([
      open('admin-1','/manage/control'),
      open('player-1','/',{width:360,height:800}),
      open('player-2'),
      open('player-3'),
      open('projector','/present',{width:1600,height:900}),
    ]);
    await expect(one.getByRole('heading',{name:'${APP_DISPLAY_NAME}'})).toBeVisible();
    await expect(one.getByRole('button',{name:'始める'})).toBeInViewport({ratio:1});
    await expect(one.locator('.brand')).toContainText('${APP_SHORT_NAME}');
    await expect.poll(() => one.locator('body').evaluate(body => body.scrollWidth)).toBeLessThanOrEqual(360);
    expect((await one.request.get('/api/admin/questions')).status()).toBe(403);
    await Promise.all([one,two,three].map(page => page.getByRole('button',{name:'始める'}).click()));
    await expect(admin.getByRole('heading',{name:'参加者 3 名'})).toBeVisible();
    const kickoff = `クイズを開始（全 ${seedQuestions.length} 問）`;
    await expect(admin.getByRole('button',{name:kickoff})).toBeEnabled();
    await admin.getByRole('button',{name:kickoff}).click();

    for (let index = 0; index < seedQuestions.length; index++) {
      const no = index + 1;
      const question = seedQuestions[index];
      const correct = question.choices.find(choice => choice.key === question.answer)!;
      if (no === seedQuestions.length) {
        await expect(projector.getByText('LAST CHANCE ×10',{exact:true})).toBeVisible();
      }
      await expect(one.locator('button.choice')).toHaveCount(3,{timeout:12_000});
      const openState: PublicState = await (await one.request.get('/api/quiz/current')).json();
      expect(openState).toMatchObject({phase:'open',qIndex:no});
      expect(openState.question).not.toHaveProperty('answer');
      expect(openState.question).not.toHaveProperty('explanation');
      const masked = openState.question?.diagram?.nodes.filter(node => node.hidden) ?? [];
      expect(masked).toEqual(openState.question?.diagram ? [{label:'',hidden:true}] : []);

      const accepted = one.waitForResponse(response =>
        response.url().endsWith('/api/quiz/current/answers') &&
        response.request().method() === 'POST' &&
        response.status() === 202);
      await one.locator('button.choice').filter({hasText:correct.text}).click();
      await accepted;
      await expect(one.getByText(/回答を受け付けました/)).toBeVisible();
      const duplicate = await one.request.post('/api/quiz/current/answers',{data:{
        quizId:openState.quizId,qIndex:no,choice:correct.key,clientElapsedMs:10,
      }});
      expect(duplicate.status()).toBe(409);
      if (no === 2) {
        await one.reload();
        await expect(one.getByText(/回答を受け付けました/)).toBeVisible();
      }

      await admin.getByRole('button',{name:'今すぐ締め切る'}).click();
      await expect(projector.getByRole('heading',{name:'締切！'})).toBeVisible({timeout:15_000});
      const reveal = admin.getByRole('button',{name:'正解発表',exact:true});
      await expect(reveal).toBeEnabled({timeout:6_000});
      await reveal.click();
      await expect(one.getByText('正解！',{exact:true})).toBeVisible({timeout:12_000});
      await expect(one.getByText(question.explanation.oneLine,{exact:true})).toBeVisible();
      if (no === seedQuestions.length) {
        await expect(one.getByRole('heading',{name:'総合ランキング'})).toHaveCount(0);
        await expect(one.locator('.mine')).toHaveCount(0);
      }
      await admin.getByRole('button',{
        name:no === seedQuestions.length ? '最終発表を準備' : '早押しランキングを表示',
      }).click();
      if (no === seedQuestions.length) {
        await expect(one.getByRole('heading',{name:'順位は最終結果発表で公開されます'})).toBeVisible();
        await expect(projector.getByRole('heading',{name:'順位は最終結果発表で公開されます'})).toBeVisible();
        const hidden: Board = await (await one.request.get('/api/quiz/current/board')).json();
        expect(hidden).toMatchObject({top:[],fast:[],podium:[],teams:[],leaderGap:0});
        expect(hidden.mine).toBeUndefined();
        expect(hidden.myFast).toBeUndefined();
      } else {
        await expect(one.getByRole('heading',{name:'早押しランキング'})).toBeVisible();
      }
      await admin.getByRole('button',{
        name:no === seedQuestions.length ? '最終発表へ' : `次の問題へ（第 ${no+1} 問）`,
      }).click();
    }

    await expect(projector.getByRole('heading',{name:'Final results'})).toBeVisible();
    await admin.getByRole('button',{name:'10 位〜4 位を発表'}).click();
    for (const rank of [3,2,1]) {
      await admin.getByRole('button',{name:`第 ${rank} 位を発表`}).click();
      await expect(projector.getByRole('heading',{name:`第 ${rank} 位は…`})).toBeVisible();
    }
    await admin.getByRole('button',{name:'表彰台を表示'}).click();
    await expect(projector.getByRole('heading',{name:'ありがとうございました'})).toBeVisible();
    admin.once('dialog',dialog => dialog.accept());
    await admin.getByRole('button',{name:'クイズを終了'}).click({timeout:5_000});
    await expect(one.getByRole('heading',{name:'最終結果'})).toBeVisible();
    await expect(one.locator('.review-question')).toHaveCount(seedQuestions.length);

    await admin.getByRole('link',{name:'結果',exact:true}).click();
    const results = await admin.request.get('/api/admin/quiz');
    expect(results.status()).toBe(200);
    const state: PublicState = await (await one.request.get('/api/quiz/current')).json();
    const final: Results = await (await admin.request.get(
      `/api/admin/quiz/${state.quizId}/results`)).json();
    expect(final.rows).toHaveLength(3);
    const csvDownload = admin.waitForEvent('download');
    await admin.getByRole('button',{name:'CSV をダウンロード'}).click();
    const csv = await readFile(await (await csvDownload).path(),'utf8');
    expect(csv).toContain('"Rank","Name","Email"');
  } finally {
    await Promise.all(contexts.map(context => context.close()));
    await server?.close();
    await rm(directory,{force:true,recursive:true});
  }
});
