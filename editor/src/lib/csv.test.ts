import { describe, expect, it } from 'vitest';
import { appendBundleRow, parseCsv, sameDescriptors, serializeCsv, updateBundleRow } from './csv';

// The editor's pull requests change only the rows they mean to, in
// the list's standard form, so the tag search's checks pass and the diff is readable. Before, the
// parser dropped quote characters ("" inside a field), split fields holding a line end, and an
// edit lower-cased every descriptor of the row because the search index holds them lower case.

const A = '5af6d756-4294-4c76-879d-50fc559dcb8c';
const B = '1cb186c8-c9a7-4fb1-88c4-156c7e0171a6';
const LIST =
	'index,descriptors,area/point,core/prop,tags\n' +
	`${A},cafe|Coffee shop,point,core,"amenity=cafe, shop=coffee"\n` +
	`${B},"the ""old"" pub",point,core,amenity=pub\n`;

describe('the tag list CSV', () => {
	it('reads quoted fields with commas, quotes and line ends', () => {
		const rows = parseCsv(LIST + `x,"two\nlines",,,a=b\n`);
		expect(rows[1][4]).toBe('amenity=cafe, shop=coffee');
		expect(rows[2][1]).toBe('the "old" pub');
		expect(rows[3][1]).toBe('two\nlines');
		expect(rows).toHaveLength(4);
	});

	it('writes the same text back (the standard form)', () => {
		expect(serializeCsv(parseCsv(LIST))).toBe(LIST);
	});

	it('changes one row and keeps every other line byte for byte', () => {
		const change = updateBundleRow(LIST, A, 'amenity=cafe, shop=coffee, cuisine=coffee_shop');
		const before = LIST.split('\n');
		const after = change.content.split('\n');
		expect(after[0]).toBe(before[0]);
		expect(after[2]).toBe(before[2]);
		expect(after[1]).toBe(
			`${A},cafe|Coffee shop,point,core,"amenity=cafe, shop=coffee, cuisine=coffee_shop"`
		);
		expect(change.oldTags).toBe('amenity=cafe, shop=coffee');
	});

	it('keeps the descriptors as written when only their case differs', () => {
		const change = updateBundleRow(LIST, A, 'amenity=cafe', 'cafe|coffee shop');
		expect(change.content.split('\n')[1]).toBe(`${A},cafe|Coffee shop,point,core,amenity=cafe`);
		expect(sameDescriptors('cafe|Coffee shop', 'cafe| coffee shop|cafe')).toBe(true);
	});

	it('takes new descriptors when they differ', () => {
		const change = updateBundleRow(LIST, A, 'amenity=cafe', 'cafe|coffee shop|bistro');
		expect(change.content.split('\n')[1]).toBe(
			`${A},cafe|coffee shop|bistro,point,core,amenity=cafe`
		);
	});

	it('refuses an id the list does not have', () => {
		expect(() => updateBundleRow(LIST, '00000000-0000-4000-8000-000000000000', 'a=b')).toThrow(
			/not found in the tag list/
		);
	});

	it('adds a new bundle at the end with area/point and core/prop left for the reviewer', () => {
		const id = '3be33ef8-056e-4725-8fbc-b1a3032d68e2';
		const text = appendBundleRow(LIST, id, 'bank|atm', 'amenity=bank, amenity=atm');
		expect(text).toBe(LIST + `${id},bank|atm,,,"amenity=bank, amenity=atm"\n`);
		expect(text).not.toMatch(/POINT\/AREA|CORE\/PROP/);
	});
});
