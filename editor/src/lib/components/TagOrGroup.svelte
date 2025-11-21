<script lang="ts">
	import type { OsmTagOr } from '$lib/types';
	import TagCondition from './TagCondition.svelte';
	import TagAndGroup from './TagAndGroup.svelte';

	interface Props {
		group: OsmTagOr;
	}

	let { group }: Props = $props();
</script>

<div class="space-y-1">
	{#each group.or as orItem, idx}
		{#if idx > 0}
			<div class="text-xs text-purple-600 font-semibold pl-2">OR</div>
		{/if}
		{#if 'and' in orItem}
			<TagAndGroup group={orItem} nested={true} />
		{:else}
			<TagCondition condition={orItem} />
		{/if}
	{/each}
</div>
