<script lang="ts">
	import type { OsmTagImrItem } from '$lib/types';
	import TagOrGroup from './TagOrGroup.svelte';
	import TagAndGroup from './TagAndGroup.svelte';

	interface Props {
		imrGroup: OsmTagImrItem;
	}

	let { imrGroup }: Props = $props();
</script>

<div class="bg-gray-50 rounded p-2">
	{#if 'or' in imrGroup}
		<TagOrGroup group={imrGroup} />
	{:else if 'and' in imrGroup}
		<TagAndGroup group={imrGroup} />
	{/if}
</div>
