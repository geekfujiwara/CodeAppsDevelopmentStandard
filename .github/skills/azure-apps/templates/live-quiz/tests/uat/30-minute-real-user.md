# 30-minute real-user UAT

Run this on the generated deployment with at least three distinct work accounts. Use the URLs printed by `scripts/uat_preflight.ps1`.

1. Confirm `/healthz`, SignalR mode, protected API responses, and Always Ready capacity with:
   `.\scripts\uat_preflight.ps1 -ExpectedAlwaysReadyInstances 0`
2. Open the administrator and presentation pages.
3. Open participant pages in separate browser profiles or devices.
4. Join the lobby and verify balanced Red / Green / Blue teams after switching to team mode.
5. Start the quiz and answer one question with each participant.
6. Pause and resume once; confirm remaining time and duplicate-answer rejection.
7. Close and reveal the question; confirm the correct answer and explanation.
8. Continue through the final question and reveal the team results.
9. End the quiz, open review, and download the JSON/CSV result.
10. Run the replay flow to create a clean lobby without deleting the completed run.
11. Switch the deployment to Idle after the event and record the health result.

Pass only after the participant, administrator, and presentation views remain consistent after one tab reconnect and one full page reload.
