import _ from "lodash";
import {action, computed, observable} from "mobx";

import {
    datasetOptions,
    getDefaultDegree,
    getValidDegree,
    isUnsupportedDegree,
} from "@/constants/dataConstants";

class DatasetModelOptionStore {
    constructor(rootStore) {
        this.rootStore = rootStore;
    }

    @observable options = [];

    @computed get canEdit() {
        return this.rootStore.mainStore.canEdit;
    }

    @computed get getModelType() {
        return this.rootStore.mainStore.model_type;
    }

    @computed get unsupportedDegreeDatasetNames() {
        const datasets = this.rootStore.dataStore.datasets;
        return this.options
            .filter(o => isUnsupportedDegree(this.getModelType, o.degree))
            .map(o => {
                const ds = _.find(datasets, d => d.metadata.id === o.dataset_id);
                return ds ? ds.metadata.name : `Dataset ${o.dataset_id}`;
            });
    }

    @action.bound setDatasetOptions(options) {
        this.options = options;
    }
    @action.bound updateOption(dataset_id, key, value) {
        const index = _.findIndex(this.options, d => d.dataset_id === dataset_id);
        this.options[index][key] = value;
        this.rootStore.mainStore.setInputsChangedFlag();
    }
    @action.bound deleteOption(dataset_id) {
        const index = _.findIndex(this.options, d => d.dataset_id === dataset_id);
        this.options.splice(index, 1);
    }
    @action.bound createOption(dataset) {
        const option = _.cloneDeep(datasetOptions[this.getModelType]);
        option.dataset_id = dataset.metadata.id;
        this.options.push(option);
    }
    @action.bound updateDefaultDegree(dataset) {
        const index = _.findIndex(this.options, d => d.dataset_id === dataset.metadata.id),
            dtype = this.getModelType;
        if (this.options[index].degree !== undefined) {
            this.options[index].degree = getDefaultDegree(dtype, dataset);
        }
    }
    @action.bound getDataset(option) {
        return _.find(this.rootStore.dataStore.datasets, d => d.metadata.id === option.dataset_id);
    }

    @action.bound validateDegree(dataset) {
        const index = _.findIndex(this.options, d => d.dataset_id === dataset.metadata.id);
        if (index === -1) {
            return null;
        }
        const option = this.options[index];
        if (option.degree === undefined) {
            return null;
        }
        const valid = getValidDegree(this.getModelType, dataset, option.degree);
        if (valid === option.degree) {
            return null;
        }
        const previous = option.degree;
        option.degree = valid;
        return {datasetName: dataset.metadata.name, previous, current: valid};
    }
}

export default DatasetModelOptionStore;
