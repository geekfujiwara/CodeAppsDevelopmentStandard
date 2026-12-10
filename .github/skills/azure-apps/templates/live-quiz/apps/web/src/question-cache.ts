import type { EncryptedOpenQuestion, Lang, OpenQuestion, QuestionPack } from '../../../packages/quiz-core/src/types.js';

const DATABASE = 'live-quiz-local-cache';
const STORE = 'question-packs';
const VERSION = 1;
const decoder = new TextDecoder();

function fromBase64Url(value: string) {
  const normalized = value.replaceAll('-','+').replaceAll('_','/');
  const binary = atob(normalized.padEnd(Math.ceil(normalized.length / 4) * 4,'='));
  return Uint8Array.from(binary,character => character.charCodeAt(0));
}

function recordKey(cacheId: string, lang: Lang) { return `${cacheId}:${lang}`; }

async function database() {
  return new Promise<IDBDatabase>((resolve,reject) => {
    const request = indexedDB.open(DATABASE,VERSION);
    request.onupgradeneeded = () => {
      if (!request.result.objectStoreNames.contains(STORE)) {
        request.result.createObjectStore(STORE,{keyPath:'id'});
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error('indexeddb_open_failed'));
  });
}

async function transaction<T>(
  mode: IDBTransactionMode,
  operation: (store: IDBObjectStore) => IDBRequest<T>,
) {
  const db = await database();
  try {
    return await new Promise<T>((resolve,reject) => {
      const tx = db.transaction(STORE,mode);
      const request = operation(tx.objectStore(STORE));
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error ?? new Error('indexeddb_operation_failed'));
    });
  } finally { db.close(); }
}

type StoredPack = {id:string;pack:QuestionPack;savedAt:number};

export class BrowserQuestionCache {
  private readonly decrypted = new Map<string,OpenQuestion>();
  private readonly packs = new Map<string,QuestionPack>();

  async get(cacheId: string, lang: Lang) {
    const id = recordKey(cacheId,lang);
    const local = this.packs.get(id);
    if (local) {
      if (local.expiresAt >= Date.now()) return local;
      this.packs.delete(id);
    }
    const record = await transaction<StoredPack | undefined>('readonly',store => store.get(id));
    if (!record) return undefined;
    if (record.pack.expiresAt < Date.now()) {
      await transaction('readwrite',store => store.delete(record.id));
      return undefined;
    }
    this.packs.set(id,record.pack);
    return record.pack;
  }

  async put(pack: QuestionPack) {
    const id = recordKey(pack.cacheId,pack.lang);
    this.packs.delete(id);
    this.packs.set(id,pack);
    while (this.packs.size > 10) {
      const oldest = this.packs.keys().next().value;
      if (oldest === undefined) break;
      this.packs.delete(oldest);
    }
    await transaction('readwrite',store => store.put({id,pack,savedAt:Date.now()} satisfies StoredPack));
    const stale = await transaction<StoredPack[]>('readonly',store => store.getAll());
    const remove = stale.filter(item => item.pack.expiresAt < Date.now())
      .concat(stale.sort((a,b) => a.savedAt - b.savedAt).slice(0,Math.max(0,stale.length - 10)));
    if (remove.length) await transaction('readwrite',store => {
      for (const item of remove) store.delete(item.id);
      return store.count();
    });
  }

  async remove(cacheId: string, lang: Lang) {
    this.packs.delete(recordKey(cacheId,lang));
    await transaction('readwrite',store => store.delete(recordKey(cacheId,lang)));
  }

  private async decrypt(item: EncryptedOpenQuestion, encodedKey: string, signature: string) {
    const previous = this.decrypted.get(signature);
    if (previous) return previous;
    const key = await crypto.subtle.importKey('raw',fromBase64Url(encodedKey),{name:'AES-GCM'},false,['decrypt']);
    const ciphertext = fromBase64Url(item.ciphertext);
    const plain = await crypto.subtle.decrypt({name:'AES-GCM',iv:fromBase64Url(item.iv)},key,ciphertext);
    const question = JSON.parse(decoder.decode(plain)) as OpenQuestion;
    this.decrypted.set(signature,question);
    return question;
  }

  async question(pack: QuestionPack, no: number, encodedKey: string) {
    const encrypted = pack.questions.find(question => question.no === no);
    if (!encrypted) throw new Error('question_cache_miss');
    return this.decrypt(encrypted,encodedKey,`${pack.cacheId}:${pack.lang}:${no}:${encodedKey}`);
  }
}
