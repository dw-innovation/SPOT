<script lang="ts">
	import { createQuery } from '@tanstack/svelte-query';
	import { resolve } from '$app/paths';
	import { bundleAsResult, fetchWithParams, filterBundles } from '$lib/services';
	import TagSearchResult from '$lib/components/TagSearchResult.svelte';
	import EditorModal from '$lib/components/EditorModal.svelte';
	import { tagStore } from '$lib/stores/appState.svelte';
	import type { BundleList, OsmTagSearchResult } from '$lib/types';

	// Every bundle of the one tag list, as the tag search serves it (GET /bundles).
	let filter = $state('');
	let openEditor = $state(() => {});
	let closeEditor = $state(() => {});

	const listQuery = createQuery(() => ({
		queryKey: ['bundleList'],
		// The whole tag list, from the tag search through this server.
		queryFn: () => fetchWithParams<BundleList>('/api/bundles')
	}));

	const shown = $derived(listQuery.data ? filterBundles(listQuery.data.bundles, filter) : []);

	const handleSelectForEdit = (result: OsmTagSearchResult) => {
		tagStore.setSelectedResult(result);
		openEditor();
	};
</script>

<div class="min-h-screen bg-gray-50/80">
	<header class="bg-white border-b border-gray-200">
		<div class="max-w-5xl mx-auto px-4 sm:px-6 py-5">
			<h1 class="text-2xl font-bold tracking-tight text-gray-900">All tag bundles</h1>
			<p class="mt-1 text-sm text-gray-500 max-w-2xl">
				The whole tag list of SPOT, as the tag search serves it.
				<a href={resolve('/')} class="text-blue-500 hover:underline">Back to the search</a>
			</p>
		</div>
	</header>

	<main class="max-w-5xl mx-auto px-4 sm:px-6 py-6">
		<input
			bind:value={filter}
			placeholder="Filter by descriptor, tag or id"
			aria-label="Filter the bundles"
			class="w-full px-4 py-2.5 bg-white border border-gray-300 rounded-lg shadow-sm text-sm focus:outline-none focus:ring-2 focus:ring-blue-500"
		/>

		<EditorModal bind:open={openEditor} bind:close={closeEditor} />

		{#if listQuery.isLoading}
			<p class="mt-10 text-center text-gray-400 text-sm">Loading the tag list...</p>
		{:else if listQuery.isError}
			<div class="mt-6 p-3 bg-red-50 border border-red-200 rounded-lg text-red-700 text-sm">
				Error: {listQuery.error.message}
			</div>
		{:else if listQuery.data}
			<p class="mt-6 mb-3 text-sm text-gray-500" data-testid="bundle-count">
				{shown.length} of {listQuery.data.count} bundles (list version {listQuery.data.version})
			</p>
			<div class="space-y-3">
				{#each shown as bundle (bundle.id)}
					<TagSearchResult result={bundleAsResult(bundle)} onEdit={handleSelectForEdit} />
				{/each}
			</div>
		{/if}
	</main>
</div>
