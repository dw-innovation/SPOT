<div class="relative self-stretch float-left w-3 overflow-visible connector">
	<div class="up-connector"></div>
	<div class="down-connector"></div>
</div>

<style>
	.connector {
		margin-right: 0.5rem;
	}

	:global(.connector-container) > .connector > .up-connector {
		width: 0.75rem;
		height: 100%;
		border-width: 0 0 0 1px;
		border-color: #d1d5db;
		height: calc(50% + 10px);
		position: absolute;
		top: -10px;
	}

	:global(.connector-container) > .connector > .down-connector {
		width: 0.75rem;
		height: 100%;
		border-width: 1px 0 0 1px;
		border-color: #d1d5db;
		height: calc(50% + 10px);
		position: absolute;
		bottom: -10px;
	}

	:global(.connector-container:last-of-type) > .connector > .up-connector {
		border-width: 0 0 1px 1px;
		border-radius: 0 0 0 3px;
	}

	:global(.connector-container:last-of-type) > .connector > .down-connector {
		border: 0;
	}

	:global(.connector-container:first-of-type) > .connector > .up-connector {
		border: 0;
	}

	:global(.connector-container:first-of-type) > .connector > .down-connector {
		border-radius: 3px 0 0 0;
	}
</style>
