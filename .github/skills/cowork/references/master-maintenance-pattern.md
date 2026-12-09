# Dataverse master maintenance skill pattern

Use this reference when Cowork must maintain master data that affects AI extraction or action
selection.

## Design

```text
standard account
  <- account lookup (buyer/supplier case)
  <- alias table (normalized email, person alias, role, active)

product master
validation rule
human support request
```

- Reuse standard `account` for trading companies. Do not create a parallel company master.
- Keep only email/person alias and buyer/supplier role in an alias table.
- Give the alias table an alternate key on normalized email.
- Reuse standard `product` where it exists. If the environment does not expose it, document that
  metadata result and create a project-scoped replacement only after approval.
- Keep human support as the write boundary for unresolved AI checks. Do not auto-resolve it.

## Metadata contract

Package a sanitized reference containing, for each target table:

1. logical name and collection name;
2. primary ID and primary name;
3. writable business columns;
4. Lookup target and navigation property;
5. alternate key columns;
6. Choice values;
7. allowed Cowork operations.

Do not package tenant URLs, record IDs, UPNs, business records, credentials or customer names.
At runtime the skill must call the Dataverse metadata operation and stop on mismatch.

## Approval workflow

1. Read target rows and metadata, including `@odata.etag` or an equivalent atomic row-version token.
2. Build one table with record ID, table, key, current value, proposed value, source Evidence,
   affected row count and risk.
3. Ask for explicit approval of named candidate IDs.
4. Re-query the alternate key and capture the current version token immediately before write.
5. Stop if the row identity or version token changed after approval. Re-plan and ask for approval again.
6. Create only new approved rows. Update only with an atomic `If-Match: <etag>` / row-version guard.
7. Treat a `412 Precondition Failed` as a concurrent edit, not as a retryable transient failure.
8. Read the written row and compare every approved field.
9. Do not mark success if any read-back field differs.

If the selected Dataverse tool cannot submit an ETag / row-version guard, the maintenance skill
must stop with a proposed change and human handoff. A re-read followed by an unconditional update is
not concurrency-safe and is not an acceptable substitute.

Allowed examples:

| Table | Operation |
|---|---|
| account | create / update after representative-email duplicate check |
| party alias | create / update after normalized-email alternate-key check |
| product | create / update after product-code alternate-key check |
| validation rule | create / update after rule-key and JSON validation |
| human support | update status / owner / waiting-on / resolved-at after human confirmation |

Never delete, merge, bulk-update, alter schema, change roles or send external mail from the
maintenance skill.

## Output

Return one `results.json` to:

- Render UI: master mismatch, quote impact and human-support status;
- KPI cards: quote count, quote amount, processed mail, unresolved support;
- table: proposed/current values and read-back;
- HTML: script-free report.

The skill must include the same result consistency checks as the visual output standard.
