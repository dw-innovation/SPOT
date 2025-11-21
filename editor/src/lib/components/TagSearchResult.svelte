<script lang="ts">
	import type { OsmTagSearchResult } from '$lib/types';
	import TagLogicGroup from './TagLogicGroup.svelte';

	interface Props {
		result: OsmTagSearchResult;
	}

	let { result }: Props = $props();
</script>

<div class="border rounded-lg p-4 shadow-sm">
	<div class="flex justify-between items-start mb-2">
		<h3 class="text-lg font-semibold">{result.name}</h3>
		<span class="text-sm text-gray-600">Score: {result.score.toFixed(3)}</span>
	</div>

	<div class="space-y-2">
		{#each result.imr as imrGroup}
			<TagLogicGroup {imrGroup} />
		{/each}
	</div>
</div>
