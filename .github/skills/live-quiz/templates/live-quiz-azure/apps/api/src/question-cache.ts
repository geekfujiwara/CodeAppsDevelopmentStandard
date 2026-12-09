import { createCipheriv, createHash, createHmac, randomBytes } from 'node:crypto';
import type { Lang, OpenQuestion, QuestionPack } from '../../../packages/quiz-core/src/types.js';

export function cacheIdentifier(quizId: string, snapshotPath: string) {
  return createHash('sha256').update(`${quizId}:${snapshotPath}`).digest('base64url').slice(0,24);
}

export function questionCacheKey(secret: string, cacheId: string, lang: Lang, no: number) {
  return createHmac('sha256',Buffer.from(secret,'base64url'))
    .update(`${cacheId}:${lang}:${no}`).digest('base64url');
}

export function encryptQuestionPack(
  quizId: string, cacheId: string, lang: Lang, expiresAt: number, secret: string,
  questions: OpenQuestion[],
): QuestionPack {
  return {
    version:1,quizId,cacheId,lang,expiresAt,algorithm:'AES-GCM',
    resources:[...new Set(questions.flatMap(question =>
      Object.values(question.choiceImages ?? {}).flatMap(image => image ? [image.src] : [])))],
    questions:questions.map(question => {
      const key = Buffer.from(questionCacheKey(secret,cacheId,lang,question.no),'base64url');
      const iv = randomBytes(12);
      const cipher = createCipheriv('aes-256-gcm',key,iv);
      const payload = Buffer.from(JSON.stringify(question),'utf8');
      const ciphertext = Buffer.concat([cipher.update(payload),cipher.final(),cipher.getAuthTag()]);
      return {no:question.no,iv:iv.toString('base64url'),ciphertext:ciphertext.toString('base64url')};
    }),
  };
}
