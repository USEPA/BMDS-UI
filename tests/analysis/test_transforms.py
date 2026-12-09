import pytest

import pybmds
from bmds_ui.analysis import transforms
from pybmds.types.continuous import ContinuousRiskType
from pybmds.types.dichotomous import DichotomousRiskType


class TestOptions:
    def test_options_continuous(self):
        options = {
            "bmr_type": 2,
            "bmr_value": 1.5,
            "tail_probability": 0.4,
            "confidence_level": 0.95,
            "dist_type": 1,
        }
        dataset_options = {"dataset_id": 123, "enabled": True, "degree": 0, "adverse_direction": -1}
        res = transforms.build_model_settings(
            dataset_type=pybmds.constants.Dtype.CONTINUOUS,
            prior_class=transforms.PriorEnum.frequentist_restricted,
            options=options,
            dataset_options=dataset_options,
            model=None,
            mcmc_options=None,
        )
        assert res.bmr_type is ContinuousRiskType.StandardDeviation
        assert pytest.approx(res.bmr) == 1.5
        assert pytest.approx(res.alpha) == 0.05
        assert pytest.approx(res.tail_prob) == 0.4
        assert res.degree == 0
        assert res.is_increasing is None

    @pytest.mark.parametrize("estimate_background", [True, False])
    def test_options_nested_dichotomous_estimate_background(self, estimate_background):
        options = {
            "bmr_type": 1,
            "bmr_value": 0.1,
            "confidence_level": 0.95,
            "litter_specific_covariate": 1,
            "bootstrap_iterations": 1000,
            "bootstrap_seed": 0,
            "estimate_background": estimate_background,
        }
        res = transforms.build_model_settings(
            dataset_type=pybmds.constants.Dtype.NESTED_DICHOTOMOUS,
            prior_class=transforms.PriorEnum.frequentist_restricted,
            options=options,
            dataset_options={},
            model=None,
            mcmc_options=None,
        )
        assert res.estimate_background is estimate_background

    def test_options_dichotomous(self):
        options = {
            "bmr_type": 0,
            "bmr_value": 0.15,
            "confidence_level": 0.95,
        }
        dataset_options = {"dataset_id": 123, "enabled": True, "degree": 1}
        res = transforms.build_model_settings(
            dataset_type=pybmds.constants.Dtype.DICHOTOMOUS,
            prior_class=transforms.PriorEnum.frequentist_restricted,
            options=options,
            dataset_options=dataset_options,
            model=None,
            mcmc_options=None,
        )
        assert res.bmr_type is DichotomousRiskType.AddedRisk
        assert pytest.approx(res.bmr) == 0.15
        assert pytest.approx(res.alpha) == 0.05
        assert res.degree == 1

    def test_mcmc_options(self):
        options = {
            "bmr_type": 0,
            "bmr_value": 0.15,
            "confidence_level": 0.95,
        }

        mcmc_options = {"iterations_per_chain": 50000, "burnin": 5000, "seed": 0, "n_chains": 1}

        dataset_options = {"dataset_id": 123, "enabled": True, "degree": 1}
        res = transforms.build_model_settings(
            dataset_type=pybmds.constants.Dtype.DICHOTOMOUS,
            prior_class=transforms.PriorEnum.loud_bayesian,
            options=options,
            dataset_options=dataset_options,
            model=None,
            mcmc_options=mcmc_options,
        )
        assert res.samples == 50000
        assert res.burnin == 5000
        assert res.seed == 0
        assert res.n_chains == 1
