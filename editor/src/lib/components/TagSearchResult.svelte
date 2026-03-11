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
</script>

<div class="bg-white border border-gray-200 rounded-lg shadow-sm hover:shadow-md transition-shadow">
	<!-- Card header -->
	<div class="flex justify-between items-center px-5 py-3 border-b border-gray-100">
		<div>
			<h3 class="text-base font-semibold text-gray-900">{result.name}</h3>
			{#if result.cluster_id}
				<p class="text-[11px] text-gray-400 font-mono mt-0.5">{result.cluster_id}</p>
			{/if}
		</div>
		{#if !editable}
			<button
				onclick={handleSelectForEdit}
				class="px-3 py-1.5 text-sm bg-blue-600 hover:bg-blue-700 text-white rounded-md transition-colors flex items-center gap-1.5 shadow-sm"
			>
				<svg
					xmlns="http://www.w3.org/2000/svg"
					class="w-3.5 h-3.5"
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

	<div class="px-5 py-3">
		{#if result.descriptors && result.descriptors.length > 0}
			<div class="mb-3">
				<p class="text-[11px] font-medium text-gray-400 uppercase tracking-wide mb-1.5">Descriptors</p>
				<div class="flex flex-wrap gap-1.5">
					{#each result.descriptors as descriptor}
						<button
							onclick={() => handleDescriptorClick(descriptor)}
							class="px-2 py-0.5 text-xs bg-gray-100 text-gray-600 rounded-full hover:bg-blue-50 hover:text-blue-700 transition-colors cursor-pointer"
						>
							{descriptor}
						</button>
					{/each}
				</div>
			</div>
		{/if}

		<!-- Tag rules -->
		<div>
			<p class="text-[11px] font-medium text-gray-400 uppercase tracking-wide mb-1.5">Tag Rules</p>
			<div class="space-y-2">
				{#each result.imr as imrGroup, index}
					<TagLogicGroup {imrGroup} {index} {editable} />
				{/each}
			</div>
		</div>
	</div>
</div>
