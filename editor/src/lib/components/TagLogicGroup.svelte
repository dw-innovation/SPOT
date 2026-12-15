<script lang="ts">
	import type { OsmTagImrItem } from '$lib/types';
	import TagOrGroup from './TagOrGroup.svelte';
	import TagAndGroup from './TagAndGroup.svelte';

	interface Props {
		imrGroup: OsmTagImrItem;
		index: number;
		editable?: boolean;
	}

	let { imrGroup, index, editable = false }: Props = $props();
</script>

<div class="bg-gray-50 rounded-lg p-3 mb-2">
	{#if 'or' in imrGroup}
		<TagOrGroup group={imrGroup} pathString="imr[{index}]" path={[index]} {editable} />
	{:else if 'and' in imrGroup}
		<TagAndGroup group={imrGroup} pathString="imr[{index}]" path={[index]} {editable} />
	{/if}
</div>
