// The monitor (kid2-spot-benchmark, `./bench monitor`) sends test sentences through the NLP now and then.
// The NLP records them under the username "monitor" whatever the request body says (it reads the service
// token's subject), and the dashboard's counts and exports leave them out (session 23b).
export const MONITOR_USER = "monitor";

/** A $match stage for the `nlpRequests` collection that drops the monitor's records. */
export const withoutMonitorRequests = { $match: { username: { $ne: MONITOR_USER } } };

/** A $match stage for the `errors` collection (its `userId`); a record without one stays. */
export const withoutMonitorErrors = { $match: { userId: { $ne: MONITOR_USER } } };
