<script lang="ts">
	import { browser } from '$app/environment';
	import { modalStore } from '$lib/modalStore.svelte';
	import { onDestroy, onMount } from 'svelte';

	const handleEscKeyDown = (event: KeyboardEvent) => {
		if (event.key === 'Escape') modalStore.closeTopModal();
	};

	onMount(() => {
		if (!browser) return;
		window.addEventListener('keydown', handleEscKeyDown);
	});

	onDestroy(() => {
		if (!browser) return;
		window.removeEventListener('keydown', handleEscKeyDown);
	});
</script>
