<script lang="ts">
	import type { OsmTagSearchResult } from '$lib/types';
	import TagLogicGroup from './TagLogicGroup.svelte';
	import { tagStore } from '$lib/stores/appState.svelte';
	import { imrToHumanReadable } from '$lib/services';

	interface Props {
		result: OsmTagSearchResult;
		editable?: boolean;
		onDescriptorClick?: (descriptor: string) => void;
	}

	let { result, editable = false, onDescriptorClick }: Props = $props();

	const handleSelectForEdit = () => {
		tagStore.setSelectedResult(result);
	};

	const handleDescriptorClick = (descriptor: string) => {
		if (onDescriptorClick) {
			onDescriptorClick(descriptor);
		}
	};

	const humanReadable = $derived(imrToHumanReadable(result.imr));
</script>

<div class="border rounded-lg p-4 shadow-sm">
	<div class="flex justify-between items-start mb-2">
		<h3 class="text-lg font-semibold">{result.name}</h3>
		<div class="flex items-center gap-2">
			<span class="text-sm text-gray-600">Score: {result.score.toFixed(3)}</span>
			{#if !editable}
				<button
					onclick={handleSelectForEdit}
					class="px-3 py-1 text-sm bg-blue-500 hover:bg-blue-600 text-white rounded transition-colors flex items-center gap-1"
				>
					<svg
						xmlns="http://www.w3.org/2000/svg"
						class="w-4 h-4"
						viewBox="0 0 24 24"
						fill="none"
						stroke="currentColor"
						stroke-width="2"
						stroke-linecap="round"
						stroke-linejoin="round"
					>
						<path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z" />
						<path d="m15 5 4 4" />
					</svg>
					Edit
				</button>
			{/if}
		</div>
	</div>

	{#if result.cluster_id}
		<div class="mb-2 text-sm text-gray-500">
			<span class="font-medium">Cluster ID:</span>
			<span class="font-mono">{result.cluster_id}</span>
		</div>
	{/if}

	{#if result.descriptors && result.descriptors.length > 0}
		<div class="mb-3">
			<span class="text-sm font-medium text-gray-700">Descriptors:</span>
			<div class="flex flex-wrap gap-1 mt-1">
				{#each result.descriptors as descriptor}
					<button
						onclick={() => handleDescriptorClick(descriptor)}
						class="px-2 py-0.5 text-xs bg-gray-100 text-gray-700 rounded-full hover:bg-blue-100 hover:text-blue-700 transition-colors cursor-pointer"
					>
						{descriptor}
					</button>
				{/each}
			</div>
		</div>
	{/if}

	<div class="mb-3 p-3 bg-blue-50 rounded border border-blue-200">
		<div class="text-xs font-medium text-blue-700 mb-1">Query:</div>
		<div class="text-sm text-blue-900 font-mono break-all">{humanReadable}</div>
	</div>

	<div class="space-y-2">
		{#each result.imr as imrGroup, index}
			<TagLogicGroup {imrGroup} {index} {editable} />
		{/each}
	</div>
</div>
