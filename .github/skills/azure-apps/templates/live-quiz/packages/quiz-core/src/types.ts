export const LANGS = ['ja', 'en', 'ko', 'zh-Hant', 'zh-Hans'] as const;
export type Lang = (typeof LANGS)[number];
export const KEYS = ['A', 'B', 'C'] as const;
export type Key = (typeof KEYS)[number];
export const TEAMS = ['red', 'green', 'blue'] as const;
export type Team = (typeof TEAMS)[number];
export const QUIZ_MODES = ['individual', 'teams'] as const;
export type QuizMode = (typeof QUIZ_MODES)[number];
export const BLANK = '【■■■■■】';
export const TITLES: Record<Lang, string> = {
  ja: '${APP_DISPLAY_NAME}', en: '${APP_DISPLAY_NAME}', ko: '${APP_DISPLAY_NAME}',
  'zh-Hant': '${APP_DISPLAY_NAME}', 'zh-Hans': '${APP_DISPLAY_NAME}',
};

export const DIAGRAM_TYPES = ['pillars','flow','hub','roles','bars','row','cycle','stack','fork'] as const;
export type DiagramType = (typeof DIAGRAM_TYPES)[number];
export const DIAGRAM_ICONS = ['person','spark','shield','book','group','target','clock','message','briefcase','search','layers','globe',
  'plug','tools','bell','filter','check','dismiss','chip','cloud','database','code','app','branch','image','tag','play'] as const;
export type DiagramIcon = (typeof DIAGRAM_ICONS)[number];
export type Tone = 'indigo' | 'purple' | 'teal' | 'blue' | 'green' | 'red' | 'slate' | 'amber';
export interface Node { label: string; sub?: string; tone?: Tone; icon?: DiagramIcon; hidden?: boolean; value?: number }
export interface Diagram {
  type: DiagramType; title: string; description?: string; center?: Node; nodes: Node[]; footer?: Node;
}
export interface Choice { key: Key; text: string }
export interface Citation { label: string; url: string }
export interface QuestionImage { src: string; alt: string; caption?: string }
export interface EncryptedOpenQuestion {
  no: number; iv: string; ciphertext: string;
}
export interface QuestionPack {
  version: 1; quizId: string; cacheId: string; lang: Lang; expiresAt: number;
  algorithm: 'AES-GCM'; questions: EncryptedOpenQuestion[]; resources: string[];
}
export interface Related {
  title: string; stage: string; timing: string; summary: string; start: string;
  links: Citation[];
}
export interface LocalizedQuestion {
  category: string; prompt: string; choices: Choice[];
  explanation: { oneLine: string; why: string; filled?: string };
  source: string; citations?: Citation[]; diagram?: Diagram; related: Related[];
  kind?: 'standard' | 'icebreaker'; scoreMultiplier?: number;
  choiceImages?: Partial<Record<Key, QuestionImage>>; revealImages?: QuestionImage[];
}
export interface Question extends LocalizedQuestion {
  no: number; answer: Key; i18n?: Partial<Record<Exclude<Lang, 'ja'>, Partial<LocalizedQuestion>>>;
}
export type Phase = 'lobby' | 'countdown' | 'open' | 'closed' | 'reveal' | 'ranking' | 'final' | 'ended';
export const ACTIONS = ['start','close','reveal','ranking','next','final-next','auto-final','pause','resume','void','end'] as const;
export type Action = (typeof ACTIONS)[number];
export interface Identity { id: string; name: string; email: string; roles: string[]; login?: string }
export interface AdminInvitation { email: string; status: 'pending' | 'active' | 'revoked'; invitedAt: number }
export interface QuizState {
  quizId: string; phase: Phase; version: number; qIndex: number; qTotal: number;
  mode: QuizMode;
  phaseAt: number; dueAt: number | null; openedAt: number | null; deadline: number | null;
  pausedAt: number | null; pausedTotal: number; remainMs: number | null;
  finalStep: number; autoFinal: boolean; revealed: number[]; voided: number[];
  controller: string; endedAt: number | null;
}
export interface Player { userId: string; displayName: string; email: string; joinedAt: number }
export interface TeamMember { userId: string; team: Team }
export interface Answer { userId: string; qIndex: number; choice: Key; elapsedMs: number; receivedAt: number }
export interface Standing {
  userId: string; name: string; pos: number; points: number; correct: number; timeMs: number; move: number;
  lastChanceMove: number;
}
export interface Fast { userId: string; name: string; pos: number; elapsedMs: number }
export interface TeamStanding {
  team: Team; pos: number; memberCount: number; points: number; averagePoints: number; correct: number; timeMs: number;
}
export type PublicStanding = Omit<Standing, 'userId'> & { team?: Team };
export type PublicFast = Omit<Fast, 'userId'> & { team?: Team };
export interface Board {
  version: number; top: PublicStanding[]; mine?: PublicStanding;
  fast: PublicFast[]; myFast?: PublicFast;
  podium: PublicStanding[]; leaderGap: number; myGap?: number; possiblePoints: number;
  mode: QuizMode; myTeam?: Team; teams: TeamStanding[];
}
export interface Detail {
  no: number; choice: Key; text: string; receivedAt: number; elapsedMs: number;
  correct: boolean | null; points: number | null; voided: boolean;
}
export interface ResultRow extends Standing { email: string; team?: Team; answers: Detail[] }
export interface Results {
  quizId: string; version: number; phase: Phase; qTotal: number; recordedAt: number; rows: ResultRow[];
  mode?: QuizMode; teams?: TeamStanding[];
}
export interface ArchivedRun { quizId: string; endedAt: number }
export interface Live {
  playerCount: number; answerCount: number; counts: Record<Key, number>;
  players: string[]; missing: string[]; teamCounts?: Record<Team, number>;
  teamPlayers?: Record<Team, string[]>;
}
export interface LogEntry { at: number; actor: string; action: string; qIndex: number }
export interface OpenQuestion {
  no: number; category: string; prompt: string; choices: Choice[]; diagram?: Diagram;
  kind?: 'standard' | 'icebreaker'; scoreMultiplier?: number; choiceImages?: Partial<Record<Key, QuestionImage>>;
}
export interface RevealedQuestion extends OpenQuestion {
  answer: Key; explanation: LocalizedQuestion['explanation']; source: string; citations?: Citation[]; related: Related[];
  counts: Record<Key, number>; revealImages?: QuestionImage[];
}
export interface ReviewedQuestion extends Omit<RevealedQuestion, 'counts'> { voided: boolean }
export interface PublicState {
  quizId: string; title: string; phase: Phase; version: number; qIndex: number; qTotal: number;
  mode: QuizMode; myTeam?: Team; teamCounts?: Record<Team, number>;
  prepared: boolean; resetting?: true; cacheId?: string; cacheKey?: string;
  phaseAt: number; openedAt: number | null; deadline: number | null; dueAt: number | null;
  remainMs: number | null; paused: boolean; pausedTotal: number; finalStep: number; autoFinal: boolean;
  playerCount: number; answerCount: number; serverTime: number; voided: boolean;
  category?: string; question?: OpenQuestion; revealedQuestion?: RevealedQuestion;
}
export function isLang(value: unknown): value is Lang { return LANGS.some(lang => lang === value); }
export function isKey(value: unknown): value is Key { return KEYS.some(key => key === value); }
