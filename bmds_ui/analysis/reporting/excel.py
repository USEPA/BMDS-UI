from __future__ import annotations

from typing import Any

import pandas as pd

from pybmds.constants import Dtype
from pybmds.session import Session

from ..executor import AnalysisSession, MultiTumorSession


def add_session(
    models: list, dataset_index: int, option_index: int, analysis_type: str, session: Session
) -> None:
    # Model-average priors/posteriors are stored in model-average order, which can differ
    # frpm session.models order (LOUD sorts models), so look them up by model identity. 
    ma_weight_lookup: dict[int, tuple[float, float]] = {}
    if session.model_average: 
        ma_results = session.model_average.results
        ma_weight_lookup = {
            id(ma_model): (ma_results.priors[idx], ma_results.posteriors[idx])
            for idx, ma_model in enumerate(session.model_average.models)
        }

    # add a row for each model
    for model_index, model in enumerate(session.models):
        d: dict[str, Any] = dict(
            dataset_index=dataset_index,
            option_index=option_index,
            analysis_type=analysis_type,
            model_index=model_index,
            model_name=model.name(),
        )
        model.settings.update_record(d)
        model.results.update_record(d)

        if session.recommendation_enabled and session.recommender.results is not None:
            session.recommender.results.update_record(d, model_index)
            session.selected.update_record(d, model_index)

        if id(model) in ma_weight_lookup:
            prior, posterior = ma_weight_lookup[id(model)]
            d.update(model_prior=prior, model_posterior=posterior)

        models.append(d)

    # add model average row
    if session.model_average:
        d = dict(
            dataset_index=dataset_index,
            option_index=option_index,
            analysis_type=analysis_type,
            model_index=100,
            model_name="Model average",
        )
        session.model_average.settings.update_record(d)
        session.model_average.results.update_record(d)
        models.append(d)


def summary_df(sessions: list[AnalysisSession]) -> pd.DataFrame:
    dataset_data: dict[int, dict] = {}
    model_data = []
    for session in sessions:
        if session.dataset_index not in dataset_data:
            dataset = None
            if session.frequentist:
                dataset = session.frequentist.dataset
            elif session.toxicr_bayesian:
                dataset = session.toxicr_bayesian.dataset
            elif session.loud_bayesian:
                dataset = session.loud_bayesian.dataset
            d = dict(dataset_index=session.dataset_index)
            dataset.update_record(d)
            dataset_data[d["dataset_index"]] = d

        for name, model in (
            ("frequentist", session.frequentist),
            ("toxicr_bayesian", session.toxicr_bayesian),
            ("loud_bayesian", session.loud_bayesian),
        ):
            if model:
                add_session(
                    model_data,
                    session.dataset_index,
                    session.option_index,
                    name,
                    model,
                )

    df1 = pd.DataFrame(dataset_data.values())
    df2 = pd.DataFrame(model_data)
    df3 = df1.merge(df2, on="dataset_index").fillna("-")
    return df3


def params_df(sessions: list[AnalysisSession]) -> pd.DataFrame:
    data = []
    for session in sessions:
        for analysis_type, analysis in (
            ("frequentist", session.frequentist),
            ("toxicr_bayesian", session.toxicr_bayesian),
            ("loud_bayesian", session.loud_bayesian),
        ):
            if analysis is None:
                continue

            is_nested = (
                analysis_type == "frequentist"
                and analysis.dataset.dtype == Dtype.NESTED_DICHOTOMOUS
            )

            for model_index, model in enumerate(analysis.models):
                if model.has_results:
                    extras = dict(
                        dataset_index=session.dataset_index,
                        option_index=session.option_index,
                        analysis_type=analysis_type,
                        model_index=model_index,
                        model_name=model.name(),
                    )

                    if is_nested:
                        data.extend(model.results.parameter_rows(extras=extras))
                    else:
                        data.extend(model.results.parameters.rows(extras=extras))

    return pd.DataFrame(data=data)


def dataset_df(sessions: list[AnalysisSession]) -> pd.DataFrame:
    data: list[dict] = []
    datasets: set = set()
    for session in sessions:
        if session.dataset_index not in datasets:
            if session.frequentist:
                dataset = session.frequentist.dataset
            elif session.toxicr_bayesian:
                dataset = session.toxicr_bayesian.dataset
            elif session.loud_bayesian:
                dataset = session.loud_bayesian.dataset

            datasets.add(session.dataset_index)
            data.extend(dataset.rows(extras=dict(dataset_index=session.dataset_index)))
    return pd.DataFrame(data=data)


def multitumor_summary_df(sessions: list[MultiTumorSession]) -> pd.DataFrame:
    return pd.concat(
        [
            session.session.to_df(extras=dict(option_index=session.option_index))
            for session in sessions
        ]
    )


def multitumor_params_df(sessions: list[MultiTumorSession]) -> pd.DataFrame:
    return pd.concat(
        [
            session.session.params_df(extras=dict(option_index=session.option_index))
            for session in sessions
        ]
    )


def multitumor_dataset_df(sessions: list[MultiTumorSession]) -> pd.DataFrame:
    # if users run multiple option-sets, only print datasets first time
    first = sessions[0].session
    return first.datasets_df()
