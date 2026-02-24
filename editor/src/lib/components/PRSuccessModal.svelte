<script lang="ts">
	interface Props {
		prUrl: string;
		onClose: () => void;
	}

	let { prUrl, onClose }: Props = $props();
</script>

<div
	class="fixed inset-0 bg-black/40 backdrop-blur-xs z-70 flex items-center justify-center p-4"
	onclick={(e) => {
		if (e.target === e.currentTarget) onClose();
	}}
	role="none"
>
	<div
		class="bg-white rounded-2xl shadow-2xl max-w-md w-full p-8 flex flex-col items-center text-center"
		role="dialog"
		aria-modal="true"
		aria-labelledby="pr-success-title"
	>
		<!-- Check icon -->
		<div class="w-16 h-16 rounded-full bg-green-100 flex items-center justify-center mb-5">
			<svg class="w-8 h-8 text-green-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
				<path
					stroke-linecap="round"
					stroke-linejoin="round"
					stroke-width="2.5"
					d="M5 13l4 4L19 7"
				/>
			</svg>
		</div>

		<h2 id="pr-success-title" class="text-xl font-bold text-gray-900 mb-2">
			Pull Request Created!
		</h2>

		<p class="text-gray-500 text-sm mb-6">
			Thank you for your contribution. The DW team will review your suggestion in the coming 3
			weeks. If you want to check the status of your suggested update feel free to reach out to <a
				href="mailto:hey@findthatspot.io">hey@findthatspot.io</a
			>.
		</p>

		<a
			href={prUrl}
			target="_blank"
			rel="noopener noreferrer"
			class="w-full flex items-center justify-center gap-2 px-4 py-2.5 bg-gray-900 hover:bg-gray-700 text-white rounded-lg transition-colors text-sm font-medium mb-3"
		>
			<svg class="w-4 h-4" viewBox="0 0 16 16" fill="currentColor">
				<path
					d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z"
				/>
			</svg>
			View Pull Request on GitHub
		</a>

		<button
			onclick={onClose}
			class="w-full px-4 py-2.5 text-sm text-gray-600 hover:text-gray-900 hover:bg-gray-100 rounded-lg transition-colors"
		>
			Close
		</button>
	</div>
</div>
