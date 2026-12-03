import {saveAs} from "file-saver";
import _ from "lodash";
import {action, computed, observable, toJS} from "mobx";
import slugify from "slugify";

import {getHeaders, simulateClick} from "@/common";
import Data from "@/components/Data/DataTab";
import * as mc from "@/constants/mainConstants";
import {parseServerErrors} from "@/utils/parsers";

// *** DEFAULT REPORT OPTIONS ***
const DEFAULT_WORD_REPORT_OPTIONS = Object.freeze({
    datasetFormatLong: true,
    allModels: false,
    bmdCdfTable: false,
    additionalNestedDichotomousPlots: false,
});

class MainStore {
    constructor(rootStore) {
        this.rootStore = rootStore;
    }

    isHydratingFromApi = false;

    @observable config = {};

    @observable analysis_name = "";
    @observable analysis_description = "";
    @observable model_type = null;
    @observable errorMessage = null;
    @observable errorData = null;
    @observable executionOutputs = null;
    @observable analysisFingerprint = null;
    @observable fingerprintEligible = false;
    @observable fingerprintDirty = false;
    @observable fingerprintBusy = false;
    @observable fingerprintEditRevision = 0;
    @observable acknowledgedFingerprint = null;
    @observable isUpdateComplete = false;

    @action.bound setConfig(config) {
        this.config = config;
    }
    @action.bound changeAnalysisName(value) {
        this.analysis_name = value;
        this.setInputsChangedFlag();
    }
    @action.bound changeAnalysisDescription(value) {
        this.analysis_description = value;
        this.setInputsChangedFlag();
    }
    @action.bound changeDatasetType(value) {
        this.model_type = value;
        // word export options setting
        if (this.isMultiTumorOrNestedDichotomous) {
            this.changeReportOptions("datasetFormatLong", false);
        }
        this.rootStore.modelsStore.setDefaultsByDatasetType(true);
        this.rootStore.optionsStore.setDefaultsByDatasetType(true);
        // this.rootStore.mcmcStore.setDefaults(true);
        this.rootStore.dataStore.setDefaultsByDatasetType();
        this.rootStore.dataOptionStore.options = [];
        this.setInputsChangedFlag();
    }
    @action.bound resetModelSelection() {
        this.rootStore.modelsStore.resetModelSelection();
    }

    @computed get getOptions() {
        return this.rootStore.optionsStore.optionsList;
    }

    @computed get getMCMCOptions() {
        return this.rootStore.mcmcStore.optionsDict;
    }

    @computed get getEnabledDatasets() {
        return this.rootStore.dataStore.getEnabledDatasets;
    }
    @computed get getPayload() {
        const editKey = this.config.editSettings ? this.config.editSettings.editKey : null;
        return {
            editKey,
            partial: true,
            data: {
                analysis_name: this.analysis_name,
                analysis_description: this.analysis_description,
                dataset_type: this.model_type,
                models: this.rootStore.modelsStore.models,
                datasets: this.rootStore.dataStore.datasets,
                dataset_options: this.rootStore.dataOptionStore.options,
                options: this.getOptions,
                ...(this.hasLOUDBayesianModelSelected && {
                    mcmc_options: this.getMCMCOptions,
                }),
                recommender: this.rootStore.logicStore.logic,
            },
        };
    }
    @computed get isMultiTumor() {
        return this.model_type === mc.MODEL_MULTI_TUMOR;
    }

    @computed get isNestedDichotomous() {
        return this.model_type === "ND";
    }

    @computed get isMultiTumorOrNestedDichotomous() {
        return this.model_type === "ND" || this.model_type === "MT";
    }

    @action.bound
    async saveAnalysis() {
        this.rootStore.dataStore.cleanRows();
        this.rootStore.dataStore.validateAllDegrees();
        if (this.unsupportedDegreeMessage) {
            this.errorMessage = this.unsupportedDegreeMessage;
            return;
        }
        const url = this.config.editSettings.patchInputUrl,
            {csrfToken} = this.config.editSettings,
            revision = this.fingerprintEditRevision;
        this.errorMessage = "";
        this.errorData = null;
        await fetch(url, {
            method: "PATCH",
            mode: "cors",
            headers: getHeaders(csrfToken),
            body: JSON.stringify(this.getPayload),
        })
            .then(response => {
                if (response.ok) {
                    response.json().then(data => {
                        if (revision !== this.fingerprintEditRevision) {
                            return;
                        }
                        this.updateModelStateFromApi(data);
                    });
                } else {
                    response.json().then(errorText => {
                        const error = parseServerErrors(errorText);
                        this.errorMessage = error.message;
                        this.errorData = error.data;
                    });
                }
            })
            .catch(error => {
                this.errorMessage = error.message ?? String(error);
            });
    }

    @observable analysisSaved = false;
    @observable analysisValidated = false;
    @observable isExecuting = false;

    @action.bound
    async executeAnalysis() {
        if (!this.analysisSavedAndValidated) {
            // don't execute if we're not ready
            return;
        }
        if (this.isExecuting) {
            // don't execute if we're already executing
            return;
        }
        if (this.unsupportedDegreeMessage) {
            this.errorMessage = this.unsupportedDegreeMessage;
            return;
        }
        this.isExecuting = true;
        this.invalidateFingerprint();
        const revision = this.fingerprintEditRevision;
        this.errorMessage = "";

        const apiUrl = this.config.apiUrl,
            {csrfToken} = this.config.editSettings,
            pollInterval = this.pollInterval,
            handleServerError = error => {
                console.error("error", error);
                this.isExecuting = false;
                if (error.status == 500) {
                    this.errorMessage =
                        "A server error occurred... if the error continues or your analysis does not complete please contact us.";
                    return;
                }
                this.errorMessage = error.message ?? String(error);
            },
            pollForResults = () => {
                fetch(apiUrl, {
                    method: "GET",
                    mode: "cors",
                })
                    .then(response => {
                        if (!response.ok) {
                            throw response;
                        }
                        return response.json();
                    })
                    .then(data => {
                        if (revision !== this.fingerprintEditRevision) {
                            throw new Error(
                                "The analysis changed while execution was in progress."
                            );
                        }
                        if (data.is_executing) {
                            setTimeout(pollForResults, pollInterval);
                        } else {
                            this.updateModelStateFromApi(data);
                            simulateClick(document.getElementById("navlink-output"));
                        }
                    })
                    .catch(handleServerError);
            };

        await fetch(this.config.editSettings.executeUrl, {
            method: "POST",
            mode: "cors",
            headers: getHeaders(csrfToken),
            body: JSON.stringify({
                editKey: this.config.editSettings.editKey,
            }),
        })
            .then(response => {
                if (!response.ok) {
                    throw response;
                }
                return response.json();
            })
            .then(data => {
                if (revision !== this.fingerprintEditRevision) {
                    throw new Error("The analysis changed while execution was in progress.");
                }
                if (data.is_executing) {
                    setTimeout(pollForResults, pollInterval);
                } else {
                    this.updateModelStateFromApi(data);
                    simulateClick(document.getElementById("navlink-output"));
                }
            })
            .catch(handleServerError);
    }
    @action.bound
    async executeResetAnalysis() {
        const {csrfToken, executeResetUrl} = this.config.editSettings;
        this.invalidateFingerprint();
        const revision = this.fingerprintEditRevision;
        await fetch(executeResetUrl, {
            method: "POST",
            mode: "cors",
            headers: getHeaders(csrfToken),
            body: JSON.stringify({
                editKey: this.config.editSettings.editKey,
            }),
        })
            .then(response => response.json())
            .then(data => {
                if (revision !== this.fingerprintEditRevision) {
                    return;
                }
                this.isExecuting = false;
                this.errorMessage = "";
                this.updateModelStateFromApi(data);
            })
            .catch(error => {
                this.errorMessage = error.message ?? String(error);
                console.error("error", error);
            });
    }
    @action.bound
    async fetchSavedAnalysis() {
        const apiUrl = this.config.apiUrl;
        const revision = this.fingerprintEditRevision;
        this.errorMessage = "";
        await fetch(apiUrl, {
            method: "GET",
            mode: "cors",
        })
            .then(response => response.json())
            .then(data => {
                if (revision !== this.fingerprintEditRevision) {
                    return;
                }
                this.updateModelStateFromApi(data);
            })
            .catch(error => {
                this.errorMessage = error.message ?? String(error);
                console.error("error", error);
            });
    }
    @action.bound setInputsChangedFlag() {
        if (this.isHydratingFromApi) {
            return;
        }

        // inputs have changed and have not yet been saved or validated; prevent execution
        this.analysisSaved = false;
        this.analysisValidated = false;
        this.invalidateFingerprint();
    }

    @action.bound invalidateFingerprint() {
        this.analysisFingerprint = null;
        this.fingerprintDirty = true;
        this.fingerprintEditRevision += 1;
    }

    @computed get canGenerateFingerprint() {
        return (
            this.fingerprintEligible &&
            !this.fingerprintDirty &&
            !this.isExecuting &&
            !this.fingerprintBusy
        );
    }

    @computed get canExportCompletedAnalysis() {
        return this.canPrepareCompletedAnalysisExport && !this.fingerprintBusy;
    }

    @computed get canPrepareCompletedAnalysisExport() {
        return (
            this.fingerprintEligible &&
            !this.fingerprintDirty &&
            !this.isExecuting &&
            this.analysisSavedAndValidated &&
            this.hasOutputs &&
            this.executionOutputs.length > 0
        );
    }

    @computed get exportBlockedMessage() {
        if (!this.analysisSavedAndValidated || !this.hasOutputs || !this.fingerprintEligible) {
            return "Please save and execute analysis.";
        }
        if (this.isExecuting) {
            return "Execution in progress. Wait for completion before exporting.";
        }
        if (this.fingerprintDirty) {
            return "Analysis changed - save changes, then generate fingerprint or export.";
        }
        return "";
    }

    @action.bound async generateAnalysisFingerprint() {
        if (!this.canGenerateFingerprint) {
            this.errorMessage = "Save changes and complete the analysis first.";
            return;
        }

        const revision = this.fingerprintEditRevision;
        this.fingerprintBusy = true;
        try {
            const response = await fetch(`${this.config.apiUrl}fingerprint/`, {
                method: "GET",
                mode: "cors",
                cache: "no-store",
            });
            if (!response.ok) {
                throw new Error("Unable to generate the analysis fingerprint.");
            }
            const data = await response.json();
            if (!/^BMDS-v1-sha256:[0-9a-f]{64}$/.test(data.analysis_fingerprint || "")) {
                throw new Error("The server returned an invalid fingerprint.");
            }
            if (revision !== this.fingerprintEditRevision) {
                throw new Error("The analysis changed. Generate its fingerprint again.");
            }
            if (data.analysis_fingerprint !== this.acknowledgedFingerprint) {
                throw new Error("The saved analysis changed. Refresh before generating.");
            }
            this.analysisFingerprint = data.analysis_fingerprint;
        } catch (error) {
            this.errorMessage = error.message;
            console.error(error);
        } finally {
            this.fingerprintBusy = false;
        }
    }

    @action.bound updateModelStateFromApi(data, options = {}) {
        const {markFingerprintClean = true} = options;
        const errors = parseServerErrors(data.errors);
        if (errors) {
            this.errorMessage = errors.message;
            this.isUpdateComplete = true;
        }

        const inputs = data.inputs;

        if (_.isEmpty(inputs)) {
            this.changeDatasetType(this.model_type);
            this.isUpdateComplete = true;
            return;
        }

        const previousAcknowledged = this.acknowledgedFingerprint;
        const incomingAcknowledged = data.analysis_fingerprint ?? null;

        this.isExecuting = data.is_executing;
        if (data.outputs) {
            this.executionOutputs = data.outputs.outputs;
            this.rootStore.outputStore.outputCache = {};
            this.rootStore.outputStore.cochranArmitage =
                data.outputs.cochran_armitage_result ?? null;
            this.rootStore.outputStore.fetchSelectedOutput();
        }

        // unpack general settings
        this.isHydratingFromApi = true;
        try {
            this.analysis_name = inputs.analysis_name;
            this.analysis_description = inputs.analysis_description;
            this.model_type = inputs.dataset_type;
            this.changeDatasetType(this.model_type);
            this.rootStore.optionsStore.setOptions(inputs.options);
            if (
                inputs.mcmc_options !== undefined ||
                _.isEmpty(this.rootStore.mcmcStore.optionsDict)
            ) {
                this.rootStore.mcmcStore.setOptions(inputs.mcmc_options);
            }
            this.rootStore.dataStore.setDatasets(inputs.datasets);
            this.rootStore.dataOptionStore.setDatasetOptions(inputs.dataset_options);
            this.rootStore.modelsStore.setModels(inputs.models);
            this.rootStore.logicStore.setLogic(inputs.recommender);
        } finally {
            this.isHydratingFromApi = false;
        }

        this.starred = data.starred;
        this.collections = data.collections;

        this.fingerprintEligible = Boolean(incomingAcknowledged);
        this.acknowledgedFingerprint = incomingAcknowledged;

        if (this.analysisFingerprint && this.analysisFingerprint !== this.acknowledgedFingerprint) {
            this.analysisFingerprint = null;
        }

        if (
            previousAcknowledged &&
            incomingAcknowledged &&
            previousAcknowledged !== incomingAcknowledged
        ) {
            this.analysisFingerprint = null;
        }

        if (markFingerprintClean) {
            this.fingerprintDirty = false;
        }

        this.isUpdateComplete = true;
        this.analysisSaved = data.inputs_valid;
        this.analysisValidated = data.inputs_valid;

        if (this.canEdit && !this.errorMessage && this.unsupportedDegreeMessage) {
            this.errorMessage = this.unsupportedDegreeMessage;
        }
    }

    @action.bound loadAnalysisFromFile(file) {
        const {csrfToken, editKey, loadFileUrl} = this.config.editSettings,
            reader = new FileReader();

        this.invalidateFingerprint();
        const revision = this.fingerprintEditRevision;

        reader.onload = e => {
            let payload;
            try {
                payload = {editKey, data: JSON.parse(e.target.result)};
            } catch {
                this.showToast(
                    "Error - Cannot Load File",
                    `The data from ${file.name} is not a JSON file.`
                );
                window.setTimeout(this.hideToast, 5000);
                return;
            }
            fetch(loadFileUrl, {
                method: "POST",
                mode: "cors",
                headers: getHeaders(csrfToken),
                body: JSON.stringify(payload),
            })
                .then(response => {
                    if (!response.ok) {
                        throw response;
                    }
                    return response.json();
                })
                .then(data => {
                    if (revision !== this.fingerprintEditRevision) {
                        return;
                    }
                    this.updateModelStateFromApi(data, {markFingerprintClean: false});
                    this.analysisValidated = true;
                    this.analysisSaved = false;
                    this.showToast(
                        `${file.name} Loaded`,
                        "Analysis loaded and shown in user interface, but is not saved."
                    );
                    window.setTimeout(this.hideToast, 5000);
                })
                .catch(error => {
                    this.showToast(
                        "Error - Cannot Load File",
                        `The data from ${file.name} this analysis file could not be loaded.`
                    );
                    window.setTimeout(this.hideToast, 5000);
                    console.error(error);
                });
        };
        reader.readAsText(file);
    }

    @action.bound async saveAnalysisToFile() {
        const apiUrl = this.config.apiUrl;
        const revision = this.fingerprintEditRevision;

        if (!this.canExportCompletedAnalysis) {
            this.errorMessage =
                this.exportBlockedMessage || "Save changes and complete the analysis first.";
            return;
        }

        this.fingerprintBusy = true;
        try {
            const expectedFingerprint = await this.fetchExpectedFingerprint(revision);
            const response = await fetch(
                `${apiUrl}?${new URLSearchParams({
                    expected_fingerprint: expectedFingerprint,
                }).toString()}`,
                {
                    method: "GET",
                    mode: "cors",
                    cache: "no-store",
                }
            );

            if (!response.ok) {
                const body = await response.json().catch(() => ({}));
                throw new Error(body.detail || body.message || "Unable to download analysis JSON.");
            }

            const serialized = await response.text();
            const json = JSON.parse(serialized);
            const responseFingerprint = json.analysis_fingerprint;

            if (!/^BMDS-v1-sha256:[0-9a-f]{64}$/.test(responseFingerprint || "")) {
                throw new Error("The server returned an invalid fingerprint.");
            }
            if (responseFingerprint !== expectedFingerprint) {
                throw new Error("The analysis changed during export. Refresh and export again.");
            }
            if (
                this.acknowledgedFingerprint &&
                expectedFingerprint !== this.acknowledgedFingerprint
            ) {
                throw new Error("The saved analysis changed. Refresh before exporting.");
            }
            if (revision !== this.fingerprintEditRevision) {
                throw new Error("The analysis changed during export. Refresh and export again.");
            }

            const fn = json?.inputs?.analysis_name ? slugify(json.inputs.analysis_name) : json.id;
            const file = new File([serialized], `${fn}.json`, {
                type: "application/json",
            });
            saveAs(file);
            this.analysisFingerprint = responseFingerprint;
        } catch (error) {
            this.errorMessage = error.message ?? String(error);
            console.error(error);
        } finally {
            this.fingerprintBusy = false;
        }
    }

    async fetchExpectedFingerprint(revision = this.fingerprintEditRevision) {
        // Do not block while fingerprint is being fetched for this export request.
        if (!this.canPrepareCompletedAnalysisExport) {
            throw new Error(
                this.exportBlockedMessage || "Save changes and complete the analysis first."
            );
        }
        if (revision !== this.fingerprintEditRevision) {
            throw new Error("The analysis changed during export. Refresh and export again.");
        }

        const response = await fetch(`${this.config.apiUrl}fingerprint/`, {
            method: "GET",
            mode: "cors",
            cache: "no-store",
        });
        if (!response.ok) {
            const body = await response.json().catch(() => ({}));
            throw new Error(body.detail || "Save changes and complete the analysis first.");
        }

        const data = await response.json();
        const fingerprint = data.analysis_fingerprint;
        if (!/^BMDS-v1-sha256:[0-9a-f]{64}$/.test(fingerprint || "")) {
            throw new Error("The server returned an invalid fingerprint.");
        }
        if (revision !== this.fingerprintEditRevision) {
            throw new Error("The analysis changed during export. Refresh and export again.");
        }
        if (this.acknowledgedFingerprint && fingerprint !== this.acknowledgedFingerprint) {
            throw new Error("The saved analysis changed. Refresh before exporting.");
        }
        return fingerprint;
    }

    @computed get hasLOUDBayesianOutput() {
        return !!this.rootStore.outputStore.selectedLOUDBayesian;
    }

    @computed get hasLOUDBayesianModelSelected() {
        return (this.rootStore.modelsStore.models?.loud_bayesian?.length ?? 0) > 0;
    }

    @action.bound async saveLOUDInferenceData() {
        const output = this.rootStore.outputStore.selectedOutput;
        const params = new URLSearchParams({
            dataset_index: output.dataset_index,
            option_index: output.option_index,
        });
        const url = `${this.config.loudUrl}?${params.toString()}`;
        this.showToast(
            "Request received",
            "LOUD inference data is being generated. Please wait..."
        );

        try {
            const response = await fetch(url, {method: "GET", mode: "cors"});
            const contentType = response.headers.get("content-type") || "";

            if (contentType.includes("application/json")) {
                const json = await response.json();
                this.showToast(
                    json.header || "Request received",
                    json.message || "Inference data is still processing. Please wait..."
                );
                window.setTimeout(this.hideToast, 5000);
                return;
            }

            if (!response.ok) {
                throw new Error("Unable to download LOUD inference data.");
            }

            const blob = await response.blob();
            const contentDisposition = response.headers.get("content-disposition") || "";
            const match = contentDisposition.match(/filename="(.*)"/);
            const filename = match ? match[1] : "loud-inference-data.nc";
            saveAs(blob, filename);
            this.hideToast();
        } catch (err) {
            this.showToast(
                "Inference data download failed",
                err?.message || "An unexpected error occurred while downloading inference data."
            );
            window.setTimeout(this.hideToast, 5000);
        }
    }

    @computed get analysisSavedAndValidated() {
        return this.analysisSaved && this.analysisValidated;
    }
    @computed get canSelectModel() {
        return this.canEdit && this.hasOutputs && this.analysisSavedAndValidated;
    }
    @computed get canEdit() {
        return this.config.editSettings !== undefined;
    }
    @computed get isFuture() {
        return this.config.future;
    }
    @computed get isDesktop() {
        return this.config.is_desktop;
    }
    @computed get showClone() {
        // only show clone button if we have outputs and a real name
        return (
            this.analysisSaved &&
            this.analysisValidated &&
            this.hasOutputs &&
            this.analysis_name &&
            this.analysis_name.length > 0
        );
    }
    @computed get pollInterval() {
        return this.isDesktop ? 1000 : 5000;
    }
    @computed get getExecutionOutputs() {
        return this.executionOutputs;
    }
    @computed get getDatasets() {
        return this.rootStore.dataStore.getDatasets;
    }
    @computed get getDatasetLength() {
        return this.rootStore.dataStore.getDataLength;
    }
    @computed get getModelTypeName() {
        return _.find(mc.modelTypes, {value: this.model_type}).name;
    }
    @computed get getModelTypeChoices() {
        return mc.modelTypes.map((item, _i) => {
            return {value: item.value, text: item.name};
        });
    }
    @computed get getModels() {
        return this.rootStore.modelsStore.models;
    }

    @computed get hasAtLeastOneModelSelected() {
        return (
            _.chain(this.getModels)
                .values()
                .map(d => d.length)
                .sum() > 0
        );
    }

    @computed get hasAtLeastOneDatasetSelected() {
        return !_.isEmpty(this.getEnabledDatasets);
    }

    @computed get hasAtLeastOneOptionSelected() {
        return !_.isEmpty(this.getOptions);
    }

    @computed get isValid() {
        return (
            this.hasAtLeastOneModelSelected &&
            this.hasAtLeastOneDatasetSelected &&
            this.hasAtLeastOneOptionSelected
        );
    }

    @computed get unsupportedDegreeMessage() {
        const names = this.rootStore.dataOptionStore.unsupportedDegreeDatasetNames;
        return names.length > 0
            ? "Maximum Polynomial Degree 1 is no longer supported (use the Linear model). " +
                  ` Select a degree for: ${names.join(", ")}.`
            : "";
    }
    @computed get hasOutputs() {
        return _.isArray(this.executionOutputs);
    }

    // *** TOAST ***
    @observable toastVisible = false;
    @observable toastHeader = "";
    @observable toastMessage = "";
    @action.bound async downloadReport(url) {
        let apiUrl = this.config[url],
            params = {},
            pollInterval = this.pollInterval,
            revision = this.fingerprintEditRevision;
        if (this.canEdit) {
            params.editKey = this.config.editSettings.editKey;
        }
        if (url === "wordUrl") {
            _.extend(params, toJS(this.wordReportOptions));
        }

        if (!this.canExportCompletedAnalysis) {
            this.showToast(
                "Report Failed",
                this.exportBlockedMessage || "Save changes and complete the analysis first."
            );
            return;
        }

        this.showToast("Requesting report", "Sending your request to the server...");
        this.fingerprintBusy = true;

        const handlePollingError = error => {
            this.showToast("Report Failed", error.message || "Unable to generate report.");
            console.error(error);
        };

        try {
            const expectedFingerprint = await this.fetchExpectedFingerprint(revision);
            params.expected_fingerprint = expectedFingerprint;

            const fetchReport = async () => {
                const response = await fetch(
                    apiUrl + "?" + new URLSearchParams(params).toString(),
                    {
                        method: "GET",
                        mode: "cors",
                        cache: "no-store",
                    }
                );

                if (!response.ok) {
                    const json = await response.json().catch(() => ({}));
                    throw new Error(
                        json.detail ||
                            json.message ||
                            "An unexpected server error occurred while generating the report."
                    );
                }

                const contentType = response.headers.get("content-type") || "";
                if (contentType.includes("application/json")) {
                    const json = await response.json();

                    if (json.status === "QUEUED" || json.status === 1) {
                        this.showToast(json.header, json.message);
                        setTimeout(() => {
                            fetchReport().catch(handlePollingError);
                        }, pollInterval);
                        return;
                    }

                    if (json.status === "FAILED" || json.status === 3) {
                        console.error("Report generation failed", json);
                        throw new Error(json.message || "Report generation failed.");
                    }

                    throw new Error("Unexpected report status response.");
                }

                if (revision !== this.fingerprintEditRevision) {
                    throw new Error(
                        "The analysis changed during export. Refresh and export again."
                    );
                }

                const responseFingerprint = response.headers.get("X-BMDS-Analysis-Fingerprint");
                if (!responseFingerprint || responseFingerprint !== expectedFingerprint) {
                    throw new Error(
                        "The analysis changed during export. Refresh and export again."
                    );
                }
                if (
                    this.acknowledgedFingerprint &&
                    expectedFingerprint !== this.acknowledgedFingerprint
                ) {
                    throw new Error("The saved analysis changed. Refresh before exporting.");
                }

                const blob = await response.blob();
                if (revision !== this.fingerprintEditRevision) {
                    throw new Error(
                        "The analysis changed during export. Refresh and export again."
                    );
                }

                const contentDisposition = response.headers.get("content-disposition") || "";
                const match = contentDisposition.match(/filename="(.*)"/);
                const filename = match ? match[1] : "report";
                saveAs(blob, filename);
                this.analysisFingerprint = responseFingerprint;
                this.hideToast();
            };

            await fetchReport();
        } catch (error) {
            handlePollingError(error);
        } finally {
            this.fingerprintBusy = false;
        }
    }
    @action.bound showToast(header, message) {
        this.toastHeader = header;
        this.toastMessage = message;
        this.toastVisible = true;
    }
    @action.bound hideToast() {
        this.toastVisible = false;
        this.toastHeader = "";
        this.toastMessage = "";
    }
    // *** END TOAST ***

    @observable wordReportOptions = {...DEFAULT_WORD_REPORT_OPTIONS};

    @action.bound changeReportOptions(name, value) {
        this.wordReportOptions[name] = value;
    }
    @observable displayWordReportOptionModal = false;
    @action.bound showWordReportOptionModal() {
        // reset the report options to default every time the word report modal is displayed.
        Object.assign(this.wordReportOptions, DEFAULT_WORD_REPORT_OPTIONS);
        this.displayWordReportOptionModal = true;
    }
    @action.bound closeWordReportOptionModal() {
        this.displayWordReportOptionModal = false;
    }
    @action.bound submitWordReportRequest() {
        this.closeWordReportOptionModal();
        this.downloadReport("wordUrl");
    }
    // *** END REPORT OPTIONS ***

    // *** STAR/UNSTAR ***
    @observable starred = false;
    @action.bound
    async starToggle() {
        const {csrfToken, starUrl} = this.config.editSettings;
        await fetch(starUrl, {
            method: "POST",
            mode: "cors",
            headers: getHeaders(csrfToken),
            body: JSON.stringify({
                editKey: this.config.editSettings.editKey,
            }),
        })
            .then(response => response.json())
            .then(data => {
                this.starred = data.starred;
            })
            .catch(error => {
                this.errorMessage = error.message ?? String(error);
                console.error("error", error);
            });
    }
    // *** STAR/UNSTAR ***

    // *** COLLECTIONS ***
    @observable collections = [];
    @computed
    get collectionDefaultValues() {
        return this.collections.map(d => d.id);
    }
    @action.bound
    async collectionsToggle(collections) {
        const {csrfToken, collectionUrl} = this.config.editSettings;
        await fetch(collectionUrl, {
            method: "POST",
            mode: "cors",
            headers: getHeaders(csrfToken),
            body: JSON.stringify({
                editKey: this.config.editSettings.editKey,
                collections,
            }),
        })
            .then(response => response.json())
            .then(data => {
                this.collections = data.collections;
            })
            .catch(error => {
                this.errorMessage = error.message ?? String(error);
                console.error("error", error);
            });
    }
    // *** COLLECTIONS ***
}

export default MainStore;
