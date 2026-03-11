import { json } from '@sveltejs/kit';
import { GITHUB_TOKEN, GITHUB_ASSIGNEE } from '$env/static/private';
import { escapeCsvField } from '$lib/sanitize';
import type { RequestHandler } from './$types';
import { randomUUID } from 'crypto';

export const POST: RequestHandler = async ({ request }) => {
	if (!GITHUB_TOKEN) {
		return json({ error: 'GitHub token not configured' }, { status: 500 });
	}

	const { descriptors, humanReadable } = await request.json();

	if (!descriptors || !humanReadable) {
		return json({ error: 'Missing required fields: descriptors,  humanReadable' }, { status: 400 });
	}

	try {
		const owner = 'dw-innovation';
		const repo = 'kid2-spot';
		const filePath = 'SPOT_OSM-tag-bundles.csv';
		const clusterId = randomUUID();
		const branchName = `new-bundle-${clusterId.substring(0, 8)}-${Date.now()}`;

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

		// Append new row (strip trailing newline, add row, restore newline)
		const fields = [clusterId, descriptors, 'POINT/AREA', 'CORE/PROP', humanReadable];
		const newRow = fields.map((f) => escapeCsvField(f)).join(',');
		const newContent = currentContent.trimEnd() + '\n' + newRow + '\n';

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
					message: `Add new OSM tag bundle (${clusterId.substring(0, 8)})`,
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

		// Create pull request
		const firstDescriptor = descriptors.split('|')[0];
		const prResponse = await fetch(`https://api.github.com/repos/${owner}/${repo}/pulls`, {
			method: 'POST',
			headers: {
				Authorization: `Bearer ${GITHUB_TOKEN}`,
				Accept: 'application/vnd.github.v3+json',
				'Content-Type': 'application/json'
			},
			body: JSON.stringify({
				title: `Add new OSM tag bundle: ${firstDescriptor}`,
				body: `This PR adds a new OSM tag bundle to \`${filePath}\`\n\n## New Bundle\n\n**Cluster ID:** \`${clusterId}\`\n**Descriptors:** ${descriptors.split('|').join(', ')}\n\n**Tags:**\n\`\`\`\n${humanReadable}\n\`\`\``,
				head: branchName,
				base: defaultBranch
			})
		});

		if (!prResponse.ok) {
			const errorData = await prResponse.json();
			throw new Error(`Failed to create PR: ${errorData.message || prResponse.statusText}`);
		}

		const prData = await prResponse.json();

		// Auto-assign the PR if configured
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
		console.error('Error creating bundle PR:', error);
		return json(
			{ error: error instanceof Error ? error.message : 'Unknown error' },
			{ status: 500 }
		);
	}
};
