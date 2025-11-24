<script lang="ts">
	import type { OsmTagCondition } from '$lib/types';
	import Connectors from './Connectors.svelte';
	import { tagStore } from '$lib/stores/tagstore.svelte.ts';

	interface Props {
		condition: OsmTagCondition;
		pathString: string;
		editable?: boolean;
	}

	let { condition, pathString, editable = false }: Props = $props();

	const operators = ['=', '>', '<', '~'];

	const handleRemove = () => {
		tagStore.removeRuleOrGroup(pathString);
	};

	const handleUpdate = (keyToUpdate: string, newValue: string) => {
		tagStore.updateRuleValue(pathString, keyToUpdate, newValue);
	};
</script>

<div class="flex items-center gap-2 mb-2 connector-container">
	<Connectors />
	<div class="flex items-center gap-2 p-2 bg-white rounded-md shadow-sm border border-gray-200">
		{#if editable}
			<div class="flex items-end gap-2">
				<div class="flex flex-col">
					<label class="text-xs font-semibold text-gray-700">OSM key</label>
					<input
						value={condition.key}
						oninput={(e) => handleUpdate('key', e.currentTarget.value)}
						class="px-2 py-1 border border-gray-300 rounded text-sm"
					/>
				</div>

				<select
					onchange={(e) => handleUpdate('operator', e.currentTarget.value)}
					value={condition.operator}
					class="border border-gray-300 bg-white text-sm rounded shadow-sm h-9 px-2"
				>
					{#each operators as op}
						<option value={op}>{op}</option>
					{/each}
				</select>

				<div class="flex flex-col">
					<label class="text-xs font-semibold text-gray-700">OSM value</label>
					<input
						value={condition.value}
						oninput={(e) => handleUpdate('value', e.currentTarget.value)}
						class="px-2 py-1 border border-gray-300 rounded text-sm"
					/>
				</div>

				<button
					onclick={handleRemove}
					class="px-2 py-1 border border-gray-300 rounded hover:bg-gray-100 transition-colors"
					title="Remove"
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
			</div>
		{:else}
			<div class="flex items-center gap-2 text-sm">
				<span class="font-semibold text-blue-700 px-2 py-1 bg-blue-50 rounded">{condition.key}</span
				>
				<span class="text-gray-500 font-mono">{condition.operator}</span>
				<span class="font-medium text-green-700 px-2 py-1 bg-green-50 rounded"
					>"{condition.value}"</span
				>
			</div>
		{/if}
	</div>
</div>
