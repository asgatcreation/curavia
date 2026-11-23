"""
The bell, and acknowledging what is in it.

There is no permission code on these routes, and that is deliberate: an
alert is addressed to one person, and the queryset is already filtered to
the signed-in user. A permission would add a way to get this wrong — a role
that can read alerts would be a role that can read somebody else's — where
"yours" needs no role at all.
"""

from __future__ import annotations

from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.alerts import service as alerts
from apps.alerts.models import Alert
from apps.core.api.base import CuraviaAPIView
from apps.core.api.types import CuraviaRequest
from apps.core.tenancy import current_organisation_id


class AlertSerializer(serializers.ModelSerializer):
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    severity_label = serializers.CharField(source="get_severity_display", read_only=True)
    patient_name = serializers.SerializerMethodField()
    raised_at = serializers.DateTimeField(source="created_at", read_only=True)

    class Meta:
        model = Alert
        fields = (
            "id",
            "kind",
            "kind_label",
            "severity",
            "severity_label",
            "title",
            "body",
            "patient",
            "patient_name",
            "route",
            "raised_at",
            "acknowledged_at",
            "acknowledgement_note",
        )
        read_only_fields = fields

    def get_patient_name(self, alert: Alert) -> str:
        return alert.patient.full_name if alert.patient else ""


class AcknowledgeSerializer(serializers.Serializer):
    note = serializers.CharField(required=False, allow_blank=True, default="")


class MyAlertsView(CuraviaAPIView):
    """Everything open, addressed to me, worst first."""

    permission_classes = [IsAuthenticated]

    @extend_schema(responses={200: AlertSerializer(many=True)})
    def get(self, request: CuraviaRequest) -> Response:
        # From the scope rather than the request: the route is behind the
        # tenant middleware, so one is always set, and this types as the
        # UUID the filter wants without an assertion.
        rows = alerts.open_for(request.user, organisation_id=current_organisation_id())
        return Response(AlertSerializer(rows, many=True).data)


class AcknowledgeAlertView(CuraviaAPIView):
    """
    Say that I have seen one.

    404 rather than 403 when it belongs to somebody else: whether a given
    alert exists is not something one member of staff needs to learn by
    probing another's.
    """

    permission_classes = [IsAuthenticated]

    @extend_schema(request=AcknowledgeSerializer, responses={200: AlertSerializer})
    def post(self, request: CuraviaRequest, pk) -> Response:
        payload = AcknowledgeSerializer(data=request.data)
        payload.is_valid(raise_exception=True)

        alert = Alert.objects.filter(
            pk=pk, organisation=request.organisation, recipient=request.user
        ).first()
        if alert is None:
            return Response(
                {"detail": "No such alert.", "code": "not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )

        alert = alerts.acknowledge(
            alert=alert, actor=request.user, note=payload.validated_data["note"]
        )
        return Response(AlertSerializer(alert).data)
