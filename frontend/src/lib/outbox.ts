/** Phone work that must survive a bad signal. Lists are cached when online; what the worker does (a pick, a count, a delivery) is put in an
 *  outbox and sent in order when the phone is back online. Every request is safe to send twice (the server ignores a repeat), so a send that
 *  was cut off can simply be retried. Nothing here decides anything: the server still checks permission and state on every request. */
const NAME = "aso-work";
let opened: Promise<IDBDatabase> | null = null;

function open(): Promise<IDBDatabase> {
  opened ??= new Promise((resolve, reject) => {
    const req = indexedDB.open(NAME, 1);
    req.onupgradeneeded = () => {
      req.result.createObjectStore("cache");
      req.result.createObjectStore("outbox", { keyPath: "id", autoIncrement: true });
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
  return opened;
}

function run<T>(store: "cache" | "outbox", mode: IDBTransactionMode, fn: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  return open().then((db) => new Promise<T>((res, rej) => {
    const tx = db.transaction(store, mode);
    const r = fn(tx.objectStore(store));
    tx.oncomplete = () => res(r.result);
    tx.onerror = () => rej(tx.error);
    tx.onabort = () => rej(tx.error);
  }));
}

export const cachePut = (key: string, value: unknown) => run("cache", "readwrite", (s) => s.put(value, key)).then(() => undefined);
export const cacheGet = <T>(key: string) => run<T | undefined>("cache", "readonly", (s) => s.get(key) as IDBRequest<T | undefined>);

export interface QueuedCall { id?: number; label: string; path: string; body: unknown; at: string; error?: string }

export const enqueue = (call: Omit<QueuedCall, "id" | "at" | "error">) => run("outbox", "readwrite", (s) => s.add({ ...call, at: new Date().toISOString() })).then(() => undefined);
export const waiting = () => run<QueuedCall[]>("outbox", "readonly", (s) => s.getAll());
export const discard = (id: number) => run("outbox", "readwrite", (s) => s.delete(id)).then(() => undefined);
const mark = (c: QueuedCall) => run("outbox", "readwrite", (s) => s.put(c)).then(() => undefined);

export type Sender = (path: string, body: unknown) => Promise<void>;
export interface FlushResult { sent: number; failed: number; offline: boolean }

/** Send in the order they were made. A network failure stops the run (try again later). A refusal from the server (4xx) is kept with its
 *  message so the worker sees it and decides; it does not block the calls after it, because they are separate jobs. */
export async function flush(send: Sender, isNetworkError: (e: unknown) => boolean, isRefusal: (e: unknown) => string | null): Promise<FlushResult> {
  let sent = 0; let failed = 0;
  for (const c of await waiting()) {
    if (c.error) { failed += 1; continue; }
    try { await send(c.path, c.body); await discard(c.id!); sent += 1; }
    catch (e) {
      const refused = isRefusal(e);
      if (refused !== null) { await mark({ ...c, error: refused }); failed += 1; continue; }
      if (isNetworkError(e)) return { sent, failed, offline: true };
      await mark({ ...c, error: e instanceof Error ? e.message : "Failed" }); failed += 1;
    }
  }
  return { sent, failed, offline: false };
}
