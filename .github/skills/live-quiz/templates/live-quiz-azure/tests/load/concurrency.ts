import { mkdtemp, rm } from 'node:fs/promises';
import { randomUUID } from 'node:crypto';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { performance } from 'node:perf_hooks';
import { localConfiguration, startServer } from '../../apps/api/src/index.js';
import { seedQuestions } from '../../data/questions.js';
import type { PublicState } from '../../packages/quiz-core/src/types.js';

type Sample = { elapsed: number; status: number };
const percentile = (samples: Sample[], fraction: number) => {
  const values = samples.map(sample => sample.elapsed).sort((a,b) => a - b);
  return values[Math.min(values.length - 1, Math.floor(values.length * fraction))] ?? 0;
};
const wait = (milliseconds: number) => new Promise(resolve => setTimeout(resolve,milliseconds));
async function inBatches<T,R>(values:T[],size:number,run:(value:T,index:number) => Promise<R>) {
  const result: R[] = [];
  for (let offset=0; offset<values.length; offset+=size) {
    const batch = values.slice(offset,offset+size);
    result.push(...await Promise.all(batch.map((value,index) => run(value,offset+index))));
    if (offset + size < values.length) await wait(20);
  }
  return result;
}

async function main() {
const directory = await mkdtemp(join(tmpdir(),'live-quiz-load-'));
let server: Awaited<ReturnType<typeof startServer>> | undefined;
try {
  server = await startServer(localConfiguration(0,directory));
  const address = server.server.address();
  if (!address || typeof address === 'string') throw new Error('load server did not start');
  const origin = `http://127.0.0.1:${address.port}`;
  const users = Number(process.env.LIVE_QUIZ_LOAD_USERS ?? 450);
  const answering = Math.min(users,300);
  const fetchAs = async (id: string,path: string,init?: RequestInit): Promise<{sample:Sample;response:Response}> => {
    const started = performance.now();
    const response = await fetch(`${origin}${path}`,{...init,headers:{
      'X-LiveQuiz-Local-User':id,...(init?.body ? {'Content-Type':'application/json'} : {}),...init?.headers,
    }});
    return {sample:{elapsed:performance.now()-started,status:response.status},response};
  };

  const joins = await inBatches(Array.from({length:users},(_,index)=>index),50,index =>
    fetchAs(`load-player-${index+1}`,'/api/quiz/current/join',{method:'POST',body:JSON.stringify({role:'player'})}));
  if (joins.some(item => item.sample.status !== 200)) {
    throw new Error(`join failures: ${joins.filter(item => item.sample.status !== 200).map(item => item.sample.status).join(',')}`);
  }
  console.info(`joined ${joins.length} users`);
  const setup = joins[0].response;
  const first = await setup.json() as {quizId:string};
  const lobby = await (await fetchAs('admin-1','/api/quiz/current')).response.json() as {version:number};
  const mode = await fetchAs('admin-1',`/api/admin/quiz/${first.quizId}/mode`,{
    method:'POST',body:JSON.stringify({mode:'teams',expectedVersion:lobby.version}),
  });
  if (mode.sample.status !== 200) throw new Error(`team mode returned ${mode.sample.status}`);
  const roster = await (await fetchAs('admin-1',`/api/admin/quiz/${first.quizId}/live`)).response.json() as {
    teamCounts?:Record<string,number>;
  };
  const teams = Object.values(roster.teamCounts ?? {});
  if (teams.length !== 3 || Math.max(...teams) - Math.min(...teams) > 1) throw new Error('team allocation was not balanced');
  console.info(`balanced teams: ${teams.join('/')}`);
  const controllers: AbortController[] = [];
  const connections = await inBatches(Array.from({length:users},(_,index)=>index),50,async index => {
    const controller = new AbortController();
    controllers.push(controller);
    const started = performance.now();
    const response = await fetch(`${origin}/api/realtime?lang=ja&client=${randomUUID()}`,{
      headers:{'X-LiveQuiz-Local-User':`load-player-${index+1}`},signal:controller.signal,
    });
    const reader = response.body?.getReader();
    if (!reader || response.status !== 200) throw new Error(`stream ${index+1} returned ${response.status}`);
    try {
      const initial = await reader.read();
      if (initial.done) throw new Error(`stream ${index+1} closed before state`);
    } finally { reader.releaseLock(); }
    void (async () => {
      const stream = response.body!.getReader();
      try { while (!(await stream.read()).done) { /* keep the stream active */ } }
      finally { stream.releaseLock(); }
    })().catch(() => undefined);
    return {elapsed:performance.now()-started,status:response.status};
  });
  console.info(`connected ${connections.length} realtime streams`);
  const started = await fetchAs('admin-1','/api/admin/quiz/start',{method:'POST'});
  if (started.sample.status !== 200) throw new Error(`quiz start returned ${started.sample.status}`);
  let state: PublicState;
  const startDeadline = performance.now() + 12_000;
  do {
    state = await (await fetchAs('admin-1','/api/quiz/current')).response.json() as PublicState;
    if (state.phase === 'open') break;
    await wait(100);
  } while (performance.now() < startDeadline);
  if (state.phase !== 'open') throw new Error(`quiz did not open: ${state.phase}`);
  console.info('quiz opened for the answer burst');

  const answers = await inBatches(Array.from({length:answering},(_,index)=>index),75,index =>
    fetchAs(`load-player-${index+1}`,'/api/quiz/current/answers',{method:'POST',
      body:JSON.stringify({quizId:state.quizId,qIndex:1,choice:seedQuestions[0].answer,clientElapsedMs:index+10})}));
  const answerFailures = answers.filter(item => item.sample.status !== 202);
  if (answerFailures.length) throw new Error(`${answerFailures.length} answers failed`);
  const aggregateStarted = performance.now();
  const aggregate = await server.game.aggregate({kind:'answer',quizId:state.quizId,qIndex:1});
  const aggregateMs = performance.now() - aggregateStarted;
  if (!('progress' in aggregate) || aggregate.progress.answerCount !== answering) {
    throw new Error(`aggregate count was ${'progress' in aggregate ? aggregate.progress.answerCount : 0}, expected ${answering}`);
  }
  const duplicate = await fetchAs('load-player-1','/api/quiz/current/answers',{method:'POST',
    body:JSON.stringify({quizId:state.quizId,qIndex:1,choice:'B',clientElapsedMs:1})});
  const live = await fetchAs('admin-1',`/api/admin/quiz/${state.quizId}/live`);
  const liveResult = await live.response.json() as {answerCount:number};
  if (liveResult.answerCount !== answering) throw new Error(`admin count was ${liveResult.answerCount}`);
  if (duplicate.sample.status !== 409) throw new Error(`duplicate returned ${duplicate.sample.status}`);
  const statuses = [...joins.map(item => item.sample),...connections,...answers.map(item => item.sample)];
  const serverErrors = statuses.filter(sample => sample.status >= 500 || sample.status === 429);
  const report = {
    users,connections:connections.length,answers:answers.length,
    joinP95Ms:Math.round(percentile(joins.map(item => item.sample),0.95)),
    connectP95Ms:Math.round(percentile(connections,0.95)),
    answerP95Ms:Math.round(percentile(answers.map(item => item.sample),0.95)),
    aggregateMs:Math.round(aggregateMs),duplicateStatus:duplicate.sample.status,
    throttledOrServerErrors:serverErrors.length,
  };
  console.info(JSON.stringify(report,null,2));
  if (report.joinP95Ms > 10_000 || report.connectP95Ms > 5_000 || report.answerP95Ms > 3_000 ||
      report.aggregateMs > 5_000 || report.throttledOrServerErrors !== 0) {
    throw new Error('concurrency acceptance threshold failed');
  }
  for (const controller of controllers) controller.abort();
} finally {
  await server?.close();
  await rm(directory,{force:true,recursive:true});
}
}

void main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
