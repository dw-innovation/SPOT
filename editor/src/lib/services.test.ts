import { describe, expect, it } from 'vitest';
import { bundleAsResult, filterBundles } from './services';
import type { BundleListEntry } from './types';

// The page "All tag bundles" shows the list the tag search serves.

const bundle = (id: string, descriptors: string[], tags: string): BundleListEntry => ({
	id,
	name: descriptors[0],
	descriptors,
	tags,
	imr: [{ or: [{ key: 'amenity', operator: '=', value: 'cafe' }] }],
	area_point: 'point',
	core_prop: 'core',
	row: 2
});

describe('the bundle list page', () => {
	const list = [
		bundle('a1', ['cafe', 'coffee shop'], 'amenity=cafe'),
		bundle('b2', ['pub'], 'amenity=pub')
	];

	it('shows a bundle as the search shows a hit, with the list id', () => {
		expect(bundleAsResult(list[0])).toEqual({
			imr: list[0].imr,
			name: 'cafe',
			score: 1,
			cluster_id: 'a1',
			descriptors: ['cafe', 'coffee shop']
		});
	});

	it('filters by descriptor, tag or id, every word', () => {
		expect(filterBundles(list, '').length).toBe(2);
		expect(filterBundles(list, 'COFFEE').map((b) => b.id)).toEqual(['a1']);
		expect(filterBundles(list, 'amenity=pub').map((b) => b.id)).toEqual(['b2']);
		expect(filterBundles(list, 'cafe pub')).toEqual([]);
		expect(filterBundles(list, 'b2').map((b) => b.id)).toEqual(['b2']);
	});
});
