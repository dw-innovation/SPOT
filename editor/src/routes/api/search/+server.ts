import { json } from '@sveltejs/kit';
import { env } from '$env/dynamic/private';
import { serviceAuthHeaders } from '$lib/server/serviceToken';
import type { RequestHandler } from './$types';

// The tag search, asked by this server with the SPOT service token (the tag search refuses calls
// without one).
export const GET: RequestHandler = async ({ url }) => {
	const tagApi = (env.TAG_API || '').trim();
	if (!tagApi) {
		return json({ error: 'TAG_API not configured' }, { status: 500 });
	}

	const searchParams = new URLSearchParams();
	for (const key of ['word', 'limit', 'detail']) {
		const value = url.searchParams.get(key);
		if (value !== null) {
			searchParams.set(key, value);
		}
	}

	const response = await fetch(`${tagApi}?${searchParams.toString()}`, {
		headers: serviceAuthHeaders(env)
	});

	if (!response.ok) {
		return json(
			{ error: `Upstream API error: ${response.statusText}` },
			{ status: response.status }
		);
	}

	const data = await response.json();
	return json(data);
};
