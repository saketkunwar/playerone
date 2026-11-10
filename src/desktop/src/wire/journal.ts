import type { Envelope } from "./envelope";

/** Durable store for unacknowledged outbound envelopes and processed inbound ids (Req 3.5, 3.8). */
export interface WireStore {
  /** Append an outbound envelope; order of append is the send order. */
  append(env: Envelope): Promise<void>;
  /** Remove an acknowledged envelope. Unknown ids are ignored. */
  remove(id: string): Promise<void>;
  /** All journaled envelopes in original send order. */
  list(): Promise<Envelope[]>;
  /** Record that an inbound envelope id was processed. */
  markProcessed(id: string): Promise<void>;
  hasProcessed(id: string): Promise<boolean>;
}

export class MemoryWireStore implements WireStore {
  private readonly journal = new Map<string, Envelope>();
  private readonly processed = new Set<string>();

  append(env: Envelope): Promise<void> {
    this.journal.set(env.id, env);
    return Promise.resolve();
  }
  remove(id: string): Promise<void> {
    this.journal.delete(id);
    return Promise.resolve();
  }
  list(): Promise<Envelope[]> {
    return Promise.resolve([...this.journal.values()]);
  }
  markProcessed(id: string): Promise<void> {
    this.processed.add(id);
    return Promise.resolve();
  }
  hasProcessed(id: string): Promise<boolean> {
    return Promise.resolve(this.processed.has(id));
  }
}

const JOURNAL = "journal";
const PROCESSED = "processed";

function request<T>(req: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    req.onsuccess = () => {
      resolve(req.result);
    };
    req.onerror = () => {
      reject(req.error ?? new Error("IndexedDB request failed"));
    };
  });
}

function done(tx: IDBTransaction): Promise<void> {
  return new Promise((resolve, reject) => {
    tx.oncomplete = () => {
      resolve();
    };
    tx.onerror = () => {
      reject(tx.error ?? new Error("IndexedDB transaction failed"));
    };
    tx.onabort = () => {
      reject(tx.error ?? new Error("IndexedDB transaction aborted"));
    };
  });
}

/** IndexedDB-backed store. The journal uses an auto-increment key to keep send order. */
export class IndexedDbWireStore implements WireStore {
  private db: Promise<IDBDatabase> | undefined;

  constructor(
    private readonly factory: IDBFactory,
    private readonly name = "capme_wire",
  ) {}

  private open(): Promise<IDBDatabase> {
    this.db ??= new Promise<IDBDatabase>((resolve, reject) => {
      const req = this.factory.open(this.name, 1);
      req.onupgradeneeded = () => {
        const db = req.result;
        const j = db.createObjectStore(JOURNAL, { autoIncrement: true });
        j.createIndex("id", "id", { unique: true });
        db.createObjectStore(PROCESSED);
      };
      req.onsuccess = () => {
        resolve(req.result);
      };
      req.onerror = () => {
        reject(req.error ?? new Error("IndexedDB open failed"));
      };
    });
    return this.db;
  }

  async append(env: Envelope): Promise<void> {
    const db = await this.open();
    const tx = db.transaction(JOURNAL, "readwrite");
    const store = tx.objectStore(JOURNAL);
    const existing = await request(store.index("id").getKey(env.id));
    if (existing === undefined) store.add(env);
    await done(tx);
  }

  async remove(id: string): Promise<void> {
    const db = await this.open();
    const tx = db.transaction(JOURNAL, "readwrite");
    const store = tx.objectStore(JOURNAL);
    const key = await request(store.index("id").getKey(id));
    if (key !== undefined) store.delete(key);
    await done(tx);
  }

  async list(): Promise<Envelope[]> {
    const db = await this.open();
    const tx = db.transaction(JOURNAL, "readonly");
    const all = await request(tx.objectStore(JOURNAL).getAll());
    return all as Envelope[];
  }

  async markProcessed(id: string): Promise<void> {
    const db = await this.open();
    const tx = db.transaction(PROCESSED, "readwrite");
    tx.objectStore(PROCESSED).put(true, id);
    await done(tx);
  }

  async hasProcessed(id: string): Promise<boolean> {
    const db = await this.open();
    const tx = db.transaction(PROCESSED, "readonly");
    const key = await request(tx.objectStore(PROCESSED).getKey(id));
    return key !== undefined;
  }
}
