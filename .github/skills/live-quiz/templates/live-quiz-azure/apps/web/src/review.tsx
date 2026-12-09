import { useEffect, useState } from 'react';
import { BLANK } from '../../../packages/quiz-core/src/types.js';
import type { Lang, ReviewedQuestion } from '../../../packages/quiz-core/src/types.js';
import type { Api } from './api.js';
import { errorText } from './admin.js';
import type { T } from './i18n.js';
import { QuestionExplanation, RelatedAnnouncements, resolvedAnswer } from './screens.js';

const COWORK = 'https://copilot.cloud.microsoft/cowork';

export function QuizReview({api,quizId,lang,t}: {api: Api; quizId: string; lang: Lang; t: T}) {
  const [questions,setQuestions] = useState<ReviewedQuestion[]>();
  const [error,setError] = useState<unknown>();
  const [copy,setCopy] = useState<'done' | 'failed'>();
  const [retry,setRetry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    void api.get<{questions: ReviewedQuestion[]}>(`/quiz/current/review?quizId=${quizId}&lang=${lang}`,controller.signal).then(result => {
      if (!controller.signal.aborted) setQuestions(result.questions);
    }, error => { if (!controller.signal.aborted) setError(error); });
    return () => controller.abort();
  },[api,quizId,lang,retry]);

  const copyPrompt = async (items: ReviewedQuestion[]) => {
    const details = items.map(question => [
      `## ${t('question',{n:question.no})} · ${question.category}`,
      question.prompt,
      `${t('answerLabel')}: ${resolvedAnswer(question)}`,
      `${t('why')}: ${question.explanation.oneLine} ${question.explanation.why}`,
      ...(question.diagram?.description ? [question.diagram.description] : []),
      `${t('source')}: ${question.source}`,
      ...[...new Map([...(question.citations ?? []),...question.related.flatMap(item => item.links)]
        .map(link => [link.url,link])).values()].map(link => `${link.label}: ${link.url}`),
    ].join('\n'));
    try { await navigator.clipboard.writeText([t('studyPrompt'),...details].join('\n\n')); setCopy('done'); }
    catch { setCopy('failed'); }
  };

  return <section className="stack" aria-labelledby="review-title">
    <div className="panel stack review-intro">
      <h2 id="review-title" tabIndex={-1}>{t('reviewTitle')}</h2>
      <p className="quiet">{t('coworkHint')}</p>
      <div className="actions">
        <button type="button" className="primary" disabled={!questions?.length} onClick={() => questions && void copyPrompt(questions)}>{t('copyPrompt')}</button>
        <a className="button" href={COWORK} target="_blank" rel="noopener noreferrer">{t('openCowork')}<span className="sr-only"> ({t('newTab')})</span></a>
      </div>
      {copy === 'done' && <p role="status">{t('promptCopied')}</p>}
      {copy === 'failed' && <p role="alert" className="error">{t('error')}</p>}
      {error ? <div><p role="alert" className="error">{errorText(t,error)}</p>
        <button type="button" onClick={() => {setError(undefined);setRetry(n => n + 1);}}>{t('reload')}</button></div> :
        !questions && <p role="status">{t('loading')}</p>}
    </div>
    {questions?.map(question => {
      const answer = resolvedAnswer(question);
      return <article className="panel review-question" key={question.no} aria-labelledby={`review-q${question.no}`}>
        <p className="eyebrow">{question.category}</p>
        <h3 id={`review-q${question.no}`}>{t('question',{n:question.no})}</h3>
        <p>{question.prompt.replace(BLANK,() => question.explanation.filled ?? answer)}</p>
        <p className="answer-text"><strong>{t('answerLabel')}: {answer}</strong></p>
        {question.voided && <p className="pill bonus">{t('voided')}</p>}
        <QuestionExplanation t={t} question={question} summaryHeading="h4" />
        <RelatedAnnouncements t={t} items={question.related} heading="h4" />
      </article>;
    })}
  </section>;
}
