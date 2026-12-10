import { z } from 'zod';
import { BLANK, DIAGRAM_ICONS, DIAGRAM_TYPES, KEYS } from './types.js';
import { RuleError } from './engine.js';
import type { Question } from './types.js';

const text = (max: number) => z.string().trim().min(1).max(max);
const prompt = text(400).refine(value => value.split(BLANK).length === 2, 'missing_or_duplicate_blank');
const choices = z.array(z.object({ key: z.enum(KEYS), text: text(120) })).length(3)
  .refine(items => new Set(items.map(item => item.key)).size === 3);
const explanation = z.object({ oneLine: text(300), why: text(600), filled: text(120).optional() });
const image = z.object({
  src:z.string().max(512).refine(value => /^\/assets\/[a-z0-9_./-]+$/i.test(value),'invalid_asset_path'),
  alt:text(240), caption:text(240).optional(),
});
const choiceImages = z.object({A:image.optional(),B:image.optional(),C:image.optional()});
const node = z.object({ label: text(120), sub: text(160).optional(), hidden: z.boolean().optional(),
  tone: z.enum(['indigo','purple','teal','blue','green','red','slate','amber']).optional(), icon:z.enum(DIAGRAM_ICONS).optional(),
  value: z.number().min(0).max(100).optional() });
const diagram = z.object({
  type: z.enum(DIAGRAM_TYPES), title: text(120), description: text(600).optional(),
  center: node.optional(), nodes: z.array(node).min(1).max(6), footer: node.optional(),
});
const citation = z.object({ label: text(100), url: z.string().max(512).url().refine(value => {
  const url = new URL(value);
  return url.protocol === 'https:' && !url.username && !url.password;
}) });
const related = z.array(z.object({
  title: text(160), stage: text(80), timing: text(120), summary: text(400), start: text(260),
  links: z.array(citation).max(4),
})).max(4);
const language = z.object({ category: text(80), prompt, choices, explanation, source: text(200), citations:z.array(citation).max(4).optional(),
  diagram: diagram.optional(), related,
  kind:z.enum(['standard','icebreaker']).optional(),scoreMultiplier:z.number().int().min(0).max(10).optional(),
  choiceImages:choiceImages.optional(),revealImages:z.array(image).max(4).optional() });
const translation = language.partial();
const question = language.extend({ no: z.number().int().positive(), answer: z.enum(KEYS),
  i18n: z.object({ en: translation.optional(), ko: translation.optional(), 'zh-Hant': translation.optional(), 'zh-Hans': translation.optional() }).optional() });
const bank = z.object({ questions: z.array(question).min(1).max(30) });

export function parseBank(value: unknown): Question[] {
  const result = bank.safeParse(value);
  if (!result.success) throw new RuleError(422, `invalid_bank:${result.error.issues[0]?.path.join('.') ?? 'questions'}`);
  return result.data.questions.map((q, index) => ({ ...q, no: index + 1 }));
}
