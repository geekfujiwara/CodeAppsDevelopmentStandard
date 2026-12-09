import { resolve } from 'node:path';
import { localConfiguration, startServer } from './index.js';

const port = Number(process.env.PORT ?? 4100);
void startServer(localConfiguration(port,resolve(process.env.QUIZ_LOCAL_DIR ?? '.live-quiz-local'))).then(({close}) => {
  console.info(`Live quiz listening on http://127.0.0.1:${port}`);
  for (const signal of ['SIGINT','SIGTERM']) process.once(signal, () => {
    void close().catch(error => { console.error('shutdown_failed',error); process.exitCode = 1; });
  });
}, error => { console.error('startup_failed',error); process.exitCode = 1; });
