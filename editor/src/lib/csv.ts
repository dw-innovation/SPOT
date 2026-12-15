// The tag list's CSV (the tag search repository's `datasets/SPOT_OSM-tag-bundles.csv`): columns
// index, descriptors, area/point, core/prop, tags; UTF-8, `\n` line ends, quotes only where needed
// (the list's standard form, which its checks require). A pull request of the editor changes only
// the rows it means to change, so its diff shows exactly that.

export const COLUMNS = ['index', 'descriptors', 'area/point', 'core/prop', 'tags'] as const;
const COL_INDEX = 0;
const COL_DESCRIPTORS = 1;
const COL_TAGS = 4;

/** Every row of a CSV text (RFC 4180: quoted fields may hold commas, quotes as "" and line ends). */
export function parseCsv(text: string): string[][] {
	const rows: string[][] = [];
	let row: string[] = [];
	let field = '';
	let quoted = false;
	for (let i = 0; i < text.length; i++) {
		const ch = text[i];
		if (quoted) {
			if (ch === '"' && text[i + 1] === '"') {
				field += '"';
				i++;
			} else if (ch === '"') {
				quoted = false;
			} else {
				field += ch;
			}
		} else if (ch === '"') {
			quoted = true;
		} else if (ch === ',') {
			row.push(field);
			field = '';
		} else if (ch === '\n' || ch === '\r') {
			if (ch === '\r' && text[i + 1] === '\n') i++;
			row.push(field);
			rows.push(row);
			row = [];
			field = '';
		} else {
			field += ch;
		}
	}
	// The last row, when the text does not end with a line end.
	if (field !== '' || row.length) {
		row.push(field);
		rows.push(row);
	}
	return rows;
}

/** One field as the list writes it: quoted only when it holds a comma, a quote or a line end. */
export function escapeCsvField(value: string): string {
	if (/[",\n\r]/.test(value)) return `"${value.replace(/"/g, '""')}"`;
	return value;
}

export const serializeRow = (fields: string[]): string => fields.map(escapeCsvField).join(',');

export const serializeCsv = (rows: string[][]): string =>
	rows.map(serializeRow).join('\n') + (rows.length ? '\n' : '');

const words = (value: string): string[] =>
	value
		.split('|')
		.map((w) => w.trim().toLowerCase())
		.filter(Boolean);

/** The same descriptors, ignoring case, spaces and repeats (the search index lower-cases them). */
export const sameDescriptors = (a: string, b: string): boolean =>
	JSON.stringify([...new Set(words(a))]) === JSON.stringify([...new Set(words(b))]);

export interface RowChange {
	content: string;
	oldDescriptors: string;
	oldTags: string;
	newDescriptors: string;
}

/**
 * The list with one bundle's tags (and descriptors, when they really differ) replaced; every other
 * line is kept byte for byte. Throws when the id is not in the list.
 */
export function updateBundleRow(
	content: string,
	clusterId: string,
	tags: string,
	descriptors?: string
): RowChange {
	const rows = parseCsv(content);
	// Row 0 is the header line, so it is never matched.
	const at = rows.findIndex((row, n) => n > 0 && row[COL_INDEX]?.trim() === clusterId);
	if (at < 0) throw new Error(`Cluster ID ${clusterId} not found in the tag list`);
	const fields = [...rows[at]];
	while (fields.length < COLUMNS.length) fields.push('');
	const oldDescriptors = fields[COL_DESCRIPTORS];
	const oldTags = fields[COL_TAGS];
	fields[COL_TAGS] = tags;
	if (descriptors && !sameDescriptors(descriptors, oldDescriptors)) {
		fields[COL_DESCRIPTORS] = descriptors;
	}
	// Edit only the row's own line when the parsed row, written back, equals exactly one raw
	// line; otherwise the whole file is written again (below).
	const original = serializeRow(rows[at]);
	const lines = content.split('\n');
	const line = lines.indexOf(original);
	let updated: string;
	if (line >= 0 && lines.indexOf(original, line + 1) < 0) {
		lines[line] = serializeRow(fields);
		updated = lines.join('\n');
	} else {
		rows[at] = fields; // a row not in the standard form: the whole file is written in it
		updated = serializeCsv(rows);
	}
	return { content: updated, oldDescriptors, oldTags, newDescriptors: fields[COL_DESCRIPTORS] };
}

/**
 * The list with a new bundle at its end. `area/point` and `core/prop` stay empty for the reviewer
 * (the list's checks accept empty; a placeholder such as POINT/AREA would fail them).
 */
export function appendBundleRow(
	content: string,
	clusterId: string,
	descriptors: string,
	tags: string
) {
	const row = serializeRow([clusterId, descriptors, '', '', tags]);
	return content.trimEnd() + '\n' + row + '\n';
}

/** The note every pull request of the editor carries: what the reviewer still has to do. */
export const reviewerNote = (file: string): string =>
	[
		'---',
		'',
		`Made by the SPOT tag editor. Before merging, on this branch: \`python -m app.search_engine.bundle_sheet\``,
		`(it checks \`${file}\` row by row and writes the index file, \`datasets/imr-tag-search-indices.jsonl\`;`,
		'the check "the index file is not stale" fails until that file is committed). Fill in `area/point` and',
		'`core/prop` of a new bundle where they are empty.'
	].join('\n');
