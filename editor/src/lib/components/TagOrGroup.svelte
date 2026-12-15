<script lang="ts">
	import type { OsmTagOr } from '$lib/types';
	import TagCondition from './TagCondition.svelte';
	import TagAndGroup from './TagAndGroup.svelte';
	import Connectors from './Connectors.svelte';
	import AddBar from './AddBar.svelte';
	import { tagStore } from '$lib/stores/appState.svelte';
	import Self from './TagOrGroup.svelte';

	interface Props {
		group: OsmTagOr;
		nested?: boolean;
		pathString: string;
		path: number[];
		editable?: boolean;
	}

	let { group, nested = false, pathString, path, editable = false }: Props = $props();

	const handleSwitchOperator = () => {
		tagStore.switchOperatorAtPath(pathString);
	};

	const handleRemove = () => {
		tagStore.removeRuleOrGroup(pathString);
	};
</script>

<div class="flex items-center connector-container">
	{#if nested}
		<Connectors />
	{/if}
	<div
		class="flex items-center p-2 {nested
			? 'bg-slate-200 rounded-md shadow-md mb-2'
			: ''} border-l-4 border-purple-400"
	>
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
				{:else if 'or' in orItem}
					<Self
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
		{#if editable && nested}
			<button
				onclick={handleRemove}
				class="px-2 py-1 ml-4 self-start border border-gray-300 rounded hover:bg-gray-100 transition-colors"
				title="Remove group"
			>
				<svg
					xmlns="http://www.w3.org/2000/svg"
					width="16"
					height="16"
					viewBox="0 0 24 24"
					fill="none"
					stroke="currentColor"
					stroke-width="2"
					stroke-linecap="round"
					stroke-linejoin="round"
				>
					<path d="M3 6h18" />
					<path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6" />
					<path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2" />
				</svg>
			</button>
		{/if}
	</div>
</div>
