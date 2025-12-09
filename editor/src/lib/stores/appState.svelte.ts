import * as _ from 'lodash-es';
import type { OsmTagSearchResult, OsmTagImrItem, OsmTagCondition } from '$lib/types';

const createTagStore = () => {
	const state = $state<{
		selectedResult: OsmTagSearchResult | null;
		imr: OsmTagImrItem[];
	}>({
		selectedResult: null,
		imr: []
	});

	return {
		get selectedResult() {
			return state.selectedResult;
		},
		get imr() {
			return state.imr;
		},

		setSelectedResult: (result: OsmTagSearchResult | null) => {
			state.selectedResult = result;
			state.imr = result ? _.cloneDeep(result.imr) : [];
		},

		addRuleOrGroup: (pathString: string, newObject: OsmTagImrItem | OsmTagCondition) => {
			const arrayAtPath = _.get(state, pathString);

			if (!Array.isArray(arrayAtPath)) {
				_.set(state, pathString, [newObject]);
			} else {
				arrayAtPath.push(newObject);
			}
		},

		removeRuleOrGroup: (pathString: string) => {
			const pathArray = _.toPath(pathString);

			let parentPath = pathArray.slice(0, -1).join('.');
			let lastPathElement = pathArray[pathArray.length - 1];

			if (lastPathElement === 'and' || lastPathElement === 'or') {
				parentPath = pathArray.slice(0, -2).join('.');
				lastPathElement = pathArray[pathArray.length - 2];
			}

			const index = parseInt(lastPathElement, 10);
			const parent = _.get(state, parentPath);

			if (Array.isArray(parent) && !isNaN(index)) {
				parent.splice(index, 1);
			}
		},

		switchOperatorAtPath: (pathString: string) => {
			const nodeToSwitch = _.get(state, pathString);

			if (!nodeToSwitch) return;

			const hasOr = 'or' in nodeToSwitch;
			const hasAnd = 'and' in nodeToSwitch;

			if (!hasOr && !hasAnd) return;

			// Get the items array and create a new object with swapped key
			const items = hasOr ? nodeToSwitch.or : nodeToSwitch.and;
			const newNode = hasOr ? { and: items } : { or: items };

			// Use _.set to replace the node and trigger reactivity
			_.set(state, pathString, newNode);
		},

		updateRuleValue: (pathString: string, keyToUpdate: string, newValue: string) => {
			const fullPath = `${pathString}.${keyToUpdate}`;
			_.set(state, fullPath, newValue);
		}
	};
};

export const tagStore = createTagStore();
