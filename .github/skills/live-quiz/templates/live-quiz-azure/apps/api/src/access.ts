import { createHash } from 'node:crypto';
import type { JWTPayload } from 'jose';
import { RuleError } from '../../../packages/quiz-core/src/engine.js';
import type { AdminInvitation, Identity } from '../../../packages/quiz-core/src/types.js';
import { conflict } from './storage.js';
import type { Store } from './storage.js';

export interface AccessPolicy {
  tenantDomains: Readonly<Record<string,string>>;
  allowedDomains: readonly string[];
  primaryAdmin: string;
}

const accessPrefix = 'access/admins/';
const PRIMARY_PATH = 'access/primary.json';
const address = /^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@([a-z0-9-]+(?:\.[a-z0-9-]+)+)$/i;
const guid = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const domain = /^[a-z0-9-]+(?:\.[a-z0-9-]+)+$/i;

export function localAccessPolicy(): AccessPolicy {
  return {
    tenantDomains:{'local-tenant':'example.com'},
    allowedDomains:['example.com','example.org'],
    primaryAdmin:'admin-1@example.com',
  };
}

export function accessPolicyFromEnvironment(env: NodeJS.ProcessEnv = process.env): AccessPolicy {
  const raw = env.ACCESS_TENANT_DOMAIN_MAP?.trim();
  const primaryAdmin = env.PRIMARY_ADMIN_UPN?.trim().toLowerCase();
  if (!raw || !primaryAdmin) throw new Error('Missing ACCESS_TENANT_DOMAIN_MAP or PRIMARY_ADMIN_UPN');
  const tenantDomains: Record<string,string> = {};
  for (const pair of raw.split(',')) {
    const [tenant,...parts] = pair.split('=');
    const allowed = parts.join('=').trim().toLowerCase();
    if (!tenant?.trim() || !domain.test(allowed)) throw new Error('Invalid ACCESS_TENANT_DOMAIN_MAP');
    tenantDomains[tenant.trim().toLowerCase()] = allowed;
  }
  const allowedDomains = [...new Set(Object.values(tenantDomains))];
  const policy = {tenantDomains,allowedDomains,primaryAdmin};
  if (!eligibleAddress(primaryAdmin,policy)) throw new Error('PRIMARY_ADMIN_UPN is not in an allowed domain');
  return policy;
}

export function eligibleAddress(value: unknown, policy: AccessPolicy): string | undefined {
  if (typeof value !== 'string' || value.length > 254) return undefined;
  const normal = value.trim().toLowerCase();
  const found = address.exec(normal)?.[1];
  return found && policy.allowedDomains.includes(found) ? normal : undefined;
}

export function domainFor(tenant: unknown, policy: AccessPolicy) {
  if (typeof tenant !== 'string') return undefined;
  return policy.tenantDomains[tenant.toLowerCase()];
}

export function verifiedAccount(claims: JWTPayload, tenant: string, policy: AccessPolicy): Identity {
  const foundDomain = domainFor(tenant,policy);
  if (!foundDomain || claims.tid !== tenant || claims.ver !== '2.0' || (claims.acct !== 0 && claims.acct !== '0')) {
    throw new RuleError(403,'domain_not_allowed');
  }
  const login = eligibleAddress(claims.upn,policy);
  if (!login || login.split('@')[1] !== foundDomain || typeof claims.oid !== 'string' || !guid.test(claims.oid)) {
    throw new RuleError(403,'domain_not_allowed');
  }
  if (typeof claims.name !== 'string' || !claims.name.trim()) throw new RuleError(403,'profile_required');
  const reported = eligibleAddress(claims.email,policy);
  const email = reported?.split('@')[1] === foundDomain && (claims.xms_edov === true || reported === login) ? reported : login;
  return {id:`${tenant}.${claims.oid.toLowerCase()}`,name:claims.name.slice(0,200),email,login,roles:[]};
}

type Stored = AdminInvitation & { userId?: string };
const pathFor = (email: string) => `${accessPrefix}${createHash('sha256').update(email).digest('hex')}.json`;
const primaryRoles = ['Quiz.PrimaryAdmin','Quiz.Admin'];
const summary = ({ email, status, invitedAt }: Stored): AdminInvitation => ({email,status,invitedAt});

export class AdminAccess {
  constructor(private readonly store: Store, private readonly policy: AccessPolicy) {}

  async resolve(user: Identity) {
    if (user.login === this.policy.primaryAdmin) {
      let owner = await this.store.read<{userId: string}>(PRIMARY_PATH);
      if (!owner) {
        try { await this.store.write(PRIMARY_PATH,{userId:user.id},'*'); }
        catch (error) { if (!conflict(error)) throw error; }
        owner = await this.store.read<{userId: string}>(PRIMARY_PATH);
      }
      if (!owner) throw new Error('primary_admin_binding_missing');
      return {...user,roles:owner.value.userId === user.id ? primaryRoles : []};
    }
    if (!user.login) return user;
    const path = pathFor(user.login);
    for (let attempt = 0; attempt < 4; attempt++) {
      const invite = await this.store.read<Stored>(path);
      if (!invite || invite.value.status === 'revoked') return user;
      if (invite.value.status === 'active') return {...user,roles:invite.value.userId === user.id ? ['Quiz.Admin'] : []};
      try {
        await this.store.write(path,{...invite.value,status:'active',userId:user.id},invite.etag);
        return {...user,roles:['Quiz.Admin']};
      } catch (error) { if (!conflict(error)) throw error; }
    }
    throw new RuleError(409,'access_changed');
  }

  async list() {
    return (await this.store.list<Stored>(accessPrefix)).map(summary).sort((a,b) => b.invitedAt - a.invitedAt);
  }

  async change(raw: unknown, action: 'invite' | 'revoke') {
    const email = eligibleAddress(raw,this.policy);
    if (!email || email === this.policy.primaryAdmin) throw new RuleError(422,'invalid_admin_address');
    const path = pathFor(email);
    const previous = await this.store.read<Stored>(path);
    if (action === 'invite' && previous && previous.value.status !== 'revoked') return summary(previous.value);
    if (action === 'revoke' && !previous) throw new RuleError(404,'invite_not_found');
    const next: Stored = action === 'invite' ? {email,invitedAt:Date.now(),status:'pending'} :
      {email,invitedAt:previous!.value.invitedAt,status:'revoked'};
    await this.store.write(path,next,previous?.etag ?? '*');
    return summary(next);
  }
}
