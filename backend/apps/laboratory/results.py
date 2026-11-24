"""
Entering results, judging them, and telling somebody when it matters.

Three rules shape this module.

**A result is judged once, when it is entered.** The flag and the band it
was judged against are written onto the row - see ``Result`` - so that a
report says tomorrow what it said today. Re-judging on read would make a
correction to the catalogue silently rewrite history.

**A critical result addresses the ordering doctor before a supervisor has
checked it.** This is how laboratories actually work: a potassium of 7.2 is
phoned through at once, and the formal release follows. Waiting for
verification would mean that on a night shift with one supervisor asleep,
the one number that cannot wait is the one that does. The alert says it is
unverified, so the doctor knows what they are holding.

**Entering a result is not finishing the test.** The request moves to
``RESULTED``, which is still an open job, because nobody has stood behind
the numbers yet. ``laboratory.verification`` is what closes it, and what
replaces a number once it has been released.
"""

from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.alerts import service as alerts
from apps.alerts.models import AlertKind, AlertSeverity
from apps.core import audit
from apps.core.request_context import as_audit_kwargs
from apps.laboratory import ranges, worklist
from apps.laboratory.models import (
    Analyte,
    LabRequest,
    RequestStatus,
    Result,
    ValueType,
)

logger = logging.getLogger(__name__)


class ResultError(Exception):
    """Raised when results cannot be entered. Carries a sentence for the screen."""


#: The statuses from which results may be entered. ``RECEIVED`` is included
#: because a small laboratory books a tube in and runs it in one motion, and
#: ``RESULTED`` because correcting a number you have just typed, before
#: anybody has verified it, is ordinary work rather than an amendment.
ENTERABLE_STATUSES = (
    RequestStatus.RECEIVED,
    RequestStatus.IN_PROGRESS,
    RequestStatus.RESULTED,
)


def _as_number(analyte: Analyte, value) -> Decimal | None:
    """
    The numeric value, or None for a text or coded analyte.

    Refuses rather than guessing when a numeric analyte is given something
    unreadable: a haemoglobin of "elevated" is a typing mistake, and storing
    it as text would quietly remove that test from every range check and
    every graph the patient has.
    """
    if analyte.value_type != ValueType.NUMERIC:
        return None
    if value is None or value == "":
        raise ResultError(f"{analyte.name} needs a number.")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ResultError(f"{analyte.name}: that is not a number.") from exc
    if not number.is_finite():
        raise ResultError(f"{analyte.name}: that is not a number.")
    return number


def value_fields(
    analyte: Analyte,
    raw,
    *,
    sex: str,
    age_days: int | None,
    bands: list,
) -> tuple[dict[str, Any], bool]:
    """
    Judge one value and return the columns that record it, plus "is critical".

    Factored out of ``enter`` because an amendment in
    ``laboratory.verification`` has to judge a replacement value by exactly
    the same rule, against exactly the same snapshotting. Two
    implementations of "what does this number mean" is the one duplication
    this module cannot afford: it is the difference between a potassium that
    rings a bell and one that does not.
    """
    number = _as_number(analyte, raw)
    judged = ranges.flag(
        analyte,
        number if number is not None else raw,
        sex=sex,
        age_days=age_days,
        ranges=bands,
    )
    applied = judged.applied
    return (
        {
            "value_numeric": number,
            "value_text": "" if number is not None else str(raw or ""),
            "flag_level": str(judged.level),
            "flag_marker": judged.marker,
            "applied_range": applied,
            "range_low": applied.low if applied else None,
            "range_high": applied.high if applied else None,
            "range_critical_low": applied.critical_low if applied else None,
            "range_critical_high": applied.critical_high if applied else None,
            "range_label": ranges.describe(analyte, sex=sex, age_days=age_days, ranges=bands),
            "unit": analyte.unit,
        },
        judged.is_critical,
    )


@transaction.atomic
def enter(
    *,
    request: LabRequest,
    values: dict,
    actor=None,
    note: str = "",
    now=None,
) -> list[Result]:
    """
    Write the numbers for one request, judge each one, and alert if critical.

    ``values`` maps analyte id to the value as typed. Analytes left out are
    left alone, so a bench can save half a panel and come back to it - which
    is what happens when one analyser is busy.

    Returns the rows written, in report order.
    """
    if request.status == RequestStatus.CANCELLED:
        raise ResultError("That test was cancelled.")
    if request.status == RequestStatus.VERIFIED:
        raise ResultError("That report has been verified. Correcting it now needs an amendment.")
    if request.status not in ENTERABLE_STATUSES:
        raise ResultError("That test has no sample at the laboratory yet.")
    if not values:
        raise ResultError("Nothing to save.")

    now = now or timezone.now()
    patient = request.patient
    age_days = ranges.age_days(patient, on=now.date())

    analytes = {
        str(analyte.pk): analyte
        for analyte in request.panel.analytes.filter(is_active=True).prefetch_related("ranges")
    }
    unknown = set(map(str, values)) - set(analytes)
    if unknown:
        raise ResultError("That result is not part of this test.")

    written: list[Result] = []
    criticals: list[Result] = []

    for analyte_id, raw in values.items():
        analyte = analytes[str(analyte_id)]
        fields, is_critical = value_fields(
            analyte,
            raw,
            sex=patient.sex,
            age_days=age_days,
            bands=list(analyte.ranges.all()),
        )

        row, _created = Result.objects.update_or_create(
            request=request,
            analyte=analyte,
            defaults={
                "organisation_id": request.organisation_id,
                "branch_id": request.branch_id,
                "patient": patient,
                **fields,
                "entered_at": now,
                "entered_by": actor,
                "note": note,
                "updated_by": actor,
            },
        )
        written.append(row)
        if is_critical and row.alerted_at is None:
            criticals.append(row)

    _advance(request, actor=actor)

    audit.record(
        "lab.result.entered",
        actor=actor,
        organisation_id=request.organisation_id,
        object_type="laboratory.LabRequest",
        object_id=request.pk,
        patient_id=patient.pk,
        changes={
            "panel": request.panel.code,
            "analytes": [row.analyte.code for row in written],
            "critical": [row.analyte.code for row in criticals],
        },
        **as_audit_kwargs(),
    )

    for row in criticals:
        _alert_ordering_doctor(request=request, result=row, actor=actor, now=now)

    worklist.broadcast(request.organisation_id, request.branch_id, reason="resulted")
    return sorted(written, key=lambda row: (row.analyte.sort_order, row.analyte.name))


def _advance(request: LabRequest, *, actor=None) -> None:
    """
    Move the request to ``RESULTED`` once every active analyte has a value.

    Every one, not any one: a half-entered panel still belongs to the bench,
    and showing it to a supervisor as ready to check would invite release of
    a report with gaps in it.
    """
    expected = set(request.panel.analytes.filter(is_active=True).values_list("pk", flat=True))
    have = set(request.results.values_list("analyte_id", flat=True))
    if not expected or not expected.issubset(have):
        return
    if request.status == RequestStatus.RESULTED:
        return
    request.status = RequestStatus.RESULTED
    request.updated_by = actor
    request.save(update_fields=["status", "updated_by", "updated_at"])


def _alert_ordering_doctor(*, request: LabRequest, result: Result, actor=None, now=None) -> None:
    """
    Address the doctor who ordered the test, and record that we did.

    Silent when the order has no named requester - a request created by an
    import or by a since-deleted account has nobody to tell, and a crash
    here would lose the result as well as the alert. The critical flag is
    still on the row and still on the supervisor's screen.
    """
    doctor = request.requested_by
    if doctor is None:
        logger.warning("critical result %s has no ordering doctor to alert", result.pk)
        return

    patient = request.patient
    value = f"{result.printed_value()} {result.unit}".strip()
    alerts.raise_alert(
        recipient=doctor,
        kind=AlertKind.CRITICAL_RESULT,
        severity=AlertSeverity.CRITICAL,
        organisation_id=request.organisation_id,
        branch_id=request.branch_id,
        title=f"{result.analyte.name} {value} - {patient.full_name}",
        body=(
            f"{request.panel.name}. Reference {result.range_label or 'not set'}. "
            "Not yet verified by a supervisor."
        ),
        patient_id=patient.pk,
        subject_type="laboratory.Result",
        subject_id=result.pk,
        route=f"/patients/{patient.pk}/results/{request.pk}",
        actor=actor,
    )
    result.alerted_at = now or timezone.now()
    result.save(update_fields=["alerted_at", "updated_at"])
