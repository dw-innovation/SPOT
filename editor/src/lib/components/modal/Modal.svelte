<script module lang="ts">
	export type CloseModalFunction = () => void;
	export type OpenModalFunction = () => void;
</script>

<script lang="ts">
	import { getContext, onMount, setContext } from 'svelte';
	import { fade, scale } from 'svelte/transition';
	import { modalStore } from '$lib/modalStore.svelte';

	interface Props {
		children?: import('svelte').Snippet;
		open: OpenModalFunction;
		close: CloseModalFunction;
		maxWidth?: string;
	}

	let isOpen = $state(false);

	let {
		open = $bindable(() => (isOpen = true)),
		close = $bindable(() => (isOpen = false)),
		children,
		maxWidth = 'max-w-2xl'
	}: Props = $props();

	onMount(() => {
		open = () => {
			isOpen = true;
			document.body.style.overflow = 'hidden';
			modalStore.addCloseFn(close);
		};

		close = () => {
			isOpen = false;
			document.body.style.overflow = '';
			modalStore.removeCloseFn(close);
		};
	});

	let depth = (getContext('modalDepth') as unknown as number) || 0;
	setContext('modalDepth', depth + 1);

	const zIndex = 40 + depth * 10;
</script>

{#if isOpen}
	<div
		class="fixed inset-0"
		style:z-index={zIndex}
	>
		<!-- svelte-ignore a11y_no_static_element_interactions -->
		<div
			in:fade={{ duration: 100 }}
			out:fade={{ duration: 100 }}
			class="absolute inset-0 bg-black/40 backdrop-blur-xs"
			style:z-index={zIndex + 1}
			onclick={close}
			onkeydown={(e) => e.key === 'Enter' && close()}
			role="button"
			tabindex="-1"
			aria-label="close modal"
		></div>

		<div
			class="absolute inset-0 flex items-center justify-center p-4 pointer-events-none"
			style:z-index={zIndex + 2}
		>
			<div
				in:scale={{ duration: 100, start: 0.95 }}
				out:scale={{ duration: 100, start: 0.95 }}
				class="relative bg-white rounded-lg shadow-xl w-full max-h-[90vh] overflow-y-auto pointer-events-auto {maxWidth}"
				role="dialog"
				aria-modal="true"
			>
				<button
					onclick={close}
					class="absolute top-4 right-4 text-gray-400 hover:text-gray-600 transition-colors z-20"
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

				{@render children?.()}
			</div>
		</div>
	</div>
{/if}
