// Synthetic demo data for the analytics dashboard (decision N of the Lodestar plan): invented questions, searches,
// thumbs, comments, errors and agreements given and declined, so a demo shows how the dashboard, the comment list
// and the XLSX download look. Every record carries `demo: true`; the dashboard and the downloads say "DEMO DATA".
//
//   node demo/demoData.mjs generate [--days 28] [--seed 1] [--force]   write the records (replaces earlier demo records)
//   node demo/demoData.mjs remove                                      delete exactly the records marked `demo: true`
//   node demo/demoData.mjs status                                      count demo and other records per collection
//
// MONGO_URI and MONGO_DB_NAME name the database (the dashboard's own). `generate` refuses a database that holds records
// that are not demo records (real data) unless `--force` is given, so demo data is never mixed with real records.
import { pathToFileURL } from "node:url";

export const COLLECTIONS = ["nlpRequests", "feedback", "errors", "requests"];
export const DEMO_NOTE = "DEMO DATA";

const SENTENCES = [
  "cinemas in Koeln", "pharmacies within 200 m of a bank in Ohrid", "cafes with outdoor seating in Skopje",
  "hospitals in Leverkusen", "playgrounds near a school in Bonn", "bakeries open now in Cologne",
  "libraries in Bergisch Gladbach", "bike repair shops in Bitola", "supermarkets next to a petrol station in Skopje",
  "restaurants with wheelchair access in Koeln", "public toilets near a park in Ohrid", "museums in Strumica",
  "Apotheken in Koeln", "Kinos in Bonn", "кафулиња во Охрид", "dentists near a tram stop in Cologne",
  "swimming pools in Kumanovo", "bus stops within 100 m of a hospital in Bonn", "charging stations in Leverkusen",
  "bars that are open at night in Koeln",
];
const COMMENTS = [
  "Nice, found the cinemas right away.", "The map was slow to load for a large area.", "Great that it understands German.",
  "I expected more results near the river.", "Could it show opening hours?", "Wrong place name was used, then it fixed itself.",
  "Useful for a quick check of pharmacies.", "The answer came quickly.", "Not sure what the small circles mean.",
];
const ERRORS = [
  { errorType: "noResults", severity: "info", source: "client", route: "/api/queryOSM", status: 200, message: "No results in this area" },
  { errorType: "timeout", severity: "error", source: "server", route: "/api/transformSentence", status: 504, message: "The language model did not answer in time" },
  { errorType: "areaTooLarge", severity: "info", source: "server", route: "/api/queryOSM", status: 400, message: "The search area is too large" },
  { errorType: "tagSearchUnavailable", severity: "error", source: "server", route: "/api/transformSentence", status: 503, message: "Tag search not reachable" },
];
const REFUSALS = ["off_topic", "self_harm", "prompt_injection", "unsafe_request"];

/** A small seeded generator (mulberry32): the same seed gives the same records. */
export const rng = (seed) => {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
};

const pad = (n) => String(n).padStart(2, "0");
const stamp = (d) =>
  `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:${pad(d.getUTCSeconds())}`;

/** The records of `days` days up to `now`, as plain objects (no database). */
export const buildDemoData = ({ now = new Date(), days = 28, seed = 1 } = {}) => {
  const random = rng(seed);
  const pick = (list) => list[Math.floor(random() * list.length)];
  const out = { nlpRequests: [], feedback: [], errors: [], requests: [] };
  let n = 0;
  const id = (kind) => `demo-${kind}-${++n}`;
  const base = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), 0, 0, 0);
  for (let day = days - 1; day >= 0; day -= 1) {
    const prompts = 6 + Math.floor(random() * 20);
    for (let i = 0; i < prompts; i += 1) {
      const when = new Date(base - day * 86400_000 + Math.floor(random() * 86400_000));
      if (when > now) continue;
      const user = `demo-user-${1 + Math.floor(random() * 8)}`;
      const sentence = pick(SENTENCES);
      const ok = random() > 0.07;
      const requestId = id("req");
      out.nlpRequests.push({
        demo: true, timestamp: stamp(when), inputSentence: sentence,
        imr: { demo: true, note: DEMO_NOTE, areas: [{ type: "area", name: "demo" }], nodes: [{ type: "nws", filters: [] }] },
        modelVersion: "demo", status: ok ? "success" : "error", username: user, rawOutput: DEMO_NOTE,
      });
      const agreed = random() < 0.6;
      const refusal = random() < 0.04 ? pick(REFUSALS) : undefined;
      out.requests.push({
        demo: true, date: when, route: "/api/transformSentence", path: random() < 0.5 ? "chat" : "oneshot", requestId,
        userId: user, status: ok ? 200 : 502, ok, durationMs: 800 + Math.floor(random() * 5000), promptChars: sentence.length,
        consent: agreed, consentVersion: "demo-1", ...(refusal ? { refusal } : {}),
        ...(refusal === "self_harm" ? { selfHarmRecord: { rule: "R1", language: "en", length: sentence.length } } : {}),
        ...(agreed && !refusal ? { prompt: sentence } : {}),
      });
      if (!ok || random() < 0.05) {
        const e = pick(ERRORS);
        out.errors.push({
          demo: true, id: id("err"), date: when, ...e, userId: user, prompt: agreed ? sentence : undefined,
          sessionLink: `https://demo.invalid/session/${requestId}`, commit: "demo000",
        });
      }
      if (random() < 0.22) {
        const thumbId = id("thumb");
        out.feedback.push({ demo: true, id: thumbId, date: when, feedback: { data: { feedback: random() < 0.78 } } });
        if (random() < 0.4) {
          out.feedback.push({
            demo: true, id: id("comment"), date: new Date(when.getTime() + 60_000),
            feedback: { data: { text: pick(COMMENTS), feedbackId: thumbId, sessionLink: `https://demo.invalid/session/${requestId}` } },
          });
        }
      }
    }
  }
  return out;
};

const isDemo = { demo: true };
const notDemo = { demo: { $ne: true } };

/** Counts per collection: records marked as demo data and others. */
export const status = async (db) => {
  const out = {};
  for (const name of COLLECTIONS) {
    const c = db.collection(name);
    out[name] = { demo: await c.countDocuments(isDemo), other: await c.countDocuments(notDemo) };
  }
  return out;
};

/** Deletes exactly the demo records; every other record stays. */
export const remove = async (db) => {
  const out = {};
  for (const name of COLLECTIONS) out[name] = (await db.collection(name).deleteMany(isDemo)).deletedCount;
  return out;
};

/** Replaces the demo records with a fresh set; refuses a database that holds other records unless `force`. */
export const generate = async (db, { now = new Date(), days = 28, seed = 1, force = false } = {}) => {
  const found = await status(db);
  const others = Object.entries(found).filter(([, v]) => v.other > 0).map(([k, v]) => `${k}: ${v.other}`);
  if (others.length && !force) {
    throw new Error(`this database holds records that are not demo data (${others.join(", ")}); demo data is never mixed with them (use --force to add it anyway)`);
  }
  await remove(db);
  const data = buildDemoData({ now, days, seed });
  const counts = {};
  for (const name of COLLECTIONS) {
    if (data[name].length) await db.collection(name).insertMany(data[name]);
    counts[name] = data[name].length;
  }
  return counts;
};

const main = async () => {
  const [command, ...rest] = process.argv.slice(2);
  const flag = (name, fallback) => {
    const i = rest.indexOf(`--${name}`);
    return i >= 0 && rest[i + 1] && !rest[i + 1].startsWith("--") ? Number(rest[i + 1]) : fallback;
  };
  if (!["generate", "remove", "status"].includes(command ?? "")) {
    console.error("usage: node demo/demoData.mjs generate [--days 28] [--seed 1] [--force] | remove | status");
    process.exit(2);
  }
  if (!process.env.MONGO_URI || !process.env.MONGO_DB_NAME) {
    console.error("MONGO_URI and MONGO_DB_NAME must be set");
    process.exit(2);
  }
  const { MongoClient } = await import("mongodb");
  const client = await MongoClient.connect(process.env.MONGO_URI);
  try {
    const db = client.db(process.env.MONGO_DB_NAME);
    const result =
      command === "generate"
        ? await generate(db, { days: flag("days", 28), seed: flag("seed", 1), force: rest.includes("--force") })
        : command === "remove"
          ? await remove(db)
          : await status(db);
    console.log(JSON.stringify({ command, database: process.env.MONGO_DB_NAME, result }, null, 2));
  } catch (error) {
    console.error(error instanceof Error ? error.message : String(error));
    process.exitCode = 1;
  } finally {
    await client.close();
  }
};

if (import.meta.url === pathToFileURL(process.argv[1] ?? "").href) await main();
