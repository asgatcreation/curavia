"""
The sheet of paper at the end of it.

What is worth holding to here is not the layout - that will change - but the
handful of promises the page makes to somebody reading it on a ward:

* the band printed beside a number is the band that was used to judge it,
  even if a supervisor has since corrected the catalogue;
* the age is the age at the sample, not the age at printing;
* a critical value is readable with no colour at all;
* an amendment revokes the printed copy and issues another, so a QR scan of
  the old printout says so;
* nothing prints before release, and the public page never shows a result;
* a doctor cannot start a blank laboratory report in the document drawer.
"""

from __future__ import annotations

import datetime as dt

import pytest
from django.urls import reverse

from apps.documents import catalogue as documents_catalogue
from apps.documents import service as documents
from apps.documents.models import Document, DocumentStatus
from apps.laboratory import catalogue, report, results, verification, worklist
from apps.laboratory.models import (
    Analyte,
    LabPanel,
    LabRequest,
    ReferenceRange,
    Specimen,
    ValueType,
)
from apps.orders import service as ordering
from apps.orders.models import OrderKind
from apps.patients.models import Patient, Sex
from apps.patients.registration import RegistrationInput, register_patient
from apps.scheduling import booking

pytestmark = pytest.mark.django_db

YEAR = 365


# --------------------------------------------------------------------------
# Scaffolding
# --------------------------------------------------------------------------


@pytest.fixture
def department(hospital):
    from apps.core.models import Department

    with hospital.scope():
        found = Department.objects.filter(kind=Department.Kind.CLINIC).first()
        assert found is not None
        return found


@pytest.fixture
def doctor(hospital):
    return hospital.staff("doctor", first_name="Folake", last_name="Ilesanmi")


@pytest.fixture
def scientist(hospital):
    return hospital.staff("lab_scientist", first_name="Sunday", last_name="Eze")


@pytest.fixture
def supervisor(hospital):
    return hospital.staff("lab_supervisor", first_name="Grace", last_name="Adeyemi")


@pytest.fixture
def eucr(hospital) -> LabPanel:
    from apps.catalogue.models import Service, ServiceCategory

    with hospital.scope():
        service = Service.objects.create(
            organisation=hospital.organisation,
            code="EUCR",
            name="Electrolytes, urea and creatinine",
            category=ServiceCategory.LABORATORY,
            module="lab",
        )
        return LabPanel.objects.create(
            organisation=hospital.organisation,
            service=service,
            specimen=Specimen.SERUM,
            container="Plain tube, 5 mL",
            turnaround_minutes=240,
        )


def add_analyte(hospital, panel, **kwargs) -> Analyte:
    fields = {
        "code": "K",
        "name": "Potassium",
        "unit": "mmol/L",
        "decimal_places": 1,
        "value_type": ValueType.NUMERIC,
    }
    fields.update(kwargs)
    with hospital.scope():
        return Analyte.objects.create(organisation=hospital.organisation, panel=panel, **fields)


def add_range(hospital, analyte, **kwargs) -> ReferenceRange:
    with hospital.scope():
        band = ReferenceRange(organisation=hospital.organisation, analyte=analyte, **kwargs)
        return catalogue.save_range(band)


@pytest.fixture
def potassium(hospital, eucr) -> Analyte:
    """Adult potassium: 3.5 - 5.1, panic under 2.5 or over 6.5."""
    analyte = add_analyte(hospital, eucr)
    add_range(
        hospital,
        analyte,
        low="3.5",
        high="5.1",
        critical_low="2.5",
        critical_high="6.5",
        age_min_days=18 * YEAR,
    )
    return analyte


def make_patient(hospital, **overrides) -> Patient:
    defaults = {
        "first_name": "Tunde",
        "last_name": "Bakare",
        "sex": Sex.MALE,
        "phone": "08031234567",
        "date_of_birth": dt.date(1988, 1, 20),
    }
    defaults.update(overrides)
    with hospital.scope():
        return register_patient(
            organisation=hospital.organisation,
            branch=hospital.main_branch,
            data=RegistrationInput(**defaults),
        )


def released(
    hospital, department, panel, doctor, scientist, supervisor, analyte, value="4.2", patient=None
) -> LabRequest:
    """One request taken the whole way: ordered, drawn, booked in, typed, released."""
    from apps.journey.models import Encounter

    patient = patient or make_patient(hospital)
    with hospital.scope():
        booking.check_in(patient=patient, department=department, branch=hospital.main_branch)
        encounter = Encounter.objects.select_related("patient").get(
            patient=patient, status=Encounter.Status.OPEN
        )
        ordering.draft(
            encounter=encounter,
            kind=OrderKind.LABORATORY,
            service=panel.service,
            name=panel.name,
            priority="routine",
            actor=doctor,
        )
        ordering.sign(encounter=encounter, actor=doctor)
        request = LabRequest.objects.select_related("patient", "panel").get(encounter=encounter)
        tubes = worklist.collect(requests=[request], actor=scientist)
        worklist.receive(sample=tubes[0], actor=scientist)
        request.refresh_from_db()
        results.enter(request=request, values={str(analyte.pk): value}, actor=scientist)
        request.refresh_from_db()
        verification.verify(request=request, actor=supervisor, note="Agrees with the run.")
        request.refresh_from_db()
    return request


# --------------------------------------------------------------------------
# The document behind the paper
# --------------------------------------------------------------------------


def test_releasing_issues_a_verifiable_document(
    hospital, department, doctor, scientist, supervisor, eucr, potassium
):
    """
    The report is a real ``Document``, not a PDF conjured on demand.

    That is what gives it a reference, a QR token and a public page - and a
    way to be revoked later, which is the only route to somebody holding
    paper.
    """
    request = released(hospital, department, eucr, doctor, scientist, supervisor, potassium)

    with hospital.scope():
        document = request.report
        assert document is not None
        assert document.template_key == "lab_report"
        assert document.status == DocumentStatus.ISSUED
        assert document.reference
        assert document.token
        assert document.patient_id == request.patient_id
        # The letterhead was frozen, so a later rename does not rewrite history.
        assert document.letterhead.get("hospital")


def test_the_document_names_the_test_but_carries_no_result(
    hospital, department, doctor, scientist, supervisor, eucr, potassium
):
    """
    Four facts and not one number.

    ``Document.content`` is what the public page can reach. The results live
    on the laboratory rows, where a session is needed to see them.
    """
    request = released(hospital, department, eucr, doctor, scientist, supervisor, potassium)

    with hospital.scope():
        content = request.report.content
        assert content["accession"] == request.sample.accession
        assert content["panel"] == eucr.name
        assert content["version"] == "1"
        assert "4.2" not in str(content)
        assert "Potassium" not in str(content)


def test_an_amendment_revokes_the_printed_copy_and_issues_another(
    hospital, department, doctor, scientist, supervisor, eucr, potassium
):
    """
    The whole reason the report is a document.

    A ward is holding version 1 on paper. Nothing can reach into the folder
    and change it, so the next best thing is that scanning it says the copy
    in their hand has been superseded.
    """
    request = released(hospital, department, eucr, doctor, scientist, supervisor, potassium)

    with hospital.scope():
        first = request.report
        verification.amend(
            request=request,
            values={str(potassium.pk): "5.4"},
            reason="Transcription error against the analyser tape.",
            actor=supervisor,
        )
        request.refresh_from_db()

        first.refresh_from_db()
        assert first.status == DocumentStatus.REVOKED
        assert first.revoked_at is not None
        assert first.content["version"] == "1"

        second = request.report
        assert second.pk != first.pk
        assert second.status == DocumentStatus.ISSUED
        assert second.content["version"] == "2"
        assert second.reference != first.reference


def test_scanning_the_superseded_copy_says_so_and_shows_no_results(
    hospital, department, doctor, scientist, supervisor, eucr, potassium
):
    request = released(hospital, department, eucr, doctor, scientist, supervisor, potassium)
    with hospital.scope():
        stale_token = request.report.token
        verification.amend(
            request=request,
            values={str(potassium.pk): "5.4"},
            reason="Transcription error.",
            actor=supervisor,
        )

    found = documents.verify(stale_token)
    assert found is not None
    assert found["valid"] is False
    assert found["revoked"] is True
    assert found["kind"] == "Laboratory report"
    assert "not shown here" in found["description"]
    # Nothing clinical on a page a stranger can open.
    assert "4.2" not in str(found)
    assert "Potassium" not in str(found)


def test_a_doctor_cannot_start_a_blank_laboratory_report():
    """
    It is issued by the laboratory or not at all.

    A hand-drafted lab report would carry the same reference, QR and
    letterhead as a real one with nobody having checked a single number.
    """
    keys = {entry["key"] for entry in documents_catalogue.document_catalogue()}
    assert "lab_report" not in keys
    # Still reachable by key, which is how the public page names it.
    assert documents_catalogue.document_template("lab_report") is not None


# --------------------------------------------------------------------------
# What the page says
# --------------------------------------------------------------------------


def test_the_band_comes_off_the_result_not_the_catalogue(
    hospital, department, doctor, scientist, supervisor, eucr, potassium
):
    """
    The one that would be silently wrong.

    A supervisor widens the reference range next week. The report a doctor
    acted on last week must keep the band it was judged against, and must
    keep its flag.
    """
    request = released(
        hospital, department, eucr, doctor, scientist, supervisor, potassium, value="5.4"
    )

    with hospital.scope():
        before = report.report_context(request)
        assert before["rows"][0]["marker"] == "H"
        assert "3.5" in before["rows"][0]["band"]

        band = ReferenceRange.objects.get(analyte=potassium)
        band.high = "6.0"
        catalogue.save_range(band)

        after = report.report_context(request)
        assert after["rows"][0]["band"] == before["rows"][0]["band"]
        assert after["rows"][0]["marker"] == "H"


def test_a_critical_value_prints_a_marker_and_the_word(
    hospital, department, doctor, scientist, supervisor, eucr, potassium
):
    """No colour. A ward printer with a dead cartridge must still give it away."""
    request = released(
        hospital, department, eucr, doctor, scientist, supervisor, potassium, value="7.1"
    )

    with hospital.scope():
        context = report.report_context(request)
        row = context["rows"][0]
        assert row["is_critical"] is True
        assert row["marker"] == "HH"
        assert row["word"] == "Critically high"
        assert context["has_critical"] is True

        html = report.render_html(request)
        assert "HH" in html
        assert "Critically high" in html
        assert "Critical result" in html


def test_the_age_printed_is_the_age_at_the_sample(
    hospital, department, doctor, scientist, supervisor, eucr, potassium
):
    """
    A report pulled out of records in five years is about the patient as
    they were, not as they are. Printing today's age beside a band chosen
    for a six-week-old would make the flagging look like a mistake.
    """
    # Forty days ago, nudged off 29 February so that the third-birthday
    # assertion below has a third birthday to land on. A test that only
    # fails in a leap year is a test nobody trusts.
    born = dt.date.today() - dt.timedelta(days=40)
    if (born.month, born.day) == (2, 29):
        born -= dt.timedelta(days=1)
    baby = make_patient(hospital, first_name="Ada", last_name="Nwosu", date_of_birth=born)
    request = released(
        hospital, department, eucr, doctor, scientist, supervisor, potassium, patient=baby
    )

    with hospital.scope():
        context = report.report_context(request)
        assert context["patient"]["age"] == "1 month"
        assert report.age_at(baby, on=baby.date_of_birth + dt.timedelta(days=5)) == "5 days"
        # Three calendar years, whether or not a leap day fell inside them.
        third = born.replace(year=born.year + 3)
        assert report.age_at(baby, on=third) == "3 years"
        assert report.age_at(baby, on=third - dt.timedelta(days=1)) == "2 years"


def test_the_page_carries_its_provenance_and_version(
    hospital, department, doctor, scientist, supervisor, eucr, potassium
):
    request = released(hospital, department, eucr, doctor, scientist, supervisor, potassium)

    with hospital.scope():
        html = report.render_html(request, verify_url="https://example.test/d/abc/")

        assert "Sunday Eze" in html  # typed the numbers
        assert "Grace Adeyemi" in html  # checked and released them
        assert "Folake Ilesanmi" in html  # asked for the test
        assert request.sample.accession in html
        assert request.report.reference in html
        assert "https://example.test/d/abc/" in html
        assert "Amended report" not in html

        verification.amend(
            request=request,
            values={str(potassium.pk): "5.4"},
            reason="Transcription error.",
            actor=supervisor,
        )
        request.refresh_from_db()
        amended = report.render_html(request)
        assert "Amended report &mdash; version 2" in amended or "version 2" in amended


def test_a_single_handed_release_says_so_on_the_paper(
    hospital, department, doctor, supervisor, eucr, potassium
):
    """
    The override is honest or it is worthless.

    Where the supervisor typed the numbers and released them because there
    was nobody else at that branch, the page says it, so a reader can weigh
    the result knowing nobody double-checked it.
    """
    from apps.journey.models import Encounter

    patient = make_patient(hospital)
    with hospital.scope():
        booking.check_in(patient=patient, department=department, branch=hospital.main_branch)
        encounter = Encounter.objects.get(patient=patient, status=Encounter.Status.OPEN)
        ordering.draft(
            encounter=encounter,
            kind=OrderKind.LABORATORY,
            service=eucr.service,
            name=eucr.name,
            priority="routine",
            actor=doctor,
        )
        ordering.sign(encounter=encounter, actor=doctor)
        request = LabRequest.objects.get(encounter=encounter)
        tubes = worklist.collect(requests=[request], actor=supervisor)
        worklist.receive(sample=tubes[0], actor=supervisor)
        request.refresh_from_db()
        results.enter(request=request, values={str(potassium.pk): "4.2"}, actor=supervisor)
        request.refresh_from_db()
        verification.verify(request=request, actor=supervisor, allow_self=True)
        request.refresh_from_db()

        assert request.self_verified is True
        html = report.render_html(request)
        assert "Released by the person who entered it" in html


# --------------------------------------------------------------------------
# Over HTTP
# --------------------------------------------------------------------------


def test_printing_a_released_report_answers_with_a_pdf(
    hospital, department, doctor, scientist, supervisor, eucr, potassium, as_staff
):
    request = released(hospital, department, eucr, doctor, scientist, supervisor, potassium)
    client = as_staff(supervisor, branch=hospital.main_branch, organisation=hospital.organisation)

    response = client.get(reverse("api:v1:lab-result-report", args=[request.pk]))

    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    body = b"".join(response.streaming_content) if response.streaming else response.content
    assert body.startswith(b"%PDF")
    with hospital.scope():
        request.refresh_from_db()
        assert request.sample.accession in response["Content-Disposition"]
        assert request.report_print_count == 1


def test_an_unreleased_report_has_no_pdf(
    hospital, department, doctor, scientist, supervisor, eucr, potassium, as_staff
):
    """
    There is no draft PDF.

    A printout of unchecked numbers is indistinguishable from a real report
    the moment it leaves the building.
    """
    from apps.journey.models import Encounter

    patient = make_patient(hospital)
    with hospital.scope():
        booking.check_in(patient=patient, department=department, branch=hospital.main_branch)
        encounter = Encounter.objects.get(patient=patient, status=Encounter.Status.OPEN)
        ordering.draft(
            encounter=encounter,
            kind=OrderKind.LABORATORY,
            service=eucr.service,
            name=eucr.name,
            priority="routine",
            actor=doctor,
        )
        ordering.sign(encounter=encounter, actor=doctor)
        request = LabRequest.objects.get(encounter=encounter)
        tubes = worklist.collect(requests=[request], actor=scientist)
        worklist.receive(sample=tubes[0], actor=scientist)
        request.refresh_from_db()
        results.enter(request=request, values={str(potassium.pk): "4.2"}, actor=scientist)

    client = as_staff(supervisor, branch=hospital.main_branch, organisation=hospital.organisation)
    response = client.get(reverse("api:v1:lab-result-report", args=[request.pk]))

    assert response.status_code == 409
    with hospital.scope():
        assert not Document.objects.filter(template_key="lab_report").exists()


def test_a_ward_clerk_can_print_what_the_laboratory_released(
    hospital, department, doctor, scientist, supervisor, eucr, potassium, as_staff
):
    """
    Printing is a reading right, not a laboratory one.

    The people who actually print a report are the ward clerk, the doctor
    and records - none of whom work in the laboratory.
    """
    request = released(hospital, department, eucr, doctor, scientist, supervisor, potassium)
    client = as_staff(doctor, branch=hospital.main_branch, organisation=hospital.organisation)

    response = client.get(reverse("api:v1:lab-result-report", args=[request.pk]))
    assert response.status_code == 200


def test_printing_is_recorded(
    hospital, department, doctor, scientist, supervisor, eucr, potassium, as_staff
):
    """
    Who printed somebody's results, and how many copies are loose.

    It is also the answer to "we only ever printed one" when a copy turns up
    somewhere it should not have.
    """
    from apps.core.audit import AuditEvent

    request = released(hospital, department, eucr, doctor, scientist, supervisor, potassium)
    client = as_staff(supervisor, branch=hospital.main_branch, organisation=hospital.organisation)

    client.get(reverse("api:v1:lab-result-report", args=[request.pk]))
    client.get(reverse("api:v1:lab-result-report", args=[request.pk]))

    with hospital.scope():
        events = list(AuditEvent.objects.filter(action="lab.report.printed").order_by("sequence"))
        assert len(events) == 2
        assert [event.changes.get("copy") for event in events] == [1, 2]
        request.refresh_from_db()
        assert request.report_print_count == 2
