import { describe, expect, it } from 'vitest';
import { basicAuthProblem } from './basicAuth';

// The editor opens pull requests with the server's GitHub token, and anyone could use it.
// EDITOR_PASSWORD puts a password in front of every page and route; unset, it stays open.

describe('the password in front', () => {
	const basic = (user: string, password: string) =>
		`Basic ${Buffer.from(`${user}:${password}`).toString('base64')}`;

	it('lets every request through when EDITOR_PASSWORD is unset (as before)', () => {
		expect(basicAuthProblem(null, {})).toBeNull();
	});

	it('asks for the password when it is set, and lets the right one through', () => {
		const env = { EDITOR_PASSWORD: 'open-sesame' };
		expect(basicAuthProblem(null, env)?.status).toBe(401);
		expect(basicAuthProblem(null, env)?.headers.get('www-authenticate')).toMatch(/^Basic/);
		expect(basicAuthProblem(basic('spot', 'wrong'), env)?.status).toBe(401);
		expect(basicAuthProblem(basic('other', 'open-sesame'), env)?.status).toBe(401);
		expect(basicAuthProblem(basic('spot', 'open-sesame'), env)).toBeNull();
		expect(
			basicAuthProblem(basic('me', 'pw'), { EDITOR_PASSWORD: 'pw', EDITOR_USER: 'me' })
		).toBeNull();
	});
});
