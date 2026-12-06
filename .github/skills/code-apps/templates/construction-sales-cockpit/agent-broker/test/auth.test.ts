import assert from "node:assert/strict"
import test from "node:test"
import { verifyDelegation } from "../src/auth.js"

const expected = ["tenant", "dedicated-client", "Agent.Access"] as const
const delegated = { ver: "2.0", tid: "tenant", azp: "dedicated-client", oid: "user", scp: "Agent.Access" }

test("accepts the dedicated OAuth client only with the API's delegated permission", () => {
  assert.deepEqual(verifyDelegation(delegated, ...expected), { objectId: "user", tenantId: "tenant" })
  assert.throws(() => verifyDelegation({ ...delegated, scp: "User.Read" }, ...expected), /missing_api_scope/)
})

test("rejects the old self-client and app-only tokens even with the API scope", () => {
  assert.throws(
    () => verifyDelegation({ ...delegated, azp: "api-resource", appid: "dedicated-client" }, ...expected),
    /unexpected_token_client/,
  )
  assert.throws(() => verifyDelegation({ ...delegated, idtyp: "app" }, ...expected), /missing_delegated_api_scope/)
})

test("requires the designated tenant and a user object ID", () => {
  assert.throws(() => verifyDelegation({ ...delegated, tid: "another-tenant" }, ...expected), /unexpected_tenant/)
  assert.throws(() => verifyDelegation({ ...delegated, oid: undefined }, ...expected), /missing_user_object_id/)
})
