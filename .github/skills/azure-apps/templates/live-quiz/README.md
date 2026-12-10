# ${APP_DISPLAY_NAME}

An Entra-protected live quiz generated from the `azure-apps` skill's `live-quiz` template. It supports individual and balanced Red / Green / Blue team modes, real-time progress, encrypted browser-first question packs, presenter controls, CSV results, review, and recovery after reconnects.

## Local validation

```powershell
npm install
npm run build
npm test
npx playwright install chromium
npm run test:e2e
npm run test:load
```

The local server serves only loopback development identities:

```powershell
npm run start:local
```

Open `http://127.0.0.1:4100/?localUser=player-1` for a participant or `http://127.0.0.1:4100/manage/control?localUser=admin-1` for control.

## Deployment

The generated `.env` is ignored by Git and contains the actual Azure selection, primary administrator, and allowed tenant/domain mapping. Keep it local.

```powershell
.\scripts\auth_helper.ps1 Login `
  -Account "<approved Azure deployment account>" `
  -Tenant "<tenant-id>" `
  -Subscription "<subscription-id>"
.\scripts\auth_helper.ps1 Status
.\scripts\deploy.ps1 -WhatIf
.\scripts\deploy.ps1 -Confirm:$false
```

The deployment script creates or updates only the approved Resource Group, verifies Policy-sensitive Azure resources, deploys the package, checks protected APIs, and requires a healthy `/healthz`.

Use `.\scripts\event_capacity.ps1 Warm` before an event and `.\scripts\event_capacity.ps1 Idle` afterward. Run `.\scripts\uat_preflight.ps1` to verify the deployed service and obtain the administrator, presenter, and participant URLs.

## Replace the sample bank

`data/questions.ts` intentionally contains ten fictional Azure learning questions. Replace it with the reviewed question bank for `${QUIZ_THEME}`. Every language must provide a prompt, three choices, explanation, source, and optional diagram. Keep correct answers, explanations, and reveal images private until reveal; do not put participant or event-specific data in the template.

## Privacy and operations

- `/api/*` responses are never stored by the Service Worker.
- IndexedDB stores encrypted question packs, not access tokens, identities, answers, correct answers, explanations, or future plaintext questions.
- Answers and results remain in private Blob storage.
- The server remains authoritative for time, answer receipt, scoring, ranking, and control actions.
- Resource Group contents and local `.env` values are deployment-specific and must not be pushed to a public repository.
- The last question hides individual, fastest-answer, podium, team standings, and score-gap data until final results begin. Team-mode ranking rows show each player's team.
