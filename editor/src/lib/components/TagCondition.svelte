<script lang="ts">
	import type { OsmTagCondition } from '$lib/types';

	interface Props {
		condition: OsmTagCondition;
	}

	let { condition }: Props = $props();
</script>

<div class="text-sm font-mono pl-2">
	<span class="text-blue-600">{condition.key}</span>
	<span class="text-gray-500 mx-1">{condition.operator}</span>
	<span class="text-green-600">{condition.value}</span>
</div>
