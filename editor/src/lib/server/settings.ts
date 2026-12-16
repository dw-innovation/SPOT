// The editor's settings, read at run time (`$env/dynamic/private` in the routes; see README).

type Env = Record<string, string | undefined>;

export const DEFAULT_BUNDLE_REPO = 'dw-innovation/kid2-spot-osm-tag-search-api';
export const DEFAULT_BUNDLE_FILE = 'datasets/SPOT_OSM-tag-bundles.csv';

export interface EditorSettings {
	/** The tag search's search route, e.g. https://tags.example/search_osm_tag_v2 */
	tagApi: string;
	/** The tag search's bundle list, e.g. https://tags.example/bundles */
	bundleListUrl: string;
	/** Where the one tag list lives: the repository the pull requests go to, and the file. */
	bundleOwner: string;
	bundleRepo: string;
	bundleFile: string;
	githubToken: string;
	githubAssignee: string;
}

/** The bundle list's address: `BUNDLE_LIST_URL`, else the search route's `/bundles` beside it. */
export const bundleListUrl = (env: Env): string => {
	const given = (env.BUNDLE_LIST_URL || '').trim();
	if (given) return given;
	const search = (env.TAG_API || '').trim();
	if (!search) return '';
	return search.replace(/\/search_osm_tag_v2\/?$/, '').replace(/\/+$/, '') + '/bundles';
};

export const readSettings = (env: Env): EditorSettings => {
	const repo = (env.BUNDLE_REPO || DEFAULT_BUNDLE_REPO).trim();
	const [owner, name] = repo.split('/');
	if (!owner || !name || repo.split('/').length !== 2) {
		throw new Error(`BUNDLE_REPO must be <owner>/<repository>, not '${repo}'`);
	}
	return {
		tagApi: (env.TAG_API || '').trim(),
		bundleListUrl: bundleListUrl(env),
		bundleOwner: owner,
		bundleRepo: name,
		bundleFile: (env.BUNDLE_FILE || DEFAULT_BUNDLE_FILE).trim().replace(/^\/+/, ''),
		githubToken: (env.GITHUB_TOKEN || '').trim(),
		githubAssignee: (env.GITHUB_ASSIGNEE || '').trim()
	};
};
