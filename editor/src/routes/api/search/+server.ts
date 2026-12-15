import { json } from '@sveltejs/kit';
import { TAG_API } from '$env/static/private';
import type { RequestHandler } from './$types';

export const GET: RequestHandler = async ({ url }) => {
	if (!TAG_API) {
		return json({ error: 'TAG_API not configured' }, { status: 500 });
	}

	const searchParams = new URLSearchParams();
	for (const key of ['word', 'limit', 'detail']) {
		const value = url.searchParams.get(key);
		if (value !== null) {
			searchParams.set(key, value);
		}
	}

	const response = await fetch(`${TAG_API}?${searchParams.toString()}`);

	if (!response.ok) {
		return json(
			{ error: `Upstream API error: ${response.statusText}` },
			{ status: response.status }
		);
	}

	const data = await response.json();
	return json(data);
};
