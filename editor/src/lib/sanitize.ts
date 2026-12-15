export { escapeCsvField } from './csv';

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
