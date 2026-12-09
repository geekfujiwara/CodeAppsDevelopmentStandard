import { createHash } from 'node:crypto';
import { fnv1a, RuleError } from '../../../packages/quiz-core/src/engine.js';
import { conflict } from './storage.js';
import type { RecordValue, Store } from './storage.js';

type Shard<T> = { sealed: boolean; rows: T[] };
type Entry<T> = Shard<T> | { row: T } | { sealed: true };
const LEGACY_SHARDS = 32;

async function conditional<T, R>(store: Store, path: string, update: (previous: T | undefined) => { value?: T; result: R }): Promise<R> {
  for (let retry = 0; ; retry++) {
    const current = await store.read<T>(path);
    const {value,result} = update(current?.value);
    if (value === undefined) return result;
    try {
      await store.write(path,value,current?.etag ?? '*');
      return result;
    } catch (error) {
      if (!conflict(error)) throw error;
      if (retry >= 18) throw new RuleError(503,'storage_busy');
      await new Promise(resolve => setTimeout(resolve, Math.random() * Math.min(75, 4 * (retry + 1))));
    }
  }
}

export class Ledger<T extends { userId: string }> {
  constructor(private readonly store: Store, readonly prefix: string, private readonly cache: Map<string, RecordValue<Entry<T>>> = new Map()) {}
  private legacyName(shard: number) { return `${this.prefix}${shard}.json`; }
  private legacyShard(userId: string) { return this.legacyName(fnv1a(userId) % LEGACY_SHARDS); }
  private item(userId: string) {
    return `${this.prefix}items/${createHash('sha256').update(userId).digest('hex')}.json`;
  }
  private gate() { return `${this.prefix}sealed.json`; }

  async get(userId: string) {
    const path = this.item(userId);
    const item = await this.store.read<{row:T}>(path);
    if (item) return item.value.row;
    const legacyPath = this.legacyShard(userId);
    const value = await this.store.read<Entry<T>>(legacyPath,this.cache.get(legacyPath));
    if (value) this.cache.set(legacyPath,value);
    return value && 'rows' in value.value ? value.value.rows.find(row => row.userId === userId) : undefined;
  }

  async add(record: T, duplicate: 'return' | 'reject', closedCode: string) {
    const existing = await this.get(record.userId);
    if (existing) {
      if (duplicate === 'reject') throw new RuleError(409,'answer_exists');
      return existing;
    }
    const sealed = await this.store.read<{sealed:true}>(this.gate());
    if (sealed?.value.sealed) throw new RuleError(duplicate === 'reject' ? 410 : 409,closedCode);
    try {
      await this.store.write(this.item(record.userId),{row:record},'*');
      return record;
    } catch (error) {
      if (!conflict(error)) throw error;
      const winner = await this.get(record.userId);
      if (!winner) throw error;
      if (duplicate === 'reject') throw new RuleError(409,'answer_exists');
      return winner;
    }
  }

  async seal() {
    const path = this.gate();
    const current = await this.store.read<{sealed:true}>(path);
    if (current) return;
    try { await this.store.write(path,{sealed:true} as const,'*'); }
    catch (error) { if (!conflict(error)) throw error; }
    await Promise.all(Array.from({length:LEGACY_SHARDS}, (_, shard) =>
      conditional<Shard<T>, void>(this.store,this.legacyName(shard),previous => previous?.rows.length ? ({
        value:previous.sealed ? undefined : {...previous,sealed:true}, result:undefined,
      }) : {result:undefined})));
  }

  async list(prefix = this.prefix) {
    const records = await this.store.list<Entry<T>>(prefix,this.cache);
    return records.flatMap(record => 'row' in record ? [record.row] :
      'rows' in record ? record.rows : []);
  }
}

export async function restrictAnswerRate(store: Store, path: string, receivedAt: number) {
  await conditional<number[],void>(store,path,previous => {
    const latest = Math.max(receivedAt,...(previous ?? []));
    const recent = previous?.filter(time => time > latest - 1_000) ?? [];
    if (recent.length >= 5) throw new RuleError(429,'rate_limited');
    return {value:[...recent,Math.max(latest - 999,receivedAt)],result:undefined};
  });
}
