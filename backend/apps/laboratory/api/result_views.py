"""
The bench's entry form, over HTTP.

Two routes, and the split matters. ``GET`` returns the analytes to fill in
together with the band that applies to *this* patient, so the scientist sees
"11.5 - 16.5" beside the box rather than having to know it. ``POST`` saves
what was typed.

The reference band on the form is computed live, from the catalogue as it
stands now; the one stored against a saved result is a copy taken at the
moment of saving. They agree except when somebody edits the catalogue
between the form opening and being submitted, and in that case the copy is
the one that counts, because it is the one the flag used.
"""

from __future__ import annotations

from typing import Any

from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.generics import get_object_or_404
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.core.api.base import CuraviaAPIView
from apps.core.api.types import CuraviaRequest
from apps.core.permissions import HasPermission
from apps.laboratory import ranges, results
from apps.laboratory.models import LabRequest, RequestStatus, Result

READ = ["lab.order.view"]
ENTER = ["lab.result.enter"]


class ResultSerializer(serializers.ModelSerializer):
    analyte_code = serializers.CharField(source="analyte.code", read_only=True)
    analyte_name = serializers.CharField(source="analyte.name", read_only=True)
    value = serializers.CharField(source="printed_value", read_only=True)
    entered_by_name = serializers.SerializerMethodField()

    class Meta:
        model = Result
        fields = (
            "id",
            "analyte",
            "analyte_code",
            "analyte_name",
            "value",
            "value_numeric",
            "value_text",
            "unit",
            "flag_level",
            "flag_marker",
            "range_label",
            "note",
            "entered_at",
            "entered_by_name",
            "alerted_at",
        )
        read_only_fields = fields

    def get_entered_by_name(self, row: Result) -> str:
        return row.entered_by.get_full_name() if row.entered_by else ""


class AnalyteFormSerializer(serializers.Serializer):
    """One box on the form, with everything needed to fill it in sensibly."""

    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    value_type = serializers.CharField()
    unit = serializers.CharField()
    decimal_places = serializers.IntegerField()
    options = serializers.ListField(child=serializers.CharField())
    range_label = serializers.CharField()
    sort_order = serializers.IntegerField()
    current = serializers.CharField(allow_blank=True)


class ResultFormSerializer(serializers.Serializer):
    request = serializers.UUIDField()
    patient_name = serializers.CharField()
    patient_sex = serializers.CharField()
    panel_code = serializers.CharField()
    panel_name = serializers.CharField()
    accession = serializers.CharField(allow_blank=True)
    status = serializers.CharField()
    may_enter = serializers.BooleanField()
    analytes = AnalyteFormSerializer(many=True)
    results = ResultSerializer(many=True)


class EnterInputSerializer(serializers.Serializer):
    """
    ``values`` maps analyte id to the value as typed.

    Deliberately loose about the value's type: the browser sends what is in
    the box, and deciding whether "7.2" is a number for this analyte belongs
    in one place - ``results._as_number`` - rather than being half-decided
    by a serializer field and half by the service.
    """

    values = serializers.DictField(child=serializers.CharField(allow_blank=True))
    note = serializers.CharField(required=False, allow_blank=True, default="")


class ResultMessageSerializer(serializers.Serializer):
    detail = serializers.CharField()


def _form_payload(request_row: LabRequest, *, may_enter: bool) -> dict[str, Any]:
    patient = request_row.patient
    age_days = ranges.age_days(patient)
    saved = {
        row.analyte_id: row for row in request_row.results.select_related("analyte", "entered_by")
    }

    analytes = []
    for analyte in request_row.panel.analytes.filter(is_active=True).prefetch_related("ranges"):
        bands = list(analyte.ranges.all())
        row = saved.get(analyte.pk)
        analytes.append(
            {
                "id": analyte.pk,
                "code": analyte.code,
                "name": analyte.name,
                "value_type": analyte.value_type,
                "unit": analyte.unit,
                "decimal_places": analyte.decimal_places,
                "options": list(analyte.options or []),
                "range_label": ranges.describe(
                    analyte, sex=patient.sex, age_days=age_days, ranges=bands
                ),
                "sort_order": analyte.sort_order,
                "current": row.printed_value() if row else "",
            }
        )
    analytes.sort(key=lambda item: (item["sort_order"], item["name"]))

    return {
        "request": request_row.pk,
        "patient_name": patient.full_name,
        "patient_sex": patient.get_sex_display(),
        "panel_code": request_row.panel.code,
        "panel_name": request_row.panel.name,
        "accession": request_row.sample.accession if request_row.sample else "",
        "status": request_row.status,
        "may_enter": may_enter and request_row.status in results.ENTERABLE_STATUSES,
        "analytes": analytes,
        "results": ResultSerializer(
            sorted(saved.values(), key=lambda row: (row.analyte.sort_order, row.analyte.name)),
            many=True,
        ).data,
    }


def _request_queryset():
    return LabRequest.objects.select_related("patient", "panel", "sample", "order")


class ResultFormView(CuraviaAPIView):
    """What to fill in for one test, and what is already filled in."""

    permission_classes = [IsAuthenticated, HasPermission]
    required_permissions = READ

    @extend_schema(operation_id="lab_result_form", responses={200: ResultFormSerializer})
    def get(self, request: CuraviaRequest, pk: str) -> Response:
        row = get_object_or_404(_request_queryset(), pk=pk)
        may_enter = "lab.result.enter" in getattr(request, "tenant_permissions", frozenset())
        return Response(_form_payload(row, may_enter=may_enter))


class EnterResultsView(CuraviaAPIView):
    """
    Save the numbers for one test.

    Answers with the whole form again rather than only the rows written, so
    the screen shows the flags, the bands and the new status from one
    response - a bench that has just typed a critical potassium should not
    have to wait for a second request to see it marked as one.
    """

    permission_classes = [IsAuthenticated, HasPermission]
    required_permissions = ENTER

    @extend_schema(
        operation_id="lab_result_enter",
        request=EnterInputSerializer,
        responses={200: ResultFormSerializer, 400: ResultMessageSerializer},
    )
    def post(self, request: CuraviaRequest, pk: str) -> Response:
        form = EnterInputSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        row = get_object_or_404(_request_queryset(), pk=pk)
        try:
            results.enter(
                request=row,
                values=form.validated_data["values"],
                note=form.validated_data.get("note", ""),
                actor=request.user,
            )
        except results.ResultError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        row.refresh_from_db()
        return Response(_form_payload(row, may_enter=True))


class PatientResultsView(CuraviaAPIView):
    """
    Every result this patient has, newest first.

    Grouped by request rather than flat, because a full blood count is read
    as a panel - a haemoglobin on its own, between a sodium and a platelet
    count, tells a doctor much less than the eight numbers together.
    """

    permission_classes = [IsAuthenticated, HasPermission]
    required_permissions = READ

    @extend_schema(
        operation_id="lab_patient_results", responses={200: ResultFormSerializer(many=True)}
    )
    def get(self, request: CuraviaRequest, pk: str) -> Response:
        rows = (
            _request_queryset()
            .filter(patient_id=pk, results__isnull=False)
            .exclude(status=RequestStatus.CANCELLED)
            .distinct()
            .order_by("-requested_at")[:50]
        )
        may_enter = "lab.result.enter" in getattr(request, "tenant_permissions", frozenset())
        return Response([_form_payload(row, may_enter=may_enter) for row in rows])
