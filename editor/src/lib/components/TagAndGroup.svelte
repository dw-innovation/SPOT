<script lang="ts">
	import type { OsmTagAnd } from '$lib/types';
	import TagCondition from './TagCondition.svelte';

	interface Props {
		group: OsmTagAnd;
		nested?: boolean;
	}

	let { group, nested = false }: Props = $props();
</script>

<div class={nested ? 'pl-4 border-l-2 border-purple-300 space-y-1' : 'space-y-1'}>
	{#each group.and as condition, idx}
		{#if idx > 0}
			<div class="text-xs text-orange-600 font-semibold pl-2">AND</div>
		{/if}
		<TagCondition {condition} />
	{/each}
</div>
