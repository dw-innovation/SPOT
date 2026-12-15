import { serviceAuthHeaders } from './serviceToken';
import { bundleListUrl } from './settings';

type Env = Record<string, string | undefined>;
type Fetch = typeof fetch;

/**
 * The tag list from the tag search (`GET /bundles`), asked with the service token.
 * Passes the browser's `If-None-Match` on, so an unchanged list is a 304 without a body.
 */
export async function fetchBundleList(
	env: Env,
	ifNoneMatch: string | null,
	fetcher: Fetch = fetch
): Promise<Response> {
	const url = bundleListUrl(env);
	if (!url) {
		return Response.json({ error: 'BUNDLE_LIST_URL (or TAG_API) not configured' }, { status: 500 });
	}
	const headers: Record<string, string> = { ...serviceAuthHeaders(env) };
	if (ifNoneMatch) headers['If-None-Match'] = ifNoneMatch;
	const upstream = await fetcher(url, { headers });
	const passOn: Record<string, string> = { 'Cache-Control': 'no-cache' };
	const etag = upstream.headers.get('etag');
	if (etag) passOn.ETag = etag;
	if (upstream.status === 304) return new Response(null, { status: 304, headers: passOn });
	if (!upstream.ok) {
		return Response.json(
			{ error: `The tag list did not answer: ${upstream.status} ${upstream.statusText}` },
			// A 401 from the tag search is our own service token failing, not the browser's
			// sign-in, so it is shown as a bad gateway.
			{ status: upstream.status === 401 ? 502 : upstream.status }
		);
	}
	return new Response(await upstream.text(), {
		status: 200,
		headers: { ...passOn, 'Content-Type': 'application/json' }
	});
}
