<script lang="ts">
	import type { OsmTagAnd } from '$lib/types';
	import TagCondition from './TagCondition.svelte';
	import Connectors from './Connectors.svelte';

	interface Props {
		group: OsmTagAnd;
		nested?: boolean;
	}

	let { group, nested = false }: Props = $props();
</script>

<div class="flex items-center connector-container">
	{#if nested}
		<Connectors />
	{/if}
	<div
		class="flex items-center p-2 {nested
			? 'bg-slate-200 rounded-md shadow-md'
			: ''} border-l-4 border-amber-400"
	>
		<button class="font-bold uppercase px-3 py-1 bg-amber-100 text-amber-800 rounded text-sm">
			AND
		</button>
		<div class="flex flex-col ml-2">
			{#each group.and as condition}
				<TagCondition {condition} />
			{/each}
		</div>
	</div>
</div>
