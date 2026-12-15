<script lang="ts">
	import { createQuery } from '@tanstack/svelte-query';
	import { searchOsmTag } from '$lib/services';
	import { debounce } from 'lodash-es';
	import TagSearchResult from '$lib/components/TagSearchResult.svelte';
	import EditorModal from '$lib/components/EditorModal.svelte';
	import NewBundleModal from '$lib/components/NewBundleModal.svelte';
	import HowItWorksModal from '$lib/components/HowItWorksModal.svelte';
	import { tagStore } from '$lib/stores/appState.svelte';
	import { page } from '$app/state';
	import { resolve } from '$app/paths';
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

	const handleDescriptorClick = (descriptor: string) => {
		query = descriptor;
	};

	let openEditor = $state(() => {});
	let closeEditor = $state(() => {});
	let openNewBundle = $state(() => {});
	let closeNewBundle = $state(() => {});
	let openHowItWorks = $state(() => {});
	let closeHowItWorks = $state(() => {});

	const handleSelectForEdit = (result: import('$lib/types').OsmTagSearchResult) => {
		tagStore.setSelectedResult(result);
		openEditor();
	};
</script>

<div class="min-h-screen bg-gray-50/80">
	<!-- Header -->
	<header class="bg-white border-b border-gray-200">
		<div class="max-w-5xl mx-auto px-4 sm:px-6 py-5">
			<h1 class="text-2xl font-bold tracking-tight text-gray-900">SPOT OSM Tag Bundle Editor</h1>
			<p class="mt-1 text-sm text-gray-500 max-w-2xl">
				<a
					href="https://findthatspot.io"
					target="_blank"
					rel="noopener noreferrer"
					class="text-blue-500 hover:underline">SPOT</a
				>
				turns natural language into geospatial searches on OpenStreetMap. This editor lets journalists,
				researchers, and mappers search, request edits, and propose new OSM tag bundles that power SPOT's
				understanding of the world. Many thanks for your input!
				<button
					onclick={() => openHowItWorks()}
					class="text-blue-500 cursor-pointer block bg-blue-100 rounded-sm p-2 mt-2 hover:bg-blue-200"
					>How does this work?</button
				>
				<a href={resolve('/bundles')} class="text-blue-500 hover:underline inline-block mt-2"
					>Browse all tag bundles</a
				>
			</p>
		</div>
	</header>

	<main class="max-w-5xl mx-auto px-4 sm:px-6 py-6">
		<!-- Search -->
		<div class="flex gap-2">
			<div class="relative flex-1">
				<svg
					xmlns="http://www.w3.org/2000/svg"
					class="absolute left-3.5 top-1/2 -translate-y-1/2 w-4 h-4 text-gray-400 pointer-events-none"
					viewBox="0 0 24 24"
					fill="none"
					stroke="currentColor"
					stroke-width="2"
					stroke-linecap="round"
					stroke-linejoin="round"
				>
					<circle cx="11" cy="11" r="8" />
					<path d="m21 21-4.3-4.3" />
				</svg>
				<input
					bind:value={query}
					placeholder="Search for tags (e.g., airport)"
					class="w-full pl-10 pr-4 py-2.5 bg-white border border-gray-300 rounded-lg shadow-sm text-sm placeholder:text-gray-400 focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-blue-500 transition-shadow"
				/>
			</div>
			<button
				onclick={() => openNewBundle()}
				class="px-4 py-2.5 bg-blue-500 hover:bg-blue-600 text-white text-sm font-medium rounded-lg shadow-sm transition-colors whitespace-nowrap flex items-center gap-2"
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
				Request New Bundle
			</button>
		</div>

		<HowItWorksModal bind:open={openHowItWorks} bind:close={closeHowItWorks} />
		<EditorModal bind:open={openEditor} bind:close={closeEditor} />
		<NewBundleModal
			bind:open={openNewBundle}
			bind:close={closeNewBundle}
			initialDescriptor={query}
		/>

		{#if tagQuery.isLoading}
			<div class="flex items-center gap-2 mt-10 justify-center text-gray-400 text-sm">
				<svg class="animate-spin w-4 h-4" viewBox="0 0 24 24" fill="none">
					<circle
						class="opacity-25"
						cx="12"
						cy="12"
						r="10"
						stroke="currentColor"
						stroke-width="4"
					/>
					<path
						class="opacity-75"
						fill="currentColor"
						d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"
					/>
				</svg>
				Searching...
			</div>
		{:else if tagQuery.isError}
			<div class="mt-6 p-3 bg-red-50 border border-red-200 rounded-lg text-red-700 text-sm">
				Error: {tagQuery.error.message}
			</div>
		{:else if tagQuery.data}
			<!-- Results header -->
			<div class="mt-6 mb-3 flex items-baseline justify-between">
				<h2 class="text-sm font-medium text-gray-500 uppercase tracking-wide">
					{tagQuery.data.length}
					{tagQuery.data.length === 1 ? 'result' : 'results'}
				</h2>
				<p class="text-xs text-gray-400">
					Click
					<span
						class="inline-flex items-center gap-0.5 px-1 py-0.5 bg-blue-500 text-white text-[10px] rounded align-middle"
					>
						<svg
							xmlns="http://www.w3.org/2000/svg"
							class="w-2.5 h-2.5"
							viewBox="0 0 24 24"
							fill="none"
							stroke="currentColor"
							stroke-width="2"
							stroke-linecap="round"
							stroke-linejoin="round"
						>
							<path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z" /><path d="m15 5 4 4" />
						</svg>
						Request Edit
					</span>
					to suggest changes, or
					<button
						onclick={() => openNewBundle()}
						class="inline-flex items-center gap-0.5 px-1 py-0.5 bg-blue-500 hover:bg-blue-600 text-white text-[10px] rounded align-middle transition-colors cursor-pointer"
					>
						<svg
							xmlns="http://www.w3.org/2000/svg"
							class="w-2.5 h-2.5"
							viewBox="0 0 24 24"
							fill="none"
							stroke="currentColor"
							stroke-width="2"
							stroke-linecap="round"
							stroke-linejoin="round"
						>
							<path d="M5 12h14" /><path d="M12 5v14" />
						</svg>
						Request New Bundle
					</button>
					to propose a new mapping.
				</p>
			</div>

			<div class="space-y-3">
				{#each tagQuery.data as result (result)}
					<TagSearchResult
						{result}
						onDescriptorClick={handleDescriptorClick}
						onEdit={handleSelectForEdit}
					/>
				{/each}
			</div>
		{/if}
	</main>
</div>
