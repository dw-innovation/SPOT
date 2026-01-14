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
