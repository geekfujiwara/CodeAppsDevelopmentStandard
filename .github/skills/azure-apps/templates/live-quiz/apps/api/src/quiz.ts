import { randomBytes, randomUUID } from 'node:crypto';
import { seedQuestions, withLearningMaterials } from '../../../data/questions.js';
import { advance, answerTime, counts, initialState, publicQuestion, rankings, RuleError, scoreQuestion,
  teamRankings, translate } from '../../../packages/quiz-core/src/engine.js';
import { TEAMS, TITLES } from '../../../packages/quiz-core/src/types.js';
import { cacheIdentifier, encryptQuestionPack, questionCacheKey } from './question-cache.js';
import { parseBank } from '../../../packages/quiz-core/src/validation.js';
import type { Action, Answer, ArchivedRun, Board, Identity, Key, Lang, Live, LogEntry, Player, PublicState, Question,
  QuestionPack, QuizMode, QuizState, Results, ReviewedQuestion, Team, TeamMember } from '../../../packages/quiz-core/src/types.js';
import { Ledger, restrictAnswerRate } from './ledger.js';
import { conflict, CURRENT } from './storage.js';
import type { RecordValue, Store } from './storage.js';

interface Current { state: QuizState | null; questions?: string; cacheSecret?: string; log: LogEntry[]; result?: string; expiresAt?: number; resetting?: true }
export interface AggregateEvent { kind: 'join' | 'answer'; quizId: string; qIndex: number }
export interface Progress {
  quizId: string; qIndex: number; playerCount: number; answerCount: number;
  counts: Record<Key, number>; playerIds: string[]; answered: string[]; teamCounts: Record<Team, number>; updatedAt: number;
}
type Bank = {
  questions: Question[]; updatedAt: number; updatedBy: string;
};
const BANK = 'bank/questions.json';
const EMPTY: Current = { state: null, log: [] };
const RUN_TTL_MS = 90 * 86_400_000;
const pathFor = (id: string, suffix: string) => `runs/${id}/${suffix}`;
const runUuid = '[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}';
const archivedResult = new RegExp(`^runs/(${runUuid})/results/final\\.json$`,'i');
const participantFile = new RegExp(`^runs/${runUuid}/(?:players|answers|rate|results|progress|teams)/.+\\.json$`,'i');

type Head = RecordValue<Current>;
type Run = Current & { state: QuizState };
type GameHead = RecordValue<Run>;
type GameView = { head: GameHead; players: Player[]; answers: Answer[]; questions: Question[]; members: TeamMember[]; progress?: Progress };

export class Quiz {
  private initialized?: Promise<void>;
  private lastHead?: Head;
  private previousBank?: RecordValue<Bank>;
  private lastQuestions?: { path: string; questions: Question[] };
  private ledgers?: { quizId: string; roster: Ledger<Player>; answers: Ledger<Answer>; teams: Ledger<TeamMember> };

  constructor(readonly store: Store, private readonly clock: () => number = Date.now) {}

  initialize() {
    return this.initialized ??= this.seed().catch((error: unknown) => {
      this.initialized = undefined;
      throw error;
    });
  }

  private async seed() {
    const seedCurrent = async () => {
      if (await this.store.read(CURRENT)) return;
      try { await this.store.write(CURRENT, EMPTY, '*'); }
      catch (error) { if (!conflict(error)) throw error; }
    };
    await Promise.all([seedCurrent(),this.seedBank()]);
  }

  private async seedBank() {
    for (let attempt = 0; ; attempt++) {
      const current = await this.store.read<Bank>(BANK);
      if (current) return;
      const bank: Bank = { questions:parseBank({questions:seedQuestions}), updatedAt:this.clock(), updatedBy:'Live Quiz' };
      try { await this.store.write(BANK,bank,'*'); return; }
      catch (error) { if (!conflict(error) || attempt >= 4) throw error; }
    }
  }

  async head(): Promise<Head> {
    await this.initialize();
    const head = await this.store.read(CURRENT,this.lastHead);
    if (!head) throw new Error('current_record_missing');
    this.lastHead = head;
    return head;
  }

  private active(head: Head): head is GameHead {
    return Boolean(head.value.state && (head.value.resetting || head.value.expiresAt === undefined || this.clock() < head.value.expiresAt));
  }

  private async requireGame(id?: string, allowReset = false): Promise<GameHead> {
    const head = await this.head();
    if (!this.active(head) || (id && head.value.state.quizId !== id)) throw new RuleError(404,'quiz_not_found');
    if (!allowReset && head.value.resetting) throw new RuleError(409,'reset_in_progress');
    return head;
  }

  private records(id: string) {
    if (this.ledgers?.quizId !== id) this.ledgers = {
      quizId:id, roster:new Ledger<Player>(this.store,pathFor(id,'players/')), answers:new Ledger<Answer>(this.store,pathFor(id,'answers/')),
      teams:new Ledger<TeamMember>(this.store,pathFor(id,'teams/')),
    };
    return this.ledgers;
  }

  private round(id: string, qIndex: number) {
    return new Ledger<Answer>(this.store,pathFor(id,`answers/${qIndex}/`));
  }

  private async snapshot(head: GameHead) {
    const path = head.value.questions;
    if (!path) {
      if (head.value.state.qIndex === 0) return (await this.questionBank()).value.questions;
      throw new Error('question_snapshot_reference_missing');
    }
    if (this.lastQuestions?.path === path) return this.lastQuestions.questions;
    const record = await this.store.read<Question[]>(path);
    if (!record) throw new Error('quiz_snapshot_missing');
    const questions = this.normalizeScoring(record.value.map(withLearningMaterials));
    this.lastQuestions = { path, questions };
    return questions;
  }

  private normalizeScoring(questions: Question[]) {
    return questions.map((question,index) => question.scoreMultiplier !== undefined ? question : {
      ...question,scoreMultiplier:questions.length >= 10 && index === questions.length - 1 ? 10 : 1,
    });
  }

  private async view(head: GameHead, scope: 'round' | 'all', includeQuestions = true): Promise<GameView> {
    const {quizId,qIndex} = head.value.state;
    const {roster,answers,teams} = this.records(quizId);
    const [players, entries, questions, members] = await Promise.all([
      roster.list(),
      scope === 'all' ? answers.list() : qIndex ? answers.list(pathFor(quizId,`answers/${qIndex}/`)) : [],
      includeQuestions ? this.snapshot(head) : [],
      teams.list(),
    ]);
    return {head,players,answers:entries,questions,members};
  }

  private progressPath(id: string, qIndex: number) { return pathFor(id,`progress/${qIndex}.json`); }
  private progressLock(id: string, qIndex: number) { return pathFor(id,`progress/${qIndex}.lock.json`); }

  private async readProgress(head: GameHead) {
    return (await this.store.read<Progress>(this.progressPath(head.value.state.quizId,head.value.state.qIndex)))?.value;
  }

  async aggregate(event: AggregateEvent) {
    const head = await this.requireGame(event.quizId);
    const state = head.value.state;
    const qIndex = event.kind === 'join' ? state.qIndex : event.qIndex;
    if (qIndex > state.qIndex) return { changed:false };
    return this.store.withNamedWriter(this.progressLock(event.quizId,qIndex),async () => {
      const path = this.progressPath(event.quizId,qIndex);
      const previous = await this.store.read<Progress>(path);
      const {roster,answers,teams} = this.records(event.quizId);
      const [players,rows,members] = await Promise.all([
        roster.list(), qIndex > 0 ? answers.list(pathFor(event.quizId,`answers/${qIndex}/`)) : Promise.resolve([]),
        teams.list(),
      ]);
      const teamCounts = Object.fromEntries(TEAMS.map(team =>
        [team,members.filter(member => member.team === team).length])) as Record<Team, number>;
      const progress: Progress = {
        quizId:event.quizId,qIndex,playerCount:players.length,answerCount:rows.length,
        counts:counts(rows),playerIds:players.map(player => player.userId).sort(),
        answered:rows.map(answer => answer.userId).sort(),teamCounts,updatedAt:this.clock(),
      };
      const comparable = (value: Progress) => JSON.stringify({...value,updatedAt:0});
      if (previous && comparable(previous.value) === comparable(progress)) return {changed:false,progress:previous.value};
      const etag = await this.store.write(path,progress,previous?.etag ?? '*');
      return {changed:true,progress,etag};
    });
  }

  async state() {
    const head = await this.head();
    return this.active(head) ? head.value.state : null;
  }

  async log(id: string) { return (await this.requireGame(id)).value.log; }
  async questions(id: string) { return this.snapshot(await this.requireGame(id)); }

  async questionBank() {
    await this.initialize();
    const bank = await this.store.read(BANK,this.previousBank);
    if (!bank) throw new Error('question_bank_missing');
    this.previousBank = bank;
    return bank;
  }

  async editBank(value: unknown, etag: string, actor: Identity) {
    const questions = parseBank(value);
    await this.initialize();
    if (etag === '*') throw new RuleError(412,'bank_conflict');
    const current = await this.questionBank();
    if (current.etag !== etag) throw new RuleError(412,'bank_conflict');
    const bank: Bank = { ...current.value,questions,updatedAt:this.clock(),updatedBy:actor.name };
    try { return { etag:await this.store.write(BANK,bank,etag), value:bank }; }
    catch (error) {
      if (conflict(error)) throw new RuleError(412,'bank_conflict');
      throw error;
    }
  }

  private async newLobby(): Promise<Run> {
    const bank = await this.questionBank();
    const now = this.clock();
    return { state:initialState(randomUUID(),bank.value.questions.length,'',now),cacheSecret:randomBytes(32).toString('base64url'),
      expiresAt:now + RUN_TTL_MS,log:[] };
  }

  private async prepareLobby(run: Run, actor: string): Promise<Run> {
    if (run.questions) return run.cacheSecret ? run : {...run,cacheSecret:randomBytes(32).toString('base64url')};
    const bank = await this.questionBank();
    const questions = pathFor(run.state.quizId,`questions/${randomUUID()}.json`);
    await this.store.write(questions,this.normalizeScoring(bank.value.questions),'*');
    return { ...run,questions,cacheSecret:run.cacheSecret ?? randomBytes(32).toString('base64url'),
      state:{...run.state,qTotal:bank.value.questions.length,controller:actor},
      log:[...run.log,{at:this.clock(),actor,action:'prepare',qIndex:0}] };
  }

  async prepare(actor: Identity) {
    await this.initialize();
    return this.store.withWriter(async lease => {
      const current = await this.head();
      if (current.value.resetting) throw new RuleError(409,'reset_in_progress');
      const existing = this.active(current) && current.value.state.phase !== 'ended';
      if (existing && (current.value.state.phase !== 'lobby' || current.value.questions)) return current.value.state;
      const value = await this.prepareLobby(existing ? current.value : await this.newLobby(),actor.name);
      if (existing) value.state.version++;
      await this.store.write(CURRENT,value,current.etag,lease);
      return value.state;
    });
  }

  private async startLobby(head: Head, run: Run, actor: string, lease?: string) {
    if (run.state.phase !== 'lobby') throw new RuleError(409,'phase_conflict');
    const prepared = await this.prepareLobby(run,actor);
    const state = advance(prepared.state,'start',this.clock(),actor);
    const log = [...prepared.log,{at:state.phaseAt,actor,action:'start',qIndex:state.qIndex}];
    await this.store.write(CURRENT,{...prepared,state,log},head.etag,lease);
    return state;
  }

  async start(actor: Identity) {
    await this.initialize();
    return this.store.withWriter(async lease => {
      const head = await this.head();
      if (head.value.resetting) throw new RuleError(409,'reset_in_progress');
      return this.startLobby(head,this.active(head) ? head.value : await this.newLobby(),actor.name,lease);
    });
  }

  async sync(id: string, version: number, actor: Identity) {
    await this.initialize();
    return this.store.withWriter(async lease => {
      const head = await this.checkVersion(id,version);
      const state = head.value.state;
      if (state.phase !== 'lobby') throw new RuleError(409,'phase_conflict');
      const bank = await this.questionBank();
      const questions = pathFor(id,`questions/${randomUUID()}.json`);
      await this.store.write(questions,bank.value.questions,'*');
      const next = { ...state, version:state.version + 1, qTotal:bank.value.questions.length, controller:actor.name };
      await this.store.write(CURRENT,{ ...head.value, state:next, questions,
        cacheSecret:head.value.cacheSecret ?? randomBytes(32).toString('base64url'),
        log:this.logWith(head,next,'sync',actor.name) },head.etag,lease);
      return next;
    });
  }

  async setMode(id: string, version: number, mode: QuizMode, actor: Identity) {
    await this.initialize();
    return this.store.withWriter(async lease => {
      const head = await this.checkVersion(id,version);
      if (head.value.state.phase !== 'lobby') throw new RuleError(409,'phase_conflict');
      if (mode === 'teams') {
        const players = await this.records(id).roster.list();
        for (const player of players) await this.assignTeam(id,player.userId);
      }
      const state = {...head.value.state,mode,version:head.value.state.version + 1,controller:actor.name};
      await this.store.write(CURRENT,{...head.value,state,log:this.logWith(head,state,`mode:${mode}`,actor.name)},head.etag,lease);
      if (mode === 'teams') await this.aggregate({kind:'join',quizId:id,qIndex:0});
      return state;
    });
  }

  async action(id: string, version: number, action: Action | 'timer', actor?: Identity) {
    await this.initialize();
    return this.store.withWriter(async lease => {
      const current = await this.checkVersion(id,version);
      const run = action === 'end' && current.value.state.phase !== 'ended' ?
        await this.prepareLobby(current.value,actor?.name ?? current.value.state.controller) : current.value;
      const head = {...current,value:run};
      const state = run.state;
      if (action === 'start') return this.startLobby(head,head.value,actor?.name ?? state.controller,lease);
      const next = advance(state,action,this.clock(),actor?.name);
      const recordResult = action === 'reveal' || action === 'void' || action === 'end';
      if ((action === 'reveal' || action === 'end') && state.qIndex > 0) await this.round(id,state.qIndex).seal();
      if ((action === 'reveal' || action === 'end') && state.qIndex > 0) {
        await this.aggregate({kind:'answer',quizId:id,qIndex:state.qIndex});
      }
      if (action === 'end' || (next.phase === 'final' && state.phase !== 'final')) await this.records(id).roster.seal();
      let result = head.value.result;
      if (recordResult) {
        result = pathFor(id,action === 'end' ? 'results/final.json' : `results/v${next.version}-${randomUUID()}.json`);
        const [view,previous] = await Promise.all([
          this.view(head,'all'), action === 'end' ? this.store.read<Results>(result) : undefined,
        ]);
        await this.store.write(result,this.results(view,next),previous?.etag ?? '*');
      }
      const log = this.logWith(head,next,action,actor?.name ?? '${APP_DISPLAY_NAME}');
      await this.store.write(CURRENT,{...head.value, state:next, result, log},head.etag,lease);
      return next;
    });
  }

  async tick() {
    const head = await this.head();
    if (head.value.resetting) return;
    if (!this.active(head)) {
      if (head.value.state) await this.store.withWriter(async lease => {
        const latest = await this.head();
        if (latest.value.state && !this.active(latest)) await this.store.write(CURRENT,EMPTY,latest.etag,lease);
      });
      return;
    }
    const {quizId,version,dueAt} = head.value.state;
    if (dueAt === null || dueAt > this.clock()) return;
    try { await this.action(quizId,version,'timer'); }
    catch (error) {
      if (!(error instanceof RuleError && ['version_conflict','quiz_not_found','state_busy'].includes(error.code))) throw error;
    }
  }

  private logWith(head: Head, state: QuizState, action: string, actor: string): LogEntry[] {
    return [...head.value.log.slice(-199), { at:this.clock(), actor, action, qIndex:state.qIndex }];
  }

  private async checkVersion(id: string, version: number, allowReset = false) {
    const head = await this.requireGame(id,allowReset);
    if (head.value.state.version !== version) throw new RuleError(409,'version_conflict');
    return head;
  }

  async join(user: Identity, expectedQuiz?: string) {
    const current = await this.head();
    if (current.value.resetting) throw new RuleError(409,'reset_in_progress');
    const state = this.active(current) ? current.value.state : await this.store.withWriter(async lease => {
      const head = await this.head();
      if (head.value.resetting) throw new RuleError(409,'reset_in_progress');
      if (this.active(head)) return head.value.state;
      if (expectedQuiz) throw new RuleError(409,'quiz_changed');
      const value = await this.newLobby();
      await this.store.write(CURRENT,value,head.etag,lease);
      return value.state;
    });
    if (expectedQuiz && expectedQuiz !== state.quizId) throw new RuleError(409,'quiz_changed');
    const {roster} = this.records(state.quizId);
    if (state.phase === 'final' || state.phase === 'ended') {
      const previous = await roster.get(user.id);
      const team = await this.myTeam(state.quizId,user.id);
      if (previous) return { ...previous, quizId:state.quizId, team };
      throw new RuleError(409,'joining_closed');
    }
    const team = (state.mode ?? 'individual') === 'teams' ?
      await this.assignTeam(state.quizId,user.id) : undefined;
    const player = await roster.add({ userId:user.id, displayName:user.name, email:user.email, joinedAt:this.clock() },'return','joining_closed');
    return { ...player, quizId:state.quizId, team };
  }

  async myTeam(id: string, userId: string) {
    return (await this.records(id).teams.get(userId))?.team;
  }

  private async assignTeam(id: string, userId: string) {
    const ledger = this.records(id).teams;
    const existing = await ledger.get(userId);
    if (existing) return existing.team;
    const lock = pathFor(id,'teams/assignment.lock.json');
    return this.store.withNamedWriter(lock,async () => {
      const again = await ledger.get(userId);
      if (again) return again.team;
      const members = await ledger.list();
      const team = TEAMS.reduce((selected,candidate) =>
        members.filter(member => member.team === candidate).length <
          members.filter(member => member.team === selected).length ? candidate : selected,TEAMS[0]);
      await ledger.add({userId,team},'return','joining_closed');
      return team;
    });
  }

  async myAnswer(qIndex: number, userId: string) {
    const {value:{state}} = await this.requireGame();
    return this.round(state.quizId,qIndex).get(userId);
  }

  async answer(user: Identity, expectedQuiz: string, qIndex: number, choice: Key, clientMs: number, receivedAt: number) {
    const {value:{state}} = await this.requireGame();
    if (state.quizId !== expectedQuiz) throw new RuleError(409,'quiz_changed');
    const {roster} = this.records(state.quizId);
    if (!await roster.get(user.id)) throw new RuleError(403,'not_joined');
    await restrictAnswerRate(this.store,pathFor(state.quizId,`rate/${user.id}.json`),receivedAt);
    const elapsedMs = answerTime(state,qIndex,receivedAt,clientMs);
    return this.round(state.quizId,qIndex).add({userId:user.id,qIndex,choice,elapsedMs,receivedAt},'reject','answer_closed');
  }

  async frame() {
    const head = await this.head();
    if (!this.active(head)) return null;
    if (head.value.resetting) return {head,players:[],answers:[],questions:[],members:[]};
    const {phase} = head.value.state;
    const progress = await this.readProgress(head);
    if (!progress) return this.view(head,'round',['countdown','open','reveal'].includes(phase));
    const questions = ['countdown','open','reveal'].includes(phase) ? await this.snapshot(head) : [];
    return {head,players:[],answers:[],questions,members:[],progress};
  }

  async cachePack(id: string, lang: Lang) {
    const head = await this.requireGame(id);
    if (!head.value.questions || !head.value.cacheSecret || !head.value.expiresAt) throw new RuleError(409,'question_cache_not_ready');
    const cacheId = cacheIdentifier(head.value.state.quizId,head.value.questions);
    const path = pathFor(id,`cache/${cacheId}-${lang}.json`);
    const existing = await this.store.read<QuestionPack>(path);
    if (existing) return existing;
    const questions = (await this.snapshot(head)).map(question => publicQuestion(question,lang));
    const pack = encryptQuestionPack(id,cacheId,lang,head.value.expiresAt,head.value.cacheSecret,questions);
    try {
      const etag = await this.store.write(path,pack,'*');
      return {value:pack,etag};
    } catch (error) {
      if (!conflict(error)) throw error;
      const winner = await this.store.read<QuestionPack>(path);
      if (!winner) throw error;
      return winner;
    }
  }

  publicState(view: GameView, lang: Lang, compact = false): PublicState {
    const state = view.head.value.state;
    const { quizId, phase, version, qIndex, qTotal, phaseAt, dueAt, openedAt, deadline, remainMs, pausedTotal, finalStep, autoFinal } = state;
    const question = view.questions[qIndex - 1];
    const cacheId = view.head.value.questions && view.head.value.cacheSecret ?
      cacheIdentifier(quizId,view.head.value.questions) : undefined;
    const cacheKey = cacheId && view.head.value.cacheSecret && state.phase === 'open' ?
      questionCacheKey(view.head.value.cacheSecret,cacheId,lang,qIndex) : undefined;
    const projected: PublicState = { quizId, title:TITLES[lang], phase, prepared:Boolean(view.head.value.questions), version, qIndex, qTotal, phaseAt, dueAt, openedAt, deadline,
      mode:state.mode ?? 'individual', remainMs, pausedTotal, paused:state.pausedAt !== null, finalStep, autoFinal,
      playerCount:view.progress?.playerCount ?? view.players.length,
      answerCount:view.progress?.answerCount ?? view.answers.length, serverTime:this.clock(), voided:state.voided.includes(qIndex),
      teamCounts:(state.mode ?? 'individual') === 'teams' ? view.progress?.teamCounts : undefined,cacheId,cacheKey };
    if (view.head.value.resetting) projected.resetting = true;
    if (question && phase === 'countdown') projected.category = translate(question,lang).category;
    if (question && phase === 'open' && !compact) projected.question = publicQuestion(question,lang);
    if (question && phase === 'reveal') {
      projected.revealedQuestion = { ...translate(question,lang), no:qIndex, answer:question.answer,
        counts:view.progress?.counts ?? counts(view.answers) };
    }
    return projected;
  }

  joined(frame: GameView, userId: string) {
    return frame.progress ? frame.progress.playerIds.includes(userId) : frame.players.some(player => player.userId === userId);
  }

  async live(id: string): Promise<Live> {
    const head = await this.requireGame(id);
    const progress = await this.readProgress(head);
    const [players,answers,members] = await Promise.all([
      this.records(id).roster.list(),
      progress ? Promise.resolve([]) : this.round(id,head.value.state.qIndex).list(),
      this.records(id).teams.list(),
    ]);
    const answered = new Set(progress?.answered ?? answers.map(answer => answer.userId));
    const ordered = players.sort((a,b) => a.displayName.localeCompare(b.displayName,'ja'));
    const teams = new Map(members.map(member => [member.userId,member.team]));
    const teamCounts = Object.fromEntries(TEAMS.map(team =>
      [team,ordered.filter(player => teams.get(player.userId) === team).length])) as Record<Team, number>;
    const teamPlayers = Object.fromEntries(TEAMS.map(team =>
      [team,ordered.filter(player => teams.get(player.userId) === team).map(player => player.displayName)])) as Record<Team,string[]>;
    return { playerCount:players.length, answerCount:progress?.answerCount ?? answers.length,
      counts:progress?.counts ?? counts(answers),
      players:ordered.map(player => player.displayName),
      missing:ordered.filter(p => !answered.has(p.userId)).slice(0,40).map(player => player.displayName),
      teamCounts,teamPlayers };
  }

  private table(view: GameView, state: QuizState, upto: number) {
    const at = (q: number) => rankings(view.players,view.answers,view.questions,state.revealed,state.voided,q);
    const {ordered,speed} = at(upto);
    const prior = new Map((upto > 1 ? at(upto - 1).ordered : []).map(row => [row.userId,row.pos]));
    const finalQuestion = view.questions.length;
    const beforeLast = new Map((upto >= finalQuestion ? at(finalQuestion - 1).ordered : []).map(row => [row.userId,row.pos]));
    for (const row of ordered) {
      row.move = (prior.get(row.userId) ?? row.pos) - row.pos;
      row.lastChanceMove = (beforeLast.get(row.userId) ?? row.pos) - row.pos;
    }
    return {ordered,speed,teams:teamRankings(view.players,view.members,ordered)};
  }

  async board(user: Identity, upto?: number): Promise<Board> {
    const view = await this.view(await this.requireGame(),'all');
    const state = view.head.value.state;
    const mode = state.mode ?? 'individual';
    const teamByUser = new Map(view.members.map(member => [member.userId,member.team]));
    const myTeam = teamByUser.get(user.id);
    if (state.qIndex >= state.qTotal && !['final','ended'].includes(state.phase)) {
      return {
        version:state.version,possiblePoints:0,mode,myTeam:mode === 'teams' ? myTeam : undefined,
        teams:[],top:[],fast:[],podium:[],leaderGap:0,
      };
    }
    const scored = state.revealed.at(-1) ?? 0;
    const q = Math.min(upto ?? scored,scored);
    const {ordered,speed,teams} = this.table(view,state,q);
    const mine = ordered.find(row => row.userId === user.id);
    const fast = speed.find(row => row.userId === user.id);
    const clean = <T extends {userId: string}>({userId,...row}: T) => ({
      ...row,team:mode === 'teams' ? teamByUser.get(userId) : undefined,
    });
    const leader = ordered[0]?.points ?? 0;
    const possiblePoints = state.revealed.filter(round => round <= q && !state.voided.includes(round) && view.questions[round - 1])
      .reduce((total,round) => total + scoreQuestion(view.questions[round - 1],true,0),0);
    return { version:state.version, possiblePoints, mode,
      myTeam:mode === 'teams' ? myTeam : undefined,
      teams:mode === 'teams' ? teams : [],
      top:q === 0 && state.phase !== 'ended' ? [] : ordered.slice(0,10).map(clean),
      mine:mine && (q > 0 || state.phase === 'ended') ? clean(mine) : undefined, myFast:fast && clean(fast),
      fast:speed.slice(0,10).map(clean), podium:[1,2,3].flatMap(pos => {
        const row = ordered.find(row => row.pos === pos);
        return row ? [clean(row)] : [];
      }), leaderGap:leader - (ordered[1]?.points ?? leader), myGap:mine && leader - mine.points };
  }

  private results(view: GameView, state: QuizState): Results {
    const {ordered,teams} = this.table(view,state,state.revealed.at(-1) ?? 0);
    const roster = new Map(view.players.map(player => [player.userId,player]));
    const members = new Map(view.members.map(member => [member.userId,member.team]));
    const details = new Map<string,Answer[]>();
    for (const answer of view.answers) {
      const rows = details.get(answer.userId) ?? [];
      rows.push(answer);
      details.set(answer.userId,rows);
    }
    const rows = ordered.map(row => {
      const answers = (details.get(row.userId) ?? []).sort((a,b) => a.qIndex - b.qIndex).map(answer => {
        const question = view.questions[answer.qIndex - 1];
        const correct = state.revealed.includes(answer.qIndex) ? answer.choice === question.answer : null;
        const voided = state.voided.includes(answer.qIndex);
        return { no:answer.qIndex, choice:answer.choice, text:question.choices.find(choice => choice.key === answer.choice)!.text,
          elapsedMs:answer.elapsedMs, receivedAt:answer.receivedAt, correct, voided,
          points:correct === null ? null : scoreQuestion(question,correct && !voided,answer.elapsedMs) };
      });
      return { ...row, email:roster.get(row.userId)!.email, team:members.get(row.userId), answers };
    });
    return { quizId:state.quizId, version:state.version, phase:state.phase, qTotal:state.qTotal, mode:state.mode ?? 'individual',
      recordedAt:this.clock(), rows, teams:(state.mode ?? 'individual') === 'teams' ? teams : undefined };
  }

  async storedResults(id: string): Promise<Results> {
    const head = await this.head();
    if (head.value.resetting) throw new RuleError(409,'reset_in_progress');
    if (this.active(head) && head.value.state.quizId === id && head.value.state.phase !== 'ended') {
      return this.results(await this.view(head,'all'),head.value.state);
    }
    const path = head.value.state?.quizId === id ? head.value.result : pathFor(id,'results/final.json');
    const result = path ? await this.store.read<Results>(path) : undefined;
    if (!result) throw new RuleError(404,'results_not_found');
    return result.value;
  }

  async review(id: string, lang: Lang): Promise<ReviewedQuestion[]> {
    const head = await this.requireGame(id);
    if (head.value.state.phase !== 'ended') throw new RuleError(409,'review_not_ready');
    return (await this.snapshot(head)).map(question => ({
      ...translate(question,lang),no:question.no,answer:question.answer,voided:head.value.state.voided.includes(question.no),
    }));
  }

  async history(): Promise<ArchivedRun[]> {
    if ((await this.head()).value.resetting) throw new RuleError(409,'reset_in_progress');
    const records = await this.store.files('runs/',name => archivedResult.test(name));
    return records.map(file => ({quizId:archivedResult.exec(file.name)![1],endedAt:file.modifiedAt}))
      .sort((a,b) => b.endedAt - a.endedAt || a.quizId.localeCompare(b.quizId));
  }

  async restart(id: string, version: number, action: 'replay' | 'reset', actor: Identity) {
    await this.initialize();
    return this.store.withWriter(async lease => {
      const head = await this.checkVersion(id,version,action === 'reset');
      if (head.value.state.phase !== 'ended') throw new RuleError(409,'phase_conflict');
      const next = await this.newLobby();
      next.state.mode = head.value.state.mode ?? 'individual';
      next.state.controller = actor.name;
      next.log = [{at:this.clock(),actor:actor.name,action,qIndex:0}];
      let tag = head.etag;
      if (action === 'reset') {
        // Keep the result APIs and other writers closed if a deletion is interrupted and must be retried.
        if (!head.value.resetting) tag = await this.store.write(CURRENT,{...head.value,resetting:true},tag,lease);
        const files = await this.store.files('runs/',name => participantFile.test(name));
        await this.store.removeFiles(files.map(file => file.name));
      }
      await this.store.write(CURRENT,next,tag,lease);
      return next.state;
    });
  }
}
