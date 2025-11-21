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

export interface OsmTagImrOr {
	or: OsmTagCondition[];
}

export interface OsmTagSearchResult {
	imr: OsmTagImrOr[];
	name: string;
	score: number;
}
