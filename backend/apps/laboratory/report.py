"""
The released report, as a sheet of A4 somebody can hold.

This is the end of the laboratory's work and the start of everybody else's.
A ward files it, a patient carries it to a second hospital, a doctor reads
it in a corridor. Four decisions shaped it.

**It prints what the result says, not what the catalogue says.** Every band
on the page comes off the ``Result`` row, where it was copied at the moment
the value was judged. A supervisor who corrects a reference range next week
must not thereby re-flag a report a doctor acted on last week - and a report
that re-renders is a report whose meaning nobody can pin down.

**Abnormal has to survive a monochrome printer.** A ward printer is an old
laser with a tired cartridge, and colour is the first thing to go. So a flag
is a letter in its own column - ``L``, ``H``, ``LL``, ``HH`` - and a critical
value additionally gets the word, spelled out. A report whose meaning
depends on a tint is a report that will be misread.

**The provenance is on the face of it.** Who drew the sample and when, when
the laboratory received it, who entered the numbers, who released them. A
clinician reading a potassium needs to know how long the tube sat in a
corridor, and a report that hides that is asking to be trusted further than
it should be.

**A superseded copy must be able to say so.** The report carries a version
number and a QR code, and an amendment revokes the old document. Somebody
holding the old printout scans it and is told. That is the only way to
reach a person who is holding paper, and it is why the reference changes
when the numbers do.

Nothing here is rendered for an unreleased request. There is no draft PDF:
a report that has not been checked is not a report, and a printout of one
would be indistinguishable from the real thing the moment it left the
building.
"""

from __future__ import annotations

from typing import Any

from django.template.loader import render_to_string
from django.utils import timezone

from apps.laboratory import ranges
from apps.laboratory.models import LabRequest, Result

#: The reference ranges that print with a flag letter beside them.
_CRITICAL_WORDS: dict[str, str] = {
    ranges.Level.CRITICAL_LOW: "Critically low",
    ranges.Level.CRITICAL_HIGH: "Critically high",
    ranges.Level.CRITICAL: "Critical",
}

#: What the flag column says in words, for the ones that are not critical.
_ABNORMAL_WORDS: dict[str, str] = {
    ranges.Level.LOW: "Low",
    ranges.Level.HIGH: "High",
    ranges.Level.ABNORMAL: "Abnormal",
}


def age_at(patient, on=None) -> str:
    """
    The patient's age **as at the sample date**, spelled out.

    As at the sample, not as at printing. A report printed a year later for
    a medical board is a report about a child who was six weeks old, and
    printing today's age next to a neonatal reference range would make the
    flagging look wrong to anybody checking it.

    Months and years are counted on the calendar, not by dividing days. A
    child on their third birthday is three, and arithmetic on 365.25 makes
    them two whenever the three years happened to miss a leap day - which
    beside a band chosen for a three-year-old reads as an error in the
    flagging rather than an error in the rounding.
    """
    days = ranges.age_days(patient, on=on)
    if days is None:
        return ""
    if days < 31:
        return f"{days} days"

    born = patient.date_of_birth
    when = on or timezone.localdate()
    months = (when.year - born.year) * 12 + when.month - born.month
    if when.day < born.day:
        months -= 1

    if months < 12:
        months = max(months, 1)
        return f"{months} month{'s' if months != 1 else ''}"
    years = months // 12
    return f"{years} year{'s' if years != 1 else ''}"


def row_context(row: Result) -> dict[str, Any]:
    """
    One line of the table.

    ``band`` is ``range_label`` off the row, never ``ranges.describe`` - see
    the module docstring. ``superseded`` says only that there is history, not
    what it was: what a previous version said belongs on the screen, where
    somebody can ask for it, and not on a sheet handed to a patient.
    """
    level = row.flag_level
    return {
        "name": row.analyte.name,
        "code": row.analyte.code,
        "value": row.printed_value(),
        "unit": row.unit,
        "marker": row.flag_marker,
        "word": _CRITICAL_WORDS.get(level, "") or _ABNORMAL_WORDS.get(level, ""),
        "is_critical": level in ranges.CRITICAL_LEVELS,
        "is_abnormal": level in ranges.ABNORMAL_LEVELS,
        "band": row.range_label,
        "note": row.note,
        "version": row.version,
        "superseded": row.version > 1,
    }


def letterhead_for(request: LabRequest) -> dict[str, str]:
    """
    The hospital's details as they were when the report was released.

    Taken from the issued document, which froze them, and only read live
    when there is no document - a report that could not be issued still
    prints, with today's address, because the alternative is a page with no
    hospital name on it.
    """
    document = request.report
    if document is not None and document.letterhead:
        return {str(key): str(value) for key, value in document.letterhead.items()}

    branch = request.branch
    organisation = request.organisation
    return {
        "hospital": organisation.name if organisation else "",
        "branch": branch.name if branch else "",
        "address": (getattr(branch, "address", "") or "").strip(),
        "state": getattr(branch, "state", "") or "",
        "lga": getattr(branch, "lga", "") or "",
        "phone": getattr(branch, "phone", "") or getattr(organisation, "contact_phone", ""),
        "email": getattr(organisation, "contact_email", ""),
    }


def report_context(request: LabRequest, *, verify_url: str = "") -> dict[str, Any]:
    """Everything the template prints, assembled in one place so a test can read it."""
    from apps.documents.views import qr_svg

    patient = request.patient
    sample = request.sample
    document = request.report

    collected = timezone.localtime(sample.collected_at) if sample else None
    received = timezone.localtime(sample.received_at) if sample and sample.received_at else None
    released = timezone.localtime(request.verified_at) if request.verified_at else None

    rows = list(
        request.results.select_related("analyte", "entered_by").order_by(
            "analyte__sort_order", "analyte__code"
        )
    )

    return {
        "letterhead": letterhead_for(request),
        "patient": {
            "name": patient.full_name,
            "mrn": patient.mrn,
            "sex": str(patient.get_sex_display()) if patient.sex else "",
            "date_of_birth": patient.date_of_birth,
            "age": age_at(patient, on=collected.date() if collected else None),
        },
        "sample": {
            "accession": sample.accession if sample else "",
            "specimen": str(sample.get_specimen_display()) if sample else "",
            "collected_at": collected,
            "collected_by": _name_of(sample.collected_by) if sample else "",
            "received_at": received,
            # The gap the clinician actually wants: how long the tube was in
            # transit. Printed because a potassium that sat for two hours is
            # a different number from one that did not.
            "transit_minutes": sample.minutes_in_transit() if sample else None,
        },
        "test": {
            "panel": request.panel.name,
            "code": request.panel.code,
            "requested_by": _name_of(request.requested_by),
            "requested_at": timezone.localtime(request.requested_at),
        },
        "release": {
            "released_at": released,
            "released_by": _name_of(request.verified_by),
            "note": request.verification_note,
            "self_verified": request.self_verified,
            "self_verified_reason": request.self_verified_reason,
            "entered_by": sorted({_name_of(row.entered_by) for row in rows if row.entered_by}),
        },
        "version": request.amendment_count + 1,
        "is_amended": request.amendment_count > 0,
        "rows": [row_context(row) for row in rows],
        "has_critical": any(row.flag_level in ranges.CRITICAL_LEVELS for row in rows),
        "reference": document.reference if document else "",
        "verify_url": verify_url,
        "qr": qr_svg(verify_url) if verify_url else "",
        "signature": document.signature_block() if document else [],
    }


def _name_of(person) -> str:
    if person is None:
        return ""
    name = person.get_full_name() if hasattr(person, "get_full_name") else ""
    return (name or getattr(person, "email", "") or "").strip()


def render_html(request: LabRequest, *, verify_url: str = "") -> str:
    """The report as HTML. Also what the printable page serves."""
    context = report_context(request, verify_url=verify_url)
    return render_to_string("laboratory/report.html", context)


def render_pdf(request: LabRequest, *, verify_url: str = "") -> bytes:
    """
    The report as a PDF, on A4.

    WeasyPrint is imported inside the function, for the reason given in
    ``labels.render_pdf``: it loads Pango and cairo through cffi at import
    time, and almost nothing that imports this module will ever print.
    """
    from weasyprint import HTML

    return HTML(string=render_html(request, verify_url=verify_url)).write_pdf()


def mark_printed(request: LabRequest, *, actor=None) -> None:
    """Count the printing. See ``LabRequest.report_print_count``."""
    LabRequest.objects.filter(pk=request.pk).update(
        report_print_count=request.report_print_count + 1,
        updated_at=timezone.now(),
        updated_by=actor,
    )
    request.report_print_count += 1


__all__ = [
    "age_at",
    "letterhead_for",
    "mark_printed",
    "render_html",
    "render_pdf",
    "report_context",
    "row_context",
]
