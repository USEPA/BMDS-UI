import collections
from enum import IntEnum
from typing import Annotated, Any, ClassVar, Literal

from django.conf import settings
from django.core.exceptions import ValidationError
from pydantic import AfterValidator, BaseModel, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

import pybmds
from pybmds.constants import Dtype
from pybmds.datasets.continuous import ContinuousDatasetSchema, ContinuousIndividualDatasetSchema
from pybmds.datasets.dichotomous import DichotomousDatasetSchema
from pybmds.datasets.nested_dichotomous import NestedDichotomousDatasetSchema

from ...common.validation import pydantic_validate


def _check_non_negative(v: float) -> float:
    if v < 0:
        raise PydanticCustomError(
            "non_negative", "Value must be non-negative; got {value}.", {"value": v}
        )
    return v


def _check_positive(v: float) -> float:
    if v <= 0:
        raise PydanticCustomError("positive", "Value must be positive; got {value}.", {"value": v})
    return v


NonNegativeFloat = Annotated[float, AfterValidator(_check_non_negative)]
PositiveFloat = Annotated[float, AfterValidator(_check_positive)]

max_length = 1000 if settings.IS_DESKTOP else 10


class MaxDegree(IntEnum):
    N_MINUS_ONE = 0
    ONE = 1
    TWO = 2
    THREE = 3
    FOUR = 4
    FIVE = 5
    SIX = 6
    SEVEN = 7
    EIGHT = 8


class AdverseDirection(IntEnum):
    AUTOMATIC = -1
    UP = 1
    DOWN = 0


class DichotomousModelOptions(BaseModel):
    dataset_id: int
    enabled: bool = True
    degree: MaxDegree = MaxDegree.N_MINUS_ONE


class ContinuousModelOptions(BaseModel):
    dataset_id: int
    enabled: bool = True
    adverse_direction: AdverseDirection = AdverseDirection.AUTOMATIC
    degree: MaxDegree = MaxDegree.N_MINUS_ONE


class NestedDichotomousModelOptions(BaseModel):
    dataset_id: int
    enabled: bool = True


class DatasetValidator(BaseModel):
    @model_validator(mode="after")
    def check_id_matches(self):
        dataset_ids = [dataset.metadata.id for dataset in self.datasets]
        ds_option_ids = [opt.dataset_id for opt in self.dataset_options]
        if len(set(dataset_ids)) != len(dataset_ids):
            raise ValueError("Dataset IDs are not unique")
        if set(dataset_ids) != set(ds_option_ids):
            raise ValueError("Dataset IDs are not the same as dataset option IDs")
        if dataset_ids != ds_option_ids:
            raise ValueError("dataset_options must be in the same order as datasets")
        return self


class MaxDichotomousDatasetSchema(DichotomousDatasetSchema):
    MAX_N: ClassVar = 30
    doses: list[NonNegativeFloat]
    ns: list[PositiveFloat]
    incidences: list[NonNegativeFloat]


class MaxContinuousDatasetSchema(ContinuousDatasetSchema):
    MAX_N: ClassVar = 30
    dtype: Literal[Dtype.CONTINUOUS]
    doses: list[NonNegativeFloat]
    ns: list[PositiveFloat]
    means: list[float]
    stdevs: list[NonNegativeFloat]

    @field_validator("ns")
    @classmethod
    def n_per_group(cls, ns):
        if min(ns) <= 1:
            raise ValueError("All N must be ≥ 1")
        return ns


class MaxContinuousIndividualDatasetSchema(ContinuousIndividualDatasetSchema):
    MIN_N: ClassVar = 5
    MAX_N: ClassVar = 1000
    dtype: Literal[Dtype.CONTINUOUS_INDIVIDUAL]
    doses: list[NonNegativeFloat]

    @field_validator("doses")
    @classmethod
    def n_per_group(cls, doses):
        if min(collections.Counter(doses).values()) <= 1:
            raise ValueError("Each dose must have at > 1 response")
        return doses


class MaxNestedDichotomousDatasetSchema(NestedDichotomousDatasetSchema):
    MAX_N: ClassVar = 1000
    doses: list[NonNegativeFloat]
    litter_ns: list[PositiveFloat]
    incidences: list[NonNegativeFloat]


class DichotomousDatasets(DatasetValidator):
    dataset_options: list[DichotomousModelOptions] = Field(min_length=1, max_length=max_length)
    datasets: list[MaxDichotomousDatasetSchema] = Field(min_length=1, max_length=max_length)


ContinuousDatasetType = Annotated[
    MaxContinuousDatasetSchema | MaxContinuousIndividualDatasetSchema,
    Field(discriminator="dtype"),
]


class ContinuousDatasets(DatasetValidator):
    dataset_options: list[ContinuousModelOptions] = Field(min_length=1, max_length=max_length)
    datasets: list[ContinuousDatasetType] = Field(min_length=1, max_length=max_length)


class NestedDichotomousDataset(DatasetValidator):
    dataset_options: list[NestedDichotomousModelOptions] = Field(
        min_length=1, max_length=max_length
    )
    datasets: list[MaxNestedDichotomousDatasetSchema] = Field(min_length=1, max_length=max_length)


class MultiTumorDatasets(DatasetValidator):
    dataset_options: list[DichotomousModelOptions] = Field(min_length=1, max_length=max_length)
    datasets: list[DichotomousDatasetSchema] = Field(min_length=1, max_length=max_length)


def validate_datasets(dataset_type: str, datasets: Any, datasetOptions: Any):
    if dataset_type == pybmds.constants.ModelClass.CONTINUOUS:
        schema = ContinuousDatasets
    elif dataset_type == pybmds.constants.ModelClass.DICHOTOMOUS:
        schema = DichotomousDatasets
    elif dataset_type == pybmds.constants.ModelClass.NESTED_DICHOTOMOUS:
        schema = NestedDichotomousDataset
    elif dataset_type == pybmds.constants.ModelClass.MULTI_TUMOR:
        schema = MultiTumorDatasets
    else:
        raise ValidationError(f"Unknown dataset type: {dataset_type}")

    data = {"datasets": datasets, "dataset_options": datasetOptions}
    pydantic_validate(data, schema)
