import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { expect, test } from '@playwright/test';
import type { BrowserContext, Page } from '@playwright/test';
import { localConfiguration, startServer } from '../../apps/api/src/index.js';
import { FileStore, CURRENT } from '../../apps/api/src/storage.js';
import { GRACE_MS } from '../../packages/quiz-core/src/engine.js';
import type { Identity, PublicState, QuizState, Team } from '../../packages/quiz-core/src/types.js';
import { seedQuestions } from '../../data/questions.js';

type StoredCurrent = {state:QuizState|null;[key:string]:unknown};
const adminIdentity: Identity = {
  id:'local-admin-1',name:'管理者 1',email:'admin-1@example.com',
  roles:['Quiz.Admin','Quiz.PrimaryAdmin'],
};

test('team battle balances players and reveals the top teams together',async ({browser}) => {
  const directory = await mkdtemp(join(tmpdir(),'live-quiz-teams-'));
  const db = new FileStore(directory);
  const contexts: BrowserContext[] = [];
  let server: Awaited<ReturnType<typeof startServer>> | undefined;
  try {
    server = await startServer(localConfiguration(0,directory));
    const address = server.server.address();
    if (!address || typeof address === 'string') throw new Error('team server did not start');
    const origin = `http://127.0.0.1:${address.port}`;
    const open = async (id: string, path = '/') => {
      const context = await browser.newContext({baseURL:origin,locale:'ja-JP',reducedMotion:'reduce',
        extraHTTPHeaders:{'X-LiveQuiz-Local-User':id}});
      contexts.push(context);
      const page = await context.newPage();
      await page.goto(`${path}?localUser=${id}`);
      return page;
    };
    const [admin,one,two,three,four,projector] = await Promise.all([
      open('admin-1','/manage/control'),...['player-1','player-2','player-3','player-4'].map(player => open(player)),
      open('projector','/present'),
    ]);
    await Promise.all([one,two,three,four].map(page => page.getByRole('button',{name:'始める'}).click()));
    await expect(admin.getByRole('heading',{name:'参加者 4 名'})).toBeVisible();
    await admin.getByLabel('対戦モード').selectOption('teams');
    await expect(admin.getByText('チーム戦では、参加者を Red・Green・Blue に自動で均等配分し、個人の総得点平均で順位を決めます。'))
      .toBeVisible();
    for (const player of [one,two,three,four]) {
      await expect(player.getByText(/^あなたは (Red|Green|Blue) Team です$/)).toBeVisible();
    }
    const playerPages = [one,two,three,four];
    const teams = new Map<Page,Team>();
    for (const page of playerPages) {
      const state = await (await page.request.get('/api/quiz/current')).json() as PublicState;
      expect(state.mode).toBe('teams');
      expect(state.myTeam).toBeTruthy();
      teams.set(page,state.myTeam!);
    }
    const counts = ['red','green','blue'].map(team => [...teams.values()].filter(value => value === team).length);
    expect(Math.max(...counts) - Math.min(...counts)).toBeLessThanOrEqual(1);
    await expect(admin.locator('.team-roster')).toHaveCount(3);
    await admin.getByRole('button',{name:`クイズを開始（全 ${seedQuestions.length} 問）`}).click();
    await expect(one.locator('button.choice')).toHaveCount(3);

    const answer = seedQuestions[0].answer;
    await one.locator('button.choice').filter({
      hasText:seedQuestions[0].choices.find(choice => choice.key === answer)!.text,
    }).click();
    await admin.getByRole('button',{name:'今すぐ締め切る'}).click();
    const reveal = admin.getByRole('button',{name:'正解発表',exact:true});
    await expect(reveal).toBeEnabled({timeout:12_000});
    await reveal.click();
    await expect(one.getByText('正解！',{exact:true})).toBeVisible({timeout:12_000});
    await admin.getByRole('button',{name:'早押しランキングを表示'}).click();
    await expect(one.getByRole('heading',{name:'チーム平均ランキング'})).toBeVisible();
    await admin.getByRole('button',{name:'次の問題へ（第 2 問）'}).click();
    await expect.poll(async () => {
      const state = await server!.game.state();
      return [state?.phase,state?.qIndex];
    }).toEqual(['countdown',2]);

    const changeCurrent = async (change:(value:StoredCurrent) => StoredCurrent) => {
      for (let attempt=0; attempt<8; attempt++) {
        const record = await db.read<StoredCurrent>(CURRENT);
        if (!record?.value.state) throw new Error('current quiz state missing');
        try {
          await db.write(CURRENT,change(record.value),record.etag);
          return;
        } catch (error) {
          if (!(error && typeof error === 'object' && 'code' in error &&
              error.code === 'storage_conflict')) throw error;
        }
      }
      throw new Error('current quiz state changed too quickly');
    };
    const forceCountdownOpen = async () => {
      await changeCurrent(value => {
        if (!value.state) throw new Error('current quiz state missing');
        return {...value,state:{...value.state,dueAt:Date.now() - 1}};
      });
      await expect.poll(async () => (await server!.game.state())?.phase).toBe('open');
    };
    const forceReveal = async () => {
      const open = await server!.game.state();
      if (!open) throw new Error('open quiz state missing');
      const closed = await server!.game.action(open.quizId,open.version,'close',adminIdentity);
      await changeCurrent(value => {
        if (!value.state) throw new Error('closed quiz state missing');
        return {...value,state:{...value.state,deadline:Date.now() - GRACE_MS - 10}};
      });
      const revealState = await server!.game.state();
      if (!revealState) throw new Error('closed quiz state missing after deadline update');
      const revealed = await server!.game.action(revealState.quizId,revealState.version,'reveal',adminIdentity);
      return {closed,revealed};
    };

    for (let no=2; no<=seedQuestions.length; no++) {
      await expect.poll(async () => (await server!.game.state())?.qIndex).toBe(no);
      await forceCountdownOpen();
      const question = seedQuestions[no-1];
      for (const page of playerPages) {
        const team = teams.get(page)!;
        const choice = team === 'red' ?
          question.choices.find(item => item.key !== question.answer)!.key : question.answer;
        const current = await (await page.request.get('/api/quiz/current')).json() as PublicState;
        const response = await page.request.post('/api/quiz/current/answers',{data:{
          quizId:current.quizId,qIndex:no,choice,clientElapsedMs:team === 'blue' ? 10 : team === 'green' ? 1_000 : 10,
        }});
        expect(response.status()).toBe(202);
      }
      const {revealed} = await forceReveal();
      const ranked = await server!.game.action(revealed.quizId,revealed.version,'ranking',adminIdentity);
      if (no === 2) {
        const rankedBoard = await (await one.request.get('/api/quiz/current/board')).json();
        expect(rankedBoard.fast.length).toBeGreaterThan(0);
        expect(rankedBoard.fast.every((row:{team?:unknown}) => row.team)).toBe(true);
        await expect(projector.getByRole('heading',{name:'早押しランキング'})).toBeVisible();
        await expect(projector.getByRole('heading',{name:'早押しランキング'})
          .locator('..').locator('.ranking-player .team-badge')).toHaveCount(rankedBoard.fast.length);
      }
      if (no === seedQuestions.length) {
        const hidden = await (await one.request.get('/api/quiz/current/board')).json();
        expect(hidden).toMatchObject({top:[],fast:[],podium:[],teams:[],leaderGap:0});
        await expect(one.getByRole('heading',{name:'順位は最終結果発表で公開されます'})).toBeVisible();
      }
      const next = await server!.game.action(ranked.quizId,ranked.version,'next',adminIdentity);
      if (no < seedQuestions.length) expect(next.phase).toBe('countdown');
      else expect(next.phase).toBe('final');
    }
    const board = await (await one.request.get('/api/quiz/current/board')).json();
    expect(board.mode).toBe('teams');
    expect(board.teams.map((row:{pos:number}) => row.pos)).toEqual([1,2,3]);

    await expect(admin.getByRole('button',{name:'第 3 位チームを発表'})).toBeVisible();
    await admin.getByRole('button',{name:'第 3 位チームを発表'}).click();
    await expect(projector.getByRole('heading',{name:'第 3 位は…'})).toBeVisible();
    await expect(projector.locator('.third-place .team-award')).toHaveCount(1);
    await admin.getByRole('button',{name:'第 2 位と第 1 位を同時発表'}).click();
    await expect(projector.getByRole('heading',{name:'第 1 位・第 2 位チーム'})).toBeVisible();
    await expect(projector.locator('.top-two .team-award')).toHaveCount(2);
  } finally {
    await Promise.all(contexts.map(context => context.close()));
    await server?.close();
    await rm(directory,{force:true,recursive:true});
  }
});
