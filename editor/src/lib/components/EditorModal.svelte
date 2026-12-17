<script lang="ts">
	import TagLogicGroup from './TagLogicGroup.svelte';
	import AddBar from './AddBar.svelte';
	import Modal from './modal/Modal.svelte';
	import { tagStore } from '$lib/stores/appState.svelte';
	import { createMutation } from '@tanstack/svelte-query';
	import { imrToHumanReadable } from '$lib/services';
	import PRSuccessModal from './PRSuccessModal.svelte';

	interface Props {
		open: () => void;
		close: () => void;
	}

	let { open = $bindable(), close = $bindable() }: Props = $props();

	let prUrl = $state('');
	let descriptors = $state('');

	let openSuccessModal = $state(() => {});
	let closeSuccessModal = $state(() => {});

	// Wrap modal open/close to manage store state
	let modalOpen = $state(() => {});
	let modalClose = $state(() => {});

	$effect(() => {
		open = () => {
			modalOpen();
			descriptors = tagStore.selectedResult?.descriptors?.join(', ') ?? '';
		};
		close = () => {
			modalClose();
			tagStore.setSelectedResult(null);
		};
	});

	const createPRMutation = createMutation(() => ({
		mutationFn: async ({
			clusterId,
			humanReadable,
			descriptors
		}: {
			clusterId: string;
			humanReadable: string;
			descriptors: string;
		}) => {
			const response = await fetch('/api/create-pr', {
				method: 'POST',
				headers: {
					'Content-Type': 'application/json'
				},
				body: JSON.stringify({ clusterId, humanReadable, descriptors })
			});

			const data = await response.json();

			if (!response.ok) {
				throw new Error(data.error || 'Failed to submit suggestion');
			}

			return data;
		},
		onSuccess: (data: any) => {
			prUrl = data.prUrl;
			openSuccessModal();
			navigator.clipboard.writeText(data.prUrl);
		},
		onError: (error: any) => {
			console.error('Error submitting suggestion:', error);
			alert(
				`Failed to submit suggestion: ${error instanceof Error ? error.message : 'Unknown error'}`
			);
		}
	}));

	const handleCreatePR = () => {
		if (!tagStore.selectedResult || !tagStore.selectedResult.cluster_id) {
			alert('Cannot submit: Missing cluster ID');
			return;
		}

		const humanReadable = imrToHumanReadable(tagStore.imr);

		const normalizedDescriptors = descriptors
			.split(/[,|]/)
			.map((d) => d.trim())
			.filter(Boolean)
			.join('|');

		createPRMutation.mutate({
			clusterId: tagStore.selectedResult.cluster_id,
			humanReadable,
			descriptors: normalizedDescriptors
		});
	};
</script>

<Modal bind:open={modalOpen} bind:close={modalClose} maxWidth="max-w-4xl">
	<div class="sticky top-0 bg-white border-b border-gray-200 px-6 py-4 rounded-t-lg z-10">
		<div class="flex justify-between items-center pr-8">
			<h2 class="text-xl font-bold">
				Editing: {tagStore.selectedResult?.name ?? ''}
			</h2>
			<div class="flex gap-2">
				<button
					onclick={handleCreatePR}
					disabled={createPRMutation.isPending}
					class="px-4 py-2 bg-green-500 hover:bg-green-600 disabled:bg-green-300 text-white rounded transition-colors"
					aria-label="Create Pull Request"
				>
					{createPRMutation.isPending ? 'Submitting Suggestion...' : 'Submit Suggestion'}
				</button>
			</div>
		</div>
	</div>

	<div class="px-6 py-4 space-y-6">
		<div>
			<label for="edit-descriptors" class="block text-sm font-medium text-gray-700 mb-1">
				Descriptors
				<span class="text-gray-400 font-normal"
					>(comma separated list of natural language terms)</span
				>
			</label>
			<input
				id="edit-descriptors"
				bind:value={descriptors}
				placeholder="e.g. picnic area, picnic site, picnic table"
				class="w-full px-3 py-2 border rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-blue-500"
			/>
		</div>

		<p class="text-sm text-gray-500 mb-4">
			If you're an OSM expert feel free to edit the OSM tags. If you need help with OSM tags,
			visit <a
				href="https://taginfo.openstreetmap.org"
				target="_blank"
				rel="noopener noreferrer"
				class="text-blue-500 hover:underline">Tag Info</a
			>.
		</p>

		<div>
			<p class="text-sm font-medium text-gray-700 mb-2">Tag rules</p>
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
</Modal>

<PRSuccessModal bind:open={openSuccessModal} bind:close={closeSuccessModal} {prUrl} />
