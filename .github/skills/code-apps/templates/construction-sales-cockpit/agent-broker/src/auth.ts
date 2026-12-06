import { createRemoteJWKSet, errors, jwtVerify, type JWTPayload } from "jose"

export interface AuthenticatedUser {
  objectId: string
  tenantId: string
}

export class AuthenticationRejection extends Error {}

let keySet: ReturnType<typeof createRemoteJWKSet> | undefined

const required = (name: string) => {
  const value = process.env[name]?.trim()
  if (!value) throw new Error(`${name} is not configured`)
  return value
}

const tokenFrom = (authorization: string | null) => {
  if (!authorization?.startsWith("Bearer ")) throw new AuthenticationRejection("missing_bearer_token")
  const token = authorization.slice("Bearer ".length).trim()
  if (!token) throw new AuthenticationRejection("missing_bearer_token")
  return token
}

export async function authenticate(authorization: string | null): Promise<AuthenticatedUser> {
  const tenantId = required("AZURE_TENANT_ID")
  const audience = required("AGENT_API_AUDIENCE")
  const clientId = required("AGENT_OAUTH_CLIENT_ID")
  const scope = required("AGENT_API_SCOPE")
  const token = tokenFrom(authorization)
  keySet ??= createRemoteJWKSet(new URL(`https://login.microsoftonline.com/${tenantId}/discovery/v2.0/keys`))
  const { payload } = await jwtVerify(token, keySet, {
    audience: [audience, audience.replace(/^api:\/\//, "")],
    issuer: [`https://sts.windows.net/${tenantId}/`, `https://login.microsoftonline.com/${tenantId}/v2.0`],
    requiredClaims: ["exp", "ver"],
    algorithms: ["RS256"],
  }).catch((error: unknown) => {
    if (error instanceof errors.JWTExpired) throw new AuthenticationRejection("expired_token")
    if (error instanceof errors.JWTClaimValidationFailed) {
      if (error.claim === "aud") throw new AuthenticationRejection("unexpected_audience")
      if (error.claim === "iss") throw new AuthenticationRejection("unexpected_issuer")
      throw new AuthenticationRejection("invalid_token_claims")
    }
    if (error instanceof errors.JOSEError && !(error instanceof errors.JWKSTimeout)) {
      throw new AuthenticationRejection("invalid_access_token")
    }
    throw error
  })
  return verifyDelegation(payload, tenantId, clientId, scope)
}

export function verifyDelegation(payload: JWTPayload, tenantId: string, clientId: string, scope: string): AuthenticatedUser {
  if (payload.tid !== tenantId) throw new AuthenticationRejection("unexpected_tenant")
  const tokenClient = payload.ver === "2.0" ? payload.azp : payload.ver === "1.0" ? payload.appid : undefined
  if (tokenClient !== clientId) {
    throw new AuthenticationRejection("unexpected_token_client")
  }
  const scopes = typeof payload.scp === "string" ? payload.scp.split(/\s+/) : []
  if (payload.idtyp === "app" || !scopes.includes(scope)) {
    throw new AuthenticationRejection(scopes.includes("User.Read") ? "missing_api_scope_with_user_read" : "missing_delegated_api_scope")
  }
  const objectId = payload.oid
  if (typeof objectId !== "string" || !objectId) throw new AuthenticationRejection("missing_user_object_id")
  return { objectId, tenantId }
}
