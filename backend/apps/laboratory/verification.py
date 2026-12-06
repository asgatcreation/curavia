"""
Standing behind the numbers: releasing a report, and replacing one.

Entering a result is a measurement. Releasing it is a judgement, and a
different person's. This module owns that second act and the one thing that
can follow it.

**One person must not check their own work.** It is the oldest control in a
laboratory and the reason ``lab.result.verify`` is a separate permission
from ``lab.result.enter``. A supervisor who ran the analyser, typed the
number and released the report has had no second pair of eyes on any of it,
and the transposed digit that nobody catches is how a ward gets a potassium
belonging to the next patient.

**But a rule that cannot be obeyed gets worked around.** A single-supervisor
laboratory - which is most private hospitals in Nigeria - has nobody else to
ask at two in the morning. A system that refused outright would be answered
by the supervisor signing in as the scientist, or by the report never being
released and the ward ringing for the number instead. Either is worse than
the thing the rule was protecting against, because both are invisible.

So the rule is: **blocked by default, overridable only when there is nobody
else who could have done it**, and the override is recorded on the report
rather than in a log somebody has to go looking for. ``other_verifier``
below asks the staff list that question, and the answer is not cached: if
the branch has a second supervisor, there is no override to offer, however
inconvenient the hour.

**An amendment is a new version, never an edit.** ``amend`` copies the
current value into ``ResultVersion`` before writing the new one, and always
tells the ordering doctor - not only when the new value is critical. The
reason to tell them is that they may have prescribed against the old number,
and a creatinine corrected downwards changes a dose exactly as much as one
corrected up.
"""

from __future__ import annotations

import logging

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Role, StaffMembership
from apps.alerts import service as alerts
from apps.alerts.models import AlertKind, AlertSeverity
from apps.core import audit
from apps.core.request_context import as_audit_kwargs
from apps.laboratory import ranges, results, worklist
from apps.laboratory.models import (
    LabRequest,
    RequestStatus,
    Result,
    ResultVersion,
)
from apps.orders.models import OrderStatus

logger = logging.getLogger(__name__)

#: The permission a second pair of eyes has to hold. Named here as well as in
#: the view so the "is there anybody else" query and the route that calls it
#: cannot drift apart.
VERIFY_CODE = "lab.result.verify"

#: What is recorded on a report released by the person who entered it.
SINGLE_HANDED = "No other supervisor at this branch could check it."


class VerificationError(Exception):
    """Refused. The message is shown to the member of staff as written."""


class SelfVerificationRefused(VerificationError):
    """
    This person entered one of these results.

    ``override_available`` says whether they are the only one who could have
    released it, and so whether the screen may offer to go ahead anyway. It
    is on the exception rather than left to the caller to work out, because
    the two questions are answered by the same look at the staff list and
    asking twice could give two answers.
    """

    def __init__(self, message: str, *, override_available: bool) -> None:
        super().__init__(message)
        self.override_available = override_available


# ---------------------------------------------------------------------------
# Who else could have checked it
# ---------------------------------------------------------------------------


def other_verifier(*, organisation_id, branch_id, exclude_user_id) -> bool:
    """
    True when somebody else at this branch holds ``lab.result.verify``.

    Asked of the **branch**, not the hospital. A supervisor at the other
    site forty kilometres away is not a second pair of eyes on a report in
    this building at two in the morning, and treating them as one would make
    the override unavailable precisely where it is needed.

    Someone with ``branch.view_all`` counts wherever they are: that is the
    group laboratory manager, who can and does read any branch's reports.

    Two queries rather than a join through a JSON column, because the roles
    that hold the code are a handful of rows and the readable version of this
    is the one that will still be right after the next role is added.

    Both go through the **scoped** managers. This looks like the sort of
    staff-list question that needs the escape hatch - ``User.permission_codes``
    uses it - but that one is the bootstrap that establishes the scope in the
    first place. This runs long afterwards, inside the scope the release
    itself is happening in, and a hospital's own staff list is exactly what
    the ordinary manager is for. The ``organisation_id`` filter is left in as
    well: it is what the scope already enforces, written down where the
    question is asked.
    """
    roles = [
        role.pk
        for role in Role.objects.filter(organisation_id=organisation_id)
        if VERIFY_CODE in (role.permissions or [])
    ]
    if not roles:
        return False

    candidates = StaffMembership.objects.filter(
        organisation_id=organisation_id,
        is_active=True,
        roles__in=roles,
    ).exclude(user_id=exclude_user_id)

    for membership in candidates.distinct().prefetch_related("branches", "roles"):
        if "branch.view_all" in membership.permission_codes:
            return True
        if any(str(branch.pk) == str(branch_id) for branch in membership.branches.all()):
            return True
    return False


def entered_by_actor(request: LabRequest, actor) -> bool:
    """True when this person typed any of the numbers on this report."""
    actor_id = getattr(actor, "pk", None)
    if actor_id is None:
        return False
    return request.results.filter(entered_by_id=actor_id).exists()


# ---------------------------------------------------------------------------
# Releasing
# ---------------------------------------------------------------------------


@transaction.atomic
def verify(
    *,
    request: LabRequest,
    actor,
    note: str = "",
    allow_self: bool = False,
    membership=None,
    now=None,
) -> LabRequest:
    """
    Release one report, so that a doctor may read it.

    ``allow_self`` is the override, and it only does anything when there is
    genuinely nobody else: passing it at a branch that has a second
    supervisor is refused exactly as though it had not been passed. The
    screen offers the override because the exception told it to, not because
    it decided to.

    ``membership`` is the releaser's, and only decides what prints under
    their name on the report - the qualifications and the council
    registration number. A supervisor whose profile is incomplete still
    releases the report; it simply prints their name alone.
    """
    if request.status == RequestStatus.VERIFIED:
        raise VerificationError("That report has already been released.")
    if request.status == RequestStatus.CANCELLED:
        raise VerificationError("That test was cancelled.")
    if request.status != RequestStatus.RESULTED:
        raise VerificationError("There are no results on that test to check yet.")

    missing = _missing_analytes(request)
    if missing:
        raise VerificationError(
            "Still waiting for " + ", ".join(missing) + ". A report is released whole."
        )

    self_entered = entered_by_actor(request, actor)
    single_handed = False
    if self_entered:
        has_other = other_verifier(
            organisation_id=request.organisation_id,
            branch_id=request.branch_id,
            exclude_user_id=getattr(actor, "pk", None),
        )
        if has_other:
            raise SelfVerificationRefused(
                "You entered these results. Another supervisor has to check them.",
                override_available=False,
            )
        if not allow_self:
            raise SelfVerificationRefused(
                "You entered these results and there is no other supervisor at this "
                "branch to check them. You may release the report yourself, and it "
                "will be recorded on it.",
                override_available=True,
            )
        single_handed = True

    now = now or timezone.now()
    request.status = RequestStatus.VERIFIED
    request.verified_at = now
    request.verified_by = actor
    request.verification_note = note.strip()[:300]
    request.self_verified = single_handed
    request.self_verified_reason = SINGLE_HANDED if single_handed else ""
    request.report = _issue_report(request, actor=actor, membership=membership)
    request.updated_by = actor
    request.save(
        update_fields=[
            "status",
            "verified_at",
            "verified_by",
            "verification_note",
            "self_verified",
            "self_verified_reason",
            "report",
            "updated_by",
            "updated_at",
        ]
    )

    # The doctor's order is finished now, not when the numbers were typed.
    # Never allowed to break the release - see worklist.advance_order.
    worklist.advance_order(request.order, OrderStatus.COMPLETED, actor=actor)

    audit.record(
        "lab.result.verified",
        actor=actor,
        organisation_id=request.organisation_id,
        object_type="laboratory.LabRequest",
        object_id=request.pk,
        patient_id=request.patient_id,
        changes={
            "panel": request.panel.code,
            "note": request.verification_note,
            "self_verified": single_handed,
            "reason": request.self_verified_reason,
        },
        # A single-handed release is the thing a reviewer looks for. Flagged
        # so it surfaces without anybody having to know to filter for it.
        flags=["patient_safety"] if single_handed else None,
        **as_audit_kwargs(),
    )
    worklist.broadcast(request.organisation_id, request.branch_id, reason="verified")
    return request


def _missing_analytes(request: LabRequest) -> list[str]:
    """
    The active analytes on this panel with no value yet, by name.

    ``results.enter`` will not move a request to ``RESULTED`` until the panel
    is complete, so this should never find anything. It is checked anyway
    because the one way it could happen - a supervisor adding an analyte to
    the panel after the bench finished - is the way that would release a
    report with a silent gap in it.
    """
    have = set(request.results.values_list("analyte_id", flat=True))
    return [
        analyte.name
        for analyte in request.panel.analytes.filter(is_active=True)
        if analyte.pk not in have
    ]


# ---------------------------------------------------------------------------
# The paper
# ---------------------------------------------------------------------------


REPORT_TEMPLATE = "lab_report"


def _report_content(request: LabRequest) -> dict:
    """
    What the public verification page is allowed to know.

    Four facts, and not one result. Somebody scanning the code on a report
    may be an employer who asked to see it, and the page's job is to say
    that this hospital released this report on this date - nothing about
    what it found.
    """
    sample = request.sample
    collected = timezone.localtime(sample.collected_at) if sample else None
    return {
        "panel": request.panel.name,
        "accession": sample.accession if sample else "",
        "collected_on": collected.strftime("%d %B %Y") if collected else "",
        "version": str(request.amendment_count + 1),
    }


def _issue_report(request: LabRequest, *, actor, membership=None):
    """
    Issue the document the report is printed from.

    Done here rather than when somebody presses Print, because the reference
    and the QR code belong to the act of releasing. A report printed twice
    is the same report, and two printings that carried two references would
    be two pieces of paper a ward could not reconcile.

    A failure to issue must not stop a release. The results are checked and
    the doctor is waiting; a missing reference is a printing problem, which
    the view reports when somebody asks for the PDF. Same reasoning as
    ``worklist.advance_order``.
    """
    from apps.documents import service as documents

    try:
        document = documents.draft_document(
            patient=request.patient,
            template_key=REPORT_TEMPLATE,
            actor=actor,
            branch=request.branch,
            encounter=request.encounter,
            content=_report_content(request),
        )
        return documents.issue(document=document, actor=actor, membership=membership)
    except Exception:
        logger.exception("could not issue the report document for lab request %s", request.pk)
        return None


def _reissue_report(request: LabRequest, *, reason: str, actor, membership=None):
    """
    Revoke the printed report and issue its replacement.

    The old row and its token stay, so a ward that scans the code on the
    printout in their hand is told it has been superseded. That is the only
    way to reach somebody holding paper, and it is why an amendment does not
    simply rewrite the document.
    """
    from apps.documents import service as documents

    previous = request.report
    if previous is not None and previous.is_issued:
        try:
            documents.revoke(document=previous, reason=reason, actor=actor)
        except Exception:
            logger.exception("could not revoke the report document for %s", request.pk)
    return _issue_report(request, actor=actor, membership=membership)


# ---------------------------------------------------------------------------
# Amending
# ---------------------------------------------------------------------------


@transaction.atomic
def amend(
    *,
    request: LabRequest,
    values: dict,
    reason: str,
    actor,
    membership=None,
    now=None,
) -> list[Result]:
    """
    Replace numbers on a released report, keeping what they used to say.

    Only a released report can be amended: before release, correcting a
    number you have just typed is ordinary work and ``results.enter``
    overwrites it. After release somebody may have acted on it, and that is
    the whole difference.

    The amender releases the amended report in the same act. They hold
    ``lab.result.verify``, they have just read and changed the numbers, and
    sending the report back to ``RESULTED`` for a second look would leave a
    doctor reading a withdrawn value with nothing to replace it. The report
    stays released, its version goes up, and the ordering doctor is told.

    Returns the rows that changed. A value submitted unchanged is skipped
    rather than versioned: a history full of "180 became 180" is a history
    nobody reads.
    """
    if request.status != RequestStatus.VERIFIED:
        raise VerificationError("Only a released report can be amended.")
    if not reason.strip():
        raise VerificationError("Say what is being corrected and why.")
    if not values:
        raise VerificationError("Nothing to amend.")

    now = now or timezone.now()
    patient = request.patient
    age_days = ranges.age_days(patient, on=now.date())

    rows = {
        str(row.analyte_id): row
        for row in request.results.select_related("analyte").prefetch_related("analyte__ranges")
    }
    unknown = set(map(str, values)) - set(rows)
    if unknown:
        raise VerificationError("That result is not part of this report.")

    reason = reason.strip()[:300]
    changed: list[Result] = []

    for analyte_id, raw in values.items():
        row = rows[str(analyte_id)]
        analyte = row.analyte
        try:
            fields, is_critical = results.value_fields(
                analyte,
                raw,
                sex=patient.sex,
                age_days=age_days,
                bands=list(analyte.ranges.all()),
            )
        except results.ResultError as exc:
            # The entry rules are the amendment rules. Re-raised in this
            # module's own type so a view catches one exception, not two.
            raise VerificationError(str(exc)) from exc

        if not _differs(row, fields):
            continue

        was = row.printed_value()
        _keep_version(row, request=request, reason=reason, actor=actor, now=now)

        for name, value in fields.items():
            setattr(row, name, value)
        row.version += 1
        row.entered_at = now
        row.entered_by = actor
        row.note = reason
        # The new number has not been phoned through to anybody yet, whatever
        # was done about the old one.
        row.alerted_at = None
        row.updated_by = actor
        row.save()

        changed.append(row)
        _alert_amendment(
            request=request,
            result=row,
            was=was,
            reason=reason,
            is_critical=is_critical,
            actor=actor,
            now=now,
        )

    if not changed:
        raise VerificationError("Those are the values already on the report.")

    request.amendment_count += 1
    request.verified_at = now
    request.verified_by = actor
    # Order matters: the count is already up, so the replacement document
    # carries the new version number and the revoked one keeps the old.
    request.report = _reissue_report(
        request, reason=f"Amended: {reason}", actor=actor, membership=membership
    )
    request.updated_by = actor
    request.save(
        update_fields=[
            "amendment_count",
            "verified_at",
            "verified_by",
            "report",
            "updated_by",
            "updated_at",
        ]
    )

    audit.record(
        "lab.result.amended",
        actor=actor,
        organisation_id=request.organisation_id,
        object_type="laboratory.LabRequest",
        object_id=request.pk,
        patient_id=patient.pk,
        changes={
            "panel": request.panel.code,
            "reason": reason,
            "version": request.amendment_count + 1,
            "analytes": [row.analyte.code for row in changed],
        },
        # Always. A released number that turned out to be wrong is a
        # patient-safety event whether or not anybody was harmed by it.
        flags=["patient_safety"],
        **as_audit_kwargs(),
    )
    worklist.broadcast(request.organisation_id, request.branch_id, reason="amended")
    return changed


def _differs(row: Result, fields: dict) -> bool:
    """
    Whether the new judgement is actually a different number.

    Compared on the stored value rather than on the string that was typed:
    "7.20" and "7.2" are the same potassium, and versioning one into the
    other would put a correction in the record that corrects nothing.
    """
    return row.value_numeric != fields["value_numeric"] or row.value_text != fields["value_text"]


def _keep_version(
    row: Result,
    *,
    request: LabRequest,
    reason: str,
    actor,
    now,
) -> ResultVersion:
    """Copy what the row says now into the history, before it stops saying it."""
    return ResultVersion.objects.create(
        organisation_id=row.organisation_id,
        branch_id=row.branch_id,
        result=row,
        request=request,
        analyte=row.analyte,
        patient_id=row.patient_id,
        version=row.version,
        value_numeric=row.value_numeric,
        value_text=row.value_text,
        unit=row.unit,
        flag_level=row.flag_level,
        flag_marker=row.flag_marker,
        range_label=row.range_label,
        range_low=row.range_low,
        range_high=row.range_high,
        range_critical_low=row.range_critical_low,
        range_critical_high=row.range_critical_high,
        note=row.note,
        entered_at=row.entered_at,
        entered_by=row.entered_by,
        verified_at=request.verified_at,
        verified_by=request.verified_by,
        superseded_at=now,
        superseded_by=actor,
        reason=reason,
        created_by=actor,
        updated_by=actor,
    )


def _alert_amendment(
    *,
    request: LabRequest,
    result: Result,
    was: str,
    reason: str,
    is_critical: bool,
    actor,
    now,
) -> None:
    """
    Tell the ordering doctor that a number they may have used has changed.

    Severity follows the new value: a critical one is critical, and anything
    else is a warning rather than information, because "the number you
    prescribed against was wrong" is never merely informative.

    ``restate`` is passed because a second amendment before the doctor has
    looked at the first must not leave the bell saying the superseded value.
    See ``alerts.service.raise_alert``.
    """
    doctor = request.requested_by
    if doctor is None:
        logger.warning("amended result %s has no ordering doctor to alert", result.pk)
        return

    patient = request.patient
    unit = f" {result.unit}".rstrip()
    alerts.raise_alert(
        recipient=doctor,
        kind=AlertKind.RESULT_AMENDED,
        severity=AlertSeverity.CRITICAL if is_critical else AlertSeverity.WARNING,
        organisation_id=request.organisation_id,
        branch_id=request.branch_id,
        title=(
            f"Amended: {result.analyte.name} {result.printed_value()}{unit} - {patient.full_name}"
        ),
        body=(f"{request.panel.name}. Was {was}{unit}. {reason} Released by {_name_of(actor)}.")[
            :400
        ],
        patient_id=patient.pk,
        subject_type="laboratory.Result",
        subject_id=result.pk,
        route=f"/patients/{patient.pk}/results/{request.pk}",
        actor=actor,
        restate=True,
    )
    result.alerted_at = now
    result.save(update_fields=["alerted_at", "updated_at"])


def _name_of(actor) -> str:
    if actor is None:
        return "the laboratory"
    name = actor.get_full_name() if hasattr(actor, "get_full_name") else ""
    return name or "the laboratory"
