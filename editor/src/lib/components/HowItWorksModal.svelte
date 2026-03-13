<script lang="ts">
	import { onMount } from 'svelte';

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

{#if isOpen}
	<div
		class="fixed inset-0 bg-black/40 backdrop-blur-xs z-40 transition-opacity"
		onclick={onClose}
		role="presentation"
	></div>

	<div
		class="fixed inset-0 z-50 overflow-y-auto"
		role="dialog"
		aria-modal="true"
		aria-labelledby="how-it-works-title"
	>
		<div
			class="flex min-h-full items-center justify-center p-4"
			onclick={(e) => {
				if (e.target === e.currentTarget) onClose();
			}}
			role="none"
		>
			<div class="relative bg-white rounded-lg shadow-xl max-w-2xl w-full" role="document">
				<div class="px-6 py-5 border-b border-gray-200 flex justify-between items-center">
					<h2 id="how-it-works-title" class="text-lg font-bold text-gray-900">
						How does this work?
					</h2>
					<button
						onclick={onClose}
						class="text-gray-400 hover:text-gray-600 transition-colors"
						aria-label="Close"
					>
						<svg
							class="w-5 h-5"
							viewBox="0 0 24 24"
							fill="none"
							stroke="currentColor"
							stroke-width="2"
							stroke-linecap="round"
							stroke-linejoin="round"
						>
							<path d="M18 6 6 18" /><path d="m6 6 12 12" />
						</svg>
					</button>
				</div>

				<div class="px-6 py-5 space-y-5 text-sm text-gray-700 leading-relaxed">
					<p>
						<a
							href="https://www.findthatspot.io"
							target="_blank"
							rel="noopener noreferrer"
							class="text-blue-500 hover:underline">SPOT</a
						>
						queries OpenStreetMap data using a pre-defined list of
						<a
							href="https://wiki.openstreetmap.org/wiki/Tags"
							target="_blank"
							rel="noopener noreferrer"
							class="text-blue-500 hover:underline">OpenStreetMap tags</a
						>. This editor shows you which tags are behind a search term &mdash; and lets you
						suggest changes.
					</p>

					<div>
						<p class="font-semibold text-gray-900 mb-2">Example: searching for "church"</p>
						<p>You might get a result like this:</p>
						<div class="mt-2 bg-gray-50 border border-gray-200 rounded-lg p-3 space-y-2 text-xs">
							<div><span class="font-medium text-gray-500">Name:</span> Church</div>
							<div>
								<span class="font-medium text-gray-500">Tags:</span>
								<code class="bg-gray-100 px-1 py-0.5 rounded">amenity=place_of_worship</code>
							</div>
							<div>
								<span class="font-medium text-gray-500">Descriptors:</span>
								<span class="inline-block px-1.5 py-0.5 bg-blue-50 text-blue-700 rounded"
									>church</span
								>
								<span class="inline-block px-1.5 py-0.5 bg-blue-50 text-blue-700 rounded"
									>cathedral</span
								>
								<span class="inline-block px-1.5 py-0.5 bg-blue-50 text-blue-700 rounded"
									>chapel</span
								>
							</div>
						</div>
					</div>

					<div class="space-y-2">
						<p>
							<strong>Tags</strong> (<code class="text-xs bg-gray-100 px-1 py-0.5 rounded"
								>key=value</code
							>) are the technical OSM filters. They determine which map objects are found. For
							example,
							<code class="text-xs bg-gray-100 px-1 py-0.5 rounded">amenity=place_of_worship</code> matches
							all places of worship in OSM.
						</p>
						<p>
							<strong>Descriptors</strong> are the natural language terms mapped to a tag bundle.
							They tell SPOT: "when someone searches for <em>church</em>, <em>cathedral</em>, or
							<em>chapel</em>, use these tags."
						</p>
					</div>

					<div>
						<p class="font-semibold text-gray-900 mb-1">"church" vs. "place of worship"</p>
						<p>
							Both can match the same tag bundle, but "church" is more specific and may rank bundles
							for Christian buildings higher, while "place of worship" is broader and can include
							mosques, temples, etc.
						</p>
					</div>

					<div>
						<p class="font-semibold text-gray-900 mb-1">What can you do here?</p>
						<ul class="list-disc list-inside space-y-1 text-gray-600">
							<li><strong>Search</strong> &mdash; see which tag bundles SPOT uses for a term</li>
							<li>
								<strong>Edit</strong> &mdash; adjust tags or descriptors of an existing bundle
							</li>
							<li>
								<strong>New Bundle</strong> &mdash; create a new mapping if SPOT doesn't know a term yet
							</li>
						</ul>
						<p class="mt-2 text-gray-500">
							Every change is submitted as a GitHub pull request for review.
						</p>
					</div>
				</div>

				<div class="px-6 py-4 border-t border-gray-200 flex justify-end">
					<button
						onclick={onClose}
						class="px-4 py-2 bg-gray-100 hover:bg-gray-200 text-gray-700 text-sm font-medium rounded-lg transition-colors"
					>
						Got it
					</button>
				</div>
			</div>
		</div>
	</div>
{/if}
