# Logic Apps mail trigger for Foundry-hosted agents

Use this pattern when a mailbox event must invoke a hosted agent without a Teams chat turn.
For an agent-owned user mailbox, prefer the Graph-managed-identity transport below. Keep the
Outlook connector route only for an explicitly approved Shared Mailbox migration source.

## Architecture

```text
Distribution address -> agent mailbox
  -> Logic Apps system MI (Graph delta)
  -> Hosted Agent poll-plan / graph-page Invocations
  -> Dataverse cursor, mail, attachment File mirror and exact reservation
  -> Logic Apps system MI (Graph sendMail)
  -> Hosted Agent accepted / unknown callback
```

The agent owns classification, extraction, Dataverse registration, master matching, validation,
human review and outbound reservation. Logic Apps owns mailbox transport only. Do not duplicate the
mail parser or business policy in Workflow Definition Language.

The older Shared Mailbox connector route remains a migration fallback:

```text
Shared mailbox
  -> Office 365 Outlook connector
  -> Hosted Agent /invocations
  -> queued operations
  -> connector send
  -> delivery callback
```

Do not give ordinary Code App users access to either mailbox. Store body, extracted content and
original attachment in Dataverse so row permissions are the normal viewing path.

## Invocation contracts

### Inbound

```json
{
  "type": "trade_mail_event",
  "mail": "<Office 365 Outlook trigger body>"
}
```

The agent endpoint must:

1. validate the raw event;
2. register the message and attachments idempotently by message/hash;
3. return `ignored` for a message without the configured business key;
4. classify greeting/acknowledgement/no-request mail as `actionRequired=false`;
5. process substantive mail with token-free tools that can register lines, validation, human support
   and reservations;
6. return exact queued outbound operations.

The hosted-agent scaffold exposes this contract through `mail_invocations.py`. Attach a
domain-specific handler to `agent.mail_invocation_handler` during initialization:

```python
class MailHandler:
    async def handle_trade_mail_event(self, mail: dict) -> dict: ...

    async def handle_trade_mail_delivery(self, delivery: dict) -> dict: ...
```

Attach the handler during construction, before `initialize()`, so the capability probe can inspect it.
The handler owns validation and domain tools; the generic scaffold only authenticates and dispatches
the request. `trade_mail_capabilities` must return `implemented=true`, contract
`trade-mail-v1`, and both invocation types. The provisioner calls this non-mutating probe before any
Azure write and refuses to create a workflow when the target is not ready.
The probe uses a separate random session ID so an operator-authenticated session is never reused by
the Logic App managed identity. Probe sessions suppress SkillSync, test and evaluation background
workers and are stopped after the response.

For Graph delta transport, the same handler also implements:

```json
{
  "type": "trade_mail_poll",
  "maxMessages": 5
}
```

and:

```json
{
  "type": "trade_mail_graph_page",
  "poll": "<opaque poll plan returned by the agent>",
  "page": "<Graph delta response>"
}
```

The Agent returns a Graph delta URL and commits `nextLink` / `deltaLink` only after all registrations
on a page succeed. Bootstrap pages advance the cursor without processing historical mail.

### Outbound

Before the connector send:

```json
{
  "type": "trade_mail_delivery",
  "delivery": {
    "operation_key": "trade-mail:<sha256>",
    "outcome": "started",
    "detail": "Exact operation claimed by Logic Apps"
  }
}
```

After a connector success:

```json
{
  "type": "trade_mail_delivery",
  "delivery": {
    "operation_key": "trade-mail:<sha256>",
    "outcome": "accepted",
    "detail": "Shared-mailbox connector returned success"
  }
}
```

After a connector failure or timeout:

```json
{
  "type": "trade_mail_delivery",
  "delivery": {
    "operation_key": "trade-mail:<sha256>",
    "outcome": "failed",
    "detail": "Outcome unknown; do not retry"
  }
}
```

The `started` callback changes queued to unknown/in progress before mail leaves. A connector failure,
timeout or lost callback therefore cannot be retried by replaying the inbound event.

### Hosted Agent response shape

An HTTP action does not always expose the Hosted Agent response as a direct JSON object. Logic Apps
can return `{"$content":"<base64-json>"}` even when the endpoint says `application/json`. In that
shape, `@body('Invoke_hosted_agent')?['queued']` evaluates to `null`, so `For_each` fails before the
claim action runs.

The provisioner emits one expression for both response shapes:

```text
@if(
  contains(body('Invoke_hosted_agent'), '$content'),
  json(base64ToString(body('Invoke_hosted_agent')?['$content']))?['queued'],
  body('Invoke_hosted_agent')?['queued']
)
```

`require_mail_trigger_contract()` checks this expression before it is included in the approved plan
hash, so a future direct-reference regression is rejected even on a dry run.

## Direct-agent Graph transport

Use `scripts/provision_mail_poll.py`. It prepares the recurrence workflow Disabled, grants only the
Foundry Agent Consumer role to its system-assigned identity, and prints the principal ID. Before
`--enable`:

1. create the Exchange service-principal pointer;
2. create a mailbox-only management scope;
3. assign only `Application Mail.Read` and `Application Mail.Send`;
4. run `Test-ServicePrincipalAuthorization` for the target and one unrelated mailbox;
5. require InScope=true for the target roles and InScope=false for the unrelated mailbox;
6. verify the Logic App identity has no broad Entra Graph `Mail.Read`, `Mail.ReadWrite`, or
   `Mail.Send` application grant;
7. enable with the approved plan hash, expected principal ID and `--confirm-mail-rbac verified`.

The Foundry hosted-agent token service is not a substitute for the real mailbox endpoint. If an
Agent Identity or Blueprint token has the wrong audience, no mail roles, or receives `401`, do not
broaden it. Use the regular Logic App Managed Identity for Graph and keep the Hosted Agent
responsible for cursor state, decisions and Dataverse.

`$expand=attachments` is valid on the initial Graph delta request. Do not `$select=contentBytes`
from the base `microsoft.graph.attachment` type; it is a FileAttachment property and the request
is rejected before mailbox authorization can be tested.

The queued attachment object must be Graph-native:

```json
{
  "@odata.type": "#microsoft.graph.fileAttachment",
  "name": "example.pdf",
  "contentType": "application/pdf",
  "contentBytes": "<base64>"
}
```

Keep source hash, size and row identity in the separate operation metadata, not in the Graph
attachment object. Upload a Dataverse File column as `application/octet-stream` with
`x-ms-file-name`; retain the original MIME type in a metadata column. Download it through
`.../{fileColumn}/$value`.

## Outlook connection

Use one Office 365 Outlook API connection and verify:

- the connection status is `Connected`;
- the connection owner has Full Access to the Shared Mailbox;
- the connection owner also has `SendAs` (or connector-supported `SendOnBehalfOf`) on that mailbox;
- the mailbox is a real `SharedMailbox`, not an Office 365 group;
- `folderId` is a real connector-resolved Inbox ID when the display name `Inbox` does not resolve;
- permission replication is complete;
- SendAs, FullAccess and connector consent are revalidated after a new grant.

`FullAccess` proves the read/trigger side only. It does not prove that the send action can submit on
behalf of the mailbox. A `Connected` API connection and a successful trigger are therefore not the
send acceptance test. Require one read-back in the intended recipient Inbox for a synthetic event
that contains the configured business key before enabling production.

Mailbox permission propagation can take time. A trigger history with `ErrorFolderNotFound`,
`Default folder Inbox not found`, or `Default folder Root not found` means transport access is not
ready. Do not call the agent repeatedly and do not interpret the run as a business failure.

## Safety

- Logic Apps is a transport boundary, not an approval boundary.
- Set Outlook and Graph send actions to retry `none`; a 504 can follow a successful send.
- Set the stop variable directly from the send `Failed` / `TimedOut` branches, before and
  independently of the delivery callback. Use sequential concurrency so later sends observe it
  even when the callback itself fails.
- Set the same stop variable when `Claim_exact_operation` fails or times out. A callback with an
  unknown result must not allow the next queued send to proceed.
- Send exactly the recipient, subject and body restored from the persisted operation.
- Greeting, acknowledgement and thank-you-only mail must be registered as evidence with
  `actionRequired=false` and `queued=[]`; assert that the send action is skipped.
- If a domain tool writes a line and binds a master lookup, give the lookup target `Read` plus
  `AppendTo`. Read alone is insufficient for the association even when the master is read-only.
- Do not put bearer tokens, UPNs, mailbox addresses or tenant IDs in the workflow source.
- Resolve all values from `.env` before deployment and keep the real values local.
- Keep the Logic App system-assigned identity on the Foundry project scope with the least role that
  can invoke the agent. Mailbox access is a separate Exchange Application RBAC scope: one MI,
  one mailbox, `Application Mail.Read` + `Application Mail.Send`.
- Set `MAIL_TRIGGER_ENABLED=true` before publishing a mail-only hosted agent. This enables the
  Foundry `invocations` protocol independently of scheduled tasks.

## Deployment

The script uses the repository-wide `standard/scripts/auth_helper.py` cache for both ARM
(`https://management.azure.com/.default`) and Foundry (`https://ai.azure.com/.default`). It does not
spawn `az login` or select a separate active Azure CLI account.

```powershell
python scripts/provision_mail_trigger.py --env .env
# Approve the hash only after reading the complete target and send plan.
python scripts/provision_mail_trigger.py --env .env `
  --expected-hash <PLAN_HASH> --execute `
  --receipt .local/mail-trigger-prepare.json
# The first execute creates the workflow Disabled and verifies RBAC read-back.
python scripts/provision_mail_trigger.py --env .env `
  --expected-hash <PLAN_HASH> --enable `
  --receipt .local/mail-trigger-prepare.json `
  --expected-receipt-hash <RECEIPT_HASH>
```

Read back:

1. API connection `overallStatus=Connected`;
2. prepare phase leaves the Logic App `state=Disabled`;
3. prepare and enable both delete the approved production session while Disabled, so a replacement
   managed identity cannot inherit an old caller-owned session during the approval gap;
4. the prepare receipt binds the Disabled ARM ETag, exact managed identity and role assignment;
5. enable phase rejects any drift and uses `If-Match` before changing to `state=Enabled`;
6. trigger history status is `Skipped (Accepted)` when no new mail exists;
7. a new test mail creates a workflow run;
8. the agent request is an `invocations` call, not a Teams activity;
9. both direct JSON and `$content`-wrapped responses decode to the same `queued[]`;
10. claim, no-retry send and accepted callback all succeed;
11. every intended recipient reads the exact subject/body back from Inbox;
12. the operation moves queued -> unknown/claimed -> executed, never queued -> queued retry;
13. a failed or timed-out send stops later queued messages;
14. a greeting-only message is registered with no queued operation and no outbound reply.

The provisioner registers and waits for the `Microsoft.Logic` resource provider before its first
workflow write. The provider is included in the approved plan hash.

Direct-agent Graph transport uses two writes:

```powershell
python scripts/provision_mail_poll.py --env .env
python scripts/provision_mail_poll.py --env .env `
  --prepare --expected-hash <PLAN_HASH>
# Run Exchange Application RBAC and its in-scope / out-of-scope read-back.
python scripts/provision_mail_poll.py --env .env `
  --enable --expected-hash <PLAN_HASH> `
  --expected-principal-id <LOGIC_APP_PRINCIPAL_ID> `
  --confirm-mail-rbac verified
```

The approval hash covers the workflow definition, Logic App name, subscription, resource group,
location, Outlook API connection, Foundry project scope, allowed invoker roles and agent endpoint.
A change to any cloud target invalidates the hash. Keep the prepare receipt local: its separately
approved receipt hash binds the exact system-assigned principal and role assignment to the enable
phase. If Azure reports that the grant already exists, the prepare phase resolves and records the
actual assignment resource ID before it can issue a receipt.
On every agent republish, the publisher validates the new `trade-mail-v1` contract and recycles
only capability-probe sessions. After a full M365 publish has restored access boundaries, it
provisions a probe session on the new version and verifies
`trade-mail-v1`. A missing route or domain handler fails the publish. The production mail session is
never deleted by the publisher because it may be processing a real request. Cut it over only with
`provision_mail_trigger.py`: the workflow is disabled, active runs are drained, then the production
session is cleared before re-enable. Capability-probe sessions are ephemeral and safe to recycle;
normal chat sessions remain untouched unless `--recycle-sessions` is explicitly used.

## Environment

```env
MAIL_TRIGGER_CONNECTION_ID=/subscriptions/<subscription>/resourceGroups/<group>/providers/Microsoft.Web/connections/<name>
MAIL_TRIGGER_MAILBOX_ADDRESS=<shared-mailbox-upn>
MAIL_TRIGGER_FOLDER_ID=Inbox
MAIL_TRIGGER_REPLY_TO=<intake-address>
MAIL_TRIGGER_LOGIC_APP_NAME=<name>

# Direct agent mailbox -> Logic Apps MI Graph transport (preferred)
MAIL_POLL_LOGIC_APP_NAME=<name>
MAIL_POLL_AGENT_MAILBOX_UPN=<agent-mailbox-upn>
MAIL_POLL_AGENT_MAILBOX_OBJECT_ID=<agent-mailbox-object-id>
MAIL_POLL_REPLY_TO=<intake-address>
```
