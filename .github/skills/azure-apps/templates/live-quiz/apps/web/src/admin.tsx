import { useEffect, useState } from 'react';
import { BLANK, KEYS, TEAMS } from '../../../packages/quiz-core/src/types.js';
import { GRACE_MS, RuleError, translate } from '../../../packages/quiz-core/src/engine.js';
import { parseBank } from '../../../packages/quiz-core/src/validation.js';
import { PAGES } from '../../../packages/quiz-core/src/pages.js';
import type { Action, AdminInvitation, ArchivedRun, Board, Lang, Live, LogEntry, PublicState, Question, QuizMode,
  QuizState, Results } from '../../../packages/quiz-core/src/types.js';
import { ApiError, download } from './api.js';
import type { Api } from './api.js';
import type { Label, T } from './i18n.js';
import { Progress, RankList, Reveal, TeamName, TeamStandings, TimeRing } from './screens.js';
import { useNow } from './live.js';

type Summary = { state: QuizState | null; bank: { count: number; updatedBy: string } };
type Bank = { questions: Question[]; updatedAt: number; updatedBy: string };
const pathFor = (id: string, endpoint: string) => `/admin/quiz/${id}/${endpoint}`;
const actions: Record<string, Label> = { prepare:'manage', start:'kickoff', close:'close', reveal:'reveal', ranking:'ranking',
  next:'next', 'final-next':'stepRank', 'auto-final':'auto', pause:'pause', resume:'resume', void:'void', end:'end', sync:'sync', replay:'replay', reset:'reset' };
const phases: Record<PublicState['phase'], Label> = {
  lobby:'lobby', countdown:'question', open:'left', closed:'closed', reveal:'reveal', ranking:'fast', final:'finished', ended:'finished',
};
export const errorText = (t: T, error: unknown) => {
  if (!(error instanceof ApiError) && !(error instanceof RuleError)) return t('error');
  if (error.code === 'grace_period') return t('grace');
  if (error.code === 'reset_in_progress') return t('resetting');
  if (error.code === 'domain_not_allowed') return t('accountNotAllowed');
  if (error.code === 'invalid_admin_address') return t('invalidInviteAddress');
  if ([409,412].includes(error.status)) return t('conflict');
  if (error.status === 401) return t('signinError');
  if (error.status === 422) return `${t('error')} — ${error.code.split(':')[1] ?? ''}`;
  return `${t('error')} (${error.status})`;
};

function useResource<T>(load: (signal: AbortSignal) => Promise<T>, dependencies: (string | number | undefined | object)[]) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState<unknown>();
  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal).then(result => {
      if (!controller.signal.aborted) { setData(result); setError(undefined); }
    }, err => { if (!controller.signal.aborted) setError(err); });
    return () => controller.abort();
  }, dependencies);
  return { data, error };
}

function LinkPanel({ t }: { t: T }) {
  const [message,setMessage] = useState('');
  return <section className="panel"><h2>{t('settings')}</h2>
    {[['home','/'],['present','/present']].map(([label,path]) => {
      const url = `${location.origin}${path}`;
      return <div key={path} className="shared-link"><a href={url}>{t(label as Label)}</a><code>{url}</code>
        <button onClick={() => void navigator.clipboard.writeText(url).then(() => setMessage(t('copied')), () => setMessage(t('error')))}>{t('copy')}</button></div>;
    })}
    {message && <p role="status">{message}</p>}
  </section>;
}

export function AdminSetup({ api, state, t }: { api: Api; state: PublicState | null; t: T }) {
  const { data, error } = useResource(signal => api.get<Summary>('/admin/quiz', signal), [api, state?.quizId, state?.version]);
  const [pending,setPending] = useState(false);
  const [problem,setProblem] = useState<unknown>();
  const prepare = async () => {
    setPending(true); setProblem(undefined);
    try { await api.post('/admin/quiz'); location.assign(PAGES.control); }
    catch (error) { setProblem(error); }
    finally { setPending(false); }
  };
  return <div className="stack">
    <section className="panel stack console-panel">
      <p className="eyebrow">${EVENT_LABEL}</p><h1>{t('manage')}</h1>
      {data && <>
        <p>{t('bankSummary',{ n: data.bank.count, who: data.bank.updatedBy })}</p>
        <p className="quiet">{data.state ? [t(phases[data.state.phase], { n: data.state.qIndex }), data.state.controller,
          t('players', { n: state?.playerCount ?? 0 })].filter(Boolean).join(' · ') : t('readyToStart')}</p>
        <div className="actions">
          {!data.state || (state?.phase === 'lobby' && !state.prepared) ?
            <button type="button" className="primary big" disabled={pending} onClick={() => void prepare()}>{t('prepare', { n: data.bank.count })}</button> :
            <a className="button primary big" href={PAGES.control}>{t('control')}</a>}
          <a className="button" href={PAGES.questions}>{t('editor')}</a>
        </div>
      </>}
      {Boolean(error || problem) && <p className="error" role="alert">{errorText(t, problem ?? error)}</p>}
    </section>
    <LinkPanel t={t} />
  </div>;
}

type ControlProps = { api: Api; state: PublicState | null; t: T; offset: { current: number }; refresh: () => void };

function Roster({t, names}: {t: T; names: string[]}) {
  return names.length ? <ul className="roster" aria-label={t('roster')} tabIndex={0}>
    {names.map((name,index) => <li key={`${name}-${index}`}>{name}</li>)}
  </ul> : <p className="quiet">{t('noPlayersYet')}</p>;
}

function EmptyControl({api,t,refresh}: Pick<ControlProps,'api' | 't' | 'refresh'>) {
  const {data,error} = useResource(signal => api.get<Summary>('/admin/quiz',signal),[api]);
  const [pending,setPending] = useState(false);
  const [problem,setProblem] = useState<unknown>();
  const start = async () => {
    setPending(true); setProblem(undefined);
    try { await api.post('/admin/quiz/start'); }
    catch (error) { setProblem(error); }
    finally { refresh(); setPending(false); }
  };
  return <div className="stack">
    <section className="panel stack console-panel">
      <p className="eyebrow">${EVENT_LABEL}</p><h1>{t('control')}</h1>
      <p role="status">{t(data ? 'readyToStart' : 'loading')}</p>
      {data && !data.state && <div className="actions"><button type="button" className="primary big" disabled={pending}
        onClick={() => void start()}>{t('kickoff',{n:data.bank.count})}</button></div>}
      {Boolean(error || problem) && <p className="error" role="alert">{errorText(t,problem ?? error)}</p>}
    </section>
    <section className="panel"><h2>{t('players',{n:0})}</h2><Roster t={t} names={[]} /></section>
    <LinkPanel t={t} />
  </div>;
}

export function AdminControl(props: ControlProps) {
  return props.state ? <ActiveControl key={props.state.quizId} {...props} state={props.state} /> : <EmptyControl {...props} />;
}

function ActiveControl({ api, state, t, offset, refresh }: ControlProps & {state: PublicState}) {
  const [pending,setPending] = useState(false);
  const [problem,setProblem] = useState<unknown>();
  const id = state.quizId;
  const rankingsVisible = state.qIndex < state.qTotal || ['final','ended'].includes(state.phase);
  const { data, error } = useResource(signal => state.resetting ? Promise.resolve(undefined) : Promise.all([
    api.get<Live>(pathFor(id,'live'), signal),
    api.get<{log: LogEntry[]}>(pathFor(id,'log'), signal),
    rankingsVisible ? api.get<Board>('/quiz/current/board', signal) : Promise.resolve(undefined),
  ]), [api,id,state.version,state.answerCount,state.playerCount,Number(Boolean(state.resetting))]);
  const questions = useResource(signal => state.resetting ? Promise.resolve(undefined) : api.get<{questions: Question[]}>(pathFor(id,'questions'),signal),
    [api,id,state.phase === 'lobby' ? state.version : 0,Number(Boolean(state.resetting))]);
  const now = useNow(offset, state.phase === 'open' || state.phase === 'closed' || state.phase === 'countdown');
  const remaining = state.paused ? state.remainMs ?? 0 : Math.max(0, (state.deadline ?? now) - now);
  const operate = async (action: Action | 'sync') => {
    if (pending || (action === 'end' && !window.confirm(t('endConfirm')))) return;
    setPending(true); setProblem(undefined);
    try {
      const endpoint = action === 'sync' ? 'questions/sync' : 'actions';
      await api.post(pathFor(id,endpoint), { action, expectedVersion: state.version });
    } catch (error) {
      setProblem(error);
      if (error instanceof ApiError && error.status === 409) refresh();
    } finally { setPending(false); }
  };
  const restart = async (action: 'replay' | 'reset') => {
    if (pending || (action === 'reset' && !window.confirm(t('resetConfirm')))) return;
    setPending(true); setProblem(undefined);
    try { await api.post(pathFor(id,'restart'),{action,expectedVersion:state.version}); }
    catch (error) { setProblem(error); }
    finally { refresh(); setPending(false); }
  };
  const changeMode = async (mode: QuizMode) => {
    if (pending || state.phase !== 'lobby' || mode === state.mode) return;
    setPending(true);setProblem(undefined);
    try { await api.post(pathFor(id,'mode'),{mode,expectedVersion:state.version}); }
    catch (error) { setProblem(error); }
    finally { refresh();setPending(false); }
  };
  const [live,log,board] = data ?? [];
  const questionCount = state.prepared ? state.qTotal : questions.data?.questions.length ?? state.qTotal;
  let main: { action: Action; label: string; disabled?: boolean } | undefined;
  switch (state.phase) {
    case 'lobby': main = { action:'start', label:t('kickoff',{n:questionCount}) }; break;
    case 'countdown':
    case 'open': main = { action:'close', label:t('close') }; break;
    case 'closed': main = { action:'reveal', label:t('reveal'),
      disabled: state.openedAt !== null && now < (state.deadline ?? now) + GRACE_MS }; break;
    case 'reveal': main = { action:'ranking', label:t(state.qIndex === state.qTotal ? 'prepareFinal' : 'ranking') }; break;
    case 'ranking': main = { action:'next', label:state.qIndex < state.qTotal ? t('next',{n:state.qIndex + 1}) : t('final') }; break;
    case 'final': main = state.mode === 'teams' ?
      state.finalStep >= 2 ? {action:'end',label:t('end')} :
        {action:'final-next',label:t(state.finalStep === 0 ? 'teamThird' : 'teamTopTwo')} :
      state.finalStep >= 5 ? { action:'end', label:t('end') } : { action:'final-next',
        label: state.finalStep === 0 ? t('steps') : state.finalStep === 4 ? t('podium') : t('stepRank',{n:4-state.finalStep}) }; break;
    case 'ended': break;
  }
  const currentQuestion = questions.data?.questions[state.qIndex - 1];
  const previewQuestions = state.phase === 'lobby' ? questions.data?.questions :
    questions.data?.questions.slice(Math.max(0,state.qIndex - 1), state.qIndex + 1);
  return <div className="stack">
    <section className="panel stack console-panel">
      <p className="eyebrow">LIVE · Q {state.qIndex} / {state.qTotal}</p>
      <div className="row-between"><h1>{t('control')}</h1>
        {state.phase === 'open' && <TimeRing t={t} remaining={remaining} paused={state.paused} />}
      </div>
      <p role="status">{t(state.resetting ? 'resetting' : state.phase === 'lobby' ? 'readyToStart' : phases[state.phase],{n:state.qIndex})}</p><Progress state={state} />
      {state.phase === 'lobby' && <div className="mode-picker">
        <label>{t('quizMode')}<select disabled={pending} value={state.mode}
          onChange={event => { const mode=event.target.value; if(mode === 'individual' || mode === 'teams') void changeMode(mode); }}>
          <option value="individual">{t('individualMode')}</option>
          <option value="teams">{t('teamMode')}</option>
        </select></label>
        {state.mode === 'teams' && <p className="quiet">{t('teamModeHint')}</p>}
      </div>}
      {main && <div className="actions"><button type="button" className="primary big" disabled={pending || main.disabled}
        onClick={() => void operate(main.action)}>{main.label}</button>
      {main.disabled && <small className="quiet">{t('grace')}</small>}</div>}
      <div className="actions">
        {state.phase === 'open' && <button disabled={pending || (!state.paused && remaining === 0)} onClick={() => void operate(state.paused ? 'resume' : 'pause')}>{t(state.paused ? 'resume' : 'pause')}</button>}
        {['reveal','ranking'].includes(state.phase) && !state.voided && <button disabled={pending} onClick={() => void operate('void')}>{t('void')}</button>}
        {state.phase === 'lobby' && <button disabled={pending} onClick={() => void operate('sync')}>{t('sync')}</button>}
        {state.phase === 'final' && state.finalStep < (state.mode === 'teams' ? 2 : 5) &&
          <button disabled={pending} aria-pressed={state.autoFinal} onClick={() => void operate('auto-final')}>{t('auto')}</button>}
        {state.phase === 'ended' && <>
          <button type="button" className="primary" disabled={pending || state.resetting} onClick={() => void restart('replay')}>{t('replay')}</button>
          <button type="button" className="danger-outline" disabled={pending} onClick={() => void restart('reset')}>{t('reset')}</button>
        </>}
        <a className="button" href="/present" target="_blank" rel="noopener noreferrer">{t('present')} ↗<span className="sr-only"> ({t('newTab')})</span></a>
        <a className="button" href="/?play=1">{t('asPlayer')}</a>
        {state.phase !== 'ended' && main?.action !== 'end' && <button className="danger-outline" disabled={pending} onClick={() => void operate('end')}>{t('end')}</button>}
      </div>
      {Boolean(error || problem || questions.error) && <p role="alert" className="error">{errorText(t, problem ?? error ?? questions.error)}</p>}
    </section>
    {!state.resetting && <><div className="two-cols">
      <section className="panel">
        <h2>{t('players',{n:live?.playerCount ?? state.playerCount})}</h2>
        {state.mode === 'teams' && live?.teamCounts && <div className="team-roster-summary">
          {TEAMS.map(team => <span key={team} className={`pill team-${team}`}>
            <TeamName t={t} team={team} /> · {live.teamCounts?.[team] ?? 0}
          </span>)}
        </div>}
        {live && (state.phase === 'lobby' ? state.mode === 'teams' && live.teamPlayers ?
          <div className="team-rosters">{TEAMS.map(team => <section key={team} className={`team-roster team-${team}`}>
            <h3><TeamName t={t} team={team} /> · {live.teamPlayers?.[team].length ?? 0}</h3>
            <Roster t={t} names={live.teamPlayers?.[team] ?? []} />
          </section>)}</div> : <Roster t={t} names={live.players} /> :
          <><p>{t('count',{n:live.answerCount,total:live.playerCount})} · {live.playerCount ? Math.round(live.answerCount / live.playerCount * 100) : 0}%</p>
            <progress value={live.answerCount} max={Math.max(live.playerCount,1)} />
            <ul className="answer-summary">{KEYS.map(key => <li key={key}>{key}: {live.counts[key]} {currentQuestion?.answer === key && '✓'}</li>)}</ul>
            <h3>{t('missing')}</h3><p>{live.missing.join(' · ')} {live.playerCount - live.answerCount > live.missing.length && t('more',{n:live.playerCount - live.answerCount - live.missing.length})}</p>
            <details><summary>{t('roster')}</summary><Roster t={t} names={live.players} /></details></>)}
      </section>
      <section className="panel"><h2>{t('prompt')}</h2>
        {previewQuestions?.map(q => <details key={q.no}><summary>Q {q.no} · {q.category}</summary><p>{q.prompt.replace(BLANK,q.choices.find(c => c.key === q.answer)?.text ?? BLANK)}</p></details>)}
      </section>
    </div>
    {rankingsVisible && board && <div className="two-cols">
      {state.mode === 'teams' ? <TeamStandings t={t} rows={board.teams} /> :
        <RankList t={t} label={t('fast')} rows={board.fast.slice(0,3)} />}
      {state.mode === 'teams' ? <RankList t={t} label={t('fast')} rows={board.fast.slice(0,3)} /> :
        <RankList t={t} label={t('total')} rows={board.top}/>}
    </div>}
    <section className="panel"><h2>{t('log')}</h2>
      <ol className="log">{log?.log.slice().reverse().map((entry,i) => <li key={i}>
        <time dateTime={new Date(entry.at).toISOString()}>{new Date(entry.at).toLocaleTimeString()}</time> · {entry.actor} ·
        {entry.qIndex > 0 && ` Q${entry.qIndex} · `}{entry.action === 'timer' ? ' AUTO' : t(actions[entry.action] ?? 'status',{ n: entry.qIndex })}
      </li>)}</ol>
    </section></>}
    <LinkPanel t={t} />
  </div>;
}

const advanced = (q: Question) => JSON.stringify({ diagram:q.diagram, citations:q.citations, related:q.related, i18n:q.i18n }, null, 2);
const emptyQuestion = (): Question => ({
  no: 1, prompt: BLANK, category: '', choices: KEYS.map(key => ({ key, text: '' })),
  answer: 'A', explanation: { oneLine:'', why:'' }, source:'', related: [],
});

export function Editor({ api, t, lang }: { api: Api; t: T; lang: Lang }) {
  const [records,setRecords] = useState<Question[]>([]);
  const [tag,setTag] = useState('');
  const [index,setIndex] = useState(0);
  const [detail,setDetail] = useState<Record<number,string>>({});
  const [problem,setProblem] = useState<unknown>();
  const [message,setMessage] = useState('');
  const [busy,setBusy] = useState(false);
  const load = async (signal?: AbortSignal) => {
    try {
      const response = await api.request('/admin/questions',{signal});
      const bank: Bank = await response.json();
      if (signal?.aborted) return;
      setRecords(bank.questions); setTag(response.headers.get('etag') ?? ''); setIndex(0);
      setDetail({}); setProblem(undefined); setMessage('');
    } catch (error) { if (!signal?.aborted) setProblem(error); }
  };
  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [api]);
  const selected = records[index];
  const update = (patch: Partial<Question>) => setRecords(list => list.map((q,i) => i === index ? {...q,...patch} : q));
  const data = (question: Question, i: number): unknown => {
    if (detail[i] === undefined) return { ...question, no:i + 1 };
    const item: unknown = JSON.parse(detail[i]);
    if (item === null || typeof item !== 'object' || Array.isArray(item)) throw new ApiError(422,'invalid_bank: JSON');
    return { ...question, diagram:'diagram' in item ? item.diagram : undefined,
      citations:'citations' in item ? item.citations : question.citations,
      related:'related' in item ? item.related : [], i18n:'i18n' in item ? item.i18n : undefined, no:i+1 };
  };
  const snapshot = () => ({ questions: parseBank({ questions: records.map(data) }) });
  const reorder = (to: number) => {
    const copy = records.slice();
    const [item] = copy.splice(index,1);
    copy.splice(to,0,item);
    const order = records.map((_,i) => i); order.splice(index,1); order.splice(to,0,index);
    setRecords(copy); setIndex(to);
    setDetail(Object.fromEntries(order.flatMap((original,i) => detail[original] === undefined ? [] : [[i,detail[original]]])));
  };
  const remove = () => {
    setRecords(records.filter((_,i) => i !== index));
    setDetail(Object.fromEntries(Object.entries(detail).filter(([i]) => Number(i) !== index)
      .map(([i,value]) => [Number(i) > index ? Number(i) - 1 : Number(i),value])));
    setIndex(Math.max(0,index - 1));
  };
  const save = async () => {
    setMessage(''); setProblem(undefined); setBusy(true);
    try {
      const response = await api.request('/admin/questions',{ method:'PUT', headers:{ 'If-Match': tag }, body:JSON.stringify(snapshot()) });
      const bank: Bank = await response.json();
      setRecords(bank.questions); setTag(response.headers.get('etag') ?? ''); setDetail({}); setMessage(t('saved'));
    } catch (error) { setProblem(error); }
    finally { setBusy(false); }
  };
  const importJson = async (file?: File) => {
    if (!file) return;
    try {
      if (file.size > 2 * 1024 * 1024) throw new ApiError(422, 'invalid_bank: file size');
      const imported = parseBank(JSON.parse(await file.text()));
      setRecords(imported); setIndex(0); setDetail({}); setProblem(undefined); setMessage('');
    } catch (error) { setProblem(error); }
  };
  let preview = selected;
  if (selected && detail[index] !== undefined) {
    try { [preview] = parseBank({questions:[data(selected,index)]}); }
    catch (error) { if (!(error instanceof RuleError) && !(error instanceof SyntaxError)) throw error; }
  }
  const localized = preview ? translate(preview,lang) : undefined;
  return <div className="stack">
    <section className="panel stack console-panel"><h1>{t('editor')}</h1><p className="quiet">{t('translation')}</p>
      <div className="actions">
        <button className="primary" type="button" disabled={!tag || !records.length || busy} onClick={() => void save()}>{t('save')}</button>
        <button type="button" onClick={() => void load()}>{t('reload')}</button>
        <label className="file-pick">{t('import')} <input type="file" accept=".json,application/json" onChange={event => {
          void importJson(event.target.files?.[0]); event.target.value = '';
        }} /></label>
        <button type="button" disabled={!records.length} onClick={() => {
          try { download(new Blob([JSON.stringify(snapshot(),null,2)],{type:'application/json'}),'live-quiz-questions.json'); }
          catch (error) { setProblem(error); }
        }}>{t('export')}</button>
      </div>
      {Boolean(problem) && <p className="error" role="alert">{errorText(t,problem)}</p>}
      {message && <p className="answer-text" role="status">{message}</p>}
    </section>
    {selected && localized && <div className="editor-grid">
      <section className="panel form stack">
        <label>{t('question',{n:index+1})}<select value={index} onChange={event => setIndex(Number(event.target.value))}>
          {records.map((item,i) => <option key={i} value={i}>Q {i+1} · {item.category}</option>)}
        </select></label>
        <div className="actions">
          <button type="button" disabled={records.length >= 30} onClick={() => { setIndex(records.length); setRecords([...records,emptyQuestion()]); }}>{t('add')}</button>
          <button type="button" disabled={index === 0} onClick={() => reorder(index-1)}>{t('earlier')}</button>
          <button type="button" disabled={index === records.length-1} onClick={() => reorder(index+1)}>{t('later')}</button>
          <button type="button" disabled={records.length === 1} onClick={remove}>{t('remove')}</button>
        </div>
        <label>{t('category')}<input maxLength={80} value={selected.category} onChange={event => update({category:event.target.value})} /></label>
        <label>{t('prompt')}<textarea maxLength={400} rows={3} value={selected.prompt} onChange={event => update({prompt:event.target.value})} /></label>
        {selected.choices.map((choice,i) => <label key={choice.key}>{choice.key}
          <input maxLength={120} value={choice.text} onChange={event => update({choices:selected.choices.map((item,j) => i===j ? {...item,text:event.target.value} : item)})} /></label>)}
        <label>{t('solution')}<select value={selected.answer} onChange={event => {const key=KEYS.find(k=>k===event.target.value); if (key) update({answer:key});}}>
          {KEYS.map(key => <option key={key}>{key}</option>)}</select></label>
        <label>{t('inShort')}<input maxLength={300} value={selected.explanation.oneLine} onChange={event => update({explanation:{...selected.explanation,oneLine:event.target.value}})} /></label>
        <label>{t('why')}<textarea maxLength={600} rows={3} value={selected.explanation.why} onChange={event => update({explanation:{...selected.explanation,why:event.target.value}})} /></label>
        <label>{t('source')}<input maxLength={200} value={selected.source} onChange={event => update({source:event.target.value})} /></label>
        <details><summary>{t('advanced')}</summary><textarea className="json-editor" aria-label={t('advanced')} rows={16} value={detail[index] ?? advanced(selected)}
          onChange={event => setDetail({ ...detail, [index]:event.target.value })} /></details>
      </section>
      <div className="stack"><h2>{t('preview')}</h2>
        <Reveal t={t} question={{ ...localized, no:index+1, answer:selected.answer, counts:{A:0,B:0,C:0} }} projector />
      </div>
    </div>}
  </div>;
}

export function AdminResults({ api, state, t }: { api: Api; state: PublicState | null; t: T }) {
  const {data:history,error:historyError} = useResource(signal => api.get<{runs: ArchivedRun[]}>('/admin/quiz/history',signal),
    [api,state?.quizId,state?.phase,Number(Boolean(state?.resetting))]);
  const [selected,setSelected] = useState('');
  const past = (history?.runs ?? []).filter(run => run.quizId !== state?.quizId);
  const archived = past.find(run => run.quizId === selected);
  const id = archived?.quizId ?? state?.quizId;
  const path = id && pathFor(id,'results');
  const current = Boolean(id && id === state?.quizId);
  const {data,error} = useResource(signal => !path || state?.resetting ? Promise.resolve(null) : api.get<Results>(path,signal),
    [api,path,current ? state?.version : undefined,current ? state?.answerCount : undefined,
      current ? state?.playerCount : undefined,Number(Boolean(state?.resetting))]);
  const result = data?.quizId === id && !state?.resetting ? data : null;
  const [problem,setProblem] = useState<unknown>();
  const label = (run: ArchivedRun) => `${new Date(run.endedAt).toLocaleString(document.documentElement.lang)} · ${run.quizId.slice(0,8)}`;
  const getFile = async (csv: boolean) => {
    if (!id || !path || !result) return;
    setProblem(undefined);
    try {
      const response = await api.request(csv ? `${path}?format=csv` : path);
      download(await response.blob(),`live-quiz-${id}.${csv ? 'csv' : 'json'}`);
    } catch (error) { setProblem(error); }
  };
  return <section className="panel stack console-panel">
    <div className="row-between"><h1>{t('results')}</h1>
      <div className="actions">
        <button type="button" className="primary" disabled={!result} onClick={() => void getFile(true)}>{t('csv')}</button>
        <button type="button" disabled={!result} onClick={() => void getFile(false)}>{t('json')}</button>
      </div>
    </div>
    <div className="actions">
      <label htmlFor="result-run">{t('resultRun')}</label>
      <select id="result-run" value={archived ? selected : ''} disabled={state?.resetting || !past.length}
        onChange={event => {setSelected(event.target.value);setProblem(undefined);}}>
        <option value="">{t(state ? 'currentRun' : 'noRows')}</option>
        {past.map(run => <option key={run.quizId} value={run.quizId}>{label(run)}</option>)}
      </select>
    </div>
    {state?.resetting ? <p role="status">{t('resetting')}</p> : id ?
      <p>{t('players',{n:result?.rows.length ?? (current ? state?.playerCount ?? 0 : 0)})}
        {current && state && ` · ${t('count',{n:state.answerCount,total:state.playerCount})}`}</p> : <p>{t('noRows')}</p>}
    {Boolean((error || problem || historyError) && !state?.resetting) && <p role="alert" className="error">{errorText(t,problem ?? error ?? historyError)}</p>}
    {result?.mode === 'teams' && result.teams && <TeamStandings t={t} rows={result.teams} />}
    {result && <div className="table-scroll"><table><thead><tr><th>#</th><th>{t('name')}</th>
      {result.mode === 'teams' && <th>{t('teamMode')}</th>}<th>{t('total')}</th><th>{t('correct')}</th>
      {Array.from({ length:result.qTotal }, (_,i) => <th key={i}>Q{i+1}</th>)}</tr></thead>
      <tbody>{result.rows.map(row => {
        const answers = new Map(row.answers.map(answer => [answer.no,answer]));
        return <tr key={row.userId}><td>{row.pos}</td><th scope="row">{row.name}<small className="quiet">{row.email}</small></th>
          {result.mode === 'teams' && <td>{row.team && <span className={`pill team-${row.team}`}><TeamName t={t} team={row.team} /></span>}</td>}
          <td>{t('points',{n:row.points.toLocaleString()})}</td><td>{row.correct}</td>
          {Array.from({length:result.qTotal},(_,i) => {
            const answer = answers.get(i+1);
            return <td key={i}>{answer ? <>{answer.text}{answer.correct !== null && <small>{answer.voided ? '—' : answer.correct ? '✓' : '×'} · {answer.points} pt</small>}</> : '—'}</td>;
          })}
        </tr>;
      })}</tbody></table></div>}
  </section>;
}

export function AdminInvites({api,t}: {api: Api; t: T}) {
  const [revision,setRevision] = useState(0);
  const [email,setEmail] = useState('');
  const [busy,setBusy] = useState(false);
  const [message,setMessage] = useState('');
  const [problem,setProblem] = useState<unknown>();
  const {data,error} = useResource(signal => api.get<{invitations:AdminInvitation[]}>('/admin/access',signal),[api,revision]);
  const change = async (target: string, action: 'invite' | 'revoke') => {
    if (busy || (action === 'revoke' && !window.confirm(t('confirmRevoke')))) return;
    setBusy(true); setProblem(undefined); setMessage('');
    try {
      await api.post('/admin/access',{email:target,action});
      if (action === 'invite') setEmail('');
      setRevision(value => value + 1);
      setMessage(t('inviteSaved'));
    } catch (error) { setProblem(error); }
    finally { setBusy(false); }
  };
  const status: Record<AdminInvitation['status'],Label> = {pending:'pendingInvite',active:'activeInvite',revoked:'revokedInvite'};
  return <section className="panel stack console-panel">
    <h1>{t('access')}</h1><p>{t('inviteHint')}</p>
    <form className="form stack" onSubmit={event => {event.preventDefault(); void change(email,'invite');}}>
      <label>{t('inviteAddress')}<input type="email" autoComplete="email" required maxLength={254} value={email}
        onChange={event => setEmail(event.target.value)} /></label>
      <div className="actions"><button type="submit" className="primary" disabled={busy}>{t('inviteAdmin')}</button>
        <button type="button" onClick={() => setRevision(value => value + 1)}>{t('reload')}</button></div>
    </form>
    {Boolean(problem || error) && <p className="error" role="alert">{errorText(t,problem ?? error)}</p>}
    {message && <p role="status">{message}</p>}
    {data?.invitations.map(invite => <div key={invite.email} className="row-between">
      <span>{invite.email} · {t(status[invite.status])}</span>
      {invite.status !== 'revoked' && <button type="button" disabled={busy} onClick={() => void change(invite.email,'revoke')}>{t('revokeInvite')}</button>}
    </div>)}
  </section>;
}
