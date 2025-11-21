import { PUBLIC_TAG_API } from '$env/static/public';
import type { OsmTagSearchParams, OsmTagSearchResult } from './types';

export const fetchWithParams = async <T = unknown>(
	url: string,
	params?: Record<string, string | number | boolean>
): Promise<T> => {
	const searchParams = new URLSearchParams();

	if (params) {
		Object.entries(params).forEach(([key, value]) => {
			searchParams.append(key, String(value));
		});
	}

	const fullUrl = params ? `${url}?${searchParams.toString()}` : url;
	const response = await fetch(fullUrl);

	if (!response.ok) {
		throw new Error(`HTTP ${response.status}: ${response.statusText}`);
	}

	return response.json();
};

export const searchOsmTag = async (params: OsmTagSearchParams): Promise<OsmTagSearchResult[]> => {
	return fetchWithParams<OsmTagSearchResult[]>(PUBLIC_TAG_API, {
		word: params.word,
		limit: params.limit ?? 5,
		detail: params.detail ?? false
	});
};
