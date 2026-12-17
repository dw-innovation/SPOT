<script lang="ts">
	import type { OsmTagAnd } from '$lib/types';
	import TagCondition from './TagCondition.svelte';
	import TagOrGroup from './TagOrGroup.svelte';
	import Connectors from './Connectors.svelte';
	import AddBar from './AddBar.svelte';
	import { tagStore } from '$lib/stores/appState.svelte';
	import Self from './TagAndGroup.svelte';

	interface Props {
		group: OsmTagAnd;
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
			: ''} border-l-4 border-amber-400"
	>
		{#if editable}
			<button
				onclick={handleSwitchOperator}
				class="font-bold uppercase px-3 py-1 bg-amber-100 hover:bg-amber-200 text-amber-800 rounded text-sm transition-colors"
			>
				AND
				<span class="ml-1">▼</span>
			</button>
		{:else}
			<button class="font-bold uppercase px-3 py-1 bg-amber-100 text-amber-800 rounded text-sm">
				AND
			</button>
		{/if}
		<div class="flex flex-col ml-2">
			{#each group.and as andItem, idx}
				{#if 'or' in andItem}
					<TagOrGroup
						group={andItem}
						nested={true}
						pathString="{pathString}.and[{idx}]"
						path={[...path, idx]}
						{editable}
					/>
				{:else if 'and' in andItem}
					<Self
						group={andItem}
						nested={true}
						pathString="{pathString}.and[{idx}]"
						path={[...path, idx]}
						{editable}
					/>
				{:else}
					<TagCondition condition={andItem} pathString="{pathString}.and[{idx}]" {editable} />
				{/if}
			{/each}
			{#if editable}
				<AddBar pathString="{pathString}.and" path={[...path]} />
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
