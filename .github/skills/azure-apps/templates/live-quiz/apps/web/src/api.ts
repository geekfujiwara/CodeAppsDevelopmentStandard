import type { Identity, Lang, PublicState } from '../../../packages/quiz-core/src/types.js';
import type { QuestionPack } from '../../../packages/quiz-core/src/types.js';
import { BrowserQuestionCache } from './question-cache.js';

interface Configuration { local: boolean; webClientId: string; scope: string; realtime: 'signalr' | 'sse' }
type Session = { headers: () => Promise<Record<string, string>>; signIn: () => Promise<void>; signOut?: () => Promise<void>;
  realtime: 'signalr' | 'sse' };
export type Current = (PublicState & { joined: boolean }) | null;
export function requiresFullQuestion(state: NonNullable<Current>) {
  return state.phase === 'open' && (!state.cacheId || !state.cacheKey);
}
export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string, readonly retryAfterMs = 0) { super(code); }
}

function retryAfterMs(value: string | null) {
  if (!value) return 0;
  const ms = /^\d+$/.test(value) ? Number(value) * 1_000 : Date.parse(value) - Date.now();
  return Number.isFinite(ms) ? Math.max(0,ms) : 0;
}

export async function connectSession(): Promise<Session> {
  const response = await fetch('/api/config', { cache: 'no-store' });
  if (!response.ok) throw new ApiError(response.status, 'config_unavailable');
  const config: Configuration = await response.json();
  if (config.local) {
    const parameter = new URLSearchParams(location.search).get('localUser');
    if (parameter) sessionStorage.setItem('live-quiz-local-user', parameter);
    const id = sessionStorage.getItem('live-quiz-local-user') ?? 'player-1';
    return { headers: async () => ({ 'X-LiveQuiz-Local-User': id }), signIn: async () => undefined, realtime:config.realtime };
  }
  const { PublicClientApplication, InteractionRequiredAuthError } = await import('@azure/msal-browser');
  const app = await PublicClientApplication.createPublicClientApplication({
    auth: { clientId: config.webClientId, authority: 'https://login.microsoftonline.com/organizations',
      redirectUri: `${location.origin}/`, postLogoutRedirectUri: `${location.origin}/`, navigateToLoginRequestUrl: true },
    cache: { cacheLocation: 'sessionStorage' },
  });
  const result = await app.handleRedirectPromise();
  app.setActiveAccount(result?.account ?? app.getActiveAccount() ?? app.getAllAccounts()[0] ?? null);
  const scopes = [config.scope];
  return {
    headers: async () => {
      const account = app.getActiveAccount();
      if (!account) throw new ApiError(401, 'sign_in_required');
      try {
        const auth = await app.acquireTokenSilent({ account, scopes });
        return { Authorization: `Bearer ${auth.accessToken}` };
      } catch (error) {
        if (error instanceof InteractionRequiredAuthError) throw new ApiError(401, 'sign_in_required');
        throw error;
      }
    },
    realtime:config.realtime,
    signIn: () => app.loginRedirect({ scopes, prompt:'select_account' }),
    signOut: () => app.logoutRedirect({ account: app.getActiveAccount() }),
  };
}

export class Api {
  private readonly streamId = crypto.randomUUID();
  private userId = '';
  private readonly questionCache = new BrowserQuestionCache();
  private readonly packLoads = new Map<string,Promise<QuestionPack>>();
  constructor(private readonly session: Session) {}
  signIn = () => this.session.signIn();
  get signOut() { return this.session.signOut; }

  async request(path: string, init?: RequestInit): Promise<Response> {
    const headers = new Headers(await this.session.headers());
    if (init?.body) headers.set('Content-Type', 'application/json');
    new Headers(init?.headers).forEach((value, key) => headers.set(key, value));
    const response = await fetch(`/api${path}`, { ...init, headers, cache: 'no-store' });
    if (!response.ok) {
      let code = 'request_failed';
      if (response.headers.get('content-type')?.includes('application/json')) {
        const payload: { code?: string } = await response.json();
        code = payload.code ?? code;
      }
      throw new ApiError(response.status,code,retryAfterMs(response.headers.get('Retry-After')));
    }
    return response;
  }

  async get<T>(path: string, signal?: AbortSignal): Promise<T> {
    const response = await this.request(path, { signal });
    return await response.json();
  }
  async getOptional<T>(path: string, signal?: AbortSignal): Promise<T | null> {
    const response = await this.request(path, { signal });
    return response.status === 204 ? null : await response.json();
  }
  async post<T>(path: string, value?: unknown): Promise<T> {
    const response = await this.request(path, { method: 'POST', body: value === undefined ? undefined : JSON.stringify(value) });
    const result = await response.json() as T;
    if (path === '/quiz/current/answers' && value && typeof value === 'object') {
      const answer = value as {quizId?:string;qIndex?:number};
      if (answer.quizId && answer.qIndex) {
        sessionStorage.setItem(`live-quiz-receipt:${answer.quizId}:${answer.qIndex}`,JSON.stringify(result));
      }
    }
    return result;
  }
  me = async () => {
    const user = await this.get<Identity>('/me');
    this.userId = user.id;
    return user;
  };

  get compact() { return this.session.realtime === 'signalr'; }

  async current(lang: Lang, signal?: AbortSignal) {
    const compact = this.compact;
    let state = await this.getOptional<NonNullable<Current>>(`/quiz/current?lang=${lang}${compact ? '&compact=1' : ''}`,signal);
    if (!state || !compact) return state;
    if (requiresFullQuestion(state)) {
      return this.getOptional<NonNullable<Current>>(`/quiz/current?lang=${lang}`,signal);
    }
    if (state.prepared && state.cacheId) {
      if (state.phase === 'open' && state.cacheKey) {
        let pack: QuestionPack;
        try {
          pack = await this.questionPack(state.cacheId,lang);
        } catch (error) {
          if (signal?.aborted) throw error;
          state = await this.getOptional<NonNullable<Current>>(`/quiz/current?lang=${lang}`,signal);
          return state;
        }
        try {
          return {...state,question:await this.questionCache.question(pack,state.qIndex,state.cacheKey)};
        } catch (error) {
          if (signal?.aborted) throw error;
          await this.questionCache.remove(state.cacheId,lang);
          state = await this.getOptional<NonNullable<Current>>(`/quiz/current?lang=${lang}`,signal);
        }
      } else {
        void this.questionPack(state.cacheId,lang).catch(error => {
          if (!signal?.aborted) console.warn('question_pack_prefetch_failed',error instanceof Error ? error.name : 'cache_error');
        });
      }
    }
    return state;
  }

  private questionPack(cacheId: string, lang: Lang) {
    const key = `${cacheId}:${lang}`;
    const pending = this.packLoads.get(key);
    if (pending) return pending;
    const load = (async () => {
      const cached = await this.questionCache.get(cacheId,lang);
      if (cached) {
        this.notifyPrecache(cached.resources);
        return cached;
      }
      const pack = await this.get<QuestionPack>(`/quiz/current/cache?lang=${lang}`);
      if (pack.cacheId !== cacheId) throw new Error('question_pack_changed');
      await this.questionCache.put(pack);
      this.notifyPrecache(pack.resources);
      return pack;
    })().finally(() => this.packLoads.delete(key));
    this.packLoads.set(key,load);
    return load;
  }

  private notifyPrecache(urls: string[]) {
    if (!('serviceWorker' in navigator)) return;
    void navigator.serviceWorker.ready.then(registration =>
      registration.active?.postMessage({type:'PRECACHE_URLS',urls}));
  }

  async receipt<T>(quizId: string, qIndex: number, signal?: AbortSignal) {
    const key = `live-quiz-receipt:${quizId}:${qIndex}`;
    const stored = sessionStorage.getItem(key);
    if (stored) {
      try { return JSON.parse(stored) as T; }
      catch { sessionStorage.removeItem(key); }
    }
    const received = await this.getOptional<T>(`/quiz/current/answers/me?q=${qIndex}`,signal);
    if (received) sessionStorage.setItem(key,JSON.stringify(received));
    return received;
  }

  async subscribe(lang: Lang, signal: AbortSignal, receive: (event: string, data: unknown) => void, audience: 'participant' | 'control' = 'participant') {
    if (this.session.realtime === 'signalr') return this.subscribeSignalR(signal,receive,audience);
    const query = new URLSearchParams({lang,client:this.streamId});
    const response = await this.request(`/realtime?${query}`,{signal});
    if (!response.body || !response.headers.get('content-type')?.startsWith('text/event-stream')) throw new Error('Invalid event stream');
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = '';
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) return;
        buffer += value;
        if (buffer.length > 1_000_000) throw new Error('Oversized event stream frame');
        let index: number;
        while ((index = buffer.indexOf('\n\n')) >= 0) {
          const event = buffer.slice(0, index);
          buffer = buffer.slice(index + 2);
          const [name, data] = event.split('\n');
          if (name?.startsWith('event: ') && data?.startsWith('data: ')) receive(name.slice(7), JSON.parse(data.slice(6)));
        }
      }
    } finally {
      try { await reader.cancel(); }
      catch (error) { if (!signal.aborted) throw error; }
      finally { reader.releaseLock(); }
    }
  }

  private async subscribeSignalR(signal: AbortSignal, receive: (event: string, data: unknown) => void,
      audience: 'participant' | 'control') {
    if (!this.userId) throw new Error('SignalR subscription requires an identity');
    const response = await this.request(`/realtime/negotiate?audience=${audience}`,{
      method:'POST',headers:{'X-LiveQuiz-SignalR-User-Id':this.userId},signal,
    });
    const info = await response.json() as {url:string;accessToken:string};
    const {HubConnectionBuilder,LogLevel} = await import('@microsoft/signalr');
    const connection = new HubConnectionBuilder()
      .withUrl(info.url,{accessTokenFactory:() => info.accessToken})
      .withAutomaticReconnect([0,1_000,2_000,5_000,15_000,30_000])
      .configureLogging(LogLevel.Warning)
      .build();
    connection.on('stateChanged',data => receive('invalidate',data));
    connection.on('progressChanged',data => receive('invalidate',data));
    connection.onreconnecting(() => receive('reconnecting',undefined));
    connection.onreconnected(() => receive('connected',undefined));
    let rejectClose: ((error: unknown) => void) | undefined;
    const closed = new Promise<void>((resolve,reject) => {
      connection.onclose(error => {
        if (signal.aborted) resolve();
        else reject(error ?? new Error('SignalR connection closed'));
      });
      rejectClose = reject;
    });
    const abort = () => { void connection.stop(); };
    signal.addEventListener('abort',abort,{once:true});
    try {
      await connection.start();
      if (signal.aborted) return;
      receive('connected',undefined);
      await closed;
    } finally {
      signal.removeEventListener('abort',abort);
      try { await connection.stop(); }
      catch (error) { if (!signal.aborted) rejectClose?.(error); }
    }
  }
}

export function download(data: Blob, name: string) {
  const url = URL.createObjectURL(data);
  const a = document.createElement('a');
  a.href = url; a.download = name;
  a.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1_000);
}
