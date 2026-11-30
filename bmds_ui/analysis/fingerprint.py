import hashlib
import json

INPUT_FIELDS = (
    "dataset_type",
    "datasets",
    "dataset_options",
    "models",
    "options",
)

OUTPUT_FIELDS = (
    "analysis_schema_version",
    "bmds_ui_version",
    "bmds_python_version",
    "outputs",
)


def _effective_mcmc_options(inputs: dict):
    """MCMC options only affect LOUS Bayesian models.

    Return None when no LOUD Bayesian model is selected, so stale
    stored options can't change the fingerprint.
    """
    models = inputs.get("models") or {}
    if models.get("loud_bayesian"):
        return inputs.get("mcmc_options")
    return None


def build_fingerprint(inputs: dict, outputs: dict) -> str:
    payload = {
        "fingerprint_format": "BMDS-v1-sha256",
        "inputs": {
            **{key: inputs[key] for key in INPUT_FIELDS},
            "analysis_name": inputs.get("analysis_name", ""),
            "analysis_description": inputs.get("analysis_description", ""),
            "recommender": inputs.get("recommender"),
            "mcmc_options": _effective_mcmc_options(inputs),
        },
        "outputs": {key: outputs[key] for key in OUTPUT_FIELDS},
    }

    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("ascii")

    return "BMDS-v1-sha256:" + hashlib.sha256(canonical).hexdigest()
