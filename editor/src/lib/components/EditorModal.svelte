<script lang="ts">
	import TagLogicGroup from './TagLogicGroup.svelte';
	import AddBar from './AddBar.svelte';
	import { tagStore } from '$lib/stores/appState.svelte';

	interface Props {
		isOpen: boolean;
		onClose: () => void;
	}

	let { isOpen, onClose }: Props = $props();

	$effect(() => {
		if (isOpen) {
			document.body.style.overflow = 'hidden';
		} else {
			document.body.style.overflow = '';
		}
	});
</script>

{#if isOpen && tagStore.selectedResult}
	<div
		class="fixed inset-0 bg-black/40 backdrop-blur-xs bg-opacity-50 z-40 transition-opacity"
		onclick={onClose}
		role="presentation"
	></div>

	<div
		class="fixed inset-0 z-50 overflow-y-auto"
		role="dialog"
		aria-modal="true"
		aria-labelledby="modal-title"
	>
		<div class="flex min-h-full items-center justify-center p-4">
			<div
				class="relative bg-white rounded-lg shadow-xl max-w-4xl w-full max-h-[90vh] overflow-y-auto"
				onclick={(e) => e.stopPropagation()}
				role="document"
			>
				<div class="sticky top-0 bg-white border-b border-gray-200 px-6 py-4 rounded-t-lg z-10">
					<div class="flex justify-between items-center">
						<h2 id="modal-title" class="text-xl font-bold">
							Editing: {tagStore.selectedResult.name}
						</h2>
						<button
							onclick={onClose}
							class="px-4 py-2 bg-gray-500 hover:bg-gray-600 text-white rounded transition-colors"
							aria-label="Close editor"
						>
							Close Editor
						</button>
					</div>
				</div>

				<!-- Modal body -->
				<div class="px-6 py-4">
					<div class="space-y-2">
						{#each tagStore.imr as imrGroup, index}
							<TagLogicGroup {imrGroup} {index} editable={true} />
						{/each}
						{#if tagStore.imr.length === 0}
							<AddBar pathString="imr" path={[]} />
						{/if}
					</div>
				</div>
			</div>
		</div>
	</div>
{/if}
