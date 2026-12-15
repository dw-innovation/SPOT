// A small in-memory MongoDB for the route tests: the calls the app makes
// (insertOne, findOne by _id or fields, updateOne with $set/$push and upsert,
// findOneAndUpdate with $inc/$setOnInsert, deleteOne, the index calls).

type Doc = Record<string, unknown>;

/** The size of the disk the fake database runs on (for a share of the disk). */
export const DISK_BYTES = 10_000_000;

const matches = (doc: Doc, filter: Doc) =>
  Object.entries(filter).every(([key, want]) => {
    const have = doc[key];
    if (want && typeof want === "object" && !Array.isArray(want) && !(want instanceof Date)) {
      const ops = want as Record<string, unknown>;
      if ("$lte" in ops) return have instanceof Date && have <= (ops.$lte as Date);
      if ("$gte" in ops) return have instanceof Date && have >= (ops.$gte as Date);
    }
    return have === want;
  });

export const fakeMongo = () => {
  const store = new Map<string, Doc[]>();
  const docs = (name: string) => {
    if (!store.has(name)) store.set(name, []);
    return store.get(name)!;
  };
  const collection = (name: string) => ({
    insertOne: async (doc: Doc) => {
      docs(name).push({ ...doc });
      return { acknowledged: true };
    },
    findOne: async (filter: Doc) => docs(name).find((d) => matches(d, filter)) ?? null,
    countDocuments: async (filter: Doc) => docs(name).filter((d) => matches(d, filter)).length,
    deleteOne: async (filter: Doc) => {
      const list = docs(name);
      const i = list.findIndex((d) => matches(d, filter));
      if (i >= 0) list.splice(i, 1);
      return { deletedCount: i >= 0 ? 1 : 0 };
    },
    updateOne: async (filter: Doc, update: Doc, options: { upsert?: boolean } = {}) => {
      let doc = docs(name).find((d) => matches(d, filter));
      if (!doc && options.upsert) {
        doc = { ...filter };
        docs(name).push(doc);
      }
      if (!doc) return { matchedCount: 0 };
      Object.assign(doc, update.$set ?? {});
      for (const [key, value] of Object.entries((update.$push ?? {}) as Doc)) {
        const each = (value as { $each?: unknown[] }).$each ?? [value];
        const slice = (value as { $slice?: number }).$slice;
        const list = [...((doc[key] as unknown[]) ?? []), ...each];
        doc[key] = slice !== undefined ? list.slice(slice) : list;
      }
      return { matchedCount: 1 };
    },
    findOneAndUpdate: async (filter: Doc, update: Doc, options: { upsert?: boolean } = {}) => {
      let doc = docs(name).find((d) => matches(d, filter));
      if (!doc && options.upsert) {
        doc = { ...filter, ...((update.$setOnInsert as Doc) ?? {}) };
        docs(name).push(doc);
      }
      if (!doc) return null;
      for (const [key, by] of Object.entries((update.$inc ?? {}) as Record<string, number>)) {
        doc[key] = ((doc[key] as number) ?? 0) + by;
      }
      return doc;
    },
    // the disk limit's calls (find the oldest, delete a batch)
    find: (_filter: Doc = {}, _options: unknown = {}) => {
      let list = [...docs(name)];
      const cursor = {
        sort: (by: Record<string, number>) => {
          const [field] = Object.keys(by);
          // a document without the field sorts first, as in MongoDB
          list = list.sort((a, b) => {
            const x = a[field] === undefined ? -Infinity : +(a[field] as Date | number);
            const y = b[field] === undefined ? -Infinity : +(b[field] as Date | number);
            return (x - y) * by[field];
          });
          return cursor;
        },
        limit: (n: number) => {
          list = list.slice(0, n);
          return cursor;
        },
        toArray: async () => list.map((d) => ({ _id: d._id ?? d })), // a document without an _id stands for itself
      };
      return cursor;
    },
    deleteMany: async (filter: { _id: { $in: unknown[] } }) => {
      const ids = new Set(filter._id.$in);
      const list = docs(name);
      const before = list.length;
      const kept = list.filter((d) => !ids.has(d._id ?? d));
      list.splice(0, list.length, ...kept); // in place: tests hold the array
      return { deletedCount: before - list.length };
    },
    createIndexes: async () => [],
    createIndex: async () => "ok",
  });
  // collStats / dbStats as MongoDB answers them: the data size (a document's JSON length here)
  const command = async (cmd: Record<string, unknown>) => {
    if (typeof cmd.collStats === "string") {
      const list = docs(cmd.collStats);
      return { size: list.reduce((n, d) => n + JSON.stringify(d).length, 0), count: list.length };
    }
    if (cmd.dbStats) return { fsTotalSize: DISK_BYTES };
    return { ok: 1 };
  };
  return {
    store,
    docs,
    db: { collection, command },
    client: { db: () => ({ collection, command }) },
  };
};
