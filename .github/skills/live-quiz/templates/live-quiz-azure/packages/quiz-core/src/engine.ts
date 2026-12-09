import { KEYS, QUIZ_MODES, TEAMS } from './types.js';
import type { Action, Answer, Choice, Fast, Lang, LocalizedQuestion, Node, OpenQuestion, Player, Question, QuizState,
  Standing, Team, TeamMember, TeamStanding } from './types.js';

export const ROUND_MS = 20_000;
export const GRACE_MS = 2_500;
const CLOSE_DISPLAY_DELAY = 500;
const FINAL_MS = [6_000, 17_000, 6_500, 6_500, 9_000];

export class RuleError extends Error {
  constructor(readonly status: number, readonly code: string) { super(code); }
}

export function fnv1a(text: string): number {
  let hash = 0x811c9dc5;
  for (const byte of new TextEncoder().encode(text)) hash = Math.imul(hash ^ byte, 0x01000193);
  return hash >>> 0;
}

export function shuffle(choices: Choice[], userId: string, quizId: string, qIndex: number) {
  const result = [...choices];
  for (let i = result.length - 1; i > 0; i--) {
    const position = fnv1a(`${userId}:${quizId}:${qIndex}:${i}`) % (i + 1);
    [result[i], result[position]] = [result[position], result[i]];
  }
  return result;
}

export function score(isCorrect: boolean, elapsedMs: number, qIndex: number, multiplier = qIndex === 10 ? 10 : 1) {
  return isCorrect ? Math.round(1000 * (1 - 0.5 * Math.max(0, Math.min(ROUND_MS, elapsedMs)) / ROUND_MS)) * multiplier : 0;
}

export const scoreMultiplier = (question: Pick<Question,'no'|'scoreMultiplier'>) =>
  question.scoreMultiplier ?? 1;
export const scoreQuestion = (question: Question | LocalizedQuestion & Pick<Question,'no'>,
    isCorrect: boolean, elapsedMs: number) => score(isCorrect,elapsedMs,question.no,scoreMultiplier(question));

export function initialState(quizId: string, qTotal: number, name: string, now: number): QuizState {
  return {
    quizId, qTotal, mode:'individual', phase: 'lobby', version: 1, qIndex: 0, phaseAt: now, dueAt: null, openedAt: null,
    deadline: null, pausedAt: null, pausedTotal: 0, remainMs: null, finalStep: 0, autoFinal: false,
    revealed: [], voided: [], controller: name, endedAt: null,
  };
}

export function advance(state: QuizState, action: Action | 'timer', now: number, actor?: string): QuizState {
  const next = { ...state, mode:state.mode ?? 'individual', version: state.version + 1, controller: actor ?? state.controller };
  const invalid = () => { throw new RuleError(409, 'phase_conflict'); };
  const phase = (value: QuizState['phase'], dueAt: number | null = null) =>
    Object.assign(next, { phase: value, phaseAt: now, dueAt });
  const countdown = (qIndex: number) => {
    phase('countdown', now + (qIndex === state.qTotal ? 9_000 : 3_500));
    Object.assign(next, { qIndex, openedAt: null, deadline: null, pausedAt: null, pausedTotal: 0, remainMs: null });
  };
  const close = (deadline: number) => {
    phase('closed');
    Object.assign(next, { deadline, pausedTotal: state.pausedTotal + (state.pausedAt === null ? 0 : now - state.pausedAt), pausedAt: null, remainMs: null });
  };
  const nextStep = () => {
    const lastStep = state.mode === 'teams' ? 2 : 5;
    if (state.finalStep >= lastStep) invalid();
    next.finalStep++;
    phase('final', state.autoFinal && next.finalStep < lastStep ?
      now + FINAL_MS[next.finalStep] : null);
  };
  switch (action) {
    case 'timer':
      if (state.dueAt === null || state.dueAt > now) return invalid();
      if (state.phase === 'countdown') {
        phase('open', now + ROUND_MS + CLOSE_DISPLAY_DELAY);
        next.openedAt = now;
        next.deadline = now + ROUND_MS;
      } else if (state.phase === 'open' && state.deadline !== null) close(state.deadline);
      else if (state.phase === 'final' && state.autoFinal) nextStep();
      else return invalid();
      break;
    case 'start':
      if (state.phase !== 'lobby') return invalid();
      countdown(1);
      break;
    case 'close':
      if (state.phase !== 'open' && state.phase !== 'countdown') return invalid();
      close(Math.min(state.deadline ?? now, now));
      break;
    case 'reveal':
      if (state.phase !== 'closed' || state.deadline === null) return invalid();
      if (state.openedAt !== null && now < state.deadline + GRACE_MS) throw new RuleError(409, 'grace_period');
      phase('reveal');
      next.revealed = [...state.revealed, state.qIndex];
      break;
    case 'ranking':
      if (state.phase !== 'reveal') return invalid();
      phase('ranking');
      break;
    case 'next':
      if (state.phase !== 'ranking') return invalid();
      if (state.qIndex < state.qTotal) countdown(state.qIndex + 1);
      else phase('final');
      break;
    case 'final-next':
      if (state.phase !== 'final') return invalid();
      nextStep();
      break;
    case 'auto-final':
      if (state.phase !== 'final' || state.finalStep >= (state.mode === 'teams' ? 2 : 5)) return invalid();
      next.autoFinal = !state.autoFinal;
      next.dueAt = next.autoFinal ? Math.max(now, state.phaseAt + FINAL_MS[state.finalStep]) : null;
      break;
    case 'pause':
      if (state.phase !== 'open' || state.pausedAt !== null || state.deadline === null || state.deadline <= now) return invalid();
      Object.assign(next, { pausedAt: now, dueAt: null, remainMs: state.deadline - now });
      break;
    case 'resume':
      if (state.phase !== 'open' || state.pausedAt === null || state.remainMs === null) return invalid();
      Object.assign(next, { pausedAt: null, pausedTotal: state.pausedTotal + now - state.pausedAt,
        deadline: now + state.remainMs, dueAt: now + state.remainMs + CLOSE_DISPLAY_DELAY, remainMs: null });
      break;
    case 'void':
      if (!['reveal', 'ranking'].includes(state.phase) || state.voided.includes(state.qIndex)) return invalid();
      next.voided = [...state.voided, state.qIndex];
      break;
    case 'end':
      if (state.phase === 'ended') return invalid();
      phase('ended');
      Object.assign(next, { endedAt: now, autoFinal: false, remainMs: null, pausedAt: null });
      break;
  }
  return next;
}

export function answerTime(state: QuizState, qIndex: number, receivedAt: number, claimedMs: number) {
  if (state.qIndex !== qIndex || state.openedAt === null || state.deadline === null ||
      !['open','closed'].includes(state.phase) || receivedAt < state.openedAt || receivedAt > state.deadline + GRACE_MS) {
    throw new RuleError(410, 'answer_closed');
  }
  if (state.pausedAt !== null) throw new RuleError(409, 'answer_paused');
  const actual = Math.max(0, receivedAt - state.openedAt - state.pausedTotal);
  return Math.min(ROUND_MS, Math.max(actual - 1000, Math.min(actual, Math.round(claimedMs))));
}

export function translate(question: Question, lang: Lang): LocalizedQuestion {
  const translation = lang === 'ja' ? undefined : question.i18n?.[lang];
  return {
    category: translation?.category ?? question.category, prompt: translation?.prompt ?? question.prompt,
    choices: translation?.choices ?? question.choices, explanation: translation?.explanation ?? question.explanation,
    source: translation?.source ?? question.source, diagram: translation?.diagram ?? question.diagram,
    citations: translation?.citations ?? question.citations,
    kind:translation?.kind ?? question.kind,scoreMultiplier:translation?.scoreMultiplier ?? question.scoreMultiplier,
    choiceImages:translation?.choiceImages ?? question.choiceImages,revealImages:translation?.revealImages ?? question.revealImages,
    related: translation?.related ?? question.related,
  };
}

function hideNode(node: Node): Node {
  return node.hidden ? { label: '', hidden: true } :
    { label: node.label, sub: node.sub, tone: node.tone, icon: node.icon, value: node.value };
}

export function publicQuestion(question: Question, lang: Lang): OpenQuestion {
  const { category, prompt, choices, diagram, kind, scoreMultiplier, choiceImages } = translate(question, lang);
  return {
    no: question.no, category, prompt, choices: choices.map(({key,text}) => ({key,text})),kind,scoreMultiplier,choiceImages,
    diagram: diagram && {
      type: diagram.type, title: '', nodes: diagram.nodes.map(hideNode),
      center: diagram.center && hideNode(diagram.center), footer: diagram.footer && hideNode(diagram.footer),
    },
  };
}

export function counts(answers: Answer[]) {
  const result = { A: 0, B: 0, C: 0 };
  for (const answer of answers) if (KEYS.includes(answer.choice)) result[answer.choice]++;
  return result;
}

export function rankings(players: Player[], answers: Answer[], questions: Question[], revealed: number[], voided: number[], upto: number) {
  const valid = new Set(revealed.filter(q => q <= upto && !voided.includes(q)));
  const totals = new Map(players.map(p => [p.userId, { userId: p.userId, name: p.displayName, points: 0, correct: 0, timeMs: 0 }]));
  const fast: Omit<Fast, 'pos'>[] = [];
  for (const answer of answers) {
    const question = questions[answer.qIndex - 1];
    if (!valid.has(answer.qIndex) || question?.answer !== answer.choice || !question || scoreMultiplier(question) === 0) continue;
    const p = totals.get(answer.userId);
    if (!p) continue;
    p.correct++;
    p.points += scoreQuestion(question,true,answer.elapsedMs);
    p.timeMs += answer.elapsedMs;
    if (answer.qIndex === upto) fast.push({ userId: p.userId, name: p.name, elapsedMs: answer.elapsedMs });
  }
  const byName = (a: {name: string; userId: string}, b: {name: string; userId: string}) =>
    a.name.localeCompare(b.name, 'ja') || a.userId.localeCompare(b.userId);
  const rows = [...totals.values()].sort((a,b) => b.points - a.points || a.timeMs - b.timeMs || byName(a,b));
  const ordered: Standing[] = [];
  for (const [index, row] of rows.entries()) {
    const prev = ordered[index - 1];
    ordered.push({ ...row, pos: prev?.points === row.points && prev.timeMs === row.timeMs ? prev.pos : index + 1, move: 0, lastChanceMove: 0 });
  }
  const speed: Fast[] = [];
  fast.sort((a,b) => a.elapsedMs - b.elapsedMs || byName(a,b)).forEach((row,index) => {
    const prev = speed[index - 1];
    speed.push({ ...row, pos: prev?.elapsedMs === row.elapsedMs ? prev.pos : index + 1 });
  });
  return { ordered, speed };
}

export function teamRankings(players: Player[], members: TeamMember[], standings: Standing[]): TeamStanding[] {
  const teamByUser = new Map(members.map(member => [member.userId,member.team]));
  const standingByUser = new Map(standings.map(row => [row.userId,row]));
  const rows = TEAMS.map(team => {
    const people = players.filter(player => teamByUser.get(player.userId) === team);
    const points = people.reduce((total,player) => total + (standingByUser.get(player.userId)?.points ?? 0),0);
    const correct = people.reduce((total,player) => total + (standingByUser.get(player.userId)?.correct ?? 0),0);
    const timeMs = people.reduce((total,player) => total + (standingByUser.get(player.userId)?.timeMs ?? 0),0);
    return {team,pos:0,memberCount:people.length,points,averagePoints:people.length ? points / people.length : 0,correct,timeMs};
  });
  rows.sort((a,b) => b.averagePoints - a.averagePoints || b.correct - a.correct || a.timeMs - b.timeMs);
  return rows.map((row,index) => ({...row,pos:index + 1}));
}

export function isQuizMode(value: unknown): value is QuizState['mode'] {
  return QUIZ_MODES.some(mode => mode === value);
}
