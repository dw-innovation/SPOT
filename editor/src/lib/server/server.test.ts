import { createHmac } from 'node:crypto';
import { describe, expect, it, vi } from 'vitest';
import { fetchBundleList } from './bundleList';
import { POST as createBundle } from '../../routes/api/create-bundle/+server';
import { POST as createPr } from '../../routes/api/create-pr/+server';
import { reviewerNote } from '../csv';
import { mintServiceToken, serviceAuthHeaders } from './serviceToken';
import { DEFAULT_BUNDLE_FILE, DEFAULT_BUNDLE_REPO, bundleListUrl, readSettings } from './settings';

// The editor reads the tag list from the tag search
// (GET /bundles, with the service token), its pull requests go to the one list in the tag search
// repository. Before, it searched without a token (the
// tag search answers 401 since the service token), wrote its pull requests to the umbrella repository's
// copy.

const SECRET = 'a-secret-for-the-tests-only';

const decode = (part: string) => JSON.parse(Buffer.from(part, 'base64url').toString('utf-8'));

describe('the service token', () => {
	it('is an HS256 JWT the SPOT services read (iss spot, sub editor, scope service)', () => {
		const token = mintServiceToken(SECRET, 'editor', 300, 1_000_000);
		const [header, payload, signature] = token.split('.');
		expect(decode(header)).toEqual({ alg: 'HS256', typ: 'JWT' });
		expect(decode(payload)).toEqual({
			iss: 'spot',
			sub: 'editor',
			scope: 'service',
			iat: 1_000_000,
			exp: 1_000_300
		});
		const expected = createHmac('sha256', SECRET)
			.update(`${header}.${payload}`)
			.digest('base64url');
		expect(signature).toBe(expected);
	});

	it('is refused with a short secret, and left out with SERVICE_AUTH=off', () => {
		expect(() => mintServiceToken('short')).toThrow(/at least 16/);
		expect(serviceAuthHeaders({ SERVICE_AUTH: 'off' })).toEqual({});
		expect(serviceAuthHeaders({ SERVICE_TOKEN_SECRET: SECRET }).Authorization).toMatch(/^Bearer /);
	});
});

describe('the settings', () => {
	it('send pull requests to the one tag list by default', () => {
		const settings = readSettings({ TAG_API: 'http://tags.local/search_osm_tag_v2' });
		expect(`${settings.bundleOwner}/${settings.bundleRepo}`).toBe(DEFAULT_BUNDLE_REPO);
		expect(DEFAULT_BUNDLE_REPO).toBe('dw-innovation/kid2-spot-osm-tag-search-api');
		expect(settings.bundleFile).toBe(DEFAULT_BUNDLE_FILE);
		expect(DEFAULT_BUNDLE_FILE).toBe('datasets/SPOT_OSM-tag-bundles.csv');
	});

	it('find the bundle list next to the search unless BUNDLE_LIST_URL says', () => {
		expect(bundleListUrl({ TAG_API: 'http://tags.local/search_osm_tag_v2' })).toBe(
			'http://tags.local/bundles'
		);
		expect(bundleListUrl({ TAG_API: 'x', BUNDLE_LIST_URL: 'http://other/bundles' })).toBe(
			'http://other/bundles'
		);
		expect(bundleListUrl({})).toBe('');
	});

	it('refuse a repository that is not owner/name', () => {
		expect(() => readSettings({ BUNDLE_REPO: 'just-a-name' })).toThrow(/BUNDLE_REPO/);
	});
});

describe('the bundle list', () => {
	const env = { TAG_API: 'http://tags.local/search_osm_tag_v2', SERVICE_TOKEN_SECRET: SECRET };

	it('is asked from the tag search with the token, and its version passed on', async () => {
		const calls: { url: string; headers: Record<string, string> }[] = [];
		const fake = (async (url: string, init: RequestInit) => {
			calls.push({ url, headers: init.headers as Record<string, string> });
			return new Response('{"version":"abc","count":0,"bundles":[]}', {
				status: 200,
				headers: { ETag: '"abc"' }
			});
		}) as unknown as typeof fetch;
		const answer = await fetchBundleList(env, null, fake);
		expect(calls[0].url).toBe('http://tags.local/bundles');
		expect(calls[0].headers.Authorization).toMatch(/^Bearer /);
		expect(answer.status).toBe(200);
		expect(answer.headers.get('etag')).toBe('"abc"');
		expect((await answer.json()).version).toBe('abc');
	});

	it('answers 304 for the same version', async () => {
		const fake = (async (_url: string, init: RequestInit) => {
			expect((init.headers as Record<string, string>)['If-None-Match']).toBe('"abc"');
			return new Response(null, { status: 304, headers: { ETag: '"abc"' } });
		}) as unknown as typeof fetch;
		expect((await fetchBundleList(env, '"abc"', fake)).status).toBe(304);
	});

	it('says so when it is not configured', async () => {
		expect((await fetchBundleList({}, null)).status).toBe(500);
	});
});

vi.mock('$env/dynamic/private', () => ({ env: { GITHUB_TOKEN: 't' } }));

describe('the pull requests', () => {
	const ID = '5af6d756-4294-4c76-879d-50fc559dcb8c';
	const LIST = `index,descriptors,area/point,core/prop,tags\n${ID},cafe,point,core,amenity=cafe\n`;

	// Runs a route with a fake GitHub; returns every call and the text of the pull request.
	const run = async (route: (event: never) => Response | Promise<Response>, body: object) => {
		const urls: string[] = [];
		let pr: { title: string; body: string } = { title: '', body: '' };
		let put = '';
		vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
			urls.push(`${init.method ?? 'GET'} ${url}`);
			const sent = init.body ? JSON.parse(init.body as string) : {};
			if (url.endsWith('/pulls')) {
				pr = sent;
				return Response.json({ html_url: 'https://pr/1', number: 1 });
			}
			if (init.method === 'PUT') put = Buffer.from(sent.content, 'base64').toString('utf-8');
			if (/\/contents\//.test(url) && !init.method) {
				return Response.json({ sha: 'f1', content: Buffer.from(LIST).toString('base64') });
			}
			if (url.endsWith('/kid2-spot-osm-tag-search-api'))
				return Response.json({ default_branch: 'main' });
			if (url.includes('/git/ref/heads/')) return Response.json({ object: { sha: 'c1' } });
			return Response.json({});
		});
		const answer = await route({
			request: new Request('http://x', { method: 'POST', body: JSON.stringify(body) })
		} as never);
		vi.unstubAllGlobals();
		return { urls, pr, put, answer: await answer.json() };
	};

	it('go to the tag search repository, change one row and tell the reviewer what is left', async () => {
		const out = await run(createPr, {
			clusterId: ID,
			humanReadable: 'amenity=cafe, shop=coffee',
			descriptors: 'cafe'
		});
		expect(out.answer).toEqual({ success: true, prUrl: 'https://pr/1' });
		expect(
			out.urls.every((u) => u.includes('/repos/dw-innovation/kid2-spot-osm-tag-search-api'))
		).toBe(true);
		expect(out.urls).toContain(
			`PUT https://api.github.com/repos/dw-innovation/kid2-spot-osm-tag-search-api/contents/${DEFAULT_BUNDLE_FILE}`
		);
		expect(out.put).toBe(LIST.replace('amenity=cafe\n', '"amenity=cafe, shop=coffee"\n'));
		// The text of the pull request as before, plus the reviewer's note.
		expect(out.pr.body).toBe(
			`This PR updates an OSM tag bundle in \`${DEFAULT_BUNDLE_FILE}\`\n\n**Cluster ID:** \`${ID}\`\n\n` +
				'## Descriptors\n\n```\ncafe\n```\n\n## Tags\n\n```diff\n+ shop=coffee\n```\n\n' +
				reviewerNote(DEFAULT_BUNDLE_FILE)
		);
		expect(out.pr.body).toContain('python -m app.search_engine.bundle_sheet');
	});

	it('add a new bundle with the same text as before, plus the reviewer note', async () => {
		const out = await run(createBundle, { descriptors: 'bank|atm', humanReadable: 'amenity=bank' });
		expect(out.answer.success).toBe(true);
		expect(out.pr.title).toBe('Add new OSM tag bundle: bank');
		expect(out.pr.body).toMatch(
			new RegExp(
				`^This PR adds a new OSM tag bundle to \`${DEFAULT_BUNDLE_FILE.replace(/\./g, '\\.')}\`\\n\\n## New Bundle\\n\\n\\*\\*Cluster ID`
			)
		);
		expect(out.pr.body).toContain(
			'**Descriptors:** bank, atm\n\n**Tags:**\n```\namenity=bank\n```\n\n' +
				reviewerNote(DEFAULT_BUNDLE_FILE)
		);
		expect(out.put.split('\n')[2]).toMatch(/^[0-9a-f-]{36},bank\|atm,,,amenity=bank$/);
	});
});
