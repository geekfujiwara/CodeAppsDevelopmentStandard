import { useEffect, useId, useState } from 'react';
import { BLANK, KEYS, TEAMS } from '../../../packages/quiz-core/src/types.js';
import { GRACE_MS, ROUND_MS, scoreQuestion, shuffle } from '../../../packages/quiz-core/src/engine.js';
import type { Answer, Board, Identity, Key, OpenQuestion, PublicState, RevealedQuestion, Team, TeamStanding } from '../../../packages/quiz-core/src/types.js';
import type { Label, T } from './i18n.js';
import { DiagramView } from './diagram.js';

export type Receipt = Omit<Answer, 'userId'>;
const dots = ['●', '▲', '■'];
const noMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
const num = (n: number) => n.toLocaleString();
const sec = (ms: number) => (ms / 1000).toFixed(2);
const signalTraces = Array.from({ length: 9 }, (_, i) => i);

export function Logo() {
  return <svg viewBox="0 0 36 36" aria-hidden="true">
    <rect className="logo-base" x="1" y="1" width="34" height="34" rx="9"/>
    <path className="logo-mark" d="M9 23h4l3-10 4 14 3-10h4"/>
  </svg>;
}

export function SignalArt() {
  const id = useId();
  return <svg className="signal-art" viewBox="0 0 640 520" aria-hidden="true" focusable="false" preserveAspectRatio="xMaxYMid slice">
    <defs>
      <path id={`${id}-line`} d="M674 -46V76a128 128 0 0 1-128 128H429a76 76 0 0 0-76 76v36a104 104 0 0 1-104 104H32"/>
    </defs>
    <g className="signal-traces">
      {signalTraces.map(i => <use key={i} href={`#${id}-line`} transform={`translate(${-i * 13} ${i * 8})`}
        className={i === 3 ? 'signal-trace-core' : undefined} opacity={i === 3 ? .8 : .24 + (i % 3) * .12} strokeWidth={i === 3 ? 3 : 1.4}/>)}
      <use href={`#${id}-line`} transform="translate(-39 24)" strokeWidth="14" opacity=".11"/>
    </g>
    <path className="signal-detail" d="M473 74h68m-34-34v68M207 350h44m-22-22v44M560 400h24m-12-12v24"/>
    <circle className="signal-node" cx="507" cy="74" r="3"/>
    <circle className="signal-node" cx="229" cy="350" r="2.5"/>
    <circle className="signal-node" cx="572" cy="400" r="3"/>
  </svg>;
}

function FormatCard({ count }: { count: number }) {
  return <div className="format-card" aria-hidden="true">
    <div className="format-label"><span>${APP_SHORT_NAME_UPPER}</span><span className="format-mark">${EVENT_LABEL}</span></div>
    <div className="format-value"><strong>{String(count).padStart(2,'0')}</strong><span>QUESTIONS</span></div>
    <div className="format-meter">{Array.from({ length:count },(_,i) =>
      <span className={i === count - 1 ? 'bonus' : undefined} key={i}/>)}</div>
  </div>;
}

function HeroKicker({children}: {children: React.ReactNode}) {
  return <p className="hero-kicker"><span aria-hidden="true"/>{children}</p>;
}

export function Rules({ t }: { t: T }) {
  return <ul className="rules">{(['ruleTime','ruleSpeed','ruleLast'] as const).map(rule => <li key={rule}>{t(rule)}</li>)}</ul>;
}

export function Landing({ t, title, action, user }: {
  t: T; title: string; user?: Identity; action: () => void;
}) {
  return <>
    <section className="hero panel event-surface">
      <SignalArt />
      <div className="hero-copy">
        <HeroKicker>${EVENT_LABEL}</HeroKicker>
        <h1>{title}</h1>
        <p className="lede">{t('intro')}</p>
        <div className="hero-actions">
          <button type="button" className="hero-cta big" onClick={action}>
            {t(user ? 'start' : 'signIn')}
            <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 10h13m-5-5 5 5-5 5"/></svg>
          </button>
          {user && <p className="hero-meta">{user.name}</p>}
        </div>
        <Rules t={t} />
      </div>
      <FormatCard count={${QUESTION_COUNT}} />
    </section>
    <section className="how" aria-labelledby="how-title"><h2 id="how-title">{t('how')}</h2><ol>
      {(['howJoin','howAnswer','howRank'] as const).map((label,index) => <li className="panel" key={label}>
        <span aria-hidden="true">0{index + 1}</span><p>{t(label)}</p>
      </li>)}
    </ol></section>
  </>;
}

export function Lobby({ t, state, user, projector }: { t: T; state: PublicState; user?: Identity; projector: boolean }) {
  return <section className="hero hero-lobby panel event-surface" aria-live="polite">
    <SignalArt />
    <div className="hero-copy"><HeroKicker>LIVE · ${APP_SHORT_NAME_UPPER}</HeroKicker>
      <h1 className={projector ? undefined : 'waiting-title'}>{projector ? state.title : t(state.prepared ? 'lobby' : 'waiting')}</h1>
      {projector ? <><p className="lede">{t('invite')}</p><a className="join-url" href="/">{location.origin}</a></> :
        <p className="lede">{t('signed', { n: user?.name ?? '' })}</p>}
      <strong className="pill player-count">{t('players', { n: state.playerCount })}</strong>
      {state.mode === 'teams' && !projector && state.myTeam && <TeamBadge t={t} team={state.myTeam} />}
      {state.mode === 'teams' && projector && state.teamCounts && <div className="lobby-teams">
        {TEAMS.map(team => <div key={team} className={`team-count team-${team}`}>
          <TeamName t={t} team={team} /><b>{state.teamCounts?.[team] ?? 0}</b>
        </div>)}
      </div>}
      <Rules t={t} />
    </div><FormatCard count={state.qTotal} />
  </section>;
}

export function Progress({ state }: { state: PublicState }) {
  return <div className="progress-segments" aria-label={`Q ${state.qIndex} / ${state.qTotal}`}>
    {Array.from({ length: state.qTotal }, (_, i) =>
      <span aria-hidden="true" key={i} className={`${i < state.qIndex ? 'filled' : ''} ${i === state.qTotal - 1 ? 'bonus' : ''}`} />)}
  </div>;
}

export function Countdown({ t, now, state, projector }: { t: T; now: number; state: PublicState; projector: boolean }) {
  const left = Math.max(0, (state.dueAt ?? now) - now);
  const elapsed = Math.max(0, now - state.phaseAt);
  const last = state.qIndex === state.qTotal;
  const frame: Label = elapsed < 1900 ? 'last1' : elapsed < 3800 ? 'last2' : 'last3';
  const word = last && elapsed < 6000 ? t(frame) : left <= (last ? 0 : 500) ? 'GO!' :
    String(Math.max(1, Math.min(3, Math.ceil((left - (last ? 0 : 500)) / 1000))));
  return <section className={`panel stage event-surface ${last ? 'last-chance' : ''}`}>
    <SignalArt />
    <p className="eyebrow">{last ? 'LAST CHANCE ×10' : `${state.category ?? ''} · Q ${state.qIndex} / ${state.qTotal}`}</p>
    <h1 className="countdown-word" key={word}>{word}</h1>
  </section>;
}

export function TimeRing({ t, remaining, paused }: { t: T; remaining: number; paused: boolean }) {
  const seconds = Math.max(0, Math.ceil(remaining / 1000));
  return <div className={`round-timer ${seconds <= 5 && !paused ? 'urgent' : ''}`}
    role="timer" aria-label={`${t('left')}: ${seconds}`}>
    <svg viewBox="0 0 100 100" aria-hidden="true"><circle className="ring-track" cx="50" cy="50" r="43" />
      <circle className="ring-meter" cx="50" cy="50" r="43" pathLength="100" strokeDasharray={`${Math.max(0, Math.min(100, 100 * remaining / ROUND_MS))} 100`} /></svg>
    <b>{paused ? 'Ⅱ' : seconds}</b>
  </div>;
}

export function Prompt({ question, t, filled }: { question: OpenQuestion; t: T; filled?: string }) {
  const [before, after] = question.prompt.split(BLANK);
  return <h1 className="prompt">{before}{filled ? <strong className="answer-text"> {filled} </strong> :
    <span role="img" aria-label={t('blank')} className="blank" />} {after}</h1>;
}

export function resolvedAnswer(question: Pick<RevealedQuestion,'choices'|'answer'>) {
  return question.choices.find(choice => choice.key === question.answer)?.text ?? '';
}

export function OpenRound({ t, state, now, user, projector, receipt, busy, onAnswer }: {
  t: T; state: PublicState; now: number; user: Identity; projector: boolean; receipt?: Receipt;
  busy: boolean; onAnswer: (choice: Key) => void;
}) {
  const question = state.question!;
  const choices = projector ? question.choices : shuffle(question.choices, user.id, state.quizId, state.qIndex);
  const withImages = Boolean(Object.keys(question.choiceImages ?? {}).length);
  const remaining = state.paused ? state.remainMs ?? 0 : Math.max(0, (state.deadline ?? now) - now);
  return <section className={`panel round live-round${withImages ? ' image-question' : ''}`}>
    <div className="round-head">
      <div><p className="eyebrow">Q {state.qIndex} / {state.qTotal} · {question.category}</p><Prompt question={question} t={t} /></div>
      <TimeRing t={t} remaining={remaining} paused={state.paused} />
    </div>
    {question.diagram && <DiagramView diagram={question.diagram} t={t} />}
    <div className="choices" aria-label={t('prompt')}>
      {choices.map(({ key, text }, i) => {
        const image = question.choiceImages?.[key];
        const label = <>
          <span className={`choice-label shape-${i}`} aria-hidden="true">{dots[i]} {KEYS[i]}</span>
          {image && <img className="choice-photo" src={image.src} alt={image.alt} />}
          <span>{text}</span>
        </>;
        return projector ? <div className="choice" key={key}>{label}</div> :
          <button type="button" className={`choice ${receipt?.choice === key ? 'selected' : ''} ${receipt && receipt.choice !== key ? 'not-selected' : ''}`}
            key={key} disabled={state.paused || Boolean(receipt) || busy || (state.deadline !== null && now > state.deadline + GRACE_MS)}
            aria-pressed={receipt?.choice === key} aria-label={`${KEYS[i]} ${text}`} onClick={() => onAnswer(key)}>{label}</button>;
      })}
    </div>
    <div aria-live="polite" className="round-status">
      {state.paused && <p>{t('paused')}</p>}
      {receipt && <p className="answer-text">{t('received', { n: sec(receipt.elapsedMs) })}</p>}
      {projector && <><p>{t('count', { n: state.answerCount, total: state.playerCount })}</p>
        <progress value={state.answerCount} max={Math.max(1, state.playerCount)} aria-label={t('count', { n: state.answerCount, total: state.playerCount })} /></>}
    </div>
  </section>;
}

export function Counter({ value }: { value: number }) {
  const [shown, setShown] = useState(() => noMotion() ? value : 0);
  useEffect(() => {
    if (!value || noMotion()) { setShown(value); return; }
    const begin = performance.now();
    let request: number;
    const frame = (time: number) => {
      const progress = Math.min(1, (time - begin) / 650);
      setShown(Math.round(value * (1 - (1 - progress) ** 3)));
      if (progress < 1) request = requestAnimationFrame(frame);
    };
    request = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(request);
  }, [value]);
  return <span aria-hidden="true">{num(shown)}</span>;
}

function Sparks() {
  return <div className="sparks" aria-hidden="true">{Array.from({ length: 18 }, (_, i) =>
    <i key={i} style={{ left: `${5 + (i * 43) % 90}%`, animationDelay: `${(i % 7) * 55}ms`, rotate: `${i * 53}deg` }} />)}
  </div>;
}

export function Reveal({ t, question, voided, receipt, projector }: {
  t: T; question: RevealedQuestion; voided?: boolean; receipt?: Receipt; projector: boolean;
}) {
  const correct = receipt?.choice === question.answer;
  const filled = question.explanation.filled ?? resolvedAnswer(question);
  const attempts = Object.values(question.counts).reduce((a,b) => a+b, 0);
  const points = receipt && !voided ? scoreQuestion(question,correct,receipt.elapsedMs) : 0;
  return <section className="panel round reveal">
    {!projector && <div className={`verdict ${correct && !voided ? 'right' : ''}`} aria-live="polite">
      {receipt && <svg className="verdict-icon" viewBox="0 0 24 24" aria-hidden="true">
        <path pathLength="1" d={correct ? 'M4 13l5 5L20 6' : 'M6 6l12 12M18 6L6 18'} />
      </svg>}
      {correct && !voided && <Sparks />}
      <b>{t(receipt ? correct ? 'correct' : 'wrong' : 'noAnswer')}</b>
      <span className="sr-only">{t('points', { n: num(points) })}</span>
      {question.scoreMultiplier === 0 ? <span>{t('noScore')}</span> : <><Counter value={points} /> <span aria-hidden="true">pt</span></>}
    </div>}
    {projector && question.scoreMultiplier === 0 && <p className="pill bonus">{t('noScore')}</p>}
    {voided && <p className="pill bonus" role="status">{t('voided')}</p>}
    <Prompt question={question} t={t} filled={filled} />
    <div className="reveal-layout">
      <QuestionExplanation t={t} question={question} />
      <div className="distribution"><h2>{t('breakdown')}</h2>
        <p>{t('correctCount', { n: question.counts[question.answer] })} / {attempts}</p>
        {question.choices.map(({key,text}) => {
          const count = question.counts[key], percent = attempts ? Math.round(count / attempts * 100) : 0;
          return <div key={key} className={question.answer === key ? 'answer-text' : ''}>
            <p>{question.answer === key && '✓ '}{text} {receipt?.choice === key && <small className="pill">{t('selected')}</small>}</p>
            <progress value={count} max={Math.max(1, attempts)} aria-label={text} /> <span>{count} ({percent}%)</span>
          </div>;
        })}
      </div>
    </div>
    <RelatedAnnouncements t={t} items={question.related} />
  </section>;
}

export function QuestionExplanation({t,question,summaryHeading:Summary='h2'}: {
  t: T; question: Pick<RevealedQuestion,'diagram'|'explanation'|'source'|'citations'|'revealImages'>; summaryHeading?: 'h2' | 'h4';
}) {
  return <div>
    {Boolean(question.revealImages?.length) && <div className="reveal-gallery" aria-label={t('correct')}>
      {question.revealImages?.map(image => <figure key={image.src}>
        <img src={image.src} alt={image.alt} />
        {image.caption && <figcaption>{image.caption}</figcaption>}
      </figure>)}
    </div>}
    {question.diagram && <DiagramView diagram={question.diagram} t={t} />}
    <p className="eyebrow">{t('inShort')}</p><Summary>{question.explanation.oneLine}</Summary><p>{question.explanation.why}</p>
    <p className="quiet">{t('source')}: {question.source}</p>
    {Boolean(question.citations?.length) && <div className="citations">
      <strong>{t('learnMore')}</strong>
      <ul>{question.citations?.map((link,index) => <li key={`${index}:${link.url}`}>
        <a href={link.url} target="_blank" rel="noopener noreferrer">{link.label} ↗<span className="sr-only"> ({t('newTab')})</span></a>
      </li>)}</ul>
    </div>}
  </div>;
}

export function RelatedAnnouncements({t,items,heading:Heading='h2'}: {t: T; items: RevealedQuestion['related']; heading?: 'h2' | 'h4'}) {
  return items.length > 0 && <section><Heading>{t('related')}</Heading><div className="related-grid">
      {items.map((item, index) => <article key={index}>
        <span className="pill">{item.stage}</span><h3>{item.title}</h3><p className="quiet">{item.timing}</p><p>{item.summary}</p><p>{item.start}</p>
        {item.links.map(link => <a key={link.url} href={link.url} target="_blank" rel="noopener noreferrer">{link.label} ↗<span className="sr-only"> ({t('newTab')})</span></a>)}
      </article>)}
    </div></section>;
}

export function RankList({ t, label, rows }: { t: T; label: string; rows: { pos: number; name: string; team?: Team; points?: number; move?: number; elapsedMs?: number }[] }) {
  return <section className="panel ranking-list"><h2>{label}</h2>
    {rows.length ? <ol>{rows.map((row, i) => <li key={`${row.name}-${i}`}>
      <span className={`rank-badge medal-${row.pos}`} aria-label={t('rank',{ n: row.pos })}>{row.pos}</span>
      <b className="ranking-player"><span>{row.name}</span>{row.team &&
        <small className={`pill team-badge team-${row.team}`}><TeamName t={t} team={row.team} /></small>}</b>
      <span className="row-value">{row.points !== undefined ? t('points',{ n: num(row.points) }) : `${sec(row.elapsedMs ?? 0)} s`}
        {Boolean(row.move) && <small className="move"> {row.move! > 0 ? '▲' : '▼'}{Math.abs(row.move!)}</small>}
      </span>
    </li>)}</ol> : <p className="quiet">{t('noRows')}</p>}
  </section>;
}

const teamLabel = (team: Team): Label => `${team}Team` as Label;
export function TeamName({t,team}: {t:T;team:Team}) {
  return <span>{t(teamLabel(team))}</span>;
}

export function TeamBadge({t,team}: {t:T;team:Team}) {
  return <strong className={`pill team-badge team-${team}`}>{t('yourTeam',{team:t(teamLabel(team))})}</strong>;
}

export function TeamStandings({t,rows,label}: {t:T;rows:TeamStanding[];label?:string}) {
  return <section className="panel ranking-list team-standings">
    <h2>{label ?? t('teamStandings')}</h2>
    <ol>{rows.map(row => <li key={row.team} className={`team-row team-${row.team}`}>
      <span className={`rank-badge medal-${row.pos}`}>{row.pos}</span>
      <b><TeamName t={t} team={row.team} /></b>
      <span className="row-value">{t('teamAverage',{n:row.averagePoints.toLocaleString(undefined,{maximumFractionDigits:1})})}
        <small>{t('teamMembers',{n:row.memberCount})}</small>
      </span>
    </li>)}</ol>
  </section>;
}

type RankRow = Board['top'][number];
export function Mine({ t, row, fast, possiblePoints }: { t: T; row: RankRow; fast?: Board['myFast']; possiblePoints: number }) {
  return <div className="panel mine">
    {fast && <p>{t('myFast',{ n: fast.pos, time: sec(fast.elapsedMs) })}</p>}
    <strong>{t('rank', { n: row.pos })} {row.move !== 0 && <small>{row.move > 0 ? '▲' : '▼'}{Math.abs(row.move)}</small>}</strong>
    <span>{t('points', { n: num(row.points) })} · {t('correctCount', { n: row.correct })}</span>
    {possiblePoints > 0 && <span>{t('scoreRate',{n:num(Math.round(row.points / possiblePoints * 1_000) / 10),
      earned:num(row.points),max:num(possiblePoints)})}</span>}
  </div>;
}

export function FinalStage({ t, state, board }: { t: T; state: PublicState; board?: Board }) {
  if (state.mode === 'teams') return TeamFinalStage({t,state,board});
  const step = state.phase === 'ended' ? 5 : state.finalStep;
  const rows = board?.podium ?? [];
  const award = (pos: number, row?: RankRow) => row ? <>
    <span className={`rank-badge medal-${pos}`}>{pos}</span><h2>{row.name}</h2>
    {row.team && <span className={`pill team-badge team-${row.team}`}><TeamName t={t} team={row.team} /></span>}
    <p><span className="sr-only">{t('points',{ n: num(row.points) })}</span><Counter value={row.points} /> pt · {t('correctCount',{ n: row.correct })}</p>
    {row.lastChanceMove > 0 && <span className="pill bonus">{t('upLast',{ n: row.lastChanceMove })}</span>}
  </> : <h2>{t('emptyRank',{ n: pos })}</h2>;
  if (step === 5) return <section className="panel stage event-surface podium-stage">
    <SignalArt />
    <p className="eyebrow">${EVENT_LABEL}</p><h1>{t('thanks')}</h1>
    <Sparks />
    <div className="podium">{[2,1,3].map(pos => <div key={pos} className={`podium-card spot-${pos}`}>{award(pos, rows.find(row => row.pos === pos))}</div>)}</div>
  </section>;
  if (step === 0) return <section className="panel stage event-surface">
    <SignalArt />
    <p className="eyebrow">${EVENT_LABEL}</p>
    <h1 className="final-letters" aria-label="Final results">{[...'FINAL RESULTS'].map((letter,i) =>
      <span aria-hidden="true" key={i} style={{ animationDelay: `${i * 65}ms` }}>{letter === ' ' ? '\u00a0' : letter}</span>)}</h1>
    <p>{t('players',{ n: state.playerCount })}</p>
  </section>;
  if (step === 1) {
    const placements = (board?.top ?? []).filter(row => row.pos >= 4).slice().reverse();
    const ranks = [10,9,8,7,6,5,4];
    return <section className="panel stage event-surface final-places"><SignalArt /><p className="eyebrow">FINAL RESULTS</p><h1>10–4</h1>
      <ol>{ranks.flatMap((pos,i) => {
        const tied = placements.filter(row => row.pos === pos);
        return (tied.length ? tied : [undefined]).map((row, j) => <li key={`${pos}-${j}`} style={{ animationDelay: `${i * 190}ms` }}>{award(pos, row)}</li>);
      })}</ol>
    </section>;
  }

  const pos = 5 - step;
  return <section className={`panel stage event-surface award medal-frame-${pos}`}>
    <SignalArt />
    <p className="eyebrow">FINAL RESULTS</p><h1>{t('rankWait',{ n: pos })}</h1>
    <div className="award-detail" style={{ animationDelay: pos === 1 ? '1.8s' : '.8s' }}>{award(pos, rows.find(row => row.pos === pos))}</div>
  </section>;
}

function TeamFinalStage({t,state,board}: {t:T;state:PublicState;board?:Board}) {
  const step = state.phase === 'ended' ? 2 : state.finalStep;
  const rows = board?.teams ?? [];
  const award = (row?: TeamStanding) => row ? <div className={`team-award team-${row.team}`}>
    <span className={`rank-badge medal-${row.pos}`}>{row.pos}</span>
    <h2><TeamName t={t} team={row.team} /></h2>
    <p>{t('teamAverage',{n:row.averagePoints.toLocaleString(undefined,{maximumFractionDigits:1})})} · {t('teamMembers',{n:row.memberCount})}</p>
  </div> : null;
  if (step === 0) return <section className="panel stage event-surface">
    <SignalArt /><p className="eyebrow">${EVENT_LABEL} · TEAM BATTLE</p>
    <h1 className="final-letters" aria-label={t('teamFinal')}>{[...'TEAM FINAL'].map((letter,i) =>
      <span aria-hidden="true" key={i} style={{animationDelay:`${i * 65}ms`}}>{letter === ' ' ? '\u00a0' : letter}</span>)}</h1>
  </section>;
  if (step === 1) return <section className="panel stage event-surface team-final-stage">
    <SignalArt /><p className="eyebrow">FINAL RESULTS</p><h1>{t('rankWait',{n:3})}</h1>
    <div className="team-awards third-place">{award(rows.find(row => row.pos === 3))}</div>
  </section>;
  return <section className="panel stage event-surface team-final-stage">
    <SignalArt /><p className="eyebrow">FINAL RESULTS</p><h1>{t('teamChampions')}</h1><Sparks />
    <div className="team-awards top-two">
      {award(rows.find(row => row.pos === 2))}
      {award(rows.find(row => row.pos === 1))}
    </div>
  </section>;
}
