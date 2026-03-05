<script lang="ts">
	import { createQuery } from '@tanstack/svelte-query';
	import { searchOsmTag } from '$lib/services';
	import { debounce } from 'lodash-es';
	import TagSearchResult from '$lib/components/TagSearchResult.svelte';
	import EditorModal from '$lib/components/EditorModal.svelte';
	import NewBundleModal from '$lib/components/NewBundleModal.svelte';
	import { tagStore } from '$lib/stores/appState.svelte';
	import { page } from '$app/state';
	const initialQuery = page.url.searchParams.get('q') ?? '';
	let query = $state(initialQuery);
	let debouncedQuery = $state(initialQuery);

	const updateDebouncedQuery = debounce((value: string) => {
		debouncedQuery = value;
	}, 300);

	$effect(() => {
		updateDebouncedQuery(query);
	});

	$effect(() => {
		const q = debouncedQuery;
		const url = q ? `/?q=${encodeURIComponent(q)}` : '/';
		history.replaceState(history.state, '', url);
	});

	const tagQuery = $derived(
		createQuery(() => ({
			queryKey: ['osmTags', debouncedQuery],
			queryFn: ({ queryKey }) => searchOsmTag({ word: queryKey[1] as string }),
			enabled: debouncedQuery.length > 0,
			select: (results) => {
				// Deduplicate by cluster_id, keeping the highest-scoring result per cluster
				const seen = new Map();
				for (const result of results) {
					const key = result.cluster_id ?? result.name;
					const existing = seen.get(key);
					if (!existing || result.score > existing.score) {
						seen.set(key, result);
					}
				}
				return [...seen.values()];
			}
		}))
	);

	const handleCloseEditor = () => {
		tagStore.setSelectedResult(null);
	};

	const handleDescriptorClick = (descriptor: string) => {
		query = descriptor;
	};

	let showNewBundleModal = $state(false);
</script>

<div class="container mx-auto p-4">
	<h1 class="text-2xl font-bold mb-4">SPOT OSM Tag Bundle editor</h1>

	<p class="text-gray-600 mb-4">
		Explore and contribute to SPOT's OpenStreetMap tag mapping database. SPOT uses this search to
		map a detected entity to its corresponding OSM tag bundle.
	</p>

	<div class="flex gap-2 mb-4">
		<input
			bind:value={query}
			placeholder="Search for tags (e.g., airport)"
			class="flex-1 px-4 py-2 border rounded-lg"
		/>
		<button
			onclick={() => (showNewBundleModal = true)}
			class="px-4 py-2 bg-blue-500 hover:bg-blue-600 text-white rounded-lg transition-colors whitespace-nowrap flex items-center gap-2"
		>
			<svg
				xmlns="http://www.w3.org/2000/svg"
				class="w-4 h-4"
				viewBox="0 0 24 24"
				fill="none"
				stroke="currentColor"
				stroke-width="2"
				stroke-linecap="round"
				stroke-linejoin="round"
			>
				<path d="M5 12h14" />
				<path d="M12 5v14" />
			</svg>
			New Bundle
		</button>
	</div>

	<EditorModal isOpen={!!tagStore.selectedResult} onClose={handleCloseEditor} />
	<NewBundleModal
		isOpen={showNewBundleModal}
		onClose={() => (showNewBundleModal = false)}
		initialDescriptor={query}
	/>

	{#if tagQuery.isLoading}
		<p class="text-gray-600">Loading...</p>
	{:else if tagQuery.isError}
		<p class="text-red-600">Error: {tagQuery.error.message}</p>
	{:else if tagQuery.data}
		<p class="text-sm text-gray-500 mb-3">
			These are semantically similar bundles from the SPOT tag database. Click the
			<span
				class="inline-flex items-center gap-0.5 px-1.5 py-0.5 bg-blue-500 text-white text-xs rounded align-middle"
			>
				<svg
					xmlns="http://www.w3.org/2000/svg"
					class="w-3 h-3"
					viewBox="0 0 24 24"
					fill="none"
					stroke="currentColor"
					stroke-width="2"
					stroke-linecap="round"
					stroke-linejoin="round"
				>
					<path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z" />
					<path d="m15 5 4 4" />
				</svg>
				Edit
			</span>
			button on any bundle to suggest changes to its OSM tag rules or descriptors. Your suggestion will
			be submitted as a pull request for the DW team to review. If no existing bundle matches what you're
			looking for, you can
			<button
				onclick={() => (showNewBundleModal = true)}
				class="inline-flex items-center gap-0.5 px-1.5 py-0.5 bg-blue-500 hover:bg-blue-600 text-white text-xs rounded align-middle transition-colors cursor-pointer"
			>
				<svg
					xmlns="http://www.w3.org/2000/svg"
					class="w-3 h-3"
					viewBox="0 0 24 24"
					fill="none"
					stroke="currentColor"
					stroke-width="2"
					stroke-linecap="round"
					stroke-linejoin="round"
				>
					<path d="M5 12h14" />
					<path d="M12 5v14" />
				</svg>
				add a new bundle</button
			>
			to propose an entirely new tag mapping.
		</p>
		<div class="space-y-4">
			{#each tagQuery.data as result}
				<TagSearchResult {result} onDescriptorClick={handleDescriptorClick} />
			{/each}
		</div>
	{/if}
</div>
