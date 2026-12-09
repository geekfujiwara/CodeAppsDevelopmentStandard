import { useEffect, useRef, useState } from 'react';
import type { Lang, PublicState } from '../../../packages/quiz-core/src/types.js';
import { ApiError } from './api.js';
import type { Api, Current } from './api.js';

export function deadlinePollDelay(dueAt: number, serverOffset: number, now = Date.now()) {
  return Math.max(250,Math.min(60_000,dueAt - serverOffset - now + 250));
}

export function useLive(api: Api, lang: Lang, enabled: boolean, audience: 'participant' | 'control' = 'participant') {
  const [state, setState] = useState<PublicState | null>(null);
  const [joinedQuiz, setJoined] = useState<string>();
  const [loading, setLoading] = useState(true);
  const [connected, setConnected] = useState(false);
  const [error, setError] = useState<unknown>();
  const [sync, setSync] = useState(0);
  const [reconnected, setReconnected] = useState(0);
  const offset = useRef(0);
  const nextRetry = useRef(0);
  const limitedAttempts = useRef(0);
  const last = useRef<{ time: number; state: PublicState | null }>({ time: 0, state: null });
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    const signal = controller.signal;
    let online = false;
    setConnected(false);
    let lastPoll = 0;
    let latest = 0;
    let deadlinePoll: ReturnType<typeof setTimeout> | undefined;
    const armDeadlinePoll = (incoming: PublicState | null) => {
      clearTimeout(deadlinePoll);
      if (incoming?.dueAt == null) return;
      deadlinePoll = setTimeout(() => { void poll(Date.now(),true); },
        deadlinePollDelay(incoming.dueAt,offset.current));
    };
    const update = (incoming: PublicState | null, sentAt: number, midpoint?: number) => {
      if (signal.aborted || sentAt < latest) return;
      if (incoming && last.current.state?.quizId === incoming.quizId && incoming.version < last.current.state.version) return;
      latest = sentAt;
      const merged = incoming && last.current.state?.quizId === incoming.quizId ?
        {...incoming,myTeam:incoming.myTeam ?? last.current.state.myTeam,teamCounts:incoming.teamCounts ?? last.current.state.teamCounts} :
        incoming;
      last.current = { time: sentAt, state: merged };
      if (incoming && midpoint !== undefined) offset.current = incoming.serverTime - midpoint;
      armDeadlinePoll(merged);
      setState(merged);
      setLoading(false);
      setError(undefined);
    };
    const poll = async (now = Date.now(), force = false) => {
      if (!force && now - lastPoll < 750) return;
      lastPoll = now;
      try {
        const current = await api.current(lang,signal);
        const middle = (Date.now() + now) / 2;
        update(current, current?.serverTime ?? now, middle);
        if (!signal.aborted && current?.joined) setJoined(current.quizId);
      } catch (error) {
        if (!signal.aborted) { setError(error); setLoading(false); }
      }
    };
    void poll(Date.now(),true);
    const interval = setInterval(() => {
      if (!online || Date.now() - last.current.time >= 30_000) void poll();
    }, 3_000);
    let retry: ReturnType<typeof setTimeout>;
    const stream = async () => {
      if (signal.aborted) return;
      const wait = nextRetry.current - Date.now();
      if (wait > 0) {
        retry = setTimeout(() => { void stream(); },wait);
        return;
      }
      let fault: unknown;
      let heartbeat: ReturnType<typeof setTimeout> | undefined;
      const attempt = new AbortController();
      const armHeartbeat = () => {
        clearTimeout(heartbeat);
        heartbeat = setTimeout(() => attempt.abort(),32_000);
      };
      armHeartbeat();
      try {
        await api.subscribe(lang,AbortSignal.any([signal,attempt.signal]),(event,data) => {
          if (signal.aborted) return;
          if (event === 'connected') {
            clearTimeout(heartbeat);
            heartbeat = undefined;
            online = true; setConnected(true); setReconnected(n => n + 1);
            limitedAttempts.current = 0; nextRetry.current = 0;
            void poll(Date.now(),true);
          } else if (event === 'reconnecting') {
            online = false; setConnected(false); void poll();
          } else if (event === 'invalidate') {
            void poll(Date.now(),true);
          } else if (event === 'state') {
            armHeartbeat();
            if (!online) {
              online = true; setConnected(true); setReconnected(n => n + 1);
              limitedAttempts.current = 0; nextRetry.current = 0;
            }
            void poll(Date.now(),true);
            const snapshot = data as PublicState | null;
            update(snapshot, snapshot?.serverTime ?? (Date.now() + offset.current));
          } else if (event === 'time' && typeof data === 'number') {
            if (online) armHeartbeat();
            if (Math.abs(data - Date.now() - offset.current) < 400) offset.current = (offset.current * 3 + data - Date.now()) / 4;
          }
        },audience);
      } catch (error) {
        fault = error;
      } finally {
        clearTimeout(heartbeat);
        if (!signal.aborted) {
          online = false; setConnected(false);
          if (fault instanceof ApiError && fault.status === 401) {
            setError(fault);
          } else {
            const delay = fault instanceof ApiError && fault.status === 429 ?
              Math.max(fault.retryAfterMs,15_000 * 2 ** Math.min(2,limitedAttempts.current++)) : 900;
            const backoff = delay + Math.round(Math.random() * (delay > 900 ? 1_000 : 300));
            nextRetry.current = Date.now() + backoff;
            retry = setTimeout(() => { void stream(); },backoff);
            void poll();
          }
        }
      }
    };
    void stream();
    return () => { controller.abort(); clearInterval(interval); clearTimeout(retry); clearTimeout(deadlinePoll); };
  }, [api, lang, sync, enabled, audience]);
  return { state, joined: Boolean(state && joinedQuiz === state.quizId), setJoined, loading, connected, error, offset,
    reconnected, refresh: () => setSync(n => n + 1) };
}

export function useNow(offset: { current: number }, ticking: boolean) {
  const [local, setLocal] = useState(Date.now);
  useEffect(() => {
    setLocal(Date.now());
    if (!ticking) return;
    const timer = setInterval(() => setLocal(Date.now()), 80);
    return () => clearInterval(timer);
  }, [ticking]);
  return local + offset.current;
}
