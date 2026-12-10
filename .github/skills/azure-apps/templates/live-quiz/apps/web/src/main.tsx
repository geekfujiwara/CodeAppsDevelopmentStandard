import { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { LANGS, TITLES, isLang } from '../../../packages/quiz-core/src/types.js';
import { PAGES } from '../../../packages/quiz-core/src/pages.js';
import type { Board, Identity, Key, Lang, PublicState, Team } from '../../../packages/quiz-core/src/types.js';
import { Api, ApiError, connectSession } from './api.js';
import { AdminControl, AdminInvites, AdminResults, AdminSetup, Editor, errorText } from './admin.js';
import { languages, preferredLanguage, tFor } from './i18n.js';
import type { Label, T } from './i18n.js';
import { useLive, useNow } from './live.js';
import { Countdown, FinalStage, Landing, Lobby, Logo, Mine, OpenRound, Progress, RankList, Reveal, SignalArt,
  TeamBadge, TeamStandings } from './screens.js';
import type { Receipt } from './screens.js';
import { QuizReview } from './review.js';
import { registerLocalShellCache } from './offline.js';
import './styles.css';

const nav: [string, Label][] = [[PAGES.setup,'manage'],[PAGES.control,'control'],[PAGES.questions,'editor'],[PAGES.results,'results'],[PAGES.access,'access']];
const page = location.pathname;
const adminView = nav.some(([path]) => path === page);
const projector = page === PAGES.present;
type Mode = 'home' | 'choose' | 'player';
const modeKey = 'live-quiz-mode';

function Shell({ children, t, lang, setLang, user, signOut }: {
  children: React.ReactNode; t: T; lang: Lang; setLang: (lang: Lang) => void; user?: Identity; signOut?: () => void;
}) {
  const canAdmin = user?.roles.includes('Quiz.Admin');
  return <div className={`app-shell${projector ? ' projection' : adminView && canAdmin ? ' console' : ''}`}>
    <a className="skip" href="#main">{t('skip')}</a>
    <header className="site-header"><div className="header-inner">
      <a href="/" className="brand"><Logo /><span>${APP_SHORT_NAME}</span><small aria-hidden="true">${EVENT_LABEL}</small></a>
      <div className="header-tools">
        <select aria-label={t('language')} value={lang} onChange={event => { const selected=event.target.value; if (isLang(selected)) setLang(selected); }}>
          {LANGS.map((item,index) => <option value={item} key={item}>{languages[index]}</option>)}
        </select>
        {canAdmin && !projector && <a className="button" href={PAGES.setup}>{t('admin')}</a>}
        {user && !projector && <span className="header-name">{user.name}</span>}
        {signOut && !projector && <button type="button" className="compact" onClick={signOut}>{t('signOut')}</button>}
      </div>
    </div></header>
    {adminView && canAdmin && <nav className="nav" aria-label={t('admin')}>
      {nav.filter(([url]) => url !== PAGES.access || user?.roles.includes('Quiz.PrimaryAdmin'))
        .map(([url,label]) => <a key={url} href={url} aria-current={page === url ? 'page' : undefined}>{t(label)}</a>)}
    </nav>}
    <main id="main" className="container" tabIndex={-1}>{children}</main>
    {!projector && <footer className="site-footer"><span>${APP_SHORT_NAME}</span><span>${EVENT_LABEL}</span></footer>}
  </div>;
}

function Display({ api, state, live, lang, t, user }: {
  api: Api; state: PublicState; live: ReturnType<typeof useLive>; lang: Lang; t: T; user: Identity;
}) {
  const [board,setBoard] = useState<Board>();
  const [receipt,setReceipt] = useState<Receipt>();
  const [problem,setProblem] = useState<unknown>();
  const [busy,setBusy] = useState(false);
  const [retry,setRetry] = useState(0);
  const round = useRef(state.qIndex);
  round.current = state.qIndex;
  const { phase, qIndex, version } = state;
  const rankingsVisible = qIndex < state.qTotal || ['final','ended'].includes(phase);
  const now = useNow(live.offset, phase === 'open' || phase === 'countdown');
  useEffect(() => {
    if (!projector) setReceipt(undefined);
    setProblem(undefined);
  }, [state.quizId,qIndex]);
  useEffect(() => {
    const controller = new AbortController();
    if (qIndex > 0 && !projector && ['open','closed','reveal','ranking'].includes(phase)) {
      void api.receipt<Receipt>(state.quizId,qIndex,controller.signal).then(answer => {
        if (!controller.signal.aborted && answer) setReceipt(answer);
      }, error => { if (!controller.signal.aborted) setProblem(error); });
    }
    if (!state.resetting && rankingsVisible && ['reveal','ranking','final','ended'].includes(phase)) {
      void api.get<Board>('/quiz/current/board',controller.signal).then(next => {
        if (!controller.signal.aborted) setBoard(next);
      }, error => { if (!controller.signal.aborted) setProblem(error); });
    }
    return () => controller.abort();
  }, [api,phase,qIndex,version,live.reconnected,retry,state.quizId,state.resetting]);
  const onAnswer = async (choice: Key) => {
    if (busy || receipt || !live.joined) return;
    setBusy(true); setProblem(undefined);
    try {
      const elapsed = Math.max(0, Date.now() + live.offset.current - (state.openedAt ?? Date.now()) - state.pausedTotal);
      const answer = await api.post<Receipt>('/quiz/current/answers',{ quizId:state.quizId,qIndex,choice,clientElapsedMs:elapsed });
      if (round.current === qIndex) setReceipt(answer);
    } catch (error) {
      if (round.current === qIndex) { setProblem(error); setRetry(value => value + 1); }
    } finally { setBusy(false); }
  };
  const mine = receipt?.qIndex === qIndex ? receipt : undefined;
  const boardIsCurrent = board?.version === version;
  const myScore = rankingsVisible && boardIsCurrent && board.mine &&
    <Mine t={t} row={board.mine} fast={board.myFast} possiblePoints={board.possiblePoints} />;
  let content: React.ReactNode;
  switch (phase) {
    case 'lobby': content = <Lobby t={t} state={state} user={user} projector={projector} />; break;
    case 'countdown': content = <Countdown t={t} state={state} now={now} projector={projector} />; break;
    case 'open': content = state.question && <OpenRound t={t} state={state} now={now} user={user} receipt={mine}
      projector={projector} busy={busy || (!projector && !live.joined)} onAnswer={choice => void onAnswer(choice)} />; break;
    case 'closed': content = <section className="panel stage event-surface"><SignalArt />
      <p className="eyebrow">Q {qIndex} / {state.qTotal}</p><h1 className="stamp">{t('closed')}</h1>
      {!projector && <p role="status">{mine ? t('received',{n:(mine.elapsedMs/1000).toFixed(2)}) : t('noAnswer')}</p>}
      <p>{t('count',{n:state.answerCount,total:state.playerCount})}</p></section>; break;
    case 'reveal': content = state.revealedQuestion && <div className="stack">
      <Reveal t={t} question={state.revealedQuestion} receipt={mine} projector={projector} voided={state.voided} />
      {rankingsVisible && !projector && <>{myScore}{boardIsCurrent && (state.mode === 'teams' ?
        <TeamStandings t={t} rows={board.teams} /> : <RankList t={t} label={t('total')} rows={board.top}/> )}</>}
    </div>; break;
    case 'ranking': content = !rankingsVisible ? <section className="panel stage event-surface">
      <SignalArt /><p className="eyebrow">FINAL RESULTS</p><h1>{t('ranksHidden')}</h1>
    </section> : <div className="stack">
      {state.voided && <p className="pill bonus" role="status">{t('voided')}</p>}
      {!projector && myScore}
      {state.mode === 'teams' ? <div className={projector ? 'two-cols' : 'stack'}>
        <TeamStandings t={t} rows={board?.teams ?? []} />
        <RankList t={t} label={t('fast')} rows={board?.fast ?? []}/>
      </div> : <div className={projector ? 'two-cols' : 'stack'}>
        <RankList t={t} label={t('fast')} rows={board?.fast ?? []}/>
        <RankList t={t} label={t('total')} rows={board?.top ?? []} />
      </div>}
    </div>; break;
    case 'final': content = projector ? <FinalStage t={t} state={state} board={board} /> :
      <section className="panel stage event-surface"><SignalArt /><p className="eyebrow">FINAL RESULTS</p><h1>{t('watching')}</h1></section>; break;
    case 'ended': content = state.resetting ? <p className="panel" role="status">{t('resetting')}</p> : projector ? <FinalStage t={t} state={state} board={board} /> :
      <div className="stack"><section className="panel stage event-surface"><SignalArt /><p className="eyebrow">${EVENT_LABEL}</p><h1>{t('finished')}</h1>
        <a className="button" href="#review-title">{t('reviewTitle')}</a></section>
        {myScore}
        {state.mode === 'teams' ? <TeamStandings t={t} rows={board?.teams ?? []} /> :
          <RankList t={t} label={t('total')} rows={board?.top ?? []}/>}
        <QuizReview key={`${state.quizId}:${lang}`} api={api} quizId={state.quizId} lang={lang} t={t} /></div>; break;
  }
  const announce: Record<PublicState['phase'], Label> = { lobby:'lobby', countdown:'question', open:'left', closed:'closed', reveal:'reveal', ranking:'fast', final:'watching', ended:'finished' };
  const announcement = phase === 'ranking' && !rankingsVisible ? 'ranksHidden' : announce[phase];
  return <div className="stack">
    <span className="sr-only" aria-live="polite">{t(announcement,{n:qIndex})}</span>
    {state.mode === 'teams' && phase !== 'lobby' && !projector && state.myTeam && <TeamBadge t={t} team={state.myTeam} />}
    {qIndex > 0 && !['final','ended'].includes(phase) && <Progress state={state} />}
    <div key={`${state.quizId}-${phase}-${qIndex}-${state.finalStep}`} className="phase">{content}</div>
    {Boolean(problem) && <p role="alert" className="error">{errorText(t,problem)}</p>}
  </div>;
}

function Connected({ api, user, lang, t, setLang }: {api: Api; user: Identity; lang: Lang; t: T; setLang: (lang: Lang) => void}) {
  const [mode,setModeState] = useState<Mode>(() => {
    if (new URLSearchParams(location.search).get('play') === '1') {
      sessionStorage.setItem(modeKey,'player');
      history.replaceState(null,'','/');
    }
    return sessionStorage.getItem(modeKey) === 'player' ? 'player' : 'home';
  });
  const [problem,setProblem] = useState<unknown>();
  const canAdmin = user.roles.includes('Quiz.Admin');
  const liveEnabled = projector || (adminView ?
    canAdmin && (page === PAGES.setup || page === PAGES.control || page === PAGES.results) : mode === 'player');
  const live = useLive(api,lang,liveEnabled,projector || adminView ? 'control' : 'participant');
  const joinId = useRef<string | null | undefined>(undefined);
  const [joining,setJoining] = useState(false);
  const [joinAttempt,retryJoin] = useState(0);
  const state = live.state;
  const setMode = (next: Mode) => { setModeState(next); sessionStorage.setItem(modeKey,next); };
  useEffect(() => {
    if (adminView || projector || mode !== 'player' || live.loading || live.joined || joining ||
      state?.phase === 'final' || state?.phase === 'ended') return;
    const id = state?.quizId ?? null;
    if (joinId.current === id) return;
    joinId.current = id;
    setJoining(true);
    void api.post<{quizId: string;team?:Team}>('/quiz/current/join',{role:'player',quizId:state?.quizId}).then(({quizId}) => {
      joinId.current = quizId;
      live.setJoined(quizId);
      live.refresh();
      setProblem(undefined);
    }, error => { setProblem(error); }).finally(() => setJoining(false));
  }, [api,mode,state?.quizId,state?.phase,live.loading,live.joined,joining,joinAttempt]);
  const doSignOut = api.signOut ? () => { void api.signOut!().catch(setProblem); } : undefined;
  let content: React.ReactNode;
  if (adminView) {
    if (!canAdmin) content = <section className="panel stage"><h1>{t('adminOnly')}</h1><a href="/">{t('home')}</a></section>;
    else if (page === PAGES.access) content = user.roles.includes('Quiz.PrimaryAdmin') ? <AdminInvites api={api} t={t} /> :
      <section className="panel stage"><h1>{t('adminOnly')}</h1></section>;
    else if (page === PAGES.questions) content = <Editor api={api} t={t} lang={lang} />;
    else if (page === PAGES.setup) content = <AdminSetup api={api} state={state} t={t} />;
    else if (page === PAGES.results) content = <AdminResults api={api} state={state} t={t} />;
    else content = <AdminControl api={api} state={state} t={t} offset={live.offset} refresh={live.refresh} />;
  } else if (mode === 'home' && !projector) {
    content = <Landing title={TITLES[lang]} t={t} user={user} action={() => setMode(canAdmin ? 'choose' : 'player')} />;
  } else if (mode === 'choose' && !projector) {
    content = <section className="panel stage"><p className="eyebrow">${EVENT_LABEL}</p><h1>{t('chooseRole')}</h1>
      <div className="actions">
        <button className="primary big" type="button" onClick={() => { setMode('home'); location.assign(PAGES.control); }}>{t('asAdmin')}</button>
        <button className="big" type="button" onClick={() => setMode('player')}>{t('asPlayer')}</button>
      </div><p>{t('noRank')}</p></section>;
  } else if (!state || (!projector && !live.joined && !['final','ended'].includes(state.phase))) {
    content = <section className="panel stage" role="status"><p className="eyebrow">${EVENT_LABEL}</p><h1 className="waiting-title">{t(live.loading ? 'loading' : 'waiting')}</h1>
      <p>{t('players',{n:state?.playerCount ?? 0})}</p>{canAdmin && <a className="button" href={PAGES.setup}>{t('manage')}</a>}
      {Boolean(problem) && <button type="button" onClick={() => {
        joinId.current = undefined; retryJoin(n => n + 1); live.refresh(); setProblem(undefined);
      }}>{t('reload')}</button>}
    </section>;
  } else content = <Display key={state.quizId} api={api} state={state} live={live} lang={lang} user={user} t={t} />;
  const authLost = liveEnabled && live.error instanceof ApiError && live.error.status === 401;
  return <Shell lang={lang} setLang={setLang} t={t} user={user} signOut={doSignOut}>
    {authLost ? <section className="panel stack"><p role="alert">{t('signinError')}</p><button className="primary" onClick={() => void api.signIn().catch(setProblem)}>{t('signIn')}</button></section> : content}
    {liveEnabled && !live.connected && !live.loading && !authLost && <p className="reconnecting" role="status">{t('offline')}</p>}
    {Boolean(problem || (liveEnabled && live.error)) && !authLost && <p role="alert" className="error">{errorText(t,problem ?? live.error)}</p>}
  </Shell>;
}

function App() {
  const [lang,setLang] = useState(preferredLanguage);
  const [api,setApi] = useState<Api>();
  const [user,setUser] = useState<Identity>();
  const [loading,setLoading] = useState(true);
  const [error,setError] = useState<unknown>();
  const [authPending,setAuthPending] = useState(false);
  useEffect(() => {
    connectSession().then(async session => {
      const client = new Api(session);
      setApi(client);
      try {
        const current = await client.me();
        setUser(current);
        void registerLocalShellCache();
      }
      catch (error) { if (!(error instanceof ApiError && error.status === 401)) setError(error); }
    },setError).finally(() => setLoading(false));
  },[]);
  useEffect(() => { localStorage.setItem('live-quiz-lang',lang); document.documentElement.lang = lang; },[lang]);
  const t = tFor(lang);
  if (api && user) return <Connected api={api} user={user} lang={lang} t={t} setLang={setLang} />;
  return <Shell t={t} lang={lang} setLang={setLang}>
    {loading ? <p role="status">{t('loading')}</p> : api ?
      <Landing t={t} title={TITLES[lang]} action={() => {
        if (authPending) return;
        setAuthPending(true); setError(undefined);
        void api.signIn().catch(setError).finally(() => setAuthPending(false));
      }} /> : <section className="panel stage"><h1>{TITLES[lang]}</h1><button onClick={() => location.reload()}>{t('reload')}</button></section>}
    {Boolean(error) && <p role="alert" className="error">{error instanceof ApiError ? errorText(t,error) : api ? t('signinError') : errorText(t,error)}</p>}
  </Shell>;
}

createRoot(document.getElementById('root')!).render(<App />);
