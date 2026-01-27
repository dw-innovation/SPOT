import { json } from '@sveltejs/kit';
import { GITHUB_TOKEN } from '$env/static/private';
import type { RequestHandler } from './$types';

export const POST: RequestHandler = async ({ request }) => {
	if (!GITHUB_TOKEN) {
		return json({ error: 'GitHub token not configured' }, { status: 500 });
	}

	const { clusterId, humanReadable } = await request.json();

	if (!clusterId || !humanReadable) {
		return json({ error: 'Missing required fields: clusterId and humanReadable' }, { status: 400 });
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
			throw new Error(`Failed to create branch: ${errorData.message || createBranchResponse.statusText}`);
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

		// Parse CSV and update the tags column
		const lines = currentContent.split('\n');
		const updatedLines: string[] = [];
		let rowUpdated = false;

		for (let i = 0; i < lines.length; i++) {
			const line = lines[i];

			// Keep header as-is
			if (i === 0) {
				updatedLines.push(line);
				continue;
			}

			// Skip empty lines
			if (!line.trim()) {
				if (i === lines.length - 1) {
					// Keep final empty line
					updatedLines.push(line);
				}
				continue;
			}

			// Parse CSV line (simple parsing - assumes no commas in quoted fields for now)
			const columns = line.split(',');

			if (columns.length > 0 && columns[0] === clusterId) {
				// Found the row - update the "tags" column (column index 1)
				columns[1] = humanReadable;
				updatedLines.push(columns.join(','));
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
					message: `Update tags for cluster ${clusterId}`,
					content: Buffer.from(newContent).toString('base64'),
					sha: fileSha,
					branch: branchName
				})
			}
		);

		if (!updateFileResponse.ok) {
			const errorData = await updateFileResponse.json();
			throw new Error(`Failed to update file: ${errorData.message || updateFileResponse.statusText}`);
		}

		// Create pull request
		const prResponse = await fetch(`https://api.github.com/repos/${owner}/${repo}/pulls`, {
			method: 'POST',
			headers: {
				Authorization: `Bearer ${GITHUB_TOKEN}`,
				Accept: 'application/vnd.github.v3+json',
				'Content-Type': 'application/json'
			},
			body: JSON.stringify({
				title: `Update OSM tags for cluster ${clusterId.substring(0, 8)}`,
				body: `This PR updates the OSM tags in \`${filePath}\`\n\n## Changes\n\n**Cluster ID:** \`${clusterId}\`\n\n**New Tags:**\n\`\`\`\n${humanReadable}\n\`\`\``,
				head: branchName,
				base: defaultBranch
			})
		});

		if (!prResponse.ok) {
			const errorData = await prResponse.json();
			throw new Error(`Failed to create PR: ${errorData.message || prResponse.statusText}`);
		}

		const prData = await prResponse.json();
		return json({ success: true, prUrl: prData.html_url });
	} catch (error) {
		console.error('Error creating PR:', error);
		return json(
			{ error: error instanceof Error ? error.message : 'Unknown error' },
			{ status: 500 }
		);
	}
};
