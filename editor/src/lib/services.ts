import { PUBLIC_TAG_API } from '$env/static/public';
import type {
	OsmTagSearchParams,
	OsmTagSearchResult,
	OsmTagImrItem,
	OsmTagCondition
} from './types';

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

/**
 * Converts an IMR (Internal Match Representation) structure to a human-readable syntax.
 *
 * Examples:
 * - Single condition: "tourism=picnic_site"
 * - OR conditions: "tourism=picnic_site, leisure=picnic_table"
 * - AND conditions: "amenity=shelter AND shelter_type=picnic_shelter"
 * - Mixed: "tourism=picnic_site, amenity=shelter AND shelter_type=picnic_shelter"
 *
 * @param imr - Array of IMR items (OR/AND groups)
 * @returns Human-readable string representation
 */
export const imrToHumanReadable = (imr: OsmTagImrItem[]): string => {
	const isCondition = (item: unknown): item is OsmTagCondition => {
		return (
			typeof item === 'object' &&
			item !== null &&
			'key' in item &&
			'operator' in item &&
			'value' in item
		);
	};

	const formatCondition = (condition: OsmTagCondition): string => {
		return `${condition.key}${condition.operator}${condition.value}`;
	};

	const formatGroup = (group: OsmTagImrItem): string => {
		if ('or' in group) {
			// OR group - recursively format each item
			const items = group.or.map((item) => {
				if (isCondition(item)) {
					// Simple condition
					return formatCondition(item);
				} else {
					// Nested group - format recursively
					return formatGroup(item as OsmTagImrItem);
				}
			});
			return items.join(', ');
		} else if ('and' in group) {
			// AND group - join with " AND "
			const items = group.and.map((item) => {
				if (isCondition(item)) {
					// Simple condition
					return formatCondition(item);
				} else {
					// Nested group - format recursively and wrap in parentheses
					return `(${formatGroup(item as OsmTagImrItem)})`;
				}
			});
			return items.join(' AND ');
		}
		return '';
	};

	// The top level is implicitly OR (comma-separated)
	const topLevelItems = imr.map(formatGroup);
	return topLevelItems.join(', ');
};
