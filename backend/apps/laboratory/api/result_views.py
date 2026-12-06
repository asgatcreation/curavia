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

from django.http import HttpResponse
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.generics import get_object_or_404
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.core import audit
from apps.core.api.base import CuraviaAPIView
from apps.core.api.types import CuraviaRequest
from apps.core.permissions import HasPermission
from apps.core.request_context import as_audit_kwargs
from apps.documents import service as documents
from apps.laboratory import ranges, report, results, verification
from apps.laboratory.api.worklist_views import PdfRenderer
from apps.laboratory.models import LabRequest, RequestStatus, Result, ResultVersion

READ = ["lab.order.view"]
ENTER = ["lab.result.enter"]
VERIFY = ["lab.result.verify"]


class ResultVersionSerializer(serializers.ModelSerializer):
    """One superseded value, as the report showed it at the time."""

    value = serializers.CharField(source="printed_value", read_only=True)
    entered_by_name = serializers.SerializerMethodField()
    superseded_by_name = serializers.SerializerMethodField()

    class Meta:
        model = ResultVersion
        fields = (
            "id",
            "version",
            "value",
            "unit",
            "flag_level",
            "flag_marker",
            "range_label",
            "note",
            "entered_at",
            "entered_by_name",
            "superseded_at",
            "superseded_by_name",
            "reason",
        )
        read_only_fields = fields

    def get_entered_by_name(self, row: ResultVersion) -> str:
        return row.entered_by.get_full_name() if row.entered_by else ""

    def get_superseded_by_name(self, row: ResultVersion) -> str:
        return row.superseded_by.get_full_name() if row.superseded_by else ""


class ResultSerializer(serializers.ModelSerializer):
    analyte_code = serializers.CharField(source="analyte.code", read_only=True)
    analyte_name = serializers.CharField(source="analyte.name", read_only=True)
    value = serializers.CharField(source="printed_value", read_only=True)
    entered_by_name = serializers.SerializerMethodField()
    history = ResultVersionSerializer(source="versions", many=True, read_only=True)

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
            "version",
            # Empty for all but an amended result, and carried on the result
            # itself rather than fetched separately: a doctor reading "95"
            # where a colleague read "180" needs both numbers in front of
            # them, not a link to the other one.
            "history",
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


class VerificationSerializer(serializers.Serializer):
    """Who released this report, and anything unusual about how."""

    verified_at = serializers.DateTimeField(allow_null=True)
    verified_by_name = serializers.CharField(allow_blank=True)
    note = serializers.CharField(allow_blank=True)
    self_verified = serializers.BooleanField()
    self_verified_reason = serializers.CharField(allow_blank=True)
    amendment_count = serializers.IntegerField()


class SelfVerificationSerializer(serializers.Serializer):
    """
    Whether this caller is about to check their own work.

    Sent to the screen so the button can say the right thing **before** it is
    pressed. The server decides again on the POST - this is what the screen
    shows, not what the rule is.
    """

    blocked = serializers.BooleanField()
    override_available = serializers.BooleanField()
    message = serializers.CharField(allow_blank=True)


class ResultFormSerializer(serializers.Serializer):
    request = serializers.UUIDField()
    patient_name = serializers.CharField()
    patient_sex = serializers.CharField()
    panel_code = serializers.CharField()
    panel_name = serializers.CharField()
    accession = serializers.CharField(allow_blank=True)
    status = serializers.CharField()
    status_label = serializers.CharField()
    may_enter = serializers.BooleanField()
    may_verify = serializers.BooleanField()
    may_amend = serializers.BooleanField()
    self_verification = SelfVerificationSerializer()
    verification = VerificationSerializer()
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


class VerifyInputSerializer(serializers.Serializer):
    note = serializers.CharField(required=False, allow_blank=True, default="")
    #: The override. Named for what the supervisor is agreeing to rather than
    #: "force": a flag called ``force`` gets set by a client author who wants
    #: the call to work, and this one is a decision somebody is recorded as
    #: having taken.
    release_without_second_check = serializers.BooleanField(required=False, default=False)


class AmendResultsInputSerializer(serializers.Serializer):
    values = serializers.DictField(child=serializers.CharField(allow_blank=True))
    reason = serializers.CharField()


class ResultMessageSerializer(serializers.Serializer):
    detail = serializers.CharField()
    #: Present on a refused self-verification, saying whether the screen may
    #: offer to go ahead. Absent on every other refusal.
    override_available = serializers.BooleanField(required=False)


def _self_verification(request_row: LabRequest, *, actor) -> dict[str, Any]:
    """
    What to tell the screen about checking your own work, before it is tried.

    Only asked when it could matter. Outside ``RESULTED`` there is nothing to
    release, and the staff-list query that answers "is there anybody else"
    should not run once per row when somebody opens a patient's results.
    """
    blank = {"blocked": False, "override_available": False, "message": ""}
    if request_row.status != RequestStatus.RESULTED:
        return blank
    if not verification.entered_by_actor(request_row, actor):
        return blank

    alone = not verification.other_verifier(
        organisation_id=request_row.organisation_id,
        branch_id=request_row.branch_id,
        exclude_user_id=getattr(actor, "pk", None),
    )
    return {
        "blocked": True,
        "override_available": alone,
        "message": (
            "You entered these results and there is no other supervisor at this branch. "
            "Releasing it yourself will be recorded on the report."
            if alone
            else "You entered these results. Another supervisor has to check them."
        ),
    }


def _form_payload(
    request_row: LabRequest,
    *,
    may_enter: bool,
    may_verify: bool = False,
    actor=None,
) -> dict[str, Any]:
    patient = request_row.patient
    age_days = ranges.age_days(patient)
    saved = {
        row.analyte_id: row
        for row in request_row.results.select_related("analyte", "entered_by").prefetch_related(
            "versions__analyte", "versions__entered_by", "versions__superseded_by"
        )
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
        "status_label": request_row.get_status_display(),
        "may_enter": may_enter and request_row.status in results.ENTERABLE_STATUSES,
        "may_verify": may_verify and request_row.status == RequestStatus.RESULTED,
        "may_amend": may_verify and request_row.status == RequestStatus.VERIFIED,
        "self_verification": (
            _self_verification(request_row, actor=actor)
            if may_verify
            else {"blocked": False, "override_available": False, "message": ""}
        ),
        "verification": {
            "verified_at": request_row.verified_at,
            "verified_by_name": (
                request_row.verified_by.get_full_name() if request_row.verified_by else ""
            ),
            "note": request_row.verification_note,
            "self_verified": request_row.self_verified,
            "self_verified_reason": request_row.self_verified_reason,
            "amendment_count": request_row.amendment_count,
        },
        "analytes": analytes,
        "results": ResultSerializer(
            sorted(saved.values(), key=lambda row: (row.analyte.sort_order, row.analyte.name)),
            many=True,
        ).data,
    }


def _request_queryset():
    return LabRequest.objects.select_related(
        "patient", "panel", "sample", "order", "verified_by", "requested_by", "report"
    )


def _holds(request: CuraviaRequest, code: str) -> bool:
    return code in getattr(request, "tenant_permissions", frozenset())


class ResultFormView(CuraviaAPIView):
    """What to fill in for one test, and what is already filled in."""

    permission_classes = [IsAuthenticated, HasPermission]
    required_permissions = READ

    @extend_schema(operation_id="lab_result_form", responses={200: ResultFormSerializer})
    def get(self, request: CuraviaRequest, pk: str) -> Response:
        row = get_object_or_404(_request_queryset(), pk=pk)
        return Response(
            _form_payload(
                row,
                may_enter=_holds(request, "lab.result.enter"),
                may_verify=_holds(request, "lab.result.verify"),
                actor=request.user,
            )
        )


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
        return Response(
            _form_payload(
                row,
                may_enter=True,
                may_verify=_holds(request, "lab.result.verify"),
                actor=request.user,
            )
        )


class VerifyResultsView(CuraviaAPIView):
    """
    Release one report.

    Answers 409 rather than 400 when the refusal is "you entered these":
    nothing the caller sent is malformed, the state of the world is what
    refuses, and the screen has a second thing to offer rather than a
    correction to make. The body carries ``override_available`` so that
    screen knows whether to offer it.
    """

    permission_classes = [IsAuthenticated, HasPermission]
    required_permissions = VERIFY

    @extend_schema(
        operation_id="lab_result_verify",
        request=VerifyInputSerializer,
        responses={
            200: ResultFormSerializer,
            400: ResultMessageSerializer,
            409: ResultMessageSerializer,
        },
    )
    def post(self, request: CuraviaRequest, pk: str) -> Response:
        form = VerifyInputSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        row = get_object_or_404(_request_queryset(), pk=pk)

        try:
            verification.verify(
                request=row,
                actor=request.user,
                note=form.validated_data.get("note", ""),
                allow_self=form.validated_data.get("release_without_second_check", False),
                membership=request.membership,
            )
        except verification.SelfVerificationRefused as exc:
            return Response(
                {"detail": str(exc), "override_available": exc.override_available},
                status=status.HTTP_409_CONFLICT,
            )
        except verification.VerificationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        row.refresh_from_db()
        return Response(
            _form_payload(
                row,
                may_enter=_holds(request, "lab.result.enter"),
                may_verify=True,
                actor=request.user,
            )
        )


class AmendResultsView(CuraviaAPIView):
    """
    Replace numbers on a released report, with a reason.

    Gated on ``lab.result.verify`` rather than on a permission of its own.
    Replacing a released number is the same authority as releasing one in
    the first place - the person doing it is saying "this is the value the
    laboratory stands behind now" - and a scientist who may type a result
    but not release it must not be able to overwrite one a doctor has
    already read.
    """

    permission_classes = [IsAuthenticated, HasPermission]
    required_permissions = VERIFY

    @extend_schema(
        operation_id="lab_result_amend",
        request=AmendResultsInputSerializer,
        responses={200: ResultFormSerializer, 400: ResultMessageSerializer},
    )
    def post(self, request: CuraviaRequest, pk: str) -> Response:
        form = AmendResultsInputSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        row = get_object_or_404(_request_queryset(), pk=pk)

        try:
            verification.amend(
                request=row,
                values=form.validated_data["values"],
                reason=form.validated_data["reason"],
                actor=request.user,
                membership=request.membership,
            )
        except verification.VerificationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        row.refresh_from_db()
        return Response(
            _form_payload(
                row,
                may_enter=_holds(request, "lab.result.enter"),
                may_verify=True,
                actor=request.user,
            )
        )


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
        may_enter = _holds(request, "lab.result.enter")
        may_verify = _holds(request, "lab.result.verify")
        return Response(
            [
                _form_payload(row, may_enter=may_enter, may_verify=may_verify, actor=request.user)
                for row in rows
            ]
        )


class ResultReportView(CuraviaAPIView):
    """
    The released report as a PDF.

    A ``GET``, so the browser opens it in a tab and the print dialogue is
    the operating system's - the same reasoning as the sample labels, and
    the same reason a ward with a printer needs nothing installed.

    Gated on ``lab.order.view``, not on the verify permission. The people
    who print a report are the ward clerk, the doctor and the records
    office, and none of them releases results. What stops an unchecked
    report leaving the building is the status check below, not the
    permission.

    409 rather than 404 for an unreleased request: the test exists and the
    caller may read it, but there is no paper for it yet, and a screen that
    was told "not found" would show the wrong message to somebody looking
    at the request in front of them.
    """

    permission_classes = [IsAuthenticated, HasPermission]
    required_permissions = READ
    renderer_classes = [PdfRenderer]

    @extend_schema(
        operation_id="lab_result_report",
        responses={(200, "application/pdf"): bytes, 409: ResultMessageSerializer},
    )
    def get(self, request: CuraviaRequest, pk: str) -> HttpResponse:
        row = get_object_or_404(_request_queryset(), pk=pk)
        if not row.is_released:
            return HttpResponse(
                "That report has not been checked and released yet, so there is nothing to print.",
                status=status.HTTP_409_CONFLICT,
                content_type="text/plain; charset=utf-8",
            )

        token = row.report.token if row.report and row.report.is_issued else ""
        pdf = report.render_pdf(row, verify_url=documents.public_verify_url(token))
        report.mark_printed(row, actor=request.user)

        audit.record(
            "lab.report.printed",
            actor=request.user,
            organisation_id=row.organisation_id,
            object_type="laboratory.LabRequest",
            object_id=row.pk,
            patient_id=row.patient_id,
            changes={
                "panel": row.panel.code,
                "accession": row.sample.accession if row.sample else "",
                "reference": row.report.reference if row.report else "",
                "version": row.amendment_count + 1,
                "copy": row.report_print_count,
            },
            **as_audit_kwargs(),
        )

        name = row.sample.accession if row.sample else str(row.pk)
        response = HttpResponse(pdf, content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{name}.pdf"'
        # A patient's results on paper. Never cached by a proxy or a shared
        # browser - the same rule the label PDF follows.
        response["Cache-Control"] = "no-store, private"
        return response
