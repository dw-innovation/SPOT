<script lang="ts">
	import type { OsmTagCondition } from '$lib/types';
	import Connectors from './Connectors.svelte';

	interface Props {
		condition: OsmTagCondition;
	}

	let { condition }: Props = $props();
</script>

<div class="flex items-center gap-2 mb-2 connector-container">
	<Connectors />
	<div class="flex items-center gap-2 p-2 bg-white rounded-md shadow-sm border border-gray-200">
		<div class="flex items-center gap-2 text-sm">
			<span class="font-semibold text-blue-700 px-2 py-1 bg-blue-50 rounded"
				>{condition.key}</span
			>
			<span class="text-gray-500 font-mono">{condition.operator}</span>
			<span class="font-medium text-green-700 px-2 py-1 bg-green-50 rounded"
				>"{condition.value}"</span
			>
		</div>
	</div>
</div>
