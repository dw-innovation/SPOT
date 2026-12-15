import type { Collection, Document } from "mongodb";
import { MONITOR_USER } from "@/lib/monitorTraffic";

// Where the prompts are recorded. Two stores:
// - `requests`: the frontend's record of every sentence the app turns into a search, on the chat path and
//   the one-shot path (FE33): `date` (a Date), `userId`, `path`, `status`, the text with the user's agreement.
// - `nlpRequests`: the NLP API's own log, the one-shot path only: `timestamp` (a "YYYY-MM-DD HH:MM:SS"
//   string), `username`. Until the frontend wrote `requests`, it was the only record of prompts.
// The dashboard reads `requests`, and `nlpRequests` only for the time before the first `requests` record,
// so a one-shot prompt recorded in both counts once and the years before `requests` stay visible.

/** A user the counts leave out: an old test account of the NLP log, and the monitor. */
export const EXCLUDED_USERS = ["KID2-736b0", MONITOR_USER];

/** The NLP log's timestamp format for a date (UTC). */
export const nlpTimestamp = (date: Date): string => date.toISOString().slice(0, 19).replace("T", " ");

/** The `requests` records of a period, without the monitor's. */
export const requestsMatch = (startDate?: string, endDate?: string): Document[] => [
  ...(startDate && endDate
    ? [{ $match: { date: { $gte: new Date(startDate), $lte: new Date(endDate) } } }]
    : []),
  { $match: { userId: { $nin: [MONITOR_USER] } } },
];

/** The date of the first `requests` record, or null when there is none. */
export const firstRequestDate = async (requests: Collection): Promise<Date | null> => {
  const [first] =
    (await requests
      .aggregate<{ date: Date }>([{ $sort: { date: 1 } }, { $limit: 1 }, { $project: { _id: 0, date: 1 } }])
      .toArray()) ?? [];
  return first?.date ? new Date(first.date) : null;
};

/** A $match stage for `nlpRequests`: only what was recorded before `requests` began (none: everything). */
export const beforeRequests = (cutover: Date | null): Document[] =>
  cutover ? [{ $match: { timestamp: { $lt: nlpTimestamp(cutover) } } }] : [];

type Count = { date: string; count: number };

/** Adds up counts per date from several stores, sorted by date. */
export const mergeCounts = (...lists: Count[][]): Count[] => {
  const total = new Map<string, number>();
  for (const list of lists)
    for (const { date, count } of list ?? []) total.set(date, (total.get(date) ?? 0) + count);
  return [...total.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([date, count]) => ({ date, count }));
};

/** The number of different users per date, from (date, user) pairs of several stores. */
export const countUsersPerDate = (...lists: { date: string; user: string }[][]): Count[] => {
  const users = new Map<string, Set<string>>();
  for (const list of lists)
    for (const { date, user } of list ?? []) {
      if (!users.has(date)) users.set(date, new Set());
      users.get(date)!.add(user);
    }
  return mergeCounts([...users.entries()].map(([date, set]) => ({ date, count: set.size })));
};

/** The users with the most prompts across several stores, most first. */
export const topUsers = (limit: number, ...lists: { username: string; count: number }[][]) => {
  const total = new Map<string, number>();
  for (const list of lists)
    for (const { username, count } of list ?? []) total.set(username, (total.get(username) ?? 0) + count);
  return [...total.entries()]
    .map(([username, count]) => ({ username, count }))
    .sort((a, b) => b.count - a.count || a.username.localeCompare(b.username))
    .slice(0, limit);
};
