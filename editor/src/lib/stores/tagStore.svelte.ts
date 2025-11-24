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

			const pathArray = _.toPath(pathString);
			const parentPathArray = pathArray.slice(0, -1);
			const switchedOperator = pathArray[pathArray.length - 1] === 'and' ? 'or' : 'and';
			parentPathArray.push(switchedOperator);

			const switchedFullPath = parentPathArray.join('.');

			let removeParentPath = pathArray.slice(0, -1).join('.');
			let removeLastElement = pathArray[pathArray.length - 1];

			if (removeLastElement === 'and' || removeLastElement === 'or') {
				removeParentPath = pathArray.slice(0, -2).join('.');
				removeLastElement = pathArray[pathArray.length - 2];
			}

			const index = parseInt(removeLastElement, 10);
			const parent = _.get(state, removeParentPath);

			if (Array.isArray(parent) && !isNaN(index)) {
				parent.splice(index, 1);
			}

			_.set(state, switchedFullPath, nodeToSwitch);
		},

		updateRuleValue: (pathString: string, keyToUpdate: string, newValue: string) => {
			const fullPath = `${pathString}.${keyToUpdate}`;
			_.set(state, fullPath, newValue);
		}
	};
};

export const tagStore = createTagStore();
