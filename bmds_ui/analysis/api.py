import logging
import tempfile
import traceback
from io import BytesIO
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from pandas import DataFrame, ExcelWriter
from rest_framework import exceptions, mixins, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.schemas.openapi import AutoSchema

import pybmds
from pybmds import bmdscore
from pybmds.datasets.transforms.polyk import PolyKAdjustment
from pybmds.datasets.transforms.rao_scott import RaoScott
from pybmds.plotting.LOUD import model_average_to_inferencedata

from ..common import renderers
from ..common.renderers import BinaryFile
from ..common.serializers import UnusedSerializer
from ..common.task_cache import ReportStatus
from ..common.utils import get_bool
from ..common.validation import pydantic_validate
from . import models, schema, serializers, validators
from .executor import build_loud_bayesian_session
from .reporting.cache import DocxReportCache, ExcelReportCache
from .reporting.docx import (
    add_update_url,
    build_jonckheereterpstra_docx,
    build_polyk_docx,
    build_raoscott_docx,
)
from .transforms import build_dataset

logger = logging.getLogger(__name__)


class AnalysisSnapshotChanged(exceptions.APIException):
    status_code = 409
    default_detail = "The analysis changed during export. Refresh and export again."
    default_code = "analysis_snapshot_changed"


def require_expected_fingerprint(instance: models.Analysis, expected: str) -> str:
    current = instance.analysis_fingerprint
    if current is None:
        raise exceptions.ValidationError(
            "Save changes and successfully execute the analysis first."
        )
    if not expected:
        raise exceptions.ValidationError("An expected fingerprint is required.")
    if current != expected:
        raise AnalysisSnapshotChanged()
    return current


class AnalysisViewset(mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = serializers.AnalysisSerializer
    queryset = models.Analysis.objects.prefetch_related("collections").all()
    schema = AutoSchema(operation_id_base="Analysis")

    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()
        expected = request.query_params.get("expected_fingerprint")
        if expected is None:
            serializer = self.get_serializer(instance)
            data = serializer.data
            return Response(data)

        if not expected:
            raise exceptions.ValidationError("An expected fingerprint is required.")

        serializer = self.get_serializer(instance, context={"include_full_outputs": True})
        data = serializer.data

        candidate = data.get("analysis_fingerprint")
        if candidate is None:
            raise exceptions.ValidationError(
                "Save changes and successfully execute the analysis first."
            )
        if candidate != expected:
            raise AnalysisSnapshotChanged()

        response = Response(data)
        response["Cache-Control"] = "no-store"
        return response

    @action(detail=False, url_path="default")
    def default(self, request, *args, **kwargs):
        data = models.Analysis().default_input()
        return Response(data)

    @action(detail=False, methods=("post",))
    def migrate(self, request, *args, **kwargs):
        data = request.data.get("data")
        if not isinstance(data, dict):
            raise exceptions.ValidationError("Invalid data for migration")
        try:
            update = schema.AnalysisMigrator.migrate(data)
        except schema.SchemaMigrationException:
            raise exceptions.ValidationError("Invalid data for migration") from None
        return Response(update.model_dump())

    @action(detail=True, methods=("post",), url_path="load-file")
    def load_file(self, request, *args, **kwargs):
        """
        Load a previously-exported analysis file's inputs/outputs onto this analysis instance.
        """
        instance = self.get_object()

        # permissions check
        if instance.password != request.data.get("editKey", ""):
            raise exceptions.PermissionDenied()

        data = request.data.get("data")
        if not isinstance(data, dict):
            raise exceptions.ValidationError("A 'data' object is required")

        try:
            update = schema.AnalysisMigrator.migrate(data)
        except schema.SchemaMigrationException:
            raise exceptions.ValidationError("Invalid data for migration") from None

        migrated = update.analysis
        ds_ids = [d.get("metadata", {}).get("id") for d in migrated.inputs.get("datasets", [])]
        opt_ids = [o.get("dataset_id") for o in migrated.inputs.get("dataset_options", [])]
        if ds_ids != opt_ids:
            raise exceptions.ValidationError(
                "This file's dataset options are out of order due and its results may be incorect."
            )
        instance.inputs = migrated.inputs
        instance.outputs = migrated.outputs.model_dump(by_alias=True)
        instance.errors = migrated.errors
        instance.started = migrated.started
        instance.ended = migrated.ended
        instance.save()

        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    @action(
        detail=True,
        methods=("patch",),
        url_path="patch-inputs",
    )
    def patch_inputs(self, request, *args, **kwargs):
        """
        Validate input and if successful, patch inputs on server side.
        """

        instance = self.get_object()
        data = request.data.get("data")

        edit_key = request.data.get("editKey", "")
        partial = bool(request.data.get("partial", False))

        # permission check
        if edit_key != instance.password:
            raise exceptions.PermissionDenied()

        if not isinstance(data, dict):
            raise exceptions.ValidationError("A `data` object is required")

        validators.align_dataset_options(data)
        try:
            validators.validate_input(data, partial=partial)
        except ValidationError as err:
            raise exceptions.ValidationError(err.message) from None

        instance.reset_execution()
        instance.inputs = data
        instance.save()

        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    @action(detail=True, methods=("post",))
    def execute(self, request, *args, **kwargs):
        """
        Attempt to execute the model.
        """
        instance = self.get_object()

        # permissions check
        if instance.password != request.data.get("editKey", ""):
            raise exceptions.PermissionDenied()

        # preflight execution check
        if not instance.inputs_valid():
            return Response("Invalid inputs", status=400)
        elif instance.is_executing:
            return Response("Execution already started", status=400)

        # start analysis execution
        instance.reset_execution()

        instance.start_execute()

        instance.refresh_from_db()

        serializer = self.get_serializer(instance)

        return Response(serializer.data)

    @action(detail=True, methods=("post",), url_path="select-model")
    def select_model(self, request, *args, **kwargs):
        instance = self.get_object()

        # permissions check
        if instance.password != request.data.get("editKey", ""):
            raise exceptions.PermissionDenied()

        # validate data
        data = request.data.get("data")
        if not isinstance(data, dict):
            raise exceptions.ValidationError("A `data` object is required")

        selection = pydantic_validate(data, validators.AnalysisSelectedSchema)
        instance.update_selection(selection)

        # fetch from db and get the latest
        instance.refresh_from_db()
        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    @action(detail=True, methods=("post",), url_path="execute-reset")
    def execute_reset(self, request, *args, **kwargs):
        """
        Attempt to execute the model.
        """
        instance = self.get_object()

        # permissions check
        if instance.password != request.data.get("editKey", ""):
            raise exceptions.PermissionDenied()

        # reset instance
        instance.reset_execution()
        instance.save()

        # fetch from db and get the latest
        instance.refresh_from_db()
        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    @action(detail=True, renderer_classes=(renderers.XlsxRenderer,))
    def excel(self, request, *args, **kwargs):
        instance = self.get_object()
        expected = request.query_params.get("expected_fingerprint", "")
        require_expected_fingerprint(instance, expected)

        cache = ExcelReportCache(analysis=instance, expected_fingerprint=expected)
        response = cache.request_content()

        if response.status == ReportStatus.COMPLETE:
            cache.delete()

            if response.analysis_fingerprint != expected:
                raise AnalysisSnapshotChanged()

            data = renderers.BinaryFile(data=response.content, filename=instance.slug)
            binary_response = Response(data)
            binary_response["X-BMDS-Analysis-Fingerprint"] = response.analysis_fingerprint
            binary_response["Cache-Control"] = "no-store"
            return binary_response

        return JsonResponse(response.model_dump())

    @action(detail=True, renderer_classes=(renderers.DocxRenderer,))
    def word(self, request, *args, **kwargs):
        """
        Return Word report for the selected analysis
        """
        instance: models.Analysis = self.get_object()
        uri = request.build_absolute_uri("/")[:-1]
        extra_kwargs = {
            "dataset_format_long": get_bool(request.query_params.get("datasetFormatLong")),
            "all_models": get_bool(request.query_params.get("allModels")),
            "bmd_cdf_table": get_bool(request.query_params.get("bmdCdfTable")),
            "additionalNestedDichotomousPlots": get_bool(
                request.query_params.get("additionalNestedDichotomousPlots")
            ),
        }

        # Compute result
        cochran_armitage_result = (instance.outputs or {}).get("cochran_armitage_result")

        if cochran_armitage_result:
            df = (
                DataFrame(cochran_armitage_result)
                .set_index("name")
                .T.rename_axis("Cochran-Armitage")
                .reset_index()
            )
            # Pass a JSON-serializable payload
            extra_kwargs["cochran_armitage_df"] = df.to_dict(orient="records")

        expected = request.query_params.get("expected_fingerprint", "")
        require_expected_fingerprint(instance, expected)

        cache = DocxReportCache(
            analysis=instance, expected_fingerprint=expected, uri=uri, **extra_kwargs
        )
        response = cache.request_content()
        if response.status is ReportStatus.COMPLETE:
            cache.delete()  # destroy from cache; request is now complete
            if response.analysis_fingerprint != expected:
                raise AnalysisSnapshotChanged()
            edit = instance.password == request.query_params.get("editKey", "")
            data = (
                add_update_url(instance, response.content, uri)
                if edit and not settings.IS_DESKTOP
                else response.content
            )
            binary_response = Response(renderers.BinaryFile(data=data, filename=instance.slug))
            binary_response["X-BMDS-Analysis-Fingerprint"] = response.analysis_fingerprint
            binary_response["Cache-Control"] = "no-store"
            return binary_response

        return JsonResponse(response.model_dump())

    @action(
        detail=True,
        methods=["get"],
        url_path="loud-inference-data",
        url_name="loud-inference-data",
        renderer_classes=(renderers.NetCDFRenderer,),
    )
    def loud_inference_data(self, request, *args, **kwargs):
        instance = self.get_object()
        dataset_index = request.query_params.get("dataset_index")
        option_index = request.query_params.get("option_index")

        if dataset_index is None or option_index is None:
            raise exceptions.ValidationError("dataset_index and option_index are required")

        try:
            dataset_index = int(dataset_index)
            option_index = int(option_index)
        except ValueError as err:
            raise exceptions.ValidationError(
                "dataset_index and option_index must be integers"
            ) from err

        if not instance.is_finished or instance.has_errors:
            raise exceptions.NotFound("Analysis has not finished sucessfully")

        # Find the matching output
        outputs = instance.outputs.get("outputs", [])
        match = next(
            (
                o
                for o in outputs
                if o["dataset_index"] == dataset_index and o["option_index"] == option_index
            ),
            None,
        )
        if match is None:
            raise exceptions.NotFound("No output found for given dataset_index and option_index")
        if match.get("loud_bayesian") is None:
            raise exceptions.notFound("No LOUD Bayesian sesison found for this output")

        # Version guard
        stored_version = instance.outputs.get("bmds_python_version")
        current_version = {"python": pybmds.__version__, "dll": bmdscore.version()}
        if stored_version != current_version:
            stored_python = (stored_version or {}).get("python", "unknown")
            stored_dll = (stored_version or {}).get("dll", "unknown")
            raise exceptions.ValidationError(
                "This analysis was run with pybmds "
                f"{stored_python} /bmdscore {stored_dll}, but the server is currently "
                f"running pybmds {current_version['python']} / bmdscore {current_version['dll']}. "
                "Re-run the analysis to enable this download."
            )

        # Recompute only the LOUD branch in isolation, for this dataset/option.
        try:
            inputs = instance.inputs
            dataset = build_dataset(inputs["datasets"][dataset_index])
            options = inputs["options"][option_index]
            dataset_options = inputs["dataset_options"][dataset_index]
            mcmc_options = inputs.get("mcmc_options", {})
            loud_session = build_loud_bayesian_session(
                dataset, inputs, options, dataset_options, mcmc_options
            )
            if loud_session is None:
                raise exceptions.NotFound(
                    "No LOUD Bayesian models configured for this dataset/option"
                )
            loud_session.add_model_averaging()
            loud_session.execute()

            if loud_session.model_average is None or not loud_session.model_average.has_results:
                raise exceptions.APIException("LOUD model averaging did not produce results")

        except exceptions.APIException:
            raise
        except Exception:
            err = traceback.format_exc()

            logger.error(
                f"{instance.id}: LOUD recompute failed "
                f"(dataset_index={dataset_index}, option_index={option_index}): {err}",
            )
            raise exceptions.APIException(
                "LOUD recompute failed; unable to generate inference data"
            ) from None

        with tempfile.NamedTemporaryFile(suffix=".nc", delete=False) as tmp:
            tmp_path = Path(tmp.name)

        try:
            model_average_to_inferencedata(loud_session, path=tmp_path)
            with tmp_path.open("rb") as f:
                data_bytes = BytesIO(f.read())
        finally:
            tmp_path.unlink()

        data = renderers.BinaryFile(data=data_bytes, filename=instance.slug)
        return Response(data)

    @action(detail=True, methods=["get"], url_path="output")
    def output(self, request, *args, **kwargs):
        instance = self.get_object()
        dataset_index = request.query_params.get("dataset_index")
        option_index = request.query_params.get("option_index")

        if dataset_index is None or option_index is None:
            raise exceptions.ValidationError("dataset_index and option_index are required")

        try:
            dataset_index = int(dataset_index)
            option_index = int(option_index)
        except ValueError as err:
            raise exceptions.ValidationError(
                "dataset_index and option_index must be integers"
            ) from err

        outputs = instance.outputs.get("outputs", [])
        match = next(
            (
                o
                for o in outputs
                if o["dataset_index"] == dataset_index and o["option_index"] == option_index
            ),
            None,
        )
        if match is None:
            raise exceptions.NotFound("No output found for given dataset_index and option_index")

        return Response(match)

    @action(detail=True, methods=("post",))
    def star(self, request, *args, **kwargs):
        instance = self.get_object()

        # permissions check
        if instance.password != request.data.get("editKey", ""):
            raise exceptions.PermissionDenied()

        # flip the star (but don't change last_updated)
        if settings.IS_DESKTOP:
            models.Analysis.objects.filter(id=instance.id).update(starred=not instance.starred)
            instance.refresh_from_db()

        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    @action(detail=True, methods=("post",))
    def collections(self, request, *args, **kwargs):
        instance = self.get_object()

        # permissions check
        if instance.password != request.data.get("editKey", ""):
            raise exceptions.PermissionDenied()

        # update collections
        if settings.IS_DESKTOP:
            ids = [d for d in request.data.get("collections", []) if isinstance(d, int)]
            collections = models.Collection.objects.filter(id__in=ids)
            instance.collections.set(collections)

        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    @action(detail=True, methods=("get",), url_path="fingerprint")
    def fingerprint(self, request, *args, **kwargs):
        instance = self.get_object()
        value = instance.analysis_fingerprint
        if value is None:
            raise exceptions.ValidationError(
                "Save changes and successfully execute the analysis first."
            )
        response = Response({"analysis_fingerprint": value})
        response["Cache-Control"] = "no-store"
        return response


class PolyKViewset(viewsets.GenericViewSet):
    queryset = models.Analysis.objects.none()
    serializer_class = UnusedSerializer
    schema = AutoSchema(operation_id_base="PolyK")

    def _run_analysis(self, request) -> PolyKAdjustment:
        try:
            settings = pydantic_validate(request.data, schema.PolyKInput)
        except ValidationError as err:
            raise exceptions.ValidationError(err.message) from None
        return settings.calculate()

    def create(self, request, *args, **kwargs):
        analysis = self._run_analysis(request)
        return Response(
            {
                "df": analysis.adjusted_data.to_dict(orient="list"),
                "df2": analysis.summary.to_dict(orient="list"),
            }
        )

    @action(detail=False, methods=["POST"], renderer_classes=(renderers.XlsxRenderer,))
    def excel(self, request, *args, **kwargs):
        analysis = self._run_analysis(request)
        data = BinaryFile(analysis.to_excel(), "polyk-adjustment")
        return Response(data)

    @action(detail=False, methods=["POST"], renderer_classes=(renderers.DocxRenderer,))
    def word(self, request, *args, **kwargs):
        analysis = self._run_analysis(request)
        f = build_polyk_docx(analysis)
        data = BinaryFile(f, "polyk-adjustment")
        return Response(data)


class RaoScottViewset(viewsets.GenericViewSet):
    queryset = models.Analysis.objects.none()
    serializer_class = UnusedSerializer
    schema = AutoSchema(operation_id_base="RaoScott")

    def _run_analysis(self, request) -> RaoScott:
        try:
            settings = pydantic_validate(request.data, schema.RaoScottInput)
        except ValidationError as err:
            raise exceptions.ValidationError(err.message) from None
        analysis = settings.calculate()
        return analysis

    def create(self, request, *args, **kwargs):
        analysis = self._run_analysis(request)
        return Response({"df": analysis.df})

    @action(detail=False, methods=["POST"], renderer_classes=(renderers.XlsxRenderer,))
    def excel(self, request, *args, **kwargs):
        analysis = self._run_analysis(request)
        data = BinaryFile(analysis.to_excel(), "rao-scott-transformation")
        return Response(data)

    @action(detail=False, methods=["POST"], renderer_classes=(renderers.DocxRenderer,))
    def word(self, request, *args, **kwargs):
        analysis = self._run_analysis(request)
        f = build_raoscott_docx(analysis)
        data = BinaryFile(f, "rao-scott-transformation")
        return Response(data)


class JonckheereTerpstraViewset(viewsets.GenericViewSet):
    queryset = models.Analysis.objects.none()  # not needed
    serializer_class = UnusedSerializer  # not needed, pydantic is used instead
    schema = AutoSchema(operation_id_base="JonckheereTerpstra")

    def _run_analysis(self, request):
        try:
            settings = pydantic_validate(request.data, schema.JonckheereTerpstraInput)
        except ValidationError as err:
            raise exceptions.ValidationError(err.message) from None
        analysis = settings.calculate()
        return analysis

    def create(self, request, *args, **kwargs):
        analysis, synthetic_dataset_obj = self._run_analysis(request)
        return Response({"answer": analysis, "synthetic_dataset_obj": synthetic_dataset_obj})

    @action(detail=False, methods=["POST"], renderer_classes=(renderers.XlsxRenderer,))
    def excel(self, request, *args, **kwargs):
        computed_result = request.data.get("computed_result")
        if not computed_result:
            raise exceptions.ValidationError(
                "No Jonckheere Terpstra Trend Test result was computed"
            )

        synthetic_dataset_obj = request.data.get("synthetic_dataset_obj")

        binary_stream = BytesIO()
        with ExcelWriter(binary_stream, engine="openpyxl") as writer:
            DataFrame([computed_result]).to_excel(writer, index=False, sheet_name="Results")
            DataFrame(request.data["dataset_obj"]).to_excel(
                writer, index=False, sheet_name="Dataset"
            )
            if synthetic_dataset_obj:
                DataFrame(request.data["synthetic_dataset_obj"]).to_excel(
                    writer, index=False, sheet_name="Synthetic Individual Data"
                )

        binary_stream.seek(0)
        data = BinaryFile(binary_stream, "jonckheere-terpstra-trend-test")
        return Response(data)

    @action(detail=False, methods=["POST"], renderer_classes=(renderers.DocxRenderer,))
    def word(self, request, *args, **kwargs):
        computed_result = request.data.get("computed_result")
        if not computed_result:
            raise exceptions.ValidationError(
                "No Jonckheere Terpstra Trend Test result was computed"
            )

        synthetic_dataset_obj = request.data.get("synthetic_dataset_obj")
        synthetic_df = DataFrame(synthetic_dataset_obj) if synthetic_dataset_obj else None

        analysis = DataFrame([computed_result])
        binary_stream = build_jonckheereterpstra_docx(
            analysis, DataFrame(request.data["dataset_obj"]), synthetic_df
        )
        data = BinaryFile(binary_stream, "jonckheere-terpstra-trend-test")
        return Response(data)


class CochranArmitageViewset(viewsets.GenericViewSet):
    queryset = models.Analysis.objects.none()  # not needed
    serializer_class = UnusedSerializer  # not needed, pydantic is used instead
    schema = AutoSchema(operation_id_base="CochranArmitage")

    def _run_analysis(self, request):
        try:
            settings = pydantic_validate(request.data, schema.CochranArmitage)
        except ValidationError as err:
            raise exceptions.ValidationError(err.message) from None
        analysis = settings.calculate()
        return analysis

    def create(self, request, *args, **kwargs):
        analysis = self._run_analysis(request)
        return Response({"answer": analysis})
