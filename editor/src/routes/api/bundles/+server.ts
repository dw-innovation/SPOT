import { env } from '$env/dynamic/private';
import { fetchBundleList } from '$lib/server/bundleList';
import type { RequestHandler } from './$types';

// The tag list, as the tag search serves it (GET /bundles): the editor shows it from here, not
// from a copy of its own.
export const GET: RequestHandler = async ({ request }) =>
	fetchBundleList(env, request.headers.get('if-none-match'));
