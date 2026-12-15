import type { Handle } from '@sveltejs/kit';
import { env } from '$env/dynamic/private';
import { basicAuthProblem } from '$lib/server/basicAuth';

export const handle: Handle = async ({ event, resolve }) => {
	return basicAuthProblem(event.request.headers.get('authorization'), env) ?? resolve(event);
};
