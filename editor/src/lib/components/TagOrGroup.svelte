<script lang="ts">
	import type { OsmTagOr } from '$lib/types';
	import TagCondition from './TagCondition.svelte';
	import TagAndGroup from './TagAndGroup.svelte';
	import AddBar from './AddBar.svelte';
	import { tagStore } from '$lib/stores/tagstore.svelte.ts';

	interface Props {
		group: OsmTagOr;
		pathString: string;
		path: number[];
		editable?: boolean;
	}

	let { group, pathString, path, editable = false }: Props = $props();

	const handleSwitchOperator = () => {
		tagStore.switchOperatorAtPath(pathString);
	};
</script>

<div class="flex items-center p-2 border-l-4 border-purple-400">
	{#if editable}
		<button
			onclick={handleSwitchOperator}
			class="font-bold uppercase px-3 py-1 bg-purple-100 hover:bg-purple-200 text-purple-800 rounded text-sm transition-colors"
		>
			OR
			<span class="ml-1">▼</span>
		</button>
	{:else}
		<button class="font-bold uppercase px-3 py-1 bg-purple-100 text-purple-800 rounded text-sm">
			OR
		</button>
	{/if}
	<div class="flex flex-col ml-2">
		{#each group.or as orItem, idx}
			{#if 'and' in orItem}
				<TagAndGroup
					group={orItem}
					nested={true}
					pathString="{pathString}.or[{idx}]"
					path={[...path, idx]}
					{editable}
				/>
			{:else}
				<TagCondition condition={orItem} pathString="{pathString}.or[{idx}]" {editable} />
			{/if}
		{/each}
		{#if editable}
			<AddBar pathString="{pathString}.or" path={[...path]} />
		{/if}
	</div>
</div>
