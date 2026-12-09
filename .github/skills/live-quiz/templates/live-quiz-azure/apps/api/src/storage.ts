import { randomUUID } from 'node:crypto';
import { mkdir, readFile, readdir, rename, rm, stat, writeFile } from 'node:fs/promises';
import { dirname, join, relative, resolve, sep } from 'node:path';
import { BlobServiceClient } from '@azure/storage-blob';
import { ManagedIdentityCredential } from '@azure/identity';
import type { ContainerClient } from '@azure/storage-blob';
import { RuleError } from '../../../packages/quiz-core/src/engine.js';

export const CURRENT = 'system/current.json';
export type RecordValue<T> = { value: T; etag: string };
type StoredFile = {name: string; modifiedAt: number};
export interface Store {
  read<T>(name: string, previous?: RecordValue<T>): Promise<RecordValue<T> | undefined>;
  write(name: string, value: unknown, match: string, leaseId?: string): Promise<string>;
  list<T>(prefix: string, cache?: Map<string, RecordValue<T>>): Promise<T[]>;
  files(prefix: string, matches: (name: string) => boolean): Promise<StoredFile[]>;
  removeFiles(names: string[]): Promise<void>;
  withWriter<T>(change: (leaseId?: string) => Promise<T>): Promise<T>;
  withNamedWriter<T>(name: string, change: (leaseId?: string) => Promise<T>): Promise<T>;
}

function isStatus(error: unknown, ...codes: number[]) {
  return typeof error === 'object' && error !== null && 'statusCode' in error &&
    typeof error.statusCode === 'number' && codes.includes(error.statusCode);
}
export const conflict = (error: unknown) => error instanceof RuleError && error.code === 'storage_conflict';
const wait = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

async function mapLimited<T, R>(values: T[], transform: (value: T) => Promise<R>): Promise<R[]> {
  const result: R[] = [];
  let index = 0;
  const workers = await Promise.allSettled(Array.from({ length: Math.min(24, values.length) }, async () => {
    while (index < values.length) {
      const current = index++;
      result[current] = await transform(values[current]);
    }
  }));
  const failed = workers.find(worker => worker.status === 'rejected');
  if (failed) throw failed.reason;
  return result;
}

export class BlobStore implements Store {
  private readonly container: ContainerClient;
  constructor(endpoint: string, container: string, clientId?: string) {
    const identity = clientId ? new ManagedIdentityCredential({clientId}) : new ManagedIdentityCredential();
    this.container = new BlobServiceClient(endpoint, identity, {
      retryOptions: { maxTries: 3, retryDelayInMs: 200, maxRetryDelayInMs: 1_000 },
    }).getContainerClient(container);
  }
  async read<T>(name: string, previous?: RecordValue<T>): Promise<RecordValue<T> | undefined> {
    try {
      const response = await this.container.getBlobClient(name).download(0, undefined, {
        conditions: previous ? { ifNoneMatch: previous.etag } : undefined,
      });
      if (!response.readableStreamBody || !response.etag) throw new Error('incomplete_blob_download');
      const chunks: Buffer[] = [];
      for await (const chunk of response.readableStreamBody) chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
      return { value: JSON.parse(Buffer.concat(chunks).toString('utf8')), etag: response.etag };
    } catch (error) {
      if (isStatus(error, 304) && previous) return previous;
      if (isStatus(error, 404)) return undefined;
      throw error;
    }
  }
  async write(name: string, value: unknown, match: string, leaseId?: string): Promise<string> {
    const body = JSON.stringify(value);
    try {
      const response = await this.container.getBlockBlobClient(name).upload(body, Buffer.byteLength(body), {
        conditions: { ...(match === '*' ? { ifNoneMatch: '*' } : { ifMatch: match }), leaseId },
        blobHTTPHeaders: { blobContentType: 'application/json; charset=utf-8' },
      });
      if (!response.etag) throw new Error('missing_blob_etag');
      return response.etag;
    } catch (error) {
      if (isStatus(error, 409, 412)) throw new RuleError(409, 'storage_conflict');
      throw error;
    }
  }
  async list<T>(prefix: string, cache?: Map<string, RecordValue<T>>): Promise<T[]> {
    const blobs: { name: string; etag: string }[] = [];
    for await (const item of this.container.listBlobsFlat({ prefix })) {
      if (item.name.endsWith('.json')) blobs.push({ name:item.name, etag:item.properties.etag });
    }
    return mapLimited(blobs, async ({name,etag}) => {
      const last = cache?.get(name);
      if (last?.etag === etag) return last.value;
      const record = await this.read<T>(name);
      if (!record) throw new Error('blob_missing_during_read');
      cache?.set(name, record);
      return record.value;
    });
  }
  async files(prefix: string, matches: (name: string) => boolean) {
    const files: StoredFile[] = [];
    for await (const item of this.container.listBlobsFlat({prefix})) {
      if (matches(item.name)) files.push({name:item.name,modifiedAt:item.properties.lastModified.getTime()});
    }
    return files;
  }
  async removeFiles(names: string[]) {
    await mapLimited(names, name => this.container.getBlobClient(name).deleteIfExists({deleteSnapshots:'include'}));
  }
  private async withLease<T>(name: string, change: (leaseId?: string) => Promise<T>) {
    const blob = this.container.getBlobClient(name);
    if (!await blob.exists()) {
      try { await this.write(name,{createdAt:Date.now()},'*'); }
      catch (error) { if (!conflict(error)) throw error; }
    }
    const lease = blob.getBlobLeaseClient(randomUUID());
    for (let attempt = 0; ; attempt++) {
      try { await lease.acquireLease(60); break; }
      catch (error) {
        if (!isStatus(error, 409)) throw error;
        if (attempt >= 24) throw new RuleError(409, 'state_busy');
        await wait(40 + Math.random() * 100);
      }
    }
    let renewal: Promise<unknown> | undefined;
    const timer = setInterval(() => {
      renewal ??= lease.renewLease().catch(error => {
        console.error('writer_lease_renewal_failed', error instanceof Error ? error.name : 'storage_error');
      }).finally(() => { renewal = undefined; });
    },20_000);
    try { return await change(lease.leaseId); }
    finally {
      clearInterval(timer);
      await renewal;
      await lease.releaseLease().catch(error => {
        console.error('writer_lease_release_failed', error instanceof Error ? error.name : 'storage_error');
      });
    }
  }
  withWriter<T>(change: (leaseId?: string) => Promise<T>) { return this.withLease(CURRENT,change); }
  withNamedWriter<T>(name: string, change: (leaseId?: string) => Promise<T>) { return this.withLease(name,change); }
}

export class FileStore implements Store {
  private readonly pending = new Map<string, Promise<unknown>>();
  constructor(private readonly root: string) {}
  private file(name: string) {
    const path = resolve(this.root, name);
    if (!path.startsWith(`${resolve(this.root)}${sep}`)) throw new Error('invalid_record_path');
    return path;
  }
  async read<T>(name: string, previous?: RecordValue<T>) {
    for (let attempt = 0; ; attempt++) {
      try {
        const record = JSON.parse(await readFile(this.file(name), 'utf8')) as RecordValue<T>;
        return record.etag === previous?.etag ? previous : record;
      } catch (error) {
        if (!(error instanceof Error) || !('code' in error)) throw error;
        if (error.code === 'ENOENT') return undefined;
        if (attempt >= 10 || !['EPERM','EBUSY'].includes(String(error.code))) throw error;
        await wait(10 * (attempt + 1));
      }
    }
  }
  private exclusive<T>(key: string, change: () => Promise<T>) {
    const pending = (this.pending.get(key) ?? Promise.resolve()).catch(() => undefined).then(change);
    this.pending.set(key, pending);
    const clear = () => { if (this.pending.get(key) === pending) this.pending.delete(key); };
    return pending.finally(clear);
  }
  write(name: string, value: unknown, match: string) {
    return this.exclusive(name, async () => {
      const path = this.file(name);
      await mkdir(dirname(path), { recursive: true });
      const before = await this.read(name);
      if (match === '*' ? before : before?.etag !== match) throw new RuleError(409, 'storage_conflict');
      const etag = `"${randomUUID()}"`;
      const data = JSON.stringify({ etag, value });
      const temporary = `${path}.${randomUUID()}.tmp`;
      try {
        await writeFile(temporary, data);
        for (let attempt = 0; ; attempt++) {
          try { await rename(temporary, path); break; }
          catch (error) {
            if (attempt >= 10 || !(error instanceof Error) || !('code' in error) || !['EPERM','EBUSY'].includes(String(error.code))) throw error;
            await wait(10 * (attempt + 1));
          }
        }
      } finally {
        await rm(temporary, { force: true });
      }
      return etag;
    });
  }
  private async names(prefix: string) {
    try {
      return (await readdir(this.file(prefix), {recursive:true,withFileTypes:true}))
        .filter(item => item.isFile() && item.name.endsWith('.json'))
        .map(item => relative(this.root,join(item.parentPath,item.name)).split(sep).join('/'));
    } catch (error) {
      if (error instanceof Error && 'code' in error && error.code === 'ENOENT') return [];
      throw error;
    }
  }
  async list<T>(prefix: string): Promise<T[]> {
    const names = await this.names(prefix);
    return mapLimited(names, async name => {
      const row = await this.read<T>(name);
      if (!row) throw new Error('local_record_missing');
      return row.value;
    });
  }
  async files(prefix: string, matches: (name: string) => boolean) {
    const names = (await this.names(prefix)).filter(matches);
    return mapLimited(names, async name => ({name,modifiedAt:(await stat(this.file(name))).mtimeMs}));
  }
  async removeFiles(names: string[]) {
    await mapLimited(names,name => this.exclusive(name,() => rm(this.file(name),{force:true,maxRetries:3,retryDelay:25})));
  }
  withWriter<T>(change: (leaseId?: string) => Promise<T>) { return this.exclusive('writer-lease', change); }
  withNamedWriter<T>(name: string, change: (leaseId?: string) => Promise<T>) { return this.exclusive(name,change); }
}
