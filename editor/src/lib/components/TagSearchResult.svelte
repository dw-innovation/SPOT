<script lang="ts">
	import type { OsmTagSearchResult } from '$lib/types';
	import TagLogicGroup from './TagLogicGroup.svelte';
	import { tagStore } from '$lib/stores/tagstore.svelte.ts';

	interface Props {
		result: OsmTagSearchResult;
		editable?: boolean;
	}

	let { result, editable = false }: Props = $props();

	const handleSelectForEdit = () => {
		tagStore.setSelectedResult(result);
	};
</script>

<div class="border rounded-lg p-4 shadow-sm">
	<div class="flex justify-between items-start mb-2">
		<h3 class="text-lg font-semibold">{result.name}</h3>
		<div class="flex items-center gap-2">
			<span class="text-sm text-gray-600">Score: {result.score.toFixed(3)}</span>
			{#if !editable}
				<button
					onclick={handleSelectForEdit}
					class="px-3 py-1 text-sm bg-blue-500 hover:bg-blue-600 text-white rounded transition-colors"
				>
					Edit
				</button>
			{/if}
		</div>
	</div>

	<div class="space-y-2">
		{#each result.imr as imrGroup, index}
			<TagLogicGroup {imrGroup} {index} {editable} />
		{/each}
	</div>
</div>
