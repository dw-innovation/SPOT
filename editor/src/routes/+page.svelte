<script lang="ts">
	import { createQuery } from '@tanstack/svelte-query';
	import { searchOsmTag } from '$lib/services';
	import { debounce } from 'lodash-es';
	import TagSearchResult from '$lib/components/TagSearchResult.svelte';
	import TagLogicGroup from '$lib/components/TagLogicGroup.svelte';
	import AddBar from '$lib/components/AddBar.svelte';
	import { tagStore } from '$lib/stores/tagstore.svelte.ts';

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
</script>

<div class="container mx-auto p-4">
	<h1 class="text-2xl font-bold mb-4">OSM Tag Search</h1>

	<input
		bind:value={query}
		placeholder="Search for tags (e.g., airport)"
		class="w-full px-4 py-2 border rounded-lg mb-4"
	/>

	{#if tagStore.selectedResult}
		<div class="mb-8 border-2 border-blue-500 rounded-lg p-4 bg-blue-50">
			<div class="flex justify-between items-center mb-4">
				<h2 class="text-xl font-bold">
					Editing: {tagStore.selectedResult.name}
				</h2>
				<button
					onclick={handleCloseEditor}
					class="px-4 py-2 bg-gray-500 hover:bg-gray-600 text-white rounded transition-colors"
				>
					Close Editor
				</button>
			</div>
			<div class="space-y-2">
				{#each tagStore.imr as imrGroup, index}
					<TagLogicGroup {imrGroup} {index} editable={true} />
				{/each}
				{#if tagStore.imr.length === 0}
					<AddBar pathString="imr" path={[]} />
				{/if}
			</div>
		</div>
	{/if}

	{#if tagQuery.isLoading}
		<p class="text-gray-600">Loading...</p>
	{:else if tagQuery.isError}
		<p class="text-red-600">Error: {tagQuery.error.message}</p>
	{:else if tagQuery.data}
		<div class="space-y-4">
			{#each tagQuery.data as result}
				<TagSearchResult {result} />
			{/each}
		</div>
	{/if}
</div>
