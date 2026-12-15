export interface ModalState {
	closeFns: (() => void)[];
}

export interface ModalStore {
	closeFns: (() => void)[];
	addCloseFn: (fn: () => void) => void;
	removeCloseFn: (fn: () => void) => void;
	closeTopModal: () => void;
	reset: () => void;
}

export const createModalStore = (): ModalStore => {
	const state = $state<ModalState>({
		closeFns: []
	});

	return {
		get closeFns(): (() => void)[] {
			return state.closeFns;
		},
		addCloseFn: (fn: () => void) => {
			state.closeFns.push(fn);
		},
		removeCloseFn: (fn: () => void) => {
			const index = state.closeFns.indexOf(fn);
			if (index !== -1) {
				state.closeFns.splice(index, 1);
			}
		},
		closeTopModal: () => {
			const fn = state.closeFns.pop();
			if (fn) {
				fn();
			}
		},
		reset: () => {
			state.closeFns = [];
		}
	};
};

export const modalStore = createModalStore();
