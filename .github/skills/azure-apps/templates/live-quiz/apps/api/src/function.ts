import { app } from '@azure/functions';
import type { HttpRequest } from '@azure/functions';
import { createApp, production, responseStream } from './index.js';
import type { AggregateEvent } from './quiz.js';

app.setup({enableHttpStream:true});

let service: ReturnType<typeof createApp> | undefined;
const live = () => service ??= createApp(production());

const responseInput = (request: HttpRequest, outbox?: {events:AggregateEvent[];stateChanged:boolean}) => ({
  method:request.method,url:request.url,headers:request.headers,body:request.body,outbox,
});
const responseOutput = (response: Response) => ({
  status:response.status,headers:Object.fromEntries(response.headers),body:responseStream(response.body),
});

app.http('web', {
  route:'{*path}',
  methods:['GET','HEAD','POST','PUT'],
  authLevel:'anonymous',
  handler:async request => {
    const outbox = {events:[] as AggregateEvent[],stateChanged:false};
    const response = await live().handle(responseInput(request,outbox));
    if (outbox.stateChanged) {
      const message = await live().stateMessage();
      await live().publish(message);
    }
    return responseOutput(response);
  },
});

app.timer('quizClock', {
  schedule:'* * * * * *',
  useMonitor:false,
  handler:async () => {
    const before = (await live().game.state())?.version;
    await live().game.tick();
    const after = await live().game.state();
    if (after && after.version !== before) {
      const message = await live().stateMessage();
      await live().publish(message);
    }
  },
});

app.storageQueue('aggregateProgress',{
  queueName:process.env.AGGREGATE_QUEUE ?? 'answer-events',
  connection:'QuizStorage',
  handler:async message => {
    const decoded = typeof message === 'string' ? JSON.parse(message) as unknown : message;
    if (!decoded || typeof decoded !== 'object' || !('kind' in decoded) || !('quizId' in decoded) || !('qIndex' in decoded) ||
        (decoded.kind !== 'join' && decoded.kind !== 'answer') || typeof decoded.quizId !== 'string' ||
        typeof decoded.qIndex !== 'number') throw new TypeError('invalid_aggregate_event');
    const progress = await live().progressMessage(decoded as AggregateEvent);
    await live().publish(progress);
  },
});
