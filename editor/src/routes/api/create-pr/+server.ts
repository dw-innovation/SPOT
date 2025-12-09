import { json } from '@sveltejs/kit';
import { GITHUB_TOKEN, GITHUB_OWNER, GITHUB_REPO, GITHUB_FILE_PATH } from '$env/static/private';
import type { RequestHandler } from './$types';

export const POST: RequestHandler = async ({ request }) => {
	if (!GITHUB_TOKEN) {
		return json({ error: 'GitHub token not configured' }, { status: 500 });
	}

	if (!GITHUB_OWNER || !GITHUB_REPO || !GITHUB_FILE_PATH) {
		return json({ error: 'GitHub configuration incomplete' }, { status: 500 });
	}

	const { tagName, imr } = await request.json();

	if (!tagName || !imr) {
		return json({ error: 'Missing required fields: tagName and imr' }, { status: 400 });
	}

	try {
		const owner = GITHUB_OWNER;
		const repo = GITHUB_REPO;
		const filePath = GITHUB_FILE_PATH;
		const branchName = `update-bundle-${tagName}-${new Date()}`;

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
		const latestCommitSha = refData.object.sha ?? refData.object.target?.sha;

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
			throw new Error(`Failed to create branch: ${createBranchResponse.statusText}`);
		}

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

		const lines = currentContent
			.trim()
			.split('\n')
			.filter((line) => line.trim());
		const entries = lines.map((line) => JSON.parse(line));

		const existingIndex = entries.findIndex((entry) => entry.key === tagName);

		const newEntry = {
			key: tagName,
			imr: imr
		};

		if (existingIndex !== -1) {
			entries[existingIndex] = newEntry;
		} else {
			entries.push(newEntry);
		}

		const newContent = entries.map((entry) => JSON.stringify(entry)).join('\n') + '\n';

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
					message: `Update tag bundle for ${tagName}`,
					content: Buffer.from(newContent).toString('base64'),
					sha: fileSha,
					branch: branchName
				})
			}
		);

		if (!updateFileResponse.ok) {
			throw new Error(`Failed to update file: ${updateFileResponse.statusText}`);
		}

		const prResponse = await fetch(`https://api.github.com/repos/${owner}/${repo}/pulls`, {
			method: 'POST',
			headers: {
				Authorization: `Bearer ${GITHUB_TOKEN}`,
				Accept: 'application/vnd.github.v3+json',
				'Content-Type': 'application/json'
			},
			body: JSON.stringify({
				title: `Update tag bundle for ${tagName}`,
				body: `This PR updates the tag bundle for the tag: **${tagName}**\n\n## Changes\n\n${existingIndex !== -1 ? 'Updated' : 'Added'} entry in \`${filePath}\`\n\n## IMR Data\n\n\`\`\`json\n${JSON.stringify(imr, null, 2)}\n\`\`\``,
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
