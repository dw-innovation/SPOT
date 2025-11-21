<script lang="ts">
	import { createQuery } from '@tanstack/svelte-query';
	import { searchOsmTag } from '$lib/services';
	import { debounce } from 'lodash-es';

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
</script>

<div class="container mx-auto p-4">
	<h1 class="text-2xl font-bold mb-4">OSM Tag Search</h1>

	<input
		bind:value={query}
		placeholder="Search for tags (e.g., airport)"
		class="w-full px-4 py-2 border rounded-lg mb-4"
	/>

	{#if tagQuery.isLoading}
		<p class="text-gray-600">Loading...</p>
	{:else if tagQuery.isError}
		<p class="text-red-600">Error: {tagQuery.error.message}</p>
	{:else if tagQuery.data}
		<div class="space-y-4">
			{#each tagQuery.data as result}
				<div class="border rounded-lg p-4 shadow-sm">
					<div class="flex justify-between items-start mb-2">
						<h3 class="text-lg font-semibold">{result.name}</h3>
						<span class="text-sm text-gray-600">Score: {result.score.toFixed(3)}</span>
					</div>

					<div class="space-y-2">
						{#each result.imr as imrGroup}
							<div class="bg-gray-50 rounded p-2">
								{#each imrGroup.or as condition}
									<div class="text-sm font-mono">
										<span class="text-blue-600">{condition.key}</span>
										<span class="text-gray-500">{condition.operator}</span>
										<span class="text-green-600">{condition.value}</span>
									</div>
								{/each}
							</div>
						{/each}
					</div>
				</div>
			{/each}
		</div>
	{/if}
</div>
