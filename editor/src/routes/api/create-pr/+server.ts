import { json } from '@sveltejs/kit';
import { env } from '$env/dynamic/private';
import { isValidUuid } from '$lib/sanitize';
import { reviewerNote, updateBundleRow } from '$lib/csv';
import { readSettings } from '$lib/server/settings';
import type { RequestHandler } from './$types';

/**
 * Produce a diff-fenced code block showing only the tokens that changed.
 * Tokens removed from `oldVal` get a `- ` line; tokens added in `newVal` get a `+ ` line.
 * Unchanged tokens are omitted.
 * If nothing changed, returns a plain code block with the current value.
 */
function tokenDiff(oldVal: string, newVal: string, separator: RegExp): string {
	if (oldVal === newVal) return `\`\`\`\n${oldVal}\n\`\`\``;

	const oldTokens = oldVal
		.split(separator)
		.map((t) => t.trim())
		.filter(Boolean);
	const newTokens = newVal
		.split(separator)
		.map((t) => t.trim())
		.filter(Boolean);
	const oldSet = new Set(oldTokens);
	const newSet = new Set(newTokens);

	const removed = oldTokens.filter((t) => !newSet.has(t));
	const added = newTokens.filter((t) => !oldSet.has(t));

	const lines: string[] = [];
	for (const t of removed) lines.push(`- ${t}`);
	for (const t of added) lines.push(`+ ${t}`);

	return `\`\`\`diff\n${lines.join('\n')}\n\`\`\``;
}

export const POST: RequestHandler = async ({ request }) => {
	const settings = readSettings(env);
	const { githubToken: GITHUB_TOKEN, githubAssignee: GITHUB_ASSIGNEE } = settings;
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
		const owner = settings.bundleOwner;
		const repo = settings.bundleRepo;
		const filePath = settings.bundleFile;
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
		const change = updateBundleRow(currentContent, clusterId, humanReadable, descriptors);
		const newContent = change.content;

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
		const descriptorsDiff = tokenDiff(change.oldDescriptors, change.newDescriptors, /[|]/);
		const tagsDiff = tokenDiff(change.oldTags, humanReadable, /,\s*/);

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
				body: `This PR updates an OSM tag bundle in \`${filePath}\`\n\n**Cluster ID:** \`${clusterId}\`\n\n## Descriptors\n\n${descriptorsDiff}\n\n## Tags\n\n${tagsDiff}\n\n${reviewerNote(filePath)}`,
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
