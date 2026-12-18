from typing import Any

import numpy as np
from django.core.exceptions import ValidationError
from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from pybmds.constants import Dtype, ModelClass, Models

from ...common.validation import pydantic_validate


class ModelTypeSchema(BaseModel):
    restricted: set[str]
    unrestricted: set[str]
    toxicr_bayesian: set[str]
    loud_bayesian: set[str]


DichotomousModelSchema = ModelTypeSchema(
    restricted={
        Models.DichotomousHill,
        Models.Gamma,
        Models.LogLogistic,
        Models.LogProbit,
        Models.Multistage,
        Models.Weibull,
    },
    unrestricted={
        Models.DichotomousHill,
        Models.Gamma,
        Models.Logistic,
        Models.LogLogistic,
        Models.LogProbit,
        Models.Multistage,
        Models.Probit,
        Models.QuantalLinear,
        Models.Weibull,
    },
    toxicr_bayesian={
        Models.DichotomousHill,
        Models.Gamma,
        Models.Logistic,
        Models.LogLogistic,
        Models.LogProbit,
        Models.Multistage,
        Models.Probit,
        Models.QuantalLinear,
        Models.Weibull,
    },
    loud_bayesian={
        Models.DichotomousHill,
        Models.Gamma,
        Models.Logistic,
        Models.LogLogistic,
        Models.LogProbit,
        Models.Multistage,
        Models.Probit,
        Models.QuantalLinear,
        Models.Weibull,
    },
)

ContinuousModelSchema = ModelTypeSchema(
    restricted={
        Models.ExponentialM3,
        Models.ExponentialM5,
        Models.Hill,
        Models.Polynomial,
        Models.Power,
    },
    unrestricted={Models.Hill, Models.Linear, Models.Polynomial, Models.Power},
    toxicr_bayesian=set(),  # Continuous model does not support toxicR Bayesian
    loud_bayesian={
        Models.ExponentialM3,
        Models.ExponentialM5,
        Models.Hill,
        Models.Linear,
        Models.Polynomial,
        Models.Power,
        Models.MultiplicativeHill,
        Models.InverseExponential,
        Models.Lognormal,
        Models.ContinuousGamma,
        Models.LMS2,
    },
)

NestedDichotomousModelSchema = ModelTypeSchema(
    restricted={Models.NestedLogistic, Models.NCTR},
    unrestricted={Models.NestedLogistic, Models.NCTR},
    toxicr_bayesian=set(),
    loud_bayesian=set(),
)

MultiTumorModelSchema = ModelTypeSchema(
    restricted={Models.Multistage},
    unrestricted=set(),
    toxicr_bayesian=set(),
    loud_bayesian=set(),
)


class BayesianModelSchema(BaseModel):
    model: str
    prior_weight: float = Field(ge=0, le=1)
    dist_type: int | None = None


class ModelListSchema(BaseModel):
    frequentist_restricted: list[str] = []
    frequentist_unrestricted: list[str] = []
    toxicr_bayesian: list[BayesianModelSchema] = []
    loud_bayesian: list[BayesianModelSchema] = []
    bmds_model_schema: ModelTypeSchema = Field(alias="model_schema")

    @staticmethod
    def _ensure_sum_to_one(seq, err_msg):
        if seq:
            weights = sum(b.prior_weight for b in seq)
            if not np.isclose(weights, 1.0, rtol=0.0, atol=1e-8):
                raise PydanticCustomError("weights_sum", err_msg)

    @field_validator("loud_bayesian", "toxicr_bayesian", mode="after")
    @classmethod
    def check_bayes(cls, v, info):
        label = "LOUD" if info.field_name == "loud_bayesian" else "ToxicR"
        cls._ensure_sum_to_one(v, f"Prior weight in {label} Bayesian does not sum to 1 ± 1e-8")
        return v

    @model_validator(mode="after")
    def uniqueness(self):
        schema = self.bmds_model_schema
        for field, valid_models in [
            ("frequentist_restricted", schema.restricted),
            ("frequentist_unrestricted", schema.unrestricted),
        ]:
            models = getattr(self, field)
            if len(models) != len(set(models)):
                raise ValueError(f"Models in {field} are not unique")
            extras = list(set(models) - valid_models)
            if len(extras) > 0:
                raise ValueError(f"Invalid model(s) in {field}: {','.join(extras)}")

        for field, valid_models in [
            ("toxicr_bayesian", schema.toxicr_bayesian),
            ("loud_bayesian", schema.loud_bayesian),
        ]:
            entries = getattr(self, field)
            models = [entry.model for entry in entries]
            extras = list(set(models) - valid_models)

            if field == "loud_bayesian":
                pairs = [(entry.model, entry.dist_type) for entry in entries]
                if len(pairs) != len(set(pairs)):
                    raise ValueError(f"Model/dist_type combinations in {field} are not unique")
            else:
                if len(models) != len(set(models)):
                    raise ValueError(f"Models in {field} are not unique")

            if len(extras) > 0:
                raise ValueError(f"Invalid model(s) in {field}: {','.join(extras)}")
        return self

    @model_validator(mode="after")
    def at_least_one(self):
        num_models = (
            len(self.frequentist_restricted)
            + len(self.frequentist_unrestricted)
            + len(self.toxicr_bayesian)
            + len(self.loud_bayesian)
        )
        if num_models == 0:
            raise ValueError("At least one model must be selected")
        return self


class DichotomousModelListSchema(ModelListSchema):
    bmds_model_schema: ModelTypeSchema = DichotomousModelSchema


class ContinuousModelListSchema(ModelListSchema):
    bmds_model_schema: ModelTypeSchema = ContinuousModelSchema


class NestedDichotomousModelListSchema(ModelListSchema):
    bmds_model_schema: ModelTypeSchema = NestedDichotomousModelSchema


class MultiTumorModelListSchema(ModelListSchema):
    bmds_model_schema: ModelTypeSchema = MultiTumorModelSchema


schema_map = {
    Dtype.DICHOTOMOUS: DichotomousModelListSchema,
    Dtype.CONTINUOUS: ContinuousModelListSchema,
    Dtype.CONTINUOUS_INDIVIDUAL: ContinuousModelListSchema,
    Dtype.NESTED_DICHOTOMOUS: NestedDichotomousModelListSchema,
    ModelClass.MULTI_TUMOR: MultiTumorModelListSchema,
}


def validate_models(dataset_type: str, data: Any):
    schema = schema_map.get(dataset_type)
    if schema is None:
        raise ValidationError(f"Unknown `dataset_type`: {dataset_type}")
    pydantic_validate(data, schema)


def validate_lognormal_exponential_selected(models: Any, options: Any) -> None:
    """If any continuous option set has a lognormal dist_type, at least one exponentail model must be selected"""
    has_dist_type_3 = any(option.get("dist_type") == 3 for option in options)
    if not has_dist_type_3:
        return

    # Only want to check for exponential model if ANY MLE models are selected.
    freq_restricted = models.get("frequentist_restricted", [])
    freq_unrestricted = models.get("frequentist_unrestricted", [])
    if not freq_restricted and not freq_unrestricted:
        return

    exponential_models = {Models.ExponentialM3, Models.ExponentialM5}
    if not set(freq_restricted) & exponential_models:
        raise ValidationError(
            "To run MLE analysis with lognormal distribution, at least one exponential model must be selected."
        )
