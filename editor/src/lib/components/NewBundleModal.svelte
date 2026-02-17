<script lang="ts">
	import TagLogicGroup from './TagLogicGroup.svelte';
	import AddBar from './AddBar.svelte';
	import { tagStore } from '$lib/stores/appState.svelte';
	import { createMutation } from '@tanstack/svelte-query';
	import { onMount } from 'svelte';
	import { imrToHumanReadable } from '$lib/services';

	interface Props {
		isOpen: boolean;
		onClose: () => void;
	}

	let { isOpen, onClose }: Props = $props();

	let descriptors = $state('');
	let areaOrPoint = $state<'area' | 'point'>('point');
	let coreOrProp = $state<'core' | 'prop'>('core');
	let showSuccessPopover = $state(false);
	let prUrl = $state('');

	// Use a dedicated IMR path in the store for new bundles
	// We reset it whenever the modal opens
	$effect(() => {
		if (isOpen) {
			document.body.style.overflow = 'hidden';
			// Clear the IMR for a fresh new bundle
			tagStore.setSelectedResult(null);
		} else {
			document.body.style.overflow = '';
		}
	});

	const handleClose = () => {
		descriptors = '';
		areaOrPoint = 'point';
		coreOrProp = 'core';
		showSuccessPopover = false;
		onClose();
	};

	const createBundleMutation = createMutation(() => ({
		mutationFn: async ({
			descriptors,
			areaOrPoint,
			coreOrProp,
			humanReadable
		}: {
			descriptors: string;
			areaOrPoint: string;
			coreOrProp: string;
			humanReadable: string;
		}) => {
			const response = await fetch('/api/create-bundle', {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({ descriptors, areaOrPoint, coreOrProp, humanReadable })
			});

			const data = await response.json();

			if (!response.ok) {
				throw new Error(data.error || 'Failed to submit new bundle');
			}

			return data;
		},
		onSuccess: (data: any) => {
			prUrl = data.prUrl;
			showSuccessPopover = true;
			navigator.clipboard.writeText(data.prUrl);
			setTimeout(() => {
				showSuccessPopover = false;
			}, 5000);
		},
		onError: (error: any) => {
			console.error('Error creating bundle:', error);
			alert(`Failed to submit bundle: ${error instanceof Error ? error.message : 'Unknown error'}`);
		}
	}));

	const handleSubmit = () => {
		if (!descriptors.trim()) {
			alert('Please enter at least one descriptor');
			return;
		}
		if (tagStore.imr.length === 0) {
			alert('Please add at least one tag rule');
			return;
		}

		// Normalize descriptors: split on comma or pipe, trim, rejoin with pipe
		const normalizedDescriptors = descriptors
			.split(/[,|]/)
			.map((d) => d.trim())
			.filter(Boolean)
			.join('|');

		const humanReadable = imrToHumanReadable(tagStore.imr);

		createBundleMutation.mutate({
			descriptors: normalizedDescriptors,
			areaOrPoint,
			coreOrProp,
			humanReadable
		});
	};

	onMount(() => {
		const handleKeyDown = (event: KeyboardEvent) => {
			if (event.key === 'Escape' && isOpen) {
				handleClose();
			}
		};

		window.addEventListener('keydown', handleKeyDown);

		return () => {
			window.removeEventListener('keydown', handleKeyDown);
		};
	});
</script>

{#if isOpen}
	<div
		class="fixed inset-0 bg-black/40 backdrop-blur-xs bg-opacity-50 z-40 transition-opacity"
		onclick={handleClose}
		role="presentation"
	></div>

	<div
		class="fixed inset-0 z-50 overflow-y-auto"
		role="dialog"
		aria-modal="true"
		aria-labelledby="new-bundle-modal-title"
	>
		<div
			class="flex min-h-full items-center justify-center p-4"
			onclick={(e) => {
				if (e.target === e.currentTarget) handleClose();
			}}
			role="none"
		>
			<div
				class="relative bg-white rounded-lg shadow-xl max-w-4xl w-full max-h-[90vh] overflow-y-auto"
				role="document"
			>
				<!-- Header -->
				<div class="sticky top-0 bg-white border-b border-gray-200 px-6 py-4 rounded-t-lg z-10">
					<div class="flex justify-between items-center">
						<h2 id="new-bundle-modal-title" class="text-xl font-bold">Suggest New Tag Bundle</h2>
						<div class="flex gap-2">
							<button
								onclick={handleSubmit}
								disabled={createBundleMutation.isPending}
								class="px-4 py-2 bg-green-500 hover:bg-green-600 disabled:bg-green-300 text-white rounded transition-colors"
								aria-label="Submit new bundle"
							>
								{createBundleMutation.isPending ? 'Submitting...' : 'Submit Suggestion'}
							</button>
							<button
								onclick={handleClose}
								class="px-4 py-2 bg-gray-500 hover:bg-gray-600 text-white rounded transition-colors"
								aria-label="Close modal"
							>
								Close
							</button>
						</div>
					</div>
				</div>

				<!-- Form -->
				<div class="px-6 py-4 space-y-6">
					<!-- Descriptors -->
					<div>
						<label for="descriptors" class="block text-sm font-medium text-gray-700 mb-1">
							Descriptors
							<span class="text-gray-400 font-normal">(comma or pipe separated)</span>
						</label>
						<input
							id="descriptors"
							bind:value={descriptors}
							placeholder="e.g. picnic area, picnic site, picnic table"
							class="w-full px-3 py-2 border rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-blue-500"
						/>
					</div>

					<!-- Area / Point + Core / Prop -->
					<div class="flex gap-6">
						<div>
							<p class="text-sm font-medium text-gray-700 mb-1">Geometry type</p>
							<div class="flex gap-3">
								{#each ['point', 'area'] as option}
									<label class="flex items-center gap-1.5 text-sm cursor-pointer">
										<input
											type="radio"
											name="areaOrPoint"
											value={option}
											bind:group={areaOrPoint}
											class="accent-blue-500"
										/>
										{option}
									</label>
								{/each}
							</div>
						</div>
						<div>
							<p class="text-sm font-medium text-gray-700 mb-1">Bundle type</p>
							<div class="flex gap-3">
								{#each ['core', 'prop'] as option}
									<label class="flex items-center gap-1.5 text-sm cursor-pointer">
										<input
											type="radio"
											name="coreOrProp"
											value={option}
											bind:group={coreOrProp}
											class="accent-blue-500"
										/>
										{option}
									</label>
								{/each}
							</div>
						</div>
					</div>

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

					<!-- Preview -->
					{#if tagStore.imr.length > 0}
						<div class="p-3 bg-blue-50 rounded border border-blue-200">
							<div class="text-xs font-medium text-blue-700 mb-1">Query preview:</div>
							<div class="text-sm text-blue-900 font-mono break-all">
								{imrToHumanReadable(tagStore.imr)}
							</div>
						</div>
					{/if}
				</div>
			</div>
		</div>
	</div>

	{#if showSuccessPopover}
		<div
			class="fixed top-4 right-4 z-60 bg-green-500 text-white px-6 py-4 rounded-lg shadow-xl flex items-center gap-4 animate-slide-in"
		>
			<svg class="w-6 h-6 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
				<path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7" />
			</svg>
			<div class="flex flex-col">
				<span class="font-semibold">Pull Request Created!</span>
				<div class="flex items-center gap-2 mt-1">
					<a
						href={prUrl}
						target="_blank"
						rel="noopener noreferrer"
						class="text-sm underline hover:text-green-100"
					>
						View Pull Request on GitHub →
					</a>
				</div>
			</div>
			<button
				onclick={() => (showSuccessPopover = false)}
				class="ml-4 hover:bg-green-600 rounded p-1 transition-colors"
				aria-label="Close notification"
			>
				<svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
					<path
						stroke-linecap="round"
						stroke-linejoin="round"
						stroke-width="2"
						d="M6 18L18 6M6 6l12 12"
					/>
				</svg>
			</button>
		</div>
	{/if}
{/if}

<style>
	@keyframes slide-in {
		from {
			transform: translateX(100%);
			opacity: 0;
		}
		to {
			transform: translateX(0);
			opacity: 1;
		}
	}

	.animate-slide-in {
		animation: slide-in 0.3s ease-out;
	}
</style>
