<script lang="ts">
	import TagLogicGroup from './TagLogicGroup.svelte';
	import AddBar from './AddBar.svelte';
	import { tagStore } from '$lib/stores/appState.svelte';
	import { createMutation } from '@tanstack/svelte-query';
	import { onMount } from 'svelte';
	import { imrToHumanReadable } from '$lib/services';
	import PRSuccessModal from './PRSuccessModal.svelte';

	interface Props {
		isOpen: boolean;
		onClose: () => void;
	}

	let { isOpen, onClose }: Props = $props();

	let showSuccessPopover = $state(false);
	let prUrl = $state('');
	let descriptors = $state('');

	$effect(() => {
		if (isOpen) {
			document.body.style.overflow = 'hidden';
			// Populate descriptors from the selected result (pipe-separated → comma-separated for display)
			descriptors = tagStore.selectedResult?.descriptors?.join(', ') ?? '';
		} else {
			document.body.style.overflow = '';
		}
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
			showSuccessPopover = true;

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

		// Normalize descriptors: split on comma or pipe, trim, rejoin with pipe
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

	onMount(() => {
		const handleKeyDown = (event: KeyboardEvent) => {
			if (event.key === 'Escape' && isOpen) {
				onClose();
			}
		};

		window.addEventListener('keydown', handleKeyDown);

		return () => {
			window.removeEventListener('keydown', handleKeyDown);
		};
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
		<div
			class="flex min-h-full items-center justify-center p-4"
			onclick={(e) => {
				if (e.target === e.currentTarget) {
					onClose();
				}
			}}
			role="none"
		>
			<div
				class="relative bg-white rounded-lg shadow-xl max-w-4xl w-full max-h-[90vh] overflow-y-auto"
				role="document"
			>
				<div class="sticky top-0 bg-white border-b border-gray-200 px-6 py-4 rounded-t-lg z-10">
					<div class="flex justify-between items-center">
						<h2 id="modal-title" class="text-xl font-bold">
							Editing: {tagStore.selectedResult.name}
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
							<button
								onclick={onClose}
								class="px-4 py-2 bg-gray-500 hover:bg-gray-600 text-white rounded transition-colors"
								aria-label="Close editor"
							>
								Close Editor
							</button>
						</div>
					</div>
				</div>

				<div class="px-6 py-4 space-y-6">
					<!-- Descriptors -->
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

					<!-- Tag rules -->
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
			</div>
		</div>
	</div>

	{#if showSuccessPopover}
		<PRSuccessModal {prUrl} onClose={() => (showSuccessPopover = false)} />
	{/if}
{/if}
