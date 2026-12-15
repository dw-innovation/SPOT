import { createHmac } from 'node:crypto';

// The SPOT service token: a short-lived HS256 JWT signed with
// the secret every SPOT service shares (`SERVICE_TOKEN_SECRET`), made here on the server for each
// call to the tag search. The same format is made and read by `service_auth.py` in the Python
// services and by the frontend's `serviceToken.server.ts`. `SERVICE_AUTH=off` sends none.

const ISSUER = 'spot';
export const MIN_SECRET_LENGTH = 16;
export const TOKEN_SECONDS = 300;

type Env = Record<string, string | undefined>;

const b64 = (value: Buffer | string): string => Buffer.from(value).toString('base64url');

export const serviceAuthEnabled = (env: Env): boolean =>
	!['off', 'false', '0', 'no'].includes((env.SERVICE_AUTH || 'on').trim().toLowerCase());

/** A token for `sub` (scope `service`) valid for `ttl` seconds; throws when the secret is unusable. */
export const mintServiceToken = (
	secret: string,
	sub = 'editor',
	ttl = TOKEN_SECONDS,
	now = Date.now() / 1000
): string => {
	if (secret.length < MIN_SECRET_LENGTH) {
		throw new Error(`SERVICE_TOKEN_SECRET must be at least ${MIN_SECRET_LENGTH} characters`);
	}
	const issued = Math.floor(now);
	const header = b64(JSON.stringify({ alg: 'HS256', typ: 'JWT' }));
	const payload = b64(
		JSON.stringify({ iss: ISSUER, sub, scope: 'service', iat: issued, exp: issued + ttl })
	);
	const signature = createHmac('sha256', secret).update(`${header}.${payload}`).digest('base64url');
	return `${header}.${payload}.${signature}`;
};

/** The headers that sign a call to the tag search, or none when the check is off. */
export const serviceAuthHeaders = (env: Env): Record<string, string> => {
	if (!serviceAuthEnabled(env)) return {};
	return { Authorization: `Bearer ${mintServiceToken(env.SERVICE_TOKEN_SECRET || '')}` };
};
