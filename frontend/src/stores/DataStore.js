import _ from "lodash";
import {action, computed, observable, toJS} from "mobx";

import * as dc from "@/constants/dataConstants";
import {
    columns,
    datasetTypesByModelType,
    getDefaultDataset,
    getExampleData,
} from "@/constants/dataConstants";
import {MODEL_CONTINUOUS, MODEL_DICHOTOMOUS, MODEL_MULTI_TUMOR} from "@/constants/mainConstants";
import {getDrDatasetPlotData, getDrLayout} from "@/constants/plotting";
import {getHeaders, toCSV} from "../common";
import MainStore from "./MainStore";

const DEGREE_LABELS = {
    [MODEL_CONTINUOUS]: "Maximum Polynomial Degree",
    [MODEL_DICHOTOMOUS]: "Maximum Multistage Degree",
    [MODEL_MULTI_TUMOR]: "Degree",
};

const isBlank = v => v === "" || v === null || v === undefined || Number.isNaN(v);

let validateTabularData = function (text, columns) {
    let data = [],
        errors = [];

    data = _.chain(text)
        .split("\n")
        .filter(line => line.length > 0)
        .map(line =>
            _.chain(line)
                .split("\t")
                .map(parseFloat)
                .filter(d => _.isFinite(d))
                .value()
        )
        .compact()
        .value();

    if (
        data.length > 0 &&
        _.chain(data)
            .map(d => d.length)
            .uniq()
            .value().length !== 1
    ) {
        errors.push("Data are not of equal length or contain non-numeric values.");
    }

    data = _.zip(...data);

    if (data.length !== columns.length) {
        errors.push(`Expecting ${columns.length} columns; got ${data.length} columns`);
    }

    if (data[0].length < 3) {
        errors.push(`Expecting 3+ rows; got ${data[0].length} rows`);
    }

    if (errors.length == 0) {
        data = _.zipObject(columns, data);
    }

    return {data, errors};
};

class DataStore {
    constructor(rootStore, token) {
        this.rootStore = rootStore;
        this.token = token;
    }

    @observable CochranArmitageResult = null;
    @observable canRunCochranArmitage = false;
    @observable model_type = dc.DATA_CONTINUOUS_SUMMARY;
    @observable datasets = [];
    @observable selectedDatasetId = null;

    @computed get submissionRequest() {
        return {
            method: "POST",
            mode: "cors",
            headers: getHeaders(this.rootStore.csrfToken),
            body: JSON.stringify(this.settings),
        };
    }

    datasetChanged() {
        localStorage.setItem("selected_dataset", JSON.stringify(this.selectedDataset));
        this.canRunCochranArmitage = true;
    }

    @observable showAboutModal = false;
    @action.bound
    setAboutModal(value) {
        this.showAboutModal = value;
    }

    @action.bound
    async performCochranArmitage() {
        this.selected_data = toCSV(this.selectedDataset, ["doses", "ns", "incidences"]);

        this.settings = {
            dataset: this.selected_data,
        };

        const url = "/api/v1/cochran-armitage/";
        this.error = null;
        await fetch(url, this.submissionRequest)
            .then(response => {
                if (response.ok) {
                    response.json().then(data => {
                        this.CochranArmitageResult = data.answer;
                        this.canRunCochranArmitage = false;
                    });
                } else {
                    this.CochranArmitageResult = null;
                    this.canRunCochranArmitage = true;
                    response
                        .json()
                        .then(data => {
                            this.error = true;
                            console.error(data);
                            try {
                                this.error = JSON.parse(data);
                            } catch (err) {
                                console.error(err);
                            }
                        })
                        .catch(error => {
                            this.error = true;
                            console.error(error);
                        });
                }
            })
            .catch(error => {
                this.error = true;
                console.error(error);
            });
    }

    @computed get selectedDatasetHasDuplicateDoses() {
        const doses = (this.selectedDataset?.doses ?? []).filter(d => !isBlank(d));
        return new Set(doses).size !== doses.length;
    }

    @action.bound setDefaultsByDatasetType() {
        this.selectedDatasetId = null;
        this.datasets = [];
        this.model_type = this.getFilteredDatasetTypes[0].value;
    }

    @action.bound setModelType(model_type) {
        this.model_type = model_type;
    }

    @action.bound setSelectedDataset(id) {
        this.selectedDatasetId = id;

        if (this.model_type === "DM") {
            this.performCochranArmitage();
        }

        localStorage.setItem("selected_dataset", JSON.stringify(this.selectedDataset));
    }

    @action.bound setDatasetMetadata(key, value) {
        this.selectedDataset.metadata[key] = value;
        this.rootStore.mainStore.setInputsChangedFlag();
    }

    @action.bound addDataset() {
        const dataset = getDefaultDataset(this.model_type),
            id =
                _.chain(this.datasets)
                    .map(d => d.metadata.id)
                    .max()
                    .defaultTo(-1)
                    .value() + 1;

        dataset.metadata.id = id;
        dataset.metadata.name = `Dataset #${id + 1}`;
        dataset.metadata.model_type = this.model_type;
        this.datasets.push(dataset);
        this.rootStore.dataOptionStore.createOption(dataset);
        this.selectedDatasetId = id;
        this.updateOptionDegree(dataset);

        localStorage.setItem("selected_dataset", JSON.stringify(dataset));

        if (this.model_type === "DM") {
            this.CochranArmitageResult = null;
            this.canRunCochranArmitage = false;
        }
    }

    @action.bound updateOptionDegree() {
        // sets the default degree for a newly created dataset
        this.rootStore.dataOptionStore.updateDefaultDegree(this.selectedDataset);
        this.rootStore.mainStore.setInputsChangedFlag();
    }

    @action.bound loadExampleData() {
        const exampleData = getExampleData(this.selectedDataset.metadata.model_type);
        _.extend(this.selectedDataset, exampleData);
        this.validateSelectedDegree();
        this.rootStore.mainStore.setInputsChangedFlag();

        this.datasetChanged();
    }

    @action.bound cleanRows() {
        // removes empty rows from each dataset
        this.datasets.map(dataset => {
            // get keys of row properties, and zip values into row arrays
            let keys = Object.keys(dataset).filter(key => Array.isArray(dataset[key])),
                rows = _.zip(...keys.map(key => dataset[key]));
            // splice out indices where all row properties are blank
            _.forEachRight(rows, (row, index) => {
                let isEmpty = _.every(row, isBlank);
                if (isEmpty) {
                    keys.forEach(key => dataset[key].splice(index, 1));
                }
            });
        });
    }

    @action.bound addRow() {
        const dataset = this.selectedDataset;
        Object.keys(dataset).map((key, _i) => {
            if (Array.isArray(dataset[key])) {
                dataset[key].push(null);
            }
        });
        this.rootStore.mainStore.setInputsChangedFlag();
    }

    @action.bound deleteRow = index => {
        const dataset = this.selectedDataset;
        Object.keys(dataset).map(key => {
            if (Array.isArray(dataset[key])) {
                dataset[key].splice(index, 1);
            }
        });
        this.validateSelectedDegree();
        this.rootStore.mainStore.setInputsChangedFlag();

        this.datasetChanged();
    };

    @action.bound saveDatasetCellItem(key, value, rowIdx) {
        let dataset = this.selectedDataset;
        if (value === null || value === "") {
            dataset[key][rowIdx] = "";
        } else {
            const parsedValue = parseFloat(value);
            if (_.isFinite(parsedValue)) {
                dataset[key][rowIdx] = parsedValue;
            }
        }

        this.rootStore.mainStore.setInputsChangedFlag();

        this.datasetChanged();
    }

    @action.bound changeColumnName(name, value) {
        this.selectedDataset.column_names[name] = value;
        this.rootStore.mainStore.setInputsChangedFlag();
    }

    @action.bound deleteDataset() {
        var index = this.selectedDatasetIndex,
            datasetId = toJS(this.selectedDatasetId);
        if (index > -1) {
            this.datasets.splice(index, 1);
            this.rootStore.dataOptionStore.deleteOption(datasetId);
        }
        this.selectedDatasetId = null;
        if (this.datasets.length > 0) {
            this.selectedDatasetId = this.datasets[this.datasets.length - 1].metadata.id;
        }
        this.rootStore.mainStore.setInputsChangedFlag();

        localStorage.setItem("selected_dataset", JSON.stringify(this.selectedDataset));
    }

    @action.bound setDatasets(datasets) {
        this.datasets = datasets;
        this.selectedDatasetId = datasets.length > 0 ? datasets[0].metadata.id : null;
    }

    @action.bound pruneToMaxItems() {
        while (this.datasets.length > this.maxItems) {
            this.selectedDatasetId = this.datasets[this.datasets.length - 1].metadata.id;
            this.deleteDataset();
        }
    }

    @computed get showDatasetTypeSelector() {
        return this.getModelType == MODEL_CONTINUOUS;
    }

    @computed get selectedDataset() {
        return this.datasets.find(item => item.metadata.id === this.selectedDatasetId);
    }

    @computed get selectedDatasetIndex() {
        return _.findIndex(this.datasets, item => item.metadata.id === this.selectedDatasetId);
    }

    @computed get selectedDatasetErrors() {
        const data = this.rootStore.mainStore.errorData;
        if (!_.isArray(data)) {
            return null;
        }
        const index = this.selectedDatasetIndex,
            filtered = data.filter(error => {
                return error.loc && error.loc[0] == "datasets" && error.loc[1] == index;
            });
        return filtered;
    }

    @computed get selectedDatasetErrorText() {
        const data = this.selectedDatasetErrors;
        return this.selectedDatasetErrors ? _.uniq(data.map(el => el.msg)).join("\n") : "";
    }

    @computed get getMappedArray() {
        let datasetInputForm = [],
            dataset = this.selectedDataset;
        Object.keys(dataset).map(key => {
            if (Array.isArray(dataset[key])) {
                dataset[key].map((val, i) => {
                    if (!datasetInputForm[i]) {
                        datasetInputForm.push({[key]: val});
                    } else {
                        datasetInputForm[i][key] = val;
                    }
                });
            }
        });
        return datasetInputForm;
    }

    @computed get drPlotLayout() {
        return getDrLayout(this.selectedDataset);
    }

    @computed get drPlotData() {
        const dataset = this.selectedDataset;
        return [getDrDatasetPlotData(dataset)];
    }

    @computed get getDatasets() {
        return this.datasets;
    }

    @computed get getDataLength() {
        return this.datasets.length;
    }

    @computed get canEdit() {
        return this.rootStore.mainStore.canEdit;
    }

    @computed get getExecutionOutputs() {
        return this.rootStore.mainStore.getExecutionOutputs;
    }

    @computed get getModelTypeDatasets() {
        return this.datasets.filter(item => item.model_type.includes(this.getModelType));
    }

    @computed get getFilteredDatasetTypes() {
        return datasetTypesByModelType(toJS(this.getModelType));
    }

    @computed get getModelType() {
        return this.rootStore.mainStore.model_type;
    }

    @computed get expectedColumnNames() {
        const dtype = this.selectedDataset.dtype;
        return columns[dtype].map(col => dc.columnHeaders[col]);
    }

    @computed get getEnabledDatasets() {
        return this.rootStore.dataOptionStore.options
            .filter(d => d.enabled === true)
            .map(d => d.dataset);
    }

    @computed get maxItems() {
        const hasLoudBayesian = this.rootStore.modelsStore.hasLoudBayesian;

        const isDesktop = this.rootStore.mainStore.isDesktop;

        if (hasLoudBayesian) {
            return isDesktop ? 500 : 2;
        }
        return isDesktop ? 1000 : this.rootStore.mainStore.isMultiTumor ? 10 : 6;
    }

    @computed get canAddNewDataset() {
        return this.datasets.length < this.maxItems;
    }

    @computed get hasSelectedDataset() {
        return this.selectedDatasetId !== null;
    }

    @action.bound notifyDegreeChanges(changes) {
        if (changes.length === 0) {
            return;
        }
        const {mainStore} = this.rootStore,
            label = DEGREE_LABELS[mainStore.model_type] ?? "Degree",
            detail = changes
                .map(c => `${c.datasetName}: degree changed from ${c.previous} to ${c.current}`)
                .join("; ");
        mainStore.showToast(
            `${label} Adjusted`,
            `The selected degree exceeded the number of dose groups.\n${detail}`
        );
        window.setTimeout(mainStore.hideToast, 10000);
    }

    @action.bound validateSelectedDegree() {
        const change = this.rootStore.dataOptionStore.validateDegree(this.selectedDataset);
        this.notifyDegreeChanges(change ? [change] : []);
    }

    @action.bound validateAllDegrees() {
        const changes = this.datasets
            .map(dataset => this.rootStore.dataOptionStore.validateDegree(dataset))
            .filter(Boolean);
        this.notifyDegreeChanges(changes);
        return changes;
    }

    // *** TABULAR MODAL DATASET ***
    @observable showTabularModal = false;
    @observable tabularModalError = "";
    @observable tabularModalText = "";
    @observable tabularModalData = null;
    @observable tabularModalDataValidated = false;
    @action.bound toggleDatasetModal() {
        const getDefaultText = () => {
                const expectedColumns = columns[this.selectedDataset.dtype],
                    value = _.map(this.getMappedArray, row => {
                        return _.map(expectedColumns, col => (row[col] ?? "").toString()).join(
                            "\t"
                        );
                    }).join("\n");

                return value;
            },
            willShow = !this.showTabularModal,
            tabularModalText = willShow ? getDefaultText() : "";

        this.tabularModalDataValidated = false;
        this.tabularModalText = tabularModalText;
        this.tabularModalError = "";
        this.tabularModalData = null;
        this.showTabularModal = willShow;
    }
    @action.bound changeDatasetFromModal(text) {
        text = text.trim();
        this.tabularModalDataValidated = false;
        this.tabularModalText = text;

        if (text == "") {
            return;
        }

        let expectedColumns = columns[this.selectedDataset.dtype],
            results = validateTabularData(text, expectedColumns);

        if (results.errors.length > 0) {
            this.tabularModalError = results.errors.join("\n");
            this.tabularModalData = null;
        } else {
            this.tabularModalError = "";
            this.tabularModalData = results.data;
        }

        this.tabularModalDataValidated = results.errors.length === 0;
    }
    @action.bound updateDatasetFromModal() {
        if (!this.tabularModalData) {
            return;
        }

        const dataset = _.cloneDeep(this.selectedDataset),
            index = this.selectedDatasetIndex;

        _.each(this.tabularModalData, (value, key) => {
            dataset[key] = value;
        });
        this.datasets[index] = dataset;
        this.validateSelectedDegree();
        this.rootStore.mainStore.setInputsChangedFlag();
        this.toggleDatasetModal();
    }
    // *** END TABULAR MODAL DATASET ***
}

export default DataStore;
