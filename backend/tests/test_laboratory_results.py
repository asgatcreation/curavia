"""
Entering results, flagging them, and who gets told.

The cases here are the ones that would hurt somebody if they regressed:

* a value is judged against the band for *this* patient, not a general one;
* the band is **copied onto the result**, so editing the catalogue afterwards
  does not re-flag a report a doctor has already acted on;
* a critical value alerts the ordering doctor, before verification, once;
* a half-entered panel stays on the bench rather than looking ready to check;
* entering results needs its own permission, and a ward cannot do it.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.alerts.models import Alert, AlertKind, AlertSeverity
from apps.catalogue.models import Service, ServiceCategory
from apps.core.models import Department
from apps.journey.models import Encounter
from apps.laboratory import catalogue, results, worklist
from apps.laboratory.models import (
    Analyte,
    LabPanel,
    LabRequest,
    ReferenceRange,
    RequestStatus,
    Result,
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
def department(hospital) -> Department:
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
def nurse(hospital):
    return hospital.staff("nurse", first_name="Amaka", last_name="Nwosu")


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


def arrive(hospital, department, patient=None) -> Encounter:
    patient = patient or make_patient(hospital)
    with hospital.scope():
        booking.check_in(patient=patient, department=department, branch=hospital.main_branch)
        return Encounter.objects.select_related("patient").get(
            patient=patient, status=Encounter.Status.OPEN
        )


@pytest.fixture
def eucr(hospital) -> LabPanel:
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
    """An adult potassium band, critical both ways: 3.5 - 5.1, panic under 2.5 or over 6.5."""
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


def order_and_receive(hospital, encounter, panel, doctor, scientist) -> LabRequest:
    """Take the test all the way to the bench: ordered, signed, drawn, booked in."""
    with hospital.scope():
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
        return request


# --------------------------------------------------------------------------
# Judging a value
# --------------------------------------------------------------------------


def test_a_normal_value_is_flagged_normal_and_keeps_its_band(
    hospital, department, doctor, scientist, eucr, potassium
):
    encounter = arrive(hospital, department)
    request = order_and_receive(hospital, encounter, eucr, doctor, scientist)

    with hospital.scope():
        rows = results.enter(request=request, values={str(potassium.pk): "4.2"}, actor=scientist)

        assert len(rows) == 1
        row = rows[0]
        assert row.flag_level == "normal"
        assert row.flag_marker == ""
        # The band travelled onto the row, not just a link to it.
        assert row.range_low == Decimal("3.5000")
        assert row.range_high == Decimal("5.1000")
        assert "3.5" in row.range_label and "5.1" in row.range_label
        assert row.unit == "mmol/L"
        # Printed at the analyte's precision, not as the Decimal stores it.
        assert row.printed_value() == "4.2"


def test_a_high_value_is_flagged_high(hospital, department, doctor, scientist, eucr, potassium):
    encounter = arrive(hospital, department)
    request = order_and_receive(hospital, encounter, eucr, doctor, scientist)

    with hospital.scope():
        rows = results.enter(request=request, values={str(potassium.pk): "5.6"}, actor=scientist)

    assert rows[0].flag_level == "high"
    assert rows[0].flag_marker == "H"


def test_a_value_with_no_band_for_this_patient_is_unknown_not_normal(
    hospital, department, doctor, scientist, eucr, potassium
):
    """
    A child, where only an adult band exists.

    The honest answer is no flag. Flagging a toddler against an adult band
    would be worse than saying nothing, and calling it "normal" would be a
    claim the hospital has not made.
    """
    child = make_patient(hospital, date_of_birth=timezone.now().date() - dt.timedelta(days=900))
    encounter = arrive(hospital, department, patient=child)
    request = order_and_receive(hospital, encounter, eucr, doctor, scientist)

    with hospital.scope():
        rows = results.enter(request=request, values={str(potassium.pk): "4.2"}, actor=scientist)

    assert rows[0].flag_level == "unknown"
    assert rows[0].flag_marker == ""
    assert rows[0].range_label == ""


def test_editing_the_range_afterwards_does_not_re_flag_a_saved_result(
    hospital, department, doctor, scientist, eucr, potassium
):
    """
    The whole reason the band is copied onto the result.

    A supervisor narrows the band next week; yesterday's 4.2 was normal when
    the doctor read it and has to stay normal on a reprint.
    """
    encounter = arrive(hospital, department)
    request = order_and_receive(hospital, encounter, eucr, doctor, scientist)
    with hospital.scope():
        results.enter(request=request, values={str(potassium.pk): "4.2"}, actor=scientist)

    with hospital.scope():
        band = ReferenceRange.objects.get(analyte=potassium)
        band.low = "4.5"
        catalogue.save_range(band)

        row = Result.objects.get(request=request, analyte=potassium)

    assert row.flag_level == "normal"
    assert row.range_low == Decimal("3.5000")


# --------------------------------------------------------------------------
# Telling the doctor
# --------------------------------------------------------------------------


def test_a_critical_value_alerts_the_ordering_doctor_before_verification(
    hospital, department, doctor, scientist, eucr, potassium
):
    encounter = arrive(hospital, department)
    request = order_and_receive(hospital, encounter, eucr, doctor, scientist)

    with hospital.scope():
        rows = results.enter(request=request, values={str(potassium.pk): "7.2"}, actor=scientist)
        alert = Alert.objects.get(kind=AlertKind.CRITICAL_RESULT)

        assert rows[0].flag_level == "critical_high"
        assert rows[0].alerted_at is not None
        assert alert.recipient_id == doctor.pk
        assert alert.severity == AlertSeverity.CRITICAL
        assert alert.is_open
        assert "Potassium" in alert.title
        assert "7.2" in alert.title
        # The doctor has to know they are holding an unchecked number.
        assert "not yet verified" in alert.body.lower()
        # And the test is not finished: nobody has stood behind it.
        assert request.results.first() is not None
        request.refresh_from_db()
        assert request.status == RequestStatus.RESULTED


def test_re_saving_the_same_critical_value_does_not_raise_a_second_alert(
    hospital, department, doctor, scientist, eucr, potassium
):
    """
    A doctor who has learned to dismiss a pile of alerts stops reading them.

    Re-entering the same critical result - a correction to another analyte, a
    browser retry - must not ring the bell again.
    """
    encounter = arrive(hospital, department)
    request = order_and_receive(hospital, encounter, eucr, doctor, scientist)

    with hospital.scope():
        results.enter(request=request, values={str(potassium.pk): "7.2"}, actor=scientist)
        results.enter(request=request, values={str(potassium.pk): "7.2"}, actor=scientist)

        assert Alert.objects.filter(kind=AlertKind.CRITICAL_RESULT).count() == 1


def test_a_normal_value_alerts_nobody(hospital, department, doctor, scientist, eucr, potassium):
    encounter = arrive(hospital, department)
    request = order_and_receive(hospital, encounter, eucr, doctor, scientist)

    with hospital.scope():
        rows = results.enter(request=request, values={str(potassium.pk): "4.2"}, actor=scientist)

        assert rows[0].alerted_at is None
        assert not Alert.objects.exists()


def test_only_the_recipient_can_acknowledge_an_alert(
    hospital, department, doctor, scientist, nurse, eucr, potassium
):
    """
    An alert acknowledged by somebody else records that the wrong person was
    told, which is the exact failure the acknowledgement rules out.
    """
    from apps.alerts import service as alerts

    encounter = arrive(hospital, department)
    request = order_and_receive(hospital, encounter, eucr, doctor, scientist)

    with hospital.scope():
        results.enter(request=request, values={str(potassium.pk): "7.2"}, actor=scientist)
        alert = Alert.objects.get(kind=AlertKind.CRITICAL_RESULT)

        with pytest.raises(alerts.AlertError):
            alerts.acknowledge(alert=alert, actor=nurse)

        alerts.acknowledge(alert=alert, actor=doctor, note="Seen, patient on insulin-dextrose.")
        alert.refresh_from_db()

    assert alert.acknowledged_at is not None
    assert alert.acknowledged_by_id == doctor.pk
    assert not alert.is_open


# --------------------------------------------------------------------------
# What state the test is in
# --------------------------------------------------------------------------


def test_a_half_entered_panel_stays_on_the_bench(
    hospital, department, doctor, scientist, eucr, potassium
):
    """
    Two analytes, one typed. Showing that to a supervisor as ready to check
    would invite the release of a report with a hole in it.
    """
    sodium = add_analyte(hospital, eucr, code="NA", name="Sodium", sort_order=2)
    encounter = arrive(hospital, department)
    request = order_and_receive(hospital, encounter, eucr, doctor, scientist)

    with hospital.scope():
        results.enter(request=request, values={str(potassium.pk): "4.2"}, actor=scientist)
        request.refresh_from_db()
        assert request.status == RequestStatus.IN_PROGRESS

        results.enter(request=request, values={str(sodium.pk): "138"}, actor=scientist)
        request.refresh_from_db()
        assert request.status == RequestStatus.RESULTED


def test_a_resulted_test_is_still_an_open_job(
    hospital, department, doctor, scientist, eucr, potassium
):
    encounter = arrive(hospital, department)
    request = order_and_receive(hospital, encounter, eucr, doctor, scientist)

    with hospital.scope():
        results.enter(request=request, values={str(potassium.pk): "4.2"}, actor=scientist)
        request.refresh_from_db()

    assert request.status == RequestStatus.RESULTED
    assert request.is_open


def test_results_cannot_be_entered_before_the_sample_is_at_the_laboratory(
    hospital, department, doctor, scientist, eucr, potassium
):
    encounter = arrive(hospital, department)
    with hospital.scope():
        ordering.draft(
            encounter=encounter,
            kind=OrderKind.LABORATORY,
            service=eucr.service,
            name=eucr.name,
            priority="routine",
            actor=doctor,
        )
        ordering.sign(encounter=encounter, actor=doctor)
        request = LabRequest.objects.select_related("patient", "panel").get(encounter=encounter)

        with pytest.raises(results.ResultError):
            results.enter(request=request, values={str(potassium.pk): "4.2"}, actor=scientist)


def test_a_letter_in_a_numeric_box_is_refused(
    hospital, department, doctor, scientist, eucr, potassium
):
    """
    A potassium of "high" would quietly drop that test out of every range
    check and every graph the patient has. Better to refuse the keystroke.
    """
    encounter = arrive(hospital, department)
    request = order_and_receive(hospital, encounter, eucr, doctor, scientist)

    with hospital.scope():
        with pytest.raises(results.ResultError):
            results.enter(request=request, values={str(potassium.pk): "high"}, actor=scientist)

        assert not Result.objects.exists()


# --------------------------------------------------------------------------
# Over HTTP
# --------------------------------------------------------------------------


def test_the_form_carries_the_band_for_this_patient(
    hospital, department, doctor, scientist, eucr, potassium, as_staff
):
    encounter = arrive(hospital, department)
    request = order_and_receive(hospital, encounter, eucr, doctor, scientist)

    client = as_staff(scientist, branch=hospital.main_branch, organisation=hospital.organisation)
    response = client.get(reverse("api:v1:lab-result-form", args=[request.pk]))

    assert response.status_code == 200
    body = response.json()
    assert body["may_enter"] is True
    assert body["panel_code"] == "EUCR"
    assert len(body["analytes"]) == 1
    assert "3.5" in body["analytes"][0]["range_label"]
    assert body["analytes"][0]["current"] == ""


def test_entering_results_over_http_returns_the_flags(
    hospital, department, doctor, scientist, eucr, potassium, as_staff
):
    encounter = arrive(hospital, department)
    request = order_and_receive(hospital, encounter, eucr, doctor, scientist)

    client = as_staff(scientist, branch=hospital.main_branch, organisation=hospital.organisation)
    response = client.post(
        reverse("api:v1:lab-result-enter", args=[request.pk]),
        {"values": {str(potassium.pk): "7.2"}},
        format="json",
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == RequestStatus.RESULTED
    assert body["results"][0]["flag_level"] == "critical_high"
    assert body["results"][0]["flag_marker"] == "HH"
    assert body["results"][0]["value"] == "7.2"
    assert body["results"][0]["alerted_at"] is not None


def test_a_nurse_cannot_enter_results(
    hospital, department, doctor, scientist, nurse, eucr, potassium, as_staff
):
    """
    Entering a result puts a name against a number a doctor will act on.
    A ward that could type them could close its own loop.
    """
    encounter = arrive(hospital, department)
    request = order_and_receive(hospital, encounter, eucr, doctor, scientist)

    client = as_staff(nurse, branch=hospital.main_branch, organisation=hospital.organisation)
    response = client.post(
        reverse("api:v1:lab-result-enter", args=[request.pk]),
        {"values": {str(potassium.pk): "4.2"}},
        format="json",
    )

    assert response.status_code == 403
    with hospital.scope():
        assert not Result.objects.exists()


def test_a_bad_value_answers_with_a_sentence_not_a_stack_trace(
    hospital, department, doctor, scientist, eucr, potassium, as_staff
):
    encounter = arrive(hospital, department)
    request = order_and_receive(hospital, encounter, eucr, doctor, scientist)

    client = as_staff(scientist, branch=hospital.main_branch, organisation=hospital.organisation)
    response = client.post(
        reverse("api:v1:lab-result-enter", args=[request.pk]),
        {"values": {str(potassium.pk): "high"}},
        format="json",
    )

    assert response.status_code == 400
    assert "not a number" in response.json()["detail"]


def test_my_alerts_lists_only_mine(
    hospital, department, doctor, scientist, nurse, eucr, potassium, as_staff
):
    encounter = arrive(hospital, department)
    request = order_and_receive(hospital, encounter, eucr, doctor, scientist)
    with hospital.scope():
        results.enter(request=request, values={str(potassium.pk): "7.2"}, actor=scientist)

    doctors_bell = as_staff(doctor, branch=hospital.main_branch, organisation=hospital.organisation)
    assert doctors_bell.get(reverse("api:v1:alerts")).json() != []

    nurses_bell = as_staff(nurse, branch=hospital.main_branch, organisation=hospital.organisation)
    assert nurses_bell.get(reverse("api:v1:alerts")).json() == []


def test_acknowledging_somebody_elses_alert_is_a_404(
    hospital, department, doctor, scientist, nurse, eucr, potassium, as_staff
):
    """
    404 rather than 403: whether a given alert exists is not something one
    member of staff needs to learn by probing another's.
    """
    encounter = arrive(hospital, department)
    request = order_and_receive(hospital, encounter, eucr, doctor, scientist)
    with hospital.scope():
        results.enter(request=request, values={str(potassium.pk): "7.2"}, actor=scientist)
        alert = Alert.objects.get(kind=AlertKind.CRITICAL_RESULT)

    nurses_client = as_staff(nurse, branch=hospital.main_branch, organisation=hospital.organisation)
    response = nurses_client.post(
        reverse("api:v1:alert-acknowledge", args=[alert.pk]), {}, format="json"
    )
    assert response.status_code == 404

    doctors_client = as_staff(
        doctor, branch=hospital.main_branch, organisation=hospital.organisation
    )
    response = doctors_client.post(
        reverse("api:v1:alert-acknowledge", args=[alert.pk]), {"note": "Seen."}, format="json"
    )
    assert response.status_code == 200
    assert response.json()["acknowledged_at"] is not None
