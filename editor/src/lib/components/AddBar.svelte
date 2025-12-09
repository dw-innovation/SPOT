<script lang="ts">
	import { tagStore } from '$lib/stores/appState.svelte';
	import Connectors from './Connectors.svelte';

	interface Props {
		pathString: string;
		path: number[];
	}

	let { pathString, path }: Props = $props();

	const handleAddRule = () => {
		tagStore.addRuleOrGroup(pathString, {
			key: '',
			operator: '=',
			value: ''
		});
	};

	const handleAddGroup = () => {
		tagStore.addRuleOrGroup(pathString, {
			and: [
				{
					key: '',
					operator: '=',
					value: ''
				}
			]
		});
	};
</script>

<div class="flex items-center connector-container">
	<Connectors />
	<div class="flex gap-2 ml-2">
		{#if path.length > 0}
			<button
				onclick={handleAddRule}
				class="flex items-center gap-1 px-3 py-1 text-sm bg-blue-100 hover:bg-blue-200 text-blue-800 rounded transition-colors"
			>
				<span class="text-lg leading-none">+</span> rule
			</button>
		{/if}
		{#if path.length < 2}
			<button
				onclick={handleAddGroup}
				class="flex items-center gap-1 px-3 py-1 text-sm bg-blue-100 hover:bg-blue-200 text-blue-800 rounded transition-colors"
			>
				<span class="text-lg leading-none">+</span> group
			</button>
		{/if}
	</div>
</div>
