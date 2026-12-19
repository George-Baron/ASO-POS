/** A small promise wrapper over IndexedDB. Stores: meta (key/value), variants, roster, queue, shifts. */
const NAME = "aso-pos";
const STORES = ["meta", "variants", "roster", "queue", "shifts", "customers", "tillevents", "held"] as const;
export type StoreName = (typeof STORES)[number];

let opened: Promise<IDBDatabase> | null = null;

function open(): Promise<IDBDatabase> {
  opened ??= new Promise((resolve, reject) => {
    const req = indexedDB.open(NAME, 4);
    req.onupgradeneeded = (ev) => {
      const db = req.result;
      if (ev.oldVersion < 1) {
        db.createObjectStore("meta");
        db.createObjectStore("variants", { keyPath: "id" });
        db.createObjectStore("roster", { keyPath: "id" });
        const q = db.createObjectStore("queue", { keyPath: "id" });
        q.createIndex("status", "status");
      }
      if (ev.oldVersion < 2) db.createObjectStore("shifts", { keyPath: "id" });
      if (ev.oldVersion < 3) db.createObjectStore("customers", { keyPath: "id" });
      if (ev.oldVersion < 4) { db.createObjectStore("tillevents", { keyPath: "id" }); db.createObjectStore("held", { keyPath: "id" }); }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
  return opened;
}

function wrap<T>(r: IDBRequest<T>): Promise<T> {
  return new Promise((res, rej) => { r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error); });
}

export async function put(store: StoreName, value: unknown, key?: string): Promise<void> {
  const db = await open();
  const tx = db.transaction(store, "readwrite");
  tx.objectStore(store).put(value, key);
  await new Promise<void>((res, rej) => { tx.oncomplete = () => res(); tx.onerror = () => rej(tx.error); tx.onabort = () => rej(tx.error); });
}

export async function putMany(store: StoreName, values: unknown[]): Promise<void> {
  const db = await open();
  const tx = db.transaction(store, "readwrite");
  for (const v of values) tx.objectStore(store).put(v);
  await new Promise<void>((res, rej) => { tx.oncomplete = () => res(); tx.onerror = () => rej(tx.error); tx.onabort = () => rej(tx.error); });
}

export async function get<T>(store: StoreName, key: IDBValidKey): Promise<T | undefined> {
  const db = await open();
  return wrap(db.transaction(store).objectStore(store).get(key)) as Promise<T | undefined>;
}

export async function all<T>(store: StoreName): Promise<T[]> {
  const db = await open();
  return wrap(db.transaction(store).objectStore(store).getAll()) as Promise<T[]>;
}

export async function clear(store: StoreName): Promise<void> {
  const db = await open();
  const tx = db.transaction(store, "readwrite");
  tx.objectStore(store).clear();
  await new Promise<void>((res, rej) => { tx.oncomplete = () => res(); tx.onerror = () => rej(tx.error); });
}

/** Test helper: drop everything and forget the connection. */
export async function resetDb(): Promise<void> {
  if (opened) (await opened).close();
  opened = null;
  await new Promise<void>((res) => { const r = indexedDB.deleteDatabase(NAME); r.onsuccess = r.onerror = r.onblocked = () => res(); });
}
