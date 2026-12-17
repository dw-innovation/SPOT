/**
 * Escape a value for safe inclusion in a CSV field.
 * Wraps in double quotes if the value contains commas, quotes, or newlines.
 * Inner double quotes are escaped by doubling them (RFC 4180).
 */
export function escapeCsvField(value: string): string {
	if (value.includes('"') || value.includes(',') || value.includes('\n') || value.includes('\r')) {
		return `"${value.replace(/"/g, '""')}"`;
	}
	return value;
}

/**
 * Validate that a string looks like a UUID (v4).
 */
export function isValidUuid(value: string): boolean {
	return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
}

/**
 * Strip characters that are unsafe in git branch names.
 */
export function sanitizeBranchSegment(value: string): string {
	return value.replace(/[^a-zA-Z0-9_-]/g, '');
}
