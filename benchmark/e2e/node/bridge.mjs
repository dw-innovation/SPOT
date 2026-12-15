// Runs the frontend's own chat code for the end-to-end harness (e2e/frontend.py).
//
// One JSON request per line on stdin, one JSON answer per line on stdout, in order:
//   {"id": 1, "op": "convert", "requestId": "...", "query": <ChatQuery>}
//       -> chatQueryToSpotQuery(query) from src/lib/chatQuery.server.ts
//   {"id": 2, "op": "sync", "chatQuery": ..., "spotQuery": ...}   -> syncChatQuery (src/lib/chat.ts)
//   {"id": 3, "op": "merge", "current": ..., "sent": ..., "received": ..., "imr": ...}
//       -> mergeChatTurn (src/lib/chat.ts)
//   {"id": 4, "op": "call", "module": "src/lib/units.ts", "fn": "parseLength", "args": ["1,5 km"]}
//       -> any function a module of src/lib/ exports, called with the args (the benchmark's
//          layer-4 cases of the frontend's own logic, spotbench/cases/frontend.py)
//   {"id": 5, "op": "summary", "spotQuery": ..., "chatQuery": ...}   -> summaryOf (src/lib/searchSummary.ts): the
//          summary box as {pills, place, text} (the conversation suite, e2e/conversations.py)
//   {"id": 6, "op": "searchResult", "data": <a /run-spot-query answer>}   -> what the frontend sends the chat next
//          (searchResultOf, cleaned as the route does); {"op": "searchError", "status", "body"} for a failed search
// Answer: {"id", "ok": true, "result", "fetches"} or {"id", "ok": false, "error", "errorClass",
// "httpStatus", "fetches"}. "fetches" lists every HTTP call the code made (the tag search), with
// status, time and body; "httpStatus" is what /api/transformSentence would answer (400 for a
// ChatQueryConversionError, 500 otherwise). Start with
//   node --import ./register.mjs ./bridge.mjs     (FRONTEND_ROOT, SPOT_TAG_SEARCH_URL set)
import path from "node:path";
import readline from "node:readline";
import { pathToFileURL } from "node:url";

const ROOT = process.env.FRONTEND_ROOT || "/frontend";
const MAX_BODY = 200_000;

let fetches = [];
let requestId = null;
const realFetch = globalThis.fetch;

// BRIDGE_MIN_GAP_MS (the monitor): at most one request per gap to one host.
const gapMs = Number(process.env.BRIDGE_MIN_GAP_MS || 0);
const lastCall = new Map();

globalThis.fetch = async (input, init = {}) => {
  const url = typeof input === "string" ? input : input.url ?? String(input);
  if (gapMs > 0) {
    const host = new URL(url).host;
    const wait = (lastCall.get(host) || 0) + gapMs - Date.now();
    lastCall.set(host, Date.now() + Math.max(wait, 0));
    if (wait > 0) await new Promise((resolve) => setTimeout(resolve, wait));
  }
  const headers = new Headers(init.headers || {});
  if (requestId) headers.set("X-Request-ID", requestId);
  // The monitor (spotbench/monitor) holds a read-only token, not the secret: the frontend's own code
  // signs with a placeholder secret and this call is sent with the monitor's token instead.
  if (process.env.BRIDGE_AUTHORIZATION) {
    headers.set("Authorization", process.env.BRIDGE_AUTHORIZATION);
    headers.set("X-Spot-User", "monitor");
  }
  const record = { url, method: init.method || "GET", startedAt: new Date().toISOString() };
  fetches.push(record);
  const start = performance.now();
  try {
    const response = await realFetch(input, { ...init, headers });
    const text = await response.clone().text();
    record.status = response.status;
    record.seconds = (performance.now() - start) / 1000;
    try {
      record.body = JSON.parse(text);
    } catch {
      record.body = text.slice(0, MAX_BODY);
    }
    return response;
  } catch (error) {
    record.status = 0;
    record.seconds = (performance.now() - start) / 1000;
    record.error = `${error?.name || "Error"}: ${error?.message || error}`;
    throw error;
  }
};

const load = (file) => import(pathToFileURL(path.join(ROOT, file)).href);
const conversion = await load("src/lib/chatQuery.server.ts");
const chat = await load("src/lib/chat.ts");
const summaryModule = await load("src/lib/searchSummary.ts");
const resultModule = await load("src/lib/chatResult.ts");
const errorsModule = await load("src/lib/apiErrors.ts");

const OPS = {
  convert: (req) => conversion.chatQueryToSpotQuery(req.query),
  sync: (req) => chat.syncChatQuery(req.chatQuery, req.spotQuery),
  merge: (req) =>
    chat.mergeChatTurn({ current: req.current, sent: req.sent, received: req.received, imr: req.imr }),
  summary: (req) => summaryModule.summaryOf({ spotQuery: req.spotQuery, chatQuery: req.chatQuery }),
  searchResult: (req) => resultModule.cleanSearchResult(resultModule.searchResultOf(req.data)) ?? null,
  searchError: (req) => {
    const body = req.body;
    const errorType = errorsModule.errorTypeOf(req.status, body, "unknownError");
    const detail = body && typeof body.detail === "string" ? body.detail : undefined;
    return resultModule.searchErrorOf(new errorsModule.ApiError({ errorType, detail, status: req.status }));
  },
  call: async (req) => {
    const file = String(req.module || "");
    if (!/^src\/lib\/[A-Za-z0-9_.\/-]+\.tsx?$/.test(file) || file.includes("..")) {
      throw new Error(`call: '${file}' is not a module of src/lib/`);
    }
    const module = await load(file);
    if (typeof module[req.fn] !== "function") throw new Error(`call: ${file} exports no function '${req.fn}'`);
    return await module[req.fn](...(req.args || []));
  },
};

const answer = (message) => process.stdout.write(JSON.stringify(message) + "\n");
answer({ id: 0, ok: true, result: { ready: true, ops: Object.keys(OPS), node: process.version } });

for await (const line of readline.createInterface({ input: process.stdin, crlfDelay: Infinity })) {
  if (!line.trim()) continue;
  let req;
  try {
    req = JSON.parse(line);
  } catch (error) {
    answer({ id: null, ok: false, error: `bad request: ${error.message}`, errorClass: "BadRequest", fetches: [] });
    continue;
  }
  fetches = [];
  requestId = req.requestId || null;
  try {
    const op = OPS[req.op];
    if (!op) throw new Error(`unknown op '${req.op}'`);
    answer({ id: req.id, ok: true, result: await op(req), fetches });
  } catch (error) {
    const conversionError = error instanceof conversion.ChatQueryConversionError;
    answer({
      id: req.id,
      ok: false,
      error: error?.message || String(error),
      errorClass: conversionError ? "ChatQueryConversionError" : error?.name || "Error",
      httpStatus: conversionError ? 400 : 500,
      fetches,
    });
  }
}
