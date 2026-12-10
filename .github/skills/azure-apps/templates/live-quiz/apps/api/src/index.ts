import { createHash } from 'node:crypto';
import { readFile, readdir } from 'node:fs/promises';
import { createServer } from 'node:http';
import { join, resolve } from 'node:path';
import { Readable } from 'node:stream';
import type { ReadableStream as NodeReadableStream } from 'node:stream/web';
import { createRemoteJWKSet, decodeJwt, errors, jwtVerify } from 'jose';
import { ManagedIdentityCredential } from '@azure/identity';
import { QueueClient } from '@azure/storage-queue';
import { z } from 'zod';
import { RuleError } from '../../../packages/quiz-core/src/engine.js';
import { ACTIONS, isLang, KEYS, QUIZ_MODES } from '../../../packages/quiz-core/src/types.js';
import { PAGES } from '../../../packages/quiz-core/src/pages.js';
import type { Answer, Identity, Lang, Results } from '../../../packages/quiz-core/src/types.js';
import { Quiz } from './quiz.js';
import type { AggregateEvent } from './quiz.js';
import { BlobStore, FileStore } from './storage.js';
import type { Store } from './storage.js';
import { AdminAccess, accessPolicyFromEnvironment, domainFor, localAccessPolicy, verifiedAccount } from './access.js';
import type { AccessPolicy } from './access.js';
import { SignalRTransport } from './signalr.js';
import type { SignalRMessage } from './signalr.js';

const guid = z.string().regex(/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i);
const q = z.number().int().min(1).max(30);
const version = z.number().int().positive();
const payload = {
  answer:z.object({quizId:guid,qIndex:q,choice:z.enum(KEYS),clientElapsedMs:z.number().min(0).max(300_000)}),
  action:z.object({action:z.enum(ACTIONS),expectedVersion:version}),
  sync:z.object({expectedVersion:version}),
  restart:z.object({action:z.enum(['replay','reset']),expectedVersion:version}),
  mode:z.object({mode:z.enum(QUIZ_MODES),expectedVersion:version}),
  join:z.object({role:z.literal('player'),quizId:guid.optional()}),
};

interface Configuration {
  local: boolean; port: number; host: string; webRoot: string; webClientId: string;
  apiClientId: string; origin: string; directOrigin?: string; store: Store;
  accessPolicy: AccessPolicy;
  signalR: boolean; transport?: SignalRTransport; enqueue?: (event: AggregateEvent) => Promise<void>;
  queueHealth?: () => Promise<void>;
}
interface HttpInput {
  method: string; url: string; headers: Pick<Headers,'get'>;
  body: { getReader(): Pick<ReadableStreamDefaultReader<unknown>,'read' | 'cancel' | 'releaseLock'> } | null;
  outbox?: { events: AggregateEvent[]; stateChanged: boolean };
}

function required(name: string) {
  const value = process.env[name];
  if (!value) throw new Error(`Missing ${name}`);
  return value;
}

export function production(): Configuration {
  const auth = {
    webClientId:guid.parse(required('ENTRA_WEB_CLIENT_ID')),
    apiClientId:guid.parse(required('ENTRA_API_CLIENT_ID')),
  };
  const origin = new URL(required('PUBLIC_ORIGIN'));
  const endpoint = new URL(required('BLOB_ENDPOINT'));
  if (origin.protocol !== 'https:' || endpoint.protocol !== 'https:' ||
      !endpoint.hostname.endsWith('.blob.core.windows.net') || endpoint.href !== `${endpoint.origin}/` ||
      endpoint.username || endpoint.password) throw new Error('Invalid production origin or Blob endpoint');
  const queueEndpoint = new URL(required('QUEUE_ENDPOINT'));
  const directOrigin = new URL(required('DIRECT_ORIGIN'));
  if (directOrigin.protocol !== 'https:' || directOrigin.href !== `${directOrigin.origin}/` ||
      directOrigin.username || directOrigin.password) throw new Error('Invalid production direct origin');
  if (queueEndpoint.protocol !== 'https:' || !queueEndpoint.hostname.endsWith('.queue.core.windows.net') ||
      queueEndpoint.href !== `${queueEndpoint.origin}/` || queueEndpoint.username || queueEndpoint.password) {
    throw new Error('Invalid production Queue endpoint');
  }
  if (auth.webClientId === auth.apiClientId) throw new Error('Register separate SPA and API applications.');
  const identity = new ManagedIdentityCredential({clientId:required('AZURE_CLIENT_ID')});
  const queue = new QueueClient(`${queueEndpoint.origin}/${required('AGGREGATE_QUEUE')}`,identity);
  const transport = new SignalRTransport(required('AzureSignalRConnectionString__serviceUri'),required('AZURE_CLIENT_ID'));
  return { ...auth, local:false, port:0, host:'', origin:origin.origin, directOrigin:directOrigin.origin,
    accessPolicy:accessPolicyFromEnvironment(),
    webRoot:resolve(__dirname,process.env.WEB_ROOT ?? 'web'),
    store:new BlobStore(endpoint.origin,required('BLOB_CONTAINER'),required('AZURE_CLIENT_ID')),
    signalR:true,transport,
    queueHealth:async () => { await queue.getProperties(); },
    enqueue:async event => {
      await queue.sendMessage(Buffer.from(JSON.stringify(event),'utf8').toString('base64'));
    } };
}

const localIds = {
  'admin-1': { id:'local-admin-1', name:'管理者 1', roles:['Quiz.Admin','Quiz.PrimaryAdmin'] },
  'admin-2': { id:'local-admin-2', name:'管理者 2', roles:['Quiz.Admin'] },
  'player-1': { id:'local-player-1', name:'Player One', roles:[] },
  'player-2': { id:'local-player-2', name:'Player Two', roles:[] },
  'player-3': { id:'local-player-3', name:'Player Three', roles:[] },
  'player-4': { id:'local-player-4', name:'Player Four', roles:[] },
  projector: { id:'local-projector', name:'Projector', roles:[] },
} satisfies Record<string,Omit<Identity,'email'>>;

function authenticator(config: Configuration) {
  if (config.local) {
    return async (headers: HttpInput['headers']): Promise<{user: Identity; expiresAt: number}> => {
      const id = headers.get('x-livequiz-local-user');
      const found = id && Object.entries(localIds).find(([key]) => key === id);
      const load = id && /^load-player-(\d{1,4})$/.exec(id);
      if (load) {
        const sequence = load[1].padStart(12,'0');
        return {user:{id:`load-player-${sequence}`,name:`Load Player ${load[1]}`,email:`${id}@example.com`,roles:[]},
          expiresAt:Date.now()+120_000};
      }
      if (!found) throw new RuleError(401,'sign_in_required');
      return { user:{...found[1],email:`${id}@example.com`},expiresAt:Date.now() + 120_000 };
    };
  }
  const keys = new Map<string,ReturnType<typeof createRemoteJWKSet>>();
  return async (headers: HttpInput['headers']) => {
    const raw = /^Bearer ([\w.-]+)$/.exec(headers.get('authorization') ?? '')?.[1];
    if (!raw) throw new RuleError(401,'sign_in_required');
    let claims;
    try {
      const tenant = decodeJwt(raw).tid;
      if (typeof tenant !== 'string' || !domainFor(tenant,config.accessPolicy)) throw new RuleError(403,'domain_not_allowed');
      const authority = `https://login.microsoftonline.com/${tenant}`;
      const jwks = keys.get(tenant) ?? createRemoteJWKSet(new URL(`${authority}/discovery/v2.0/keys`),{timeoutDuration:5_000});
      keys.set(tenant,jwks);
      ({payload:claims} = await jwtVerify(raw,jwks,{audience:config.apiClientId,issuer:`${authority}/v2.0`,algorithms:['RS256'],
        requiredClaims:['iss','aud','exp','iat','tid','oid','azp','scp','upn','acct']}));
      if (claims.azp !== config.webClientId || typeof claims.scp !== 'string' ||
          !claims.scp.split(' ').includes('access_as_user') || !claims.exp) throw new RuleError(401,'invalid_token');
      return { user:verifiedAccount(claims,tenant,config.accessPolicy), expiresAt:claims.exp * 1_000 };
    } catch (error) {
      if (error instanceof errors.JOSEError && error.code !== 'ERR_JWKS_TIMEOUT') throw new RuleError(401,'invalid_token');
      throw error;
    }
  };
}

const json = (status: number, value?: unknown, headers: Record<string,string> = {}) =>
  new Response(value === undefined ? null : JSON.stringify(value),{
    status,headers:{'Cache-Control':'no-store','Content-Type':'application/json; charset=utf-8',...headers},
  });

async function body(request: HttpInput): Promise<unknown> {
  if (!/^application\/json(?:\s*;|$)/i.test(request.headers.get('content-type') ?? '')) throw new RuleError(415,'json_required');
  const limit = 2 * 1024 * 1024;
  if (Number(request.headers.get('content-length') ?? 0) > limit) throw new RuleError(413,'body_too_large');
  const reader = request.body?.getReader();
  if (!reader) throw new RuleError(400,'invalid_json');
  const chunks: Uint8Array[] = [];
  let length = 0;
  try {
    for (let part = await reader.read(); !part.done; part = await reader.read()) {
      if (!(part.value instanceof Uint8Array)) throw new RuleError(400,'invalid_json');
      length += part.value.length;
      if (length > limit) {
        await reader.cancel();
        throw new RuleError(413,'body_too_large');
      }
      chunks.push(part.value);
    }
  } finally { reader.releaseLock(); }
  try { return JSON.parse(Buffer.concat(chunks).toString('utf8')); }
  catch (error) {
    if (error instanceof SyntaxError) throw new RuleError(400,'invalid_json');
    throw error;
  }
}

function checked<T>(schema: z.ZodType<T>, value: unknown): T {
  const result = schema.safeParse(value);
  if (!result.success) throw new RuleError(400,'invalid_request');
  return result.data;
}

export function toCsv(result: Results) {
  const escape = (value: string | number | undefined) => {
    const plain = String(value ?? '');
    const text = /^[\s\uFEFF]*[=+\-@]|^[\t\r\n]/u.test(plain) ? `'${plain}` : plain;
    return `"${text.replaceAll('"','""')}"`;
  };
  const teamColumns = result.mode === 'teams' ? ['Mode','Team','Team rank','Team average points'] : [];
  const teamRows = new Map((result.teams ?? []).map(team => [team.team,team]));
  const columns = [...teamColumns,'Rank','Name','Email','Total points','Correct','Correct time (ms)',
    ...Array.from({length:result.qTotal},(_,i) => [`Q${i+1} choice`,`Q${i+1} elapsed (ms)`,`Q${i+1} points`]).flat()];
  const rows = result.rows.map(row => {
    const map = new Map(row.answers.map(answer => [answer.no,answer]));
    const team = row.team ? teamRows.get(row.team) : undefined;
    const leading = result.mode === 'teams' ? ['teams',row.team,team?.pos,team?.averagePoints.toFixed(1)] : [];
    return [...leading,row.pos,row.name,row.email,row.points,row.correct,row.timeMs,...Array.from({length:result.qTotal},(_,i) => {
      const answer = map.get(i+1);
      return [answer?.text,answer?.elapsedMs,answer?.points ?? undefined];
    }).flat()];
  });
  return '\uFEFF' + [columns,...rows].map(row => row.map(escape).join(',')).join('\r\n') + '\r\n';
}

const contentTypes: Record<string,string> = { js:'text/javascript; charset=utf-8', css:'text/css; charset=utf-8',
  svg:'image/svg+xml', png:'image/png', jpg:'image/jpeg', jpeg:'image/jpeg', woff2:'font/woff2' };
const answerReceipt = ({userId:_,...answer}: Answer) => answer;
async function loadWeb(root: string) {
  const index = (await readFile(join(root,'index.html'),'utf8')).replace(/\r\n?/g,'\n');
  const inline = [...index.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(([,script]) => `'sha256-${createHash('sha256').update(script).digest('base64')}'`).join(' ');
  const assets = new Map<string,{bytes: Uint8Array<ArrayBuffer>; type: string}>();
  const entries = await readdir(join(root,'assets'),{withFileTypes:true});
  await Promise.all(entries.map(async entry => {
    const type = contentTypes[entry.name.split('.').at(-1) ?? ''];
    if (entry.isFile() && type) assets.set(`/assets/${entry.name}`,{bytes:new Uint8Array(await readFile(join(root,'assets',entry.name))),type});
  }));
  return {index,inline,assets};
}

type Frame = Awaited<ReturnType<Quiz['frame']>>;
type Subscriber = {lang: Lang; userId: string; clientId?: string; closesAt: number; send: (kind: string, value: unknown) => void; close: () => void};
function watch(game: Quiz) {
  const encoder = new TextEncoder();
  const subscribers = new Set<Subscriber>();
  let polling: ReturnType<typeof setInterval> | undefined;
  let pending: Promise<Frame> | undefined;
  let latest: {frame: Frame; etag: string; at: number} | undefined;
  let signature: string | undefined;
  let lastTime = 0;
  const refresh = () => {
    if (pending) return pending;
    const next = (async () => {
      const head = await game.head();
      const dueAt = head.value.state?.dueAt;
      const now = Date.now();
      if (dueAt != null && dueAt <= now) await game.tick();
      const frame = await game.frame();
      latest = {frame,etag:frame?.head.etag ?? head.etag,at:now};
      return frame;
    })();
    pending = next;
    return next.finally(() => { pending = undefined; });
  };
  const pump = async () => {
    const frame = await refresh();
    const current = frame ? `${frame.head.etag}:${frame.progress?.playerCount ?? frame.players.length}:${frame.progress?.answerCount ?? frame.answers.length}` : '';
    const now = Date.now();
    if (signature !== current) {
      signature = current;
      const states = new Map<Lang, ReturnType<Quiz['publicState']> | null>();
      for (const subscriber of subscribers) {
        if (!states.has(subscriber.lang)) states.set(subscriber.lang,frame ? game.publicState(frame,subscriber.lang) : null);
        subscriber.send('state',states.get(subscriber.lang));
      }
    }
    if (now - lastTime >= 15_000) {
      lastTime = now;
      for (const subscriber of subscribers) subscriber.send('time',now);
    }
  };
  function quiet() { if (subscribers.size === 0) { clearInterval(polling); polling = undefined; } }
  return {
    current: refresh,
    close: () => { for (const subscriber of subscribers) subscriber.close(); },
    async stream(lang: Lang, userId: string, expiresAt: number, clientId?: string) {
      const frame = await refresh();
      const connections = [...subscribers].filter(subscriber => subscriber.userId === userId);
      // Reusing a tab's slot also covers disconnects the Functions HTTP proxy doesn't propagate.
      if (clientId) connections.find(subscriber => subscriber.clientId === clientId)?.close();
      const active = connections.filter(subscriber => subscribers.has(subscriber));
      if (active.length >= 6) {
        const delay = Math.min(...active.map(subscriber => subscriber.closesAt)) - Date.now();
        return json(429,{code:'rate_limited'},{'Retry-After':String(Math.max(15,Math.ceil(delay / 1_000)))});
      }
      const closesAt = Math.min(Date.now() + 60_000,expiresAt);
      let expiry: ReturnType<typeof setTimeout>;
      let closeStream: () => void;
      const stream = new ReadableStream<Uint8Array>({
        start(controller) {
          const item: Subscriber = {lang,userId,clientId,closesAt,
            send: (kind,value) => {
              if ((controller.desiredSize ?? 0) <= -3) item.close();
              else controller.enqueue(encoder.encode(`event: ${kind}\ndata: ${JSON.stringify(value)}\n\n`));
            },
            close: () => { if (subscribers.delete(item)) { clearTimeout(expiry); quiet(); controller.close(); } },
          };
          closeStream = () => { subscribers.delete(item); clearTimeout(expiry); quiet(); };
          subscribers.add(item);
          expiry = setTimeout(item.close,Math.max(1,closesAt - Date.now()));
          item.send('state',frame ? game.publicState(frame,lang) : null);
          if (!polling) polling = setInterval(() => { void pump().catch(error => {
            console.error('realtime_refresh_failed',error instanceof Error ? error.name : 'storage_error');
          }); },250);
        },
        cancel() { closeStream(); },
      });
      return new Response(stream,{headers:{
        'Cache-Control':'no-cache, no-transform','Content-Type':'text/event-stream; charset=utf-8','X-Accel-Buffering':'no',
      }});
    },
  };
}

export function createApp(config: Configuration) {
  const game = new Quiz(config.store);
  const access = new AdminAccess(config.store,config.accessPolicy);
  const realtime = watch(game);
  const authorize = authenticator(config);
  let web: Promise<Awaited<ReturnType<typeof loadWeb>>> | undefined;

  async function dispatch(req: HttpInput, route: string, url: URL, receivedAt: number, site: Awaited<ReturnType<typeof loadWeb>>) {
    const method = req.method;
    const origin = req.headers.get('origin');
    if (['POST','PUT'].includes(method) && origin && origin !== config.origin && origin !== config.directOrigin &&
        !(config.local && origin === 'http://127.0.0.1:5173')) throw new RuleError(403,'origin_not_allowed');
    if (route === '/healthz' && method === 'GET') {
      await game.head();
      await Promise.all([config.transport?.health(),config.queueHealth?.()]);
      return json(200,{status:'ok'});
    }
    if (route === '/api/config' && method === 'GET') {
      const {local,webClientId,apiClientId} = config;
      return json(200,{local,webClientId,scope:local ? '' : `api://${apiClientId}/access_as_user`,
        realtime:config.signalR ? 'signalr' : 'sse'});
    }
    if (!route.startsWith('/api/')) {
      if (method !== 'GET' && method !== 'HEAD') throw new RuleError(404,'not_found');
      const asset = site.assets.get(route);
      if (asset) {
        const worker = route === '/assets/sw.js';
        return new Response(method === 'HEAD' ? null : asset.bytes,{headers:{
          'Content-Type':asset.type,
          'Cache-Control':worker ? 'no-cache' : 'public, max-age=31536000, immutable',
          ...(worker ? {'Service-Worker-Allowed':'/'} : {}),
        }});
      }
      if (!Object.values(PAGES).some(path => path === route)) throw new RuleError(404,'not_found');
      return new Response(method === 'HEAD' ? null : site.index,{headers:{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store'}});
    }
    const auth = await authorize(req.headers);
    const {expiresAt} = auth;
    const adminRoute = route.startsWith('/api/admin/');
    const user = !config.local && (adminRoute || route === '/api/me') ? await access.resolve(auth.user) : auth.user;
    if (adminRoute && !user.roles.includes('Quiz.Admin')) throw new RuleError(403,'admin_required');
    if (route === '/api/me' && method === 'GET') return json(200,user);
    if (route === '/api/admin/access') {
      if (!user.roles.includes('Quiz.PrimaryAdmin')) throw new RuleError(403,'primary_admin_required');
      if (method === 'GET') return json(200,{invitations:await access.list()});
      if (method === 'POST') {
        const change = checked(z.object({email:z.string(),action:z.enum(['invite','revoke'])}),await body(req));
        return json(200,await access.change(change.email,change.action));
      }
    }
    const segment = url.searchParams.get('lang');
    const lang: Lang = isLang(segment) ? segment : 'ja';
    if (route === '/api/realtime/negotiate' && method === 'POST') {
      const identity = !config.local ? await access.resolve(auth.user) : user;
      const requested = req.headers.get('x-livequiz-signalr-user-id');
      if (!requested || requested !== identity.id) throw new RuleError(403,'signalr_identity_mismatch');
      if (!config.transport) throw new RuleError(503,'signalr_unavailable');
      const control = identity.roles.includes('Quiz.Admin') || url.searchParams.get('audience') === 'control';
      return json(200,await config.transport.negotiate(identity.id,control));
    }
    if (route === '/api/realtime' && method === 'GET') {
      const client = url.searchParams.get('client');
      return realtime.stream(lang,user.id,expiresAt,client === null ? undefined : checked(guid,client));
    }
    if (route === '/api/quiz/current' && method === 'GET') {
      const frame = await realtime.current();
      const compact = url.searchParams.get('compact') === '1';
      return frame ? json(200,{...game.publicState(frame,lang,compact),joined:game.joined(frame,user.id),
        myTeam:(frame.head.value.state.mode ?? 'individual') === 'teams' ?
          await game.myTeam(frame.head.value.state.quizId,user.id) : undefined}) : json(204);
    }
    if (route === '/api/quiz/current/cache' && method === 'GET') {
      const frame = await realtime.current();
      if (!frame) return json(409,{code:'quiz_not_found'});
      const cached = await game.cachePack(frame.head.value.state.quizId,lang);
      const etag = cached.etag;
      if (req.headers.get('if-none-match') === etag) {
        return new Response(null,{status:304,headers:{ETag:etag,'Cache-Control':'private, no-cache'}});
      }
      return json(200,cached.value,{ETag:etag,'Cache-Control':'private, no-cache'});
    }
    if (route === '/api/quiz/current/join' && method === 'POST') {
      const input = checked(payload.join,await body(req));
      const joined = await game.join(user,input.quizId);
      req.outbox?.events.push({kind:'join',quizId:joined.quizId,qIndex:0});
      return json(200,joined);
    }
    if (route === '/api/quiz/current/answers' && method === 'POST') {
      const input = checked(payload.answer,await body(req));
      const answer = await game.answer(user,input.quizId,input.qIndex,input.choice,input.clientElapsedMs,receivedAt);
      req.outbox?.events.push({kind:'answer',quizId:input.quizId,qIndex:input.qIndex});
      return json(202,answerReceipt(answer));
    }
    if (route === '/api/quiz/current/answers/me' && method === 'GET') {
      const own = await game.myAnswer(checked(q,Number(url.searchParams.get('q'))),user.id);
      return own ? json(200,answerReceipt(own)) : json(204);
    }
    if (route === '/api/quiz/current/board' && method === 'GET') {
      const upto = url.searchParams.get('upto');
      return json(200,await game.board(user,upto === null ? undefined : checked(q,Number(upto))));
    }
    if (route === '/api/quiz/current/review' && method === 'GET') {
      const id = checked(guid,url.searchParams.get('quizId'));
      return json(200,{questions:await game.review(id,lang)});
    }
    if (route === '/api/admin/questions') {
      if (method === 'GET') {
        const bank = await game.questionBank();
        return json(200,bank.value,{ETag:bank.etag});
      }
      if (method === 'PUT') {
        const match = req.headers.get('if-match');
        if (!match) throw new RuleError(428,'etag_required');
        const bank = await game.editBank(await body(req),match,user);
        return json(200,bank.value,{ETag:bank.etag});
      }
    }
    if (route === '/api/admin/quiz') {
      if (method === 'GET') {
        const [state,{value:bank}] = await Promise.all([game.state(),game.questionBank()]);
        return json(200,{state,bank:{count:bank.questions.length,updatedAt:bank.updatedAt,updatedBy:bank.updatedBy}});
      }
      if (method === 'POST') return json(200,await game.prepare(user));
    }
    if (route === '/api/admin/quiz/start' && method === 'POST') {
      const state = await game.start(user);
      if (req.outbox) req.outbox.stateChanged = true;
      console.info('quiz_admin_action',JSON.stringify({action:'start',qIndex:state.qIndex,version:state.version}));
      return json(200,state);
    }
    if (route === '/api/admin/quiz/history' && method === 'GET') return json(200,{runs:await game.history()});
    const detail = /^\/api\/admin\/quiz\/([0-9a-f-]{36})\/(actions|restart|questions\/sync|mode|live|questions|log|results)$/i.exec(route);
    if (detail) {
      const [,id,endpoint] = detail;
      checked(guid,id);
      if (method === 'GET' && endpoint === 'results') {
        const result = await game.storedResults(id);
        if (url.searchParams.get('format') === 'csv') return new Response(toCsv(result),{headers:{
          'Content-Type':'text/csv; charset=utf-8','Cache-Control':'no-store','Content-Disposition':`attachment; filename="live-quiz-${id}.csv"`,
        }});
        return json(200,result);
      }
      if (method === 'GET' && endpoint === 'live') return json(200,await game.live(id));
      if (method === 'GET' && endpoint === 'questions') return json(200,{questions:await game.questions(id)});
      if (method === 'GET' && endpoint === 'log') return json(200,{log:await game.log(id)});
      if (method === 'POST' && endpoint === 'restart') {
        const input = checked(payload.restart,await body(req));
        const state = await game.restart(id,input.expectedVersion,input.action,user);
        if (req.outbox) req.outbox.stateChanged = true;
        console.info('quiz_admin_action',JSON.stringify({action:input.action,quizId:id,nextQuizId:state.quizId}));
        return json(200,state);
      }
      if (method === 'POST' && endpoint === 'actions') {
        const input = checked(payload.action,await body(req));
        const state = await game.action(id,input.expectedVersion,input.action,user);
        if (req.outbox) req.outbox.stateChanged = true;
        console.info('quiz_admin_action',JSON.stringify({action:input.action,qIndex:state.qIndex,version:state.version}));
        return json(200,state);
      }
      if (method === 'POST' && endpoint === 'questions/sync') {
        const input = checked(payload.sync,await body(req));
        const state = await game.sync(id,input.expectedVersion,user);
        if (req.outbox) req.outbox.stateChanged = true;
        return json(200,state);
      }
      if (method === 'POST' && endpoint === 'mode') {
        const input = checked(payload.mode,await body(req));
        const state = await game.setMode(id,input.expectedVersion,input.mode,user);
        if (req.outbox) req.outbox.stateChanged = true;
        console.info('quiz_admin_action',JSON.stringify({action:`mode:${input.mode}`,qIndex:state.qIndex,version:state.version}));
        return json(200,state);
      }
    }
    throw new RuleError(404,'not_found');
  }

  return { game, close:realtime.close,
    async stateMessage() {
      const state = await game.state();
      return state ? {target:'stateChanged',groupName:'quiz-live',
        arguments:[{quizId:state.quizId,version:state.version,phase:state.phase,qIndex:state.qIndex}]} : undefined;
    },
    async publish(message: SignalRMessage | undefined) {
      if (!message || !config.transport) return;
      try { await config.transport.send(message); }
      catch (error) { console.error('signalr_publish_failed',JSON.stringify({
        target:message.target,group:message.groupName,error:error instanceof Error ? error.message : 'signalr_error',
      })); }
    },
    async progressMessage(event: AggregateEvent) {
      const result = await game.aggregate(event);
      return result.changed && 'progress' in result ? {
        target:'progressChanged',groupName:'quiz-progress',
        arguments:[{quizId:result.progress.quizId,qIndex:result.progress.qIndex,
          playerCount:result.progress.playerCount,answerCount:result.progress.answerCount}],
      } : undefined;
    },
    async handle(req: HttpInput) {
    const receivedAt = Date.now();
    const url = new URL(req.url,config.origin);
    const route = url.pathname;
    let response: Response;
    let inline = '';
    try {
      const site = await (web ??= loadWeb(config.webRoot));
      inline = site.inline;
      response = await dispatch(req,route,url,receivedAt,site);
    } catch (error) {
      const expected = error instanceof RuleError;
      const code = expected ? error.code : 'server_error';
      const status = expected ? error.status : 500;
      if (status >= 500) console.error('api_request_failed',JSON.stringify({
        route:route.replace(/\/[0-9a-f-]{36}(?=\/|$)/gi,'/:id').slice(0,180),status,
        error:expected ? code : error instanceof Error ? error.name : 'unknown',
        diagnostic:error && typeof error === 'object' && 'code' in error ? error.code : undefined,
        storageStatus:error && typeof error === 'object' && 'statusCode' in error ? error.statusCode : undefined,
      }));
      response = json(status,{code},status === 401 ? {'WWW-Authenticate':'Bearer'} : {});
    }
    response.headers.set('X-Content-Type-Options','nosniff');
    response.headers.set('Referrer-Policy','no-referrer');
    response.headers.set('X-Frame-Options','DENY');
    response.headers.set('Content-Security-Policy',`default-src 'self'; script-src 'self' ${inline}; worker-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self' https://login.microsoftonline.com https://*.service.signalr.net wss://*.service.signalr.net; frame-src 'self' https://login.microsoftonline.com; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self' https://login.microsoftonline.com`);
    if (!config.local) response.headers.set('Strict-Transport-Security','max-age=31536000');
    if (req.outbox?.events.length && config.enqueue) {
      for (const event of req.outbox.events) {
        try { await config.enqueue(event); }
        catch (error) { console.error('aggregate_enqueue_failed',JSON.stringify({
          quizId:event.quizId,qIndex:event.qIndex,kind:event.kind,
          error:error instanceof Error ? error.name : 'queue_error',
        })); }
      }
    }
    return response;
  }};
}

export function responseStream(body: Response['body']) {
  // Node's native Response emits a Node Web Stream; TypeScript also exposes the DOM definition.
  return body ? Readable.fromWeb(body as NodeReadableStream) : undefined;
}

export async function startServer(config: Configuration) {
  const service = createApp(config);
  await service.game.initialize();
  const server = createServer(async (req,res) => {
    try {
      const response = await service.handle({ method:req.method ?? 'GET',url:req.url ?? '/',
        headers:{get:name => req.headers[name] ? String(req.headers[name]) : null},
        body:req.method === 'POST' || req.method === 'PUT' ? Readable.toWeb(req) : null });
      res.writeHead(response.status,Object.fromEntries(response.headers));
      res.flushHeaders();
      const source = responseStream(response.body);
      if (!source) { res.end(); return; }
      source.on('error',error => res.destroy(error));
      res.on('close',() => source.destroy());
      source.pipe(res);
    } catch (error) {
      console.error('local_response_failed',error instanceof Error ? error.name : 'unknown');
      if (!res.headersSent) res.statusCode = 500;
      res.end();
    }
  });
  server.requestTimeout = 25_000;
  await new Promise<void>((complete,fail) => {
    server.once('error',fail);
    server.listen(config.port,config.host,() => {server.off('error',fail);complete();});
  });
  const address = server.address();
  if (config.port === 0 && address && typeof address !== 'string') config.origin = `http://${config.host}:${address.port}`;
  let tick: Promise<void> | undefined;
  const timer = setInterval(() => {
    tick ??= service.game.tick().catch(error => {
      console.error('timer_failed',error instanceof Error ? error.name : 'unknown');
    }).finally(() => { tick = undefined; });
  },150);
  return { server, game:service.game, close:async () => {
    service.close();
    clearInterval(timer);
    await new Promise<void>((done,fail) => server.close(error => error ? fail(error) : done()));
    await tick;
  }};
}

export function localConfiguration(port: number, directory: string): Configuration {
  return {local:true,port,host:'127.0.0.1',store:new FileStore(directory),
    origin:`http://127.0.0.1:${port}`,webClientId:'',apiClientId:'',webRoot:resolve('apps/web/dist'),
    accessPolicy:localAccessPolicy(),signalR:false};
}
