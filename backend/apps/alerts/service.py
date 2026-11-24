"""
Raising an alert, and acknowledging one.

Everything that addresses a person goes through ``raise_alert`` rather than
creating rows directly, because three things have to happen together and in
this order: the row is written, the duplicate is collapsed, and only then —
on commit — is anything pushed to a screen. A push for a row that a rolled
back transaction removed would tell a doctor about a result that does not
exist.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import transaction
from django.utils import timezone

from apps.alerts.models import Alert, AlertSeverity
from apps.core import audit
from apps.core.request_context import as_audit_kwargs

logger = logging.getLogger(__name__)


class AlertError(Exception):
    """Raised when an alert cannot be acknowledged. Carries a sentence for the screen."""


def user_group(user_id: uuid.UUID | str | int) -> str:
    """
    The per-user channel group.

    Named here to match ``apps.core.ws.TenantConsumer.user_group_name``,
    which every signed-in consumer already joins. Milestone 2 built that
    plumbing; this is the first thing with something to say on it, so there
    is no new consumer and no second socket for the browser to hold open.
    """
    return f"user.{user_id}"


@transaction.atomic
def raise_alert(
    *,
    recipient,
    kind: str,
    title: str,
    organisation_id,
    branch_id,
    severity: str = AlertSeverity.WARNING,
    body: str = "",
    patient_id=None,
    subject_type: str = "",
    subject_id=None,
    route: str = "",
    actor=None,
    restate: bool = False,
) -> Alert:
    """
    Address one person about one thing, at most once while it is open.

    Returns the existing open alert when there already is one for this
    recipient, kind and subject, rather than raising: the caller's job
    (saving a result) has to succeed either way, and "already told them" is
    not an error. The row is returned unchanged so the caller can see when
    it was first raised.

    ``restate`` is for the case where that is not good enough, because the
    thing being said has changed. A result amended twice before the doctor
    looks at either amendment must not leave them reading the first new
    value as though it were current - but it must not give them two rows to
    dismiss either. So the one open row is rewritten in place and pushed
    again: still one alert, saying what is true now.
    """
    if subject_id is not None:
        existing = (
            Alert.objects.filter(
                recipient=recipient,
                kind=kind,
                subject_id=subject_id,
                acknowledged_at__isnull=True,
            )
            .order_by("created_at")
            .first()
        )
        if existing is not None:
            if restate:
                return _restate(
                    existing,
                    title=title,
                    body=body,
                    severity=severity,
                    route=route,
                    actor=actor,
                )
            return existing

    alert = Alert.objects.create(
        organisation_id=organisation_id,
        branch_id=branch_id,
        recipient=recipient,
        kind=kind,
        severity=severity,
        title=title,
        body=body,
        patient_id=patient_id,
        subject_type=subject_type,
        subject_id=subject_id,
        route=route,
        created_by=actor,
        updated_by=actor,
    )

    audit.record(
        "alert.raised",
        actor=actor,
        organisation_id=organisation_id,
        object_type="alerts.Alert",
        object_id=alert.pk,
        patient_id=patient_id,
        changes={"kind": kind, "severity": severity, "recipient": str(recipient.pk)},
        **as_audit_kwargs(),
    )
    _push(alert)
    return alert


def _restate(
    alert: Alert,
    *,
    title: str,
    body: str,
    severity: str,
    route: str,
    actor=None,
) -> Alert:
    """
    Rewrite an open alert to say the current thing, and ring the bell again.

    Deliberately not a new row and deliberately not silent. The audit entry
    is its own action rather than a second ``alert.raised``, so a reviewer
    reading the log can see that one person was told twice about one subject
    and what changed between the two.
    """
    alert.title = title
    alert.body = body
    alert.severity = severity
    alert.route = route or alert.route
    alert.updated_by = actor
    alert.save(update_fields=["title", "body", "severity", "route", "updated_by", "updated_at"])

    audit.record(
        "alert.restated",
        actor=actor,
        organisation_id=alert.organisation_id,
        object_type="alerts.Alert",
        object_id=alert.pk,
        patient_id=alert.patient_id,
        changes={"kind": alert.kind, "severity": severity, "title": title},
        **as_audit_kwargs(),
    )
    _push(alert)
    return alert


@transaction.atomic
def acknowledge(*, alert: Alert, actor, note: str = "", now=None) -> Alert:
    """
    Say that the person has seen it.

    Only the recipient may do this. Not an authorisation nicety: an alert
    acknowledged by somebody else records that the wrong person was told,
    which is the failure the acknowledgement exists to rule out.
    """
    if alert.recipient_id != getattr(actor, "pk", None):
        raise AlertError("Only the person an alert was sent to can acknowledge it.")
    if alert.acknowledged_at is not None:
        return alert

    now = now or timezone.now()
    alert.acknowledged_at = now
    alert.acknowledged_by = actor
    alert.acknowledgement_note = note
    alert.updated_by = actor
    alert.save(
        update_fields=[
            "acknowledged_at",
            "acknowledged_by",
            "acknowledgement_note",
            "updated_by",
            "updated_at",
        ]
    )

    audit.record(
        "alert.acknowledged",
        actor=actor,
        organisation_id=alert.organisation_id,
        object_type="alerts.Alert",
        object_id=alert.pk,
        patient_id=alert.patient_id,
        changes={"kind": alert.kind, "note": note},
        **as_audit_kwargs(),
    )
    _push(alert, event="alert.acknowledged")
    return alert


def open_for(user, *, organisation_id=None) -> list[Alert]:
    """Somebody's open alerts, worst first, then oldest first within a severity."""
    order = {AlertSeverity.CRITICAL: 0, AlertSeverity.WARNING: 1, AlertSeverity.INFO: 2}
    rows = Alert.objects.filter(recipient=user, acknowledged_at__isnull=True)
    if organisation_id is not None:
        rows = rows.filter(organisation_id=organisation_id)
    return sorted(
        rows.select_related("patient"),
        key=lambda alert: (order.get(alert.severity, 9), alert.created_at),
    )


def _push(alert: Alert, *, event: str = "alert.raised") -> None:
    """
    Nudge the recipient's open screens, on commit, never fatally.

    A nudge carrying the alert's own fields rather than a bare re-read
    signal: the bell has to be able to speak the first time it rings, and a
    doctor halfway through a consultation should not need a round trip
    before the screen can say what the alert is.
    """
    payload: dict[str, Any] = {
        "type": "broadcast",
        "event": event,
        "alert": {
            "id": str(alert.pk),
            "kind": alert.kind,
            "severity": alert.severity,
            "title": alert.title,
            "body": alert.body,
            "route": alert.route,
            "patient": str(alert.patient_id) if alert.patient_id else None,
            "raised_at": alert.created_at.isoformat(),
            "acknowledged": alert.acknowledged_at is not None,
        },
    }
    group = user_group(alert.recipient_id)

    def send() -> None:
        layer = get_channel_layer()
        if layer is None:  # pragma: no cover - only without a channel layer
            return
        try:
            async_to_sync(layer.group_send)(group, payload)
        except Exception:  # see the module docstring
            logger.warning("could not push an alert to %s", group, exc_info=True)

    transaction.on_commit(send)
