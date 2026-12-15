import { createUpstreamRoute } from "@/lib/createUpstreamRoute";
import { queryRequest } from "@/lib/requestContext";

export const maxDuration = 60;

// The client sends { spotQuery, prompt }; only the query goes to the API,
// the prompt goes into the error record.
export const POST = createUpstreamRoute({
  route: "/api/queryOSM",
  url: () => `${process.env.OSM_API}/run-spot-query`,
  buildBody: (data) => queryRequest(data).spotQuery,
  errorContext: (data) => queryRequest(data),
});
