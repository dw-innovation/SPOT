import { timingSafeEqual } from 'node:crypto';

// The editor opens pull requests with the server's GitHub token, so who may use it is
// asked for: `EDITOR_PASSWORD` (user `EDITOR_USER`, default `spot`) puts a password in front of
// every page and route. Unset, the editor stays open as before (a deployment decision).

type Env = Record<string, string | undefined>;

const same = (a: string, b: string): boolean => {
	const x = Buffer.from(a);
	const y = Buffer.from(b);
	return x.length === y.length && timingSafeEqual(x, y);
};

/** null when the request may pass, else the 401 to answer. */
export const basicAuthProblem = (authorization: string | null, env: Env): Response | null => {
	const password = env.EDITOR_PASSWORD || '';
	if (!password) return null;
	const user = env.EDITOR_USER || 'spot';
	const [scheme, encoded] = (authorization || '').split(' ');
	if (scheme?.toLowerCase() === 'basic' && encoded) {
		const decoded = Buffer.from(encoded, 'base64').toString('utf-8');
		const at = decoded.indexOf(':');
		// Split at the first colon (a password may hold colons); an empty user never matches.
		if (at > 0 && same(decoded.slice(0, at), user) && same(decoded.slice(at + 1), password)) {
			return null;
		}
	}
	return new Response('Sign-in required', {
		status: 401,
		headers: { 'WWW-Authenticate': 'Basic realm="SPOT tag editor", charset="UTF-8"' }
	});
};
