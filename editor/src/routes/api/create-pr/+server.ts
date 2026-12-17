import { json } from '@sveltejs/kit';
import { GITHUB_TOKEN, GITHUB_ASSIGNEE } from '$env/static/private';
import { escapeCsvField, isValidUuid } from '$lib/sanitize';
import type { RequestHandler } from './$types';

// CSV columns: index(0), descriptors(1), area/point(2), core/prop(3), tags(4)
const COL_INDEX = 0;
const COL_DESCRIPTORS = 1;
const COL_TAGS = 4;

/**
 * Parse a single CSV line respecting quoted fields.
 * Handles the format: field,field,"field with, commas",field
 */
function parseCsvLine(line: string): string[] {
	const fields: string[] = [];
	let current = '';
	let inQuotes = false;

	for (let i = 0; i < line.length; i++) {
		const ch = line[i];
		if (ch === '"') {
			inQuotes = !inQuotes;
		} else if (ch === ',' && !inQuotes) {
			fields.push(current);
			current = '';
		} else {
			current += ch;
		}
	}
	fields.push(current);
	return fields;
}

/**
 * Produce a diff-fenced code block showing only the tokens that changed.
 * Tokens removed from `oldVal` get a `- ` line; tokens added in `newVal` get a `+ ` line.
 * Unchanged tokens are omitted.
 * If nothing changed, returns a plain code block with the current value.
 */
function tokenDiff(oldVal: string, newVal: string, separator: RegExp): string {
	if (oldVal === newVal) return `\`\`\`\n${oldVal}\n\`\`\``;

	const oldTokens = oldVal.split(separator).map((t) => t.trim()).filter(Boolean);
	const newTokens = newVal.split(separator).map((t) => t.trim()).filter(Boolean);
	const oldSet = new Set(oldTokens);
	const newSet = new Set(newTokens);

	const removed = oldTokens.filter((t) => !newSet.has(t));
	const added = newTokens.filter((t) => !oldSet.has(t));

	const lines: string[] = [];
	for (const t of removed) lines.push(`- ${t}`);
	for (const t of added) lines.push(`+ ${t}`);

	return `\`\`\`diff\n${lines.join('\n')}\n\`\`\``;
}

/**
 * Serialize fields back to a CSV line, properly escaping all fields (RFC 4180).
 */
function serializeCsvLine(fields: string[]): string {
	return fields.map((field) => escapeCsvField(field)).join(',');
}

export const POST: RequestHandler = async ({ request }) => {
	if (!GITHUB_TOKEN) {
		return json({ error: 'GitHub token not configured' }, { status: 500 });
	}

	const { clusterId, humanReadable, descriptors } = await request.json();

	if (!clusterId || !humanReadable) {
		return json({ error: 'Missing required fields: clusterId and humanReadable' }, { status: 400 });
	}

	if (!isValidUuid(clusterId)) {
		return json({ error: 'Invalid clusterId format' }, { status: 400 });
	}

	try {
		const owner = 'dw-innovation';
		const repo = 'kid2-spot';
		const filePath = 'SPOT_OSM-tag-bundles.csv';
		const branchName = `update-tags-${clusterId.substring(0, 8)}-${Date.now()}`;

		// Get default branch
		const repoResponse = await fetch(`https://api.github.com/repos/${owner}/${repo}`, {
			headers: {
				Authorization: `Bearer ${GITHUB_TOKEN}`,
				Accept: 'application/vnd.github.v3+json'
			}
		});

		if (!repoResponse.ok) {
			throw new Error(`Failed to fetch repo: ${repoResponse.statusText}`);
		}

		const repoData = await repoResponse.json();
		const defaultBranch = repoData.default_branch;

		// Get latest commit SHA
		const refResponse = await fetch(
			`https://api.github.com/repos/${owner}/${repo}/git/ref/heads/${defaultBranch}`,
			{
				headers: {
					Authorization: `Bearer ${GITHUB_TOKEN}`,
					Accept: 'application/vnd.github.v3+json'
				}
			}
		);

		if (!refResponse.ok) {
			throw new Error(`Failed to fetch ref: ${refResponse.statusText}`);
		}

		const refData = await refResponse.json();
		const latestCommitSha = refData.object.sha;

		// Create new branch
		const createBranchResponse = await fetch(
			`https://api.github.com/repos/${owner}/${repo}/git/refs`,
			{
				method: 'POST',
				headers: {
					Authorization: `Bearer ${GITHUB_TOKEN}`,
					Accept: 'application/vnd.github.v3+json',
					'Content-Type': 'application/json'
				},
				body: JSON.stringify({
					ref: `refs/heads/${branchName}`,
					sha: latestCommitSha
				})
			}
		);

		if (!createBranchResponse.ok) {
			const errorData = await createBranchResponse.json();
			throw new Error(
				`Failed to create branch: ${errorData.message || createBranchResponse.statusText}`
			);
		}

		// Fetch CSV file
		const fileResponse = await fetch(
			`https://api.github.com/repos/${owner}/${repo}/contents/${filePath}?ref=${defaultBranch}`,
			{
				headers: {
					Authorization: `Bearer ${GITHUB_TOKEN}`,
					Accept: 'application/vnd.github.v3+json'
				}
			}
		);

		if (!fileResponse.ok) {
			throw new Error(`Failed to fetch file: ${fileResponse.statusText}`);
		}

		const fileData = await fileResponse.json();
		const fileSha = fileData.sha;
		const currentContent = Buffer.from(fileData.content, 'base64').toString('utf-8');

		// Parse CSV and update the matching row
		const lines = currentContent.split('\n');
		const updatedLines: string[] = [];
		let rowUpdated = false;
		let oldDescriptors = '';
		let oldTags = '';

		for (let i = 0; i < lines.length; i++) {
			const line = lines[i];

			// Keep header as-is
			if (i === 0) {
				updatedLines.push(line);
				continue;
			}

			// Preserve empty lines (e.g. trailing newline)
			if (!line.trim()) {
				updatedLines.push(line);
				continue;
			}

			const fields = parseCsvLine(line);

			if (fields[COL_INDEX] === clusterId) {
				oldDescriptors = fields[COL_DESCRIPTORS] ?? '';
				oldTags = fields[COL_TAGS] ?? '';
				fields[COL_TAGS] = humanReadable;
				if (descriptors) {
					fields[COL_DESCRIPTORS] = descriptors;
				}
				updatedLines.push(serializeCsvLine(fields));
				rowUpdated = true;
			} else {
				updatedLines.push(line);
			}
		}

		if (!rowUpdated) {
			throw new Error(`Cluster ID ${clusterId} not found in CSV`);
		}

		const newContent = updatedLines.join('\n');

		// Update file in new branch
		const updateFileResponse = await fetch(
			`https://api.github.com/repos/${owner}/${repo}/contents/${filePath}`,
			{
				method: 'PUT',
				headers: {
					Authorization: `Bearer ${GITHUB_TOKEN}`,
					Accept: 'application/vnd.github.v3+json',
					'Content-Type': 'application/json'
				},
				body: JSON.stringify({
					message: `Update OSM tag bundle for cluster ${clusterId.substring(0, 8)}`,
					content: Buffer.from(newContent).toString('base64'),
					sha: fileSha,
					branch: branchName
				})
			}
		);

		if (!updateFileResponse.ok) {
			const errorData = await updateFileResponse.json();
			throw new Error(
				`Failed to update file: ${errorData.message || updateFileResponse.statusText}`
			);
		}

		// Build token-level diff sections for descriptors and tags
		const newDescriptors = descriptors || oldDescriptors;
		const descriptorsDiff = tokenDiff(oldDescriptors, newDescriptors, /[|]/);
		const tagsDiff = tokenDiff(oldTags, humanReadable, /,\s*/);

		// Create pull request
		const prResponse = await fetch(`https://api.github.com/repos/${owner}/${repo}/pulls`, {
			method: 'POST',
			headers: {
				Authorization: `Bearer ${GITHUB_TOKEN}`,
				Accept: 'application/vnd.github.v3+json',
				'Content-Type': 'application/json'
			},
			body: JSON.stringify({
				title: `Update OSM tag bundle (cluster ${clusterId.substring(0, 8)})`,
				body: `This PR updates an OSM tag bundle in \`${filePath}\`\n\n**Cluster ID:** \`${clusterId}\`\n\n## Descriptors\n\n${descriptorsDiff}\n\n## Tags\n\n${tagsDiff}`,
				head: branchName,
				base: defaultBranch
			})
		});

		if (!prResponse.ok) {
			const errorData = await prResponse.json();
			throw new Error(`Failed to create PR: ${errorData.message || prResponse.statusText}`);
		}

		const prData = await prResponse.json();

		if (GITHUB_ASSIGNEE) {
			await fetch(
				`https://api.github.com/repos/${owner}/${repo}/issues/${prData.number}/assignees`,
				{
					method: 'POST',
					headers: {
						Authorization: `Bearer ${GITHUB_TOKEN}`,
						Accept: 'application/vnd.github.v3+json',
						'Content-Type': 'application/json'
					},
					body: JSON.stringify({
						assignees: [GITHUB_ASSIGNEE]
					})
				}
			);
		}

		return json({ success: true, prUrl: prData.html_url });
	} catch (error) {
		console.error('Error creating PR:', error);
		return json(
			{ error: error instanceof Error ? error.message : 'Unknown error' },
			{ status: 500 }
		);
	}
};
