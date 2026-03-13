<script lang="ts">
	import '../app.css';
	import favicon from '$lib/assets/favicon.svg';
	import { QueryClient, QueryClientProvider } from '@tanstack/svelte-query';
	import SharedKeyboardEvents from '$lib/components/modal/SharedKeyboardEvents.svelte';

	let { children } = $props();

	const queryClient = new QueryClient();
</script>

<svelte:head>
	<title>SPOT OSM Tag Bundle Editor</title>
	<link rel="icon" href={favicon} />
</svelte:head>

<SharedKeyboardEvents />
<QueryClientProvider client={queryClient}>
	{@render children()}
</QueryClientProvider>
