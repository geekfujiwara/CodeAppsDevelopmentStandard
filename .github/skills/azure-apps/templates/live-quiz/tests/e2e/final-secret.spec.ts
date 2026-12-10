import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { expect, test } from '@playwright/test';
import type { BrowserContext } from '@playwright/test';
import { localConfiguration, startServer } from '../../apps/api/src/index.js';
import { CURRENT, FileStore } from '../../apps/api/src/storage.js';
import { GRACE_MS } from '../../packages/quiz-core/src/engine.js';
import type { Board, Identity, QuizState } from '../../packages/quiz-core/src/types.js';
import { seedQuestions } from '../../data/questions.js';

type StoredCurrent = {state:QuizState|null;[key:string]:unknown};
const admin: Identity = {
  id:'local-admin-1',name:'管理者 1',email:'admin-1@example.com',
  roles:['Quiz.Admin','Quiz.PrimaryAdmin'],
};
const player: Identity = {
  id:'local-player-1',name:'Player One',email:'player-1@example.com',roles:[],
};

test('the last-round standings stay secret until final results begin',async ({browser}) => {
  const directory = await mkdtemp(join(tmpdir(),'live-quiz-final-secret-'));
  const db = new FileStore(directory);
  const contexts: BrowserContext[] = [];
  let server: Awaited<ReturnType<typeof startServer>> | undefined;
  try {
    server = await startServer(localConfiguration(0,directory));
    const address = server.server.address();
    if (!address || typeof address === 'string') throw new Error('final secret server did not start');
    const origin = `http://127.0.0.1:${address.port}`;
    const prepared = await server.game.prepare(admin);
    await server.game.join(player,prepared.quizId);
    await server.game.start(admin);
    for (let attempt=0; attempt<8; attempt++) {
      const record = await db.read<StoredCurrent>(CURRENT);
      if (!record?.value.state) throw new Error('quiz state missing');
      try {
        await db.write(CURRENT,{
          ...record.value,
          state:{...record.value.state,qIndex:record.value.state.qTotal,dueAt:Date.now()-1},
        },record.etag);
        break;
      } catch (error) {
        if (!(error && typeof error === 'object' && 'code' in error &&
            error.code === 'storage_conflict')) throw error;
      }
    }
    await server.game.tick();

    const open = async (id: string, path = '/') => {
      const context = await browser.newContext({baseURL:origin,locale:'ja-JP',reducedMotion:'reduce',
        extraHTTPHeaders:{'X-LiveQuiz-Local-User':id}});
      contexts.push(context);
      const page = await context.newPage();
      await page.goto(`${path}?localUser=${id}`);
      return page;
    };
    const [participant,projector] = await Promise.all([open('player-1'),open('projector','/present')]);
    await participant.getByRole('button',{name:'始める'}).click();
    const choices = participant.locator('button.choice');
    await expect(choices).toHaveCount(3,{timeout:12_000});
    await expect(projector.getByText(/1 位と 2 位の差は/)).toHaveCount(0);
    await expect(participant.getByText(/首位まで/)).toHaveCount(0);
    const beforeAnswer = await (await participant.request.get('/api/quiz/current/board')).json() as Board;
    expect(beforeAnswer).toMatchObject({top:[],fast:[],podium:[],teams:[],leaderGap:0});

    const question = seedQuestions.at(-1)!;
    const correct = question.choices.find(choice => choice.key === question.answer)!;
    await choices.filter({hasText:correct.text}).click();
    await expect(participant.getByText(/回答を受け付けました/)).toBeVisible();
    let state = await server.game.state();
    await server.game.action(state!.quizId,state!.version,'close',admin);
    await new Promise(resolve => setTimeout(resolve,GRACE_MS + 100));
    state = await server.game.state();
    await server.game.action(state!.quizId,state!.version,'reveal',admin);
    await expect(participant.getByText('正解！',{exact:true})).toBeVisible({timeout:12_000});
    await expect(participant.locator('.mine')).toHaveCount(0);
    await expect(participant.getByRole('heading',{name:'総合ランキング'})).toHaveCount(0);
    const atReveal = await (await participant.request.get('/api/quiz/current/board')).json() as Board;
    expect(atReveal).toMatchObject({top:[],fast:[],podium:[],teams:[],leaderGap:0});

    state = await server.game.state();
    await server.game.action(state!.quizId,state!.version,'ranking',admin);
    await expect(participant.getByRole('heading',{name:'順位は最終結果発表で公開されます'})).toBeVisible();
    await expect(projector.getByRole('heading',{name:'順位は最終結果発表で公開されます'})).toBeVisible();
    state = await server.game.state();
    await server.game.action(state!.quizId,state!.version,'next',admin);
    const atFinal = await (await participant.request.get('/api/quiz/current/board')).json() as Board;
    expect(atFinal.top.length).toBe(1);
    expect(atFinal.mine).toBeDefined();
    for (let step = 0; step < 4; step++) {
      state = await server.game.state();
      await server.game.action(state!.quizId,state!.version,'final-next',admin);
    }
    await expect(projector.getByRole('heading',{name:'第 1 位は…'})).toBeVisible();
    await expect(projector.getByRole('heading',{name:player.name})).toBeVisible();
  } finally {
    await Promise.all(contexts.map(context => context.close()));
    await server?.close();
    await rm(directory,{force:true,recursive:true});
  }
});
