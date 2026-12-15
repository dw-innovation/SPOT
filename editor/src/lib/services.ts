import type {
	BundleListEntry,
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
	return fetchWithParams<OsmTagSearchResult[]>('/api/search', {
		word: params.word,
		limit: params.limit ?? 5,
		detail: params.detail ?? false
	});
};

/** A bundle of the list in the form the search results and the edit dialog use. */
export const bundleAsResult = (bundle: BundleListEntry): OsmTagSearchResult => ({
	imr: bundle.imr,
	name: bundle.name,
	// A listed bundle is not a search hit; 1 is a placeholder score.
	score: 1,
	cluster_id: bundle.id,
	descriptors: bundle.descriptors
});

/** The bundles whose id, descriptors or tags hold every word of `filter` (case ignored). */
export const filterBundles = (bundles: BundleListEntry[], filter: string): BundleListEntry[] => {
	const words = filter.toLowerCase().split(/\s+/).filter(Boolean);
	if (!words.length) return bundles;
	return bundles.filter((bundle) => {
		const text = `${bundle.id} ${bundle.descriptors.join(' ')} ${bundle.tags}`.toLowerCase();
		return words.every((word) => text.includes(word));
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
