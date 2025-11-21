<script lang="ts">
	import type { OsmTagOr } from '$lib/types';
	import TagCondition from './TagCondition.svelte';
	import TagAndGroup from './TagAndGroup.svelte';

	interface Props {
		group: OsmTagOr;
	}

	let { group }: Props = $props();
</script>

<div class="flex items-center p-2 border-l-4 border-purple-400">
	<button class="font-bold uppercase px-3 py-1 bg-purple-100 text-purple-800 rounded text-sm">
		OR
	</button>
	<div class="flex flex-col ml-2">
		{#each group.or as orItem}
			{#if 'and' in orItem}
				<TagAndGroup group={orItem} nested={true} />
			{:else}
				<TagCondition condition={orItem} />
			{/if}
		{/each}
	</div>
</div>
