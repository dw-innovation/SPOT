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
	and: OsmTagCondition[];
}

export type OsmTagOrItem = OsmTagCondition | OsmTagAnd;

export interface OsmTagOr {
	or: OsmTagOrItem[];
}

export interface OsmTagAnd {
	and: OsmTagCondition[];
}

export type OsmTagImrItem = OsmTagOr | OsmTagAnd;

export interface OsmTagSearchResult {
	imr: OsmTagImrItem[];
	name: string;
	score: number;
}
