import assert from 'node:assert/strict';
import { createDecipheriv, randomBytes } from 'node:crypto';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { seedQuestions } from '../data/questions.js';
import { Quiz } from '../apps/api/src/quiz.js';
import { FileStore } from '../apps/api/src/storage.js';
import {
  AdminAccess, eligibleAddress, verifiedAccount,
} from '../apps/api/src/access.js';
import type { AccessPolicy } from '../apps/api/src/access.js';
import { toCsv } from '../apps/api/src/index.js';
import { encryptQuestionPack, questionCacheKey } from '../apps/api/src/question-cache.js';
import {
  advance, answerTime, initialState, publicQuestion, rankings, score, scoreQuestion,
  shuffle, teamRankings, translate,
} from '../packages/quiz-core/src/engine.js';
import { deadlinePollDelay } from '../apps/web/src/live.js';
import { requiresFullQuestion } from '../apps/web/src/api.js';
import { parseBank } from '../packages/quiz-core/src/validation.js';
import { LANGS } from '../packages/quiz-core/src/types.js';
import type { Identity, Player, PublicState, Results, TeamMember } from '../packages/quiz-core/src/types.js';

const tenant = '11111111-2222-3333-4444-555555555555';
const oid = '00000000-0000-0000-0000-000000000001';
const policy: AccessPolicy = {
  tenantDomains:{[tenant]:'example.com'},
  allowedDomains:['example.com','example.org'],
  primaryAdmin:'owner@example.com',
};
const user: Identity = {id:'local-user',name:'=2+2',email:'person@example.com',roles:[]};
const admin: Identity = {...user,id:'local-admin',name:'Admin',email:'owner@example.com',roles:['Quiz.Admin']};

test('deadline fallback polls immediately after the adjusted deadline',() => {
  assert.equal(deadlinePollDelay(10_000,0,6_000),4_250);
  assert.equal(deadlinePollDelay(10_000,250,6_000),4_000);
  assert.equal(deadlinePollDelay(10_000,0,10_100),250);
  assert.equal(deadlinePollDelay(70_100_000,0,0),60_000);
});

test('only configured home-tenant domains and the verified UPN are admitted',() => {
  const claims = {tid:tenant,oid,upn:'Player@Example.com',name:'Player',acct:0,ver:'2.0'};
  assert.deepEqual(verifiedAccount(claims,tenant,policy),{
    id:`${tenant}.${oid}`,name:'Player',email:'player@example.com',login:'player@example.com',roles:[],
  });
  assert.equal(eligibleAddress(' Invitee@Example.org ',policy),'invitee@example.org');
  assert.equal(eligibleAddress('player@' + 'blocked.invalid',policy),undefined);
  assert.throws(() => verifiedAccount({...claims,acct:1},tenant,policy),{code:'domain_not_allowed'});
  assert.throws(() => verifiedAccount({...claims,upn:'player@example.org'},tenant,policy),{code:'domain_not_allowed'});
  assert.equal(verifiedAccount({...claims,email:'player@example.org'},tenant,policy).email,'player@example.com');
});

test('primary administrator binding survives restart and invited accounts activate once',async t => {
  const directory = await mkdtemp(join(tmpdir(),'live-quiz-admin-'));
  t.after(() => rm(directory,{force:true,recursive:true}));
  const store = new FileStore(directory);
  const access = new AdminAccess(store,policy);
  const primary = {...user,id:'owner-object',login:policy.primaryAdmin};
  assert.deepEqual((await access.resolve(primary)).roles,['Quiz.PrimaryAdmin','Quiz.Admin']);
  assert.deepEqual((await access.resolve({...primary,id:'replacement'})).roles,[]);
  await assert.rejects(() => access.change(policy.primaryAdmin,'revoke'),{status:422});
  await access.change('invited@example.com','invite');
  const invited = await new AdminAccess(store,policy).resolve({...user,id:'invited-object',login:'invited@example.com'});
  assert.deepEqual(invited.roles,['Quiz.Admin']);
  await access.change('invited@example.com','revoke');
  assert.deepEqual((await access.resolve({...user,id:'invited-object',login:'invited@example.com'})).roles,[]);
});

test('timer, pause, grace and score ceilings are enforced',() => {
  const lobby = initialState('sample-quiz',seedQuestions.length,'Admin',1_000);
  const countdown = advance(lobby,'start',1_100);
  assert.equal(countdown.dueAt,4_600);
  const open = advance(countdown,'timer',4_600);
  const paused = advance(open,'pause',9_600);
  assert.equal(paused.remainMs,15_000);
  assert.throws(() => answerTime(paused,1,10_000,1),{code:'answer_paused'});
  const resumed = advance(paused,'resume',16_600);
  assert.equal(resumed.deadline,31_600);
  assert.equal(answerTime(resumed,1,17_600,0),5_000);
  assert.equal(answerTime(resumed,1,17_600,9_000),6_000);
  const closed = advance(resumed,'timer',32_100);
  assert.equal(answerTime(closed,1,34_100,50_000),20_000);
  assert.throws(() => answerTime(closed,1,34_101,2_000),{status:410});
  assert.equal(score(true,0,1),1_000);
  assert.equal(score(true,20_000,10),5_000);
  assert.equal(score(true,1_000,10),9_750);
});

test('stable shuffle keeps choices while hiding all private question fields',() => {
  const seed = seedQuestions[0];
  assert.deepEqual(shuffle(seed.choices,'u','g',1),shuffle(seed.choices,'u','g',1));
  assert.deepEqual(shuffle(seed.choices,'u','g',1).map(choice => choice.key).sort(),['A','B','C']);
  for (const lang of LANGS) {
    const open = publicQuestion(seed,lang);
    for (const field of ['answer','explanation','related','source','citations','i18n']) {
      assert.equal(Object.hasOwn(open,field),false);
    }
    const hidden = open.diagram?.nodes.find(node => node.hidden);
    assert.deepEqual(hidden,{label:'',hidden:true});
  }
});

test('the fictional bank is complete and valid in every locale',() => {
  const bank = parseBank({questions:seedQuestions});
  assert.equal(bank.length,10);
  assert.equal(bank.at(-1)?.scoreMultiplier,10);
  for (const question of bank) {
    assert.equal(question.prompt.split('【■■■■■】').length,2);
    for (const lang of LANGS) {
      const localized = translate(question,lang);
      assert.equal(localized.choices.length,3);
      assert.ok(localized.explanation.why);
      assert.ok(localized.citations?.every(item => new URL(item.url).protocol === 'https:'));
      const hidden = localized.diagram?.nodes.filter(node => node.hidden);
      assert.equal(hidden?.length,1);
    }
  }
});

test('server-generated packs encrypt prompts and never expose answers or reveal assets',() => {
  const secret = randomBytes(32).toString('base64url');
  const cacheId = 'fictional-cache';
  const questions = seedQuestions.map(question => publicQuestion(question,'en'));
  const pack = encryptQuestionPack('fictional-run',cacheId,'en',Date.now()+60_000,secret,questions);
  const serialized = JSON.stringify(pack);
  assert.equal(pack.questions.length,questions.length);
  assert.deepEqual(pack.resources,[]);
  for (const question of questions) {
    assert.ok(!serialized.includes(question.prompt));
    assert.ok(!serialized.includes(question.choices[0].text));
  }
  assert.ok(!serialized.includes('revealImages'));
  assert.notEqual(pack.questions[0].iv,pack.questions[1].iv);
  assert.equal(questionCacheKey(secret,cacheId,'en',1),questionCacheKey(secret,cacheId,'en',1));
  assert.notEqual(questionCacheKey(secret,cacheId,'en',1),questionCacheKey(secret,cacheId,'en',2));
});

test('compact state releases only the current open-question key and decrypts locally',async t => {
  let now = 1_000;
  const directory = await mkdtemp(join(tmpdir(),'live-quiz-cache-'));
  t.after(() => rm(directory,{force:true,recursive:true}));
  const quiz = new Quiz(new FileStore(directory),() => now);
  const prepared = await quiz.prepare(admin);
  const lobby = quiz.publicState((await quiz.frame())!,'ja',true);
  assert.equal(lobby.cacheKey,undefined);
  const pack = await quiz.cachePack(prepared.quizId,'ja');
  await quiz.start(admin);
  assert.equal(quiz.publicState((await quiz.frame())!,'ja',true).cacheKey,undefined);
  now += 3_600;
  await quiz.tick();
  const open = quiz.publicState((await quiz.frame())!,'ja',true);
  assert.ok(open.cacheKey);
  assert.equal(open.question,undefined);
  const encrypted = pack.value.questions[0];
  const decipher = createDecipheriv('aes-256-gcm',Buffer.from(open.cacheKey,'base64url'),
    Buffer.from(encrypted.iv,'base64url'));
  const payload = Buffer.from(encrypted.ciphertext,'base64url');
  decipher.setAuthTag(payload.subarray(-16));
  const clear = Buffer.concat([decipher.update(payload.subarray(0,-16)),decipher.final()]);
  assert.equal(JSON.parse(clear.toString()).prompt,publicQuestion(seedQuestions[0],'ja').prompt);
});

test('old runs without cache metadata request full question state',() => {
  const base = {phase:'open'} as PublicState & {joined:boolean};
  assert.equal(requiresFullQuestion({...base,cacheId:undefined,cacheKey:undefined}),true);
  assert.equal(requiresFullQuestion({...base,cacheId:'cache',cacheKey:'key'}),false);
  assert.equal(requiresFullQuestion({...base,phase:'countdown',cacheId:undefined}),false);
});

test('team assignments stay balanced and standings use average player points',async t => {
  const directory = await mkdtemp(join(tmpdir(),'live-quiz-teams-'));
  t.after(() => rm(directory,{force:true,recursive:true}));
  const quiz = new Quiz(new FileStore(directory));
  const state = await quiz.prepare(admin);
  await quiz.setMode(state.quizId,state.version,'teams',admin);
  const users = Array.from({length:7},(_,index) => ({
    ...user,id:`team-user-${index}`,name:`Team Player ${index}`,email:`team-${index}@example.com`,
  }));
  const joined = await Promise.all(users.map(identity => quiz.join(identity,state.quizId)));
  const counts = ['red','green','blue'].map(team => joined.filter(player => player.team === team).length);
  assert.ok(Math.max(...counts)-Math.min(...counts) <= 1);
  const players: Player[] = ['R1','R2','G1','B1'].map((userId,index) =>
    ({userId,displayName:userId,email:`${userId}@example.com`,joinedAt:index}));
  const members: TeamMember[] = [
    {userId:'R1',team:'red'},{userId:'R2',team:'red'},{userId:'G1',team:'green'},{userId:'B1',team:'blue'},
  ];
  const personal = [
    {userId:'R1',name:'R1',pos:1,points:8_000,correct:8,timeMs:8_000,move:0,lastChanceMove:0},
    {userId:'R2',name:'R2',pos:2,points:2_000,correct:2,timeMs:2_000,move:0,lastChanceMove:0},
    {userId:'G1',name:'G1',pos:3,points:4_500,correct:5,timeMs:5_000,move:0,lastChanceMove:0},
    {userId:'B1',name:'B1',pos:4,points:5_500,correct:6,timeMs:6_000,move:0,lastChanceMove:0},
  ];
  const teams = teamRankings(players,members,personal);
  assert.deepEqual(teams.map(row => row.team),['blue','red','green']);
  assert.equal(teams.find(row => row.team === 'red')?.averagePoints,5_000);
});

test('the final-question board stays redacted until final results and labels people with teams',async t => {
  let now = 1_000;
  const directory = await mkdtemp(join(tmpdir(),'live-quiz-final-rank-'));
  t.after(() => rm(directory,{force:true,recursive:true}));
  const quiz = new Quiz(new FileStore(directory),() => now);
  const prepared = await quiz.prepare(admin);
  await quiz.setMode(prepared.quizId,prepared.version,'teams',admin);
  const players = Array.from({length:3},(_,index) => ({
    ...user,id:`final-player-${index + 1}`,name:`Final Player ${index + 1}`,email:`final-${index + 1}@example.com`,
  }));
  await Promise.all(players.map(player => quiz.join(player,prepared.quizId)));
  await quiz.start(admin);
  for (const [index,question] of seedQuestions.entries()) {
    now += index === seedQuestions.length - 1 ? 9_100 : 3_600;
    await quiz.tick();
    for (const [playerIndex,player] of players.entries()) {
      await quiz.answer(player,prepared.quizId,question.no,question.answer,playerIndex * 100,now + playerIndex);
    }
    let state = await quiz.state();
    await quiz.action(prepared.quizId,state!.version,'close',admin);
    now += 2_600;
    state = await quiz.state();
    await quiz.action(prepared.quizId,state!.version,'reveal',admin);
    if (index === seedQuestions.length - 1) {
      for (const phase of ['reveal','ranking']) {
        if (phase === 'ranking') {
          state = await quiz.state();
          await quiz.action(prepared.quizId,state!.version,'ranking',admin);
        }
        const hidden = await quiz.board(players[0]);
        assert.deepEqual(hidden.top,[]);
        assert.deepEqual(hidden.fast,[]);
        assert.deepEqual(hidden.podium,[]);
        assert.deepEqual(hidden.teams,[]);
        assert.equal(hidden.mine,undefined);
        assert.equal(hidden.myFast,undefined);
        assert.equal(hidden.leaderGap,0);
        assert.equal(hidden.possiblePoints,0);
      }
      state = await quiz.state();
      const final = await quiz.action(prepared.quizId,state!.version,'next',admin);
      assert.equal(final.phase,'final');
      const shown = await quiz.board(players[0]);
      assert.ok(shown.top.length > 0);
      assert.ok(shown.fast.length > 0);
      assert.ok(shown.podium.length > 0);
      assert.ok(shown.teams.length > 0);
      assert.ok(shown.top.every(row => row.team));
      assert.ok(shown.fast.every(row => row.team));
      assert.ok(shown.podium.every(row => row.team));
      assert.ok(shown.mine?.team);
      assert.equal(shown.myTeam,shown.mine?.team);
      return;
    }
    state = await quiz.state();
    await quiz.action(prepared.quizId,state!.version,'ranking',admin);
    state = await quiz.state();
    await quiz.action(prepared.quizId,state!.version,'next',admin);
  }
  assert.fail('The final round was not reached');
});

test('ranking ties on time and voiding removes all round credit',() => {
  const players: Player[] = ['a','b','c'].map((id,index) =>
    ({userId:id,displayName:id.toUpperCase(),email:`${id}@example.com`,joinedAt:index}));
  const responses = players.map((player,index) => ({
    userId:player.userId,qIndex:1,choice:seedQuestions[0].answer,receivedAt:10+index,elapsedMs:index < 2 ? 100 : 200,
  }));
  const ranked = rankings(players,responses,seedQuestions,[1],[],1);
  assert.deepEqual(ranked.ordered.map(row => row.pos),[1,1,3]);
  const voided = rankings(players,responses,seedQuestions,[1],[1],1);
  assert.ok(voided.ordered.every(row => row.points === 0));
});

test('duplicate answers are rejected and replay keeps a new independent roster',async t => {
  const directory = await mkdtemp(join(tmpdir(),'live-quiz-lifecycle-'));
  t.after(() => rm(directory,{force:true,recursive:true}));
  let now = 10_000;
  const quiz = new Quiz(new FileStore(directory),() => now);
  const prepared = await quiz.prepare(admin);
  await quiz.join(user,prepared.quizId);
  await quiz.start(admin);
  now += 3_600;
  await quiz.tick();
  await quiz.answer(user,prepared.quizId,1,seedQuestions[0].answer,10,now);
  await assert.rejects(() => quiz.answer(user,prepared.quizId,1,seedQuestions[0].answer,10,now),{code:'answer_exists'});
  const openState = await quiz.state();
  await assert.rejects(() => quiz.action(prepared.quizId,openState!.version,'reveal',admin),{code:'phase_conflict'});
  await quiz.action(prepared.quizId,(await quiz.state())!.version,'close',admin);
  now += 2_600;
  await quiz.action(prepared.quizId,(await quiz.state())!.version,'reveal',admin);
  await quiz.action(prepared.quizId,(await quiz.state())!.version,'ranking',admin);
  await quiz.action(prepared.quizId,(await quiz.state())!.version,'end',admin);
  const result = await quiz.storedResults(prepared.quizId);
  assert.equal(result.rows.length,1);
  const restarted = await quiz.restart(prepared.quizId,(await quiz.state())!.version,'replay',admin);
  assert.notEqual(restarted.quizId,prepared.quizId);
  assert.equal((await quiz.live(restarted.quizId)).playerCount,0);
});

test('invalid banks and unsafe links fail before persistence',() => {
  const bank = structuredClone(seedQuestions);
  bank[0].i18n!.en!.prompt = 'No blank';
  assert.throws(() => parseBank({questions:bank}),{status:422});
  bank[0].i18n!.en!.prompt = seedQuestions[0].i18n!.en!.prompt;
  bank[0].i18n!.en!.citations = [{label:'unsafe',url:'http://example.com'}];
  assert.throws(() => parseBank({questions:bank}),{status:422});
});

test('CSV quoting prevents spreadsheet formulas and includes neutral English columns',() => {
  const result: Results = {
    quizId:'fictional',version:1,phase:'ended',qTotal:1,recordedAt:1,mode:'individual',
    rows:[{
      userId:'u',name:'=2+2',email:'person@example.com',pos:1,points:1_000,correct:1,timeMs:10,
      move:0,lastChanceMove:0,answers:[],
    }],
  };
  const csv = toCsv(result);
  assert.ok(csv.includes('\"Rank\",\"Name\",\"Email\"'));
  assert.ok(csv.includes(`"'=2+2"`));
});
