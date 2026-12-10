import assert from 'node:assert/strict';
import { test } from 'node:test';
import { seedQuestions } from '../data/questions.js';
import { strings } from '../apps/web/src/i18n.js';
import { translate } from '../packages/quiz-core/src/engine.js';
import { BLANK, KEYS, LANGS } from '../packages/quiz-core/src/types.js';
import type { Lang, LocalizedQuestion } from '../packages/quiz-core/src/types.js';

const direct = (question: typeof seedQuestions[number], lang: Lang): LocalizedQuestion | undefined =>
  lang === 'ja' ? question : question.i18n?.[lang] as LocalizedQuestion | undefined;
const fields: (keyof LocalizedQuestion)[] = [
  'category','prompt','choices','explanation','source','related',
];
const placeholders = (value: string) => value.split(BLANK).length - 1;
const tokens = (value: string) => [...value.matchAll(/\{(\w+)\}/g)].map(match => match[1]).sort();

test('every seeded question has complete direct translations for all five locales', () => {
  for (const [questionIndex,question] of seedQuestions.entries()) {
    for (const lang of LANGS) {
      const localized = direct(question,lang);
      assert.ok(localized,`Q${questionIndex + 1} is missing ${lang}`);
      for (const field of fields) assert.ok(localized[field] !== undefined,
        `Q${questionIndex + 1} ${lang} is missing ${field}`);
      if (!localized.prompt || !localized.choices || !localized.explanation || !localized.source) {
        throw new Error(`Q${questionIndex + 1} ${lang} is incomplete`);
      }
      assert.equal(localized.prompt.trim().length > 0,true);
      assert.equal(placeholders(localized.prompt),1,`Q${questionIndex + 1} ${lang} placeholder`);
      assert.equal(localized.choices.length,3);
      assert.deepEqual(localized.choices.map(choice => choice.key),KEYS);
      assert.ok(localized.choices.every(choice => choice.text.trim()));
      assert.ok(localized.explanation.oneLine.trim());
      assert.ok(localized.explanation.why.trim());
      assert.ok(localized.source.trim());
      assert.equal(localized.diagram?.nodes.length,question.diagram?.nodes.length);
      assert.equal(localized.choiceImages ? Object.keys(localized.choiceImages).length : 0,
        question.choiceImages ? Object.keys(question.choiceImages).length : 0);
      assert.equal(localized.revealImages?.length,question.revealImages?.length);
      for (const image of Object.values(localized.choiceImages ?? {})) {
        assert.ok(image?.alt.trim(),`Q${questionIndex + 1} ${lang} choice image alt`);
        assert.ok(image?.caption?.trim(),`Q${questionIndex + 1} ${lang} choice image caption`);
      }
      for (const image of localized.revealImages ?? []) {
        assert.ok(image.alt.trim());
        assert.ok(image.caption?.trim());
      }
      const rendered = translate(question,lang);
      for (const field of fields) assert.deepEqual(rendered[field],localized[field],
        `Q${questionIndex + 1} ${lang} rendered ${field}`);
      for (const field of ['diagram','citations','choiceImages','revealImages'] as const) {
        assert.deepEqual(rendered[field],localized[field],
          `Q${questionIndex + 1} ${lang} rendered ${field}`);
      }
      if (lang !== 'ja') {
        assert.notEqual(localized.prompt,question.prompt,`Q${questionIndex + 1} ${lang} fell back to Japanese prompt`);
        assert.notEqual(localized.explanation.oneLine,question.explanation.oneLine,
          `Q${questionIndex + 1} ${lang} fell back to Japanese summary`);
        assert.notEqual(localized.explanation.why,question.explanation.why,
          `Q${questionIndex + 1} ${lang} fell back to Japanese explanation`);
      }
    }
  }
});

test('non-Japanese translations do not contain Japanese kana', () => {
  const kana = /[\p{Script=Hiragana}\p{Script=Katakana}]/u;
  for (const question of seedQuestions) {
    for (const lang of LANGS.filter(value => value !== 'ja')) {
      const localized = direct(question,lang)!;
      const text = [
        localized.category,localized.prompt,...localized.choices.map(choice => choice.text),
        localized.explanation.oneLine,localized.explanation.why,localized.diagram?.description,
        ...Object.values(localized.choiceImages ?? {}).flatMap(image => image ? [image.alt,image.caption ?? ''] : []),
        ...(localized.revealImages ?? []).flatMap(image => [image.alt,image.caption ?? '']),
      ].filter(Boolean).join('\n');
      assert.equal(kana.test(text),false,`Q${question.no} ${lang} contains Japanese kana`);
    }
  }
});

test('UI translations have five values and identical interpolation tokens', () => {
  for (const [key,values] of Object.entries(strings)) {
    assert.equal(values.length,LANGS.length,`${key} locale count`);
    assert.ok(values.every(value => value.trim()),`${key} has an empty translation`);
    const expected = tokens(values[0]);
    for (const [index,value] of values.entries()) {
      assert.deepEqual(tokens(value),expected,`${key} ${LANGS[index]} token mismatch`);
    }
  }
});
