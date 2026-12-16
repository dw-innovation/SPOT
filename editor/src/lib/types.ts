export interface OsmTagSearchParams {
	word: string;
	limit?: number;
	detail?: boolean;
}

export interface OsmTagCondition {
	key: string;
	operator: string;
	value: string;
}

export interface OsmTagAnd {
	and: (OsmTagCondition | OsmTagOr)[];
}

export interface OsmTagOr {
	or: (OsmTagCondition | OsmTagAnd)[];
}

export type OsmTagImrItem = OsmTagOr | OsmTagAnd;

export interface OsmTagSearchResult {
	imr: OsmTagImrItem[];
	name: string;
	score: number;
	cluster_id?: string;
	descriptors?: string[];
}

/** One bundle of the tag list, as the tag search serves it (`GET /bundles`). */
export interface BundleListEntry {
	id: string;
	name: string;
	descriptors: string[];
	tags: string;
	imr: OsmTagImrItem[];
	area_point: string;
	core_prop: string;
	row: number;
}

export interface BundleList {
	version: string;
	count: number;
	bundles: BundleListEntry[];
}
