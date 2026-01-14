<script lang="ts">
	import { createQuery } from '@tanstack/svelte-query';
	import { searchOsmTag } from '$lib/services';
	import { debounce } from 'lodash-es';
	import TagSearchResult from '$lib/components/TagSearchResult.svelte';
	import EditorModal from '$lib/components/EditorModal.svelte';
	import { tagStore } from '$lib/stores/appState.svelte';

	let query = $state('');
	let debouncedQuery = $state('');

	const updateDebouncedQuery = debounce((value: string) => {
		debouncedQuery = value;
	}, 300);

	$effect(() => {
		updateDebouncedQuery(query);
	});

	const tagQuery = $derived(
		createQuery(() => ({
			queryKey: ['osmTags', debouncedQuery],
			queryFn: ({ queryKey }) => searchOsmTag({ word: queryKey[1] as string }),
			enabled: debouncedQuery.length > 0
		}))
	);

	const handleCloseEditor = () => {
		tagStore.setSelectedResult(null);
	};

	const handleDescriptorClick = (descriptor: string) => {
		query = descriptor;
	};
</script>

<div class="container mx-auto p-4">
	<h1 class="text-2xl font-bold mb-4">SPOT OSM Tag Bundle editor</h1>

	<p class="text-gray-600 mb-4">
		Explore and contribute to SPOT's OpenStreetMap tag mapping database.
	</p>

	<input
		bind:value={query}
		placeholder="Search for tags (e.g., airport)"
		class="w-full px-4 py-2 border rounded-lg mb-4"
	/>

	<EditorModal isOpen={!!tagStore.selectedResult} onClose={handleCloseEditor} />

	{#if tagQuery.isLoading}
		<p class="text-gray-600">Loading...</p>
	{:else if tagQuery.isError}
		<p class="text-red-600">Error: {tagQuery.error.message}</p>
	{:else if tagQuery.data}
		<div class="space-y-4">
			{#each tagQuery.data as result}
				<TagSearchResult {result} onDescriptorClick={handleDescriptorClick} />
			{/each}
		</div>
	{/if}
</div>
