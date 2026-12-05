"""
Releasing a report, and replacing a number on one that was released.

The cases here are the ones that would hurt somebody if they regressed:

* a supervisor cannot release results they typed themselves, while there is
  anybody else at that branch who could have checked them;
* where there is nobody else, they can - and the report says so afterwards;
* a supervisor at another branch does not count as that somebody;
* an amendment keeps the superseded value, its band and its reason, and
  never overwrites;
* an amendment tells the ordering doctor whatever the new value is, because
  they may have prescribed against the old one;
* releasing finishes the doctor's order, and a report with a gap in it is
  not released at all.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.alerts.models import Alert, AlertKind, AlertSeverity
from apps.catalogue.models import Service, ServiceCategory
from apps.core.models import Department
from apps.journey.models import Encounter
from apps.laboratory import catalogue, results, verification, worklist
from apps.laboratory.models import (
    Analyte,
    LabPanel,
    LabRequest,
    ReferenceRange,
    RequestStatus,
    Result,
    ResultVersion,
    Specimen,
    ValueType,
)
from apps.orders import service as ordering
from apps.orders.models import OrderKind, OrderStatus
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
def supervisor(hospital):
    """The only supervisor at the main branch, unless a test adds another."""
    return hospital.staff("lab_supervisor", first_name="Grace", last_name="Adeyemi")


@pytest.fixture
def second_supervisor(hospital):
    return hospital.staff("lab_supervisor", first_name="Musa", last_name="Danjuma")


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


def resulted(hospital, department, panel, doctor, scientist, analyte, value="4.2") -> LabRequest:
    """A request with every number typed, sitting at RESULTED and nobody's but a supervisor's."""
    encounter = arrive(hospital, department)
    request = order_and_receive(hospital, encounter, panel, doctor, scientist)
    with hospital.scope():
        results.enter(request=request, values={str(analyte.pk): value}, actor=scientist)
        request.refresh_from_db()
    return request


# --------------------------------------------------------------------------
# Releasing
# --------------------------------------------------------------------------


def test_a_supervisor_releases_what_the_bench_entered(
    hospital, department, doctor, scientist, supervisor, eucr, potassium
):
    request = resulted(hospital, department, eucr, doctor, scientist, potassium)
    assert request.status == RequestStatus.RESULTED

    with hospital.scope():
        verification.verify(request=request, actor=supervisor, note="Checked against the run.")
        request.refresh_from_db()

        assert request.status == RequestStatus.VERIFIED
        assert request.verified_by_id == supervisor.pk
        assert request.verified_at is not None
        assert request.verification_note == "Checked against the run."
        # Nothing unusual about this release.
        assert request.self_verified is False
        assert request.self_verified_reason == ""
        # And the doctor's order is finished, not merely being done.
        request.order.refresh_from_db()
        assert request.order.status == OrderStatus.COMPLETED


def test_a_released_report_leaves_the_open_worklist(
    hospital, department, doctor, scientist, supervisor, eucr, potassium
):
    """
    The point of the split between RESULTED and VERIFIED.

    While it is resulted it is in its own lane and still counts as open
    work; once released it is off every list, because nobody is waiting.
    """
    request = resulted(hospital, department, eucr, doctor, scientist, potassium)

    with hospital.scope():
        waiting = worklist.awaiting_verification(hospital.main_branch.pk)
        assert [row.pk for row in waiting] == [request.pk]
        assert worklist.counts(hospital.main_branch.pk)["awaiting_verification"] == 1
        # Not on the bench: the bench has finished with it.
        assert worklist.in_laboratory(hospital.main_branch.pk) == []

        verification.verify(request=request, actor=supervisor)

        assert worklist.awaiting_verification(hospital.main_branch.pk) == []
        assert worklist.counts(hospital.main_branch.pk)["awaiting_verification"] == 0


def test_releasing_the_same_report_twice_is_refused(
    hospital, department, doctor, scientist, supervisor, eucr, potassium
):
    request = resulted(hospital, department, eucr, doctor, scientist, potassium)

    with hospital.scope():
        verification.verify(request=request, actor=supervisor)
        request.refresh_from_db()
        with pytest.raises(verification.VerificationError, match="already been released"):
            verification.verify(request=request, actor=supervisor)


def test_a_report_the_bench_has_not_finished_is_not_released(
    hospital, department, doctor, scientist, supervisor, eucr, potassium
):
    """Half a panel. The request never reaches RESULTED, so there is nothing to check."""
    add_analyte(hospital, eucr, code="NA", name="Sodium", unit="mmol/L")
    request = resulted(hospital, department, eucr, doctor, scientist, potassium)

    assert request.status == RequestStatus.IN_PROGRESS
    with hospital.scope(), pytest.raises(verification.VerificationError, match="no results"):
        verification.verify(request=request, actor=supervisor)


def test_an_analyte_added_after_the_bench_finished_stops_the_release(
    hospital, department, doctor, scientist, supervisor, eucr, potassium
):
    """
    The gap that could otherwise be released silently.

    The supervisor widened the panel while the report sat waiting. It is now
    incomplete, and a release would put out a sodium-shaped hole with nothing
    saying so.
    """
    request = resulted(hospital, department, eucr, doctor, scientist, potassium)
    add_analyte(hospital, eucr, code="NA", name="Sodium", unit="mmol/L")

    with hospital.scope():
        with pytest.raises(verification.VerificationError, match="Sodium"):
            verification.verify(request=request, actor=supervisor)
        request.refresh_from_db()
        assert request.status == RequestStatus.RESULTED


# --------------------------------------------------------------------------
# Checking your own work
# --------------------------------------------------------------------------


def test_a_supervisor_cannot_release_results_they_entered_themselves(
    hospital, department, doctor, supervisor, second_supervisor, eucr, potassium
):
    """The oldest control in a laboratory, and there is somebody else to ask."""
    request = resulted(hospital, department, eucr, doctor, supervisor, potassium)

    with hospital.scope():
        with pytest.raises(verification.SelfVerificationRefused) as refused:
            verification.verify(request=request, actor=supervisor)

        assert refused.value.override_available is False
        assert "Another supervisor" in str(refused.value)
        request.refresh_from_db()
        assert request.status == RequestStatus.RESULTED


def test_the_override_is_refused_while_a_second_supervisor_exists(
    hospital, department, doctor, supervisor, second_supervisor, eucr, potassium
):
    """
    Asking for the override is not the same as having it.

    A screen that sent the flag anyway, or a client written against the API
    directly, must get the same answer as one that did not ask.
    """
    request = resulted(hospital, department, eucr, doctor, supervisor, potassium)

    with hospital.scope():
        with pytest.raises(verification.SelfVerificationRefused):
            verification.verify(request=request, actor=supervisor, allow_self=True)
        request.refresh_from_db()
        assert request.status == RequestStatus.RESULTED


def test_the_only_supervisor_may_release_their_own_work_and_it_is_recorded(
    hospital, department, doctor, supervisor, eucr, potassium
):
    """
    A one-supervisor laboratory at two in the morning.

    Refused first - so nobody does it by accident - then allowed when asked
    again deliberately, with the fact recorded on the report rather than
    only in the log.
    """
    request = resulted(hospital, department, eucr, doctor, supervisor, potassium)

    with hospital.scope():
        with pytest.raises(verification.SelfVerificationRefused) as refused:
            verification.verify(request=request, actor=supervisor)
        assert refused.value.override_available is True

        verification.verify(request=request, actor=supervisor, allow_self=True)
        request.refresh_from_db()

        assert request.status == RequestStatus.VERIFIED
        assert request.verified_by_id == supervisor.pk
        assert request.self_verified is True
        assert request.self_verified_reason == verification.SINGLE_HANDED


def test_a_supervisor_at_another_branch_is_not_a_second_pair_of_eyes(
    hospital, department, doctor, supervisor, eucr, potassium
):
    """
    Forty kilometres away is not standing at the next bench.

    If that colleague counted, the override would be unavailable exactly
    where a small hospital needs it, and the report would either never be
    released or be released under somebody else's login.
    """
    hospital.staff(
        "lab_supervisor",
        branch=hospital.second_branch,
        first_name="Ngozi",
        last_name="Okafor",
    )
    request = resulted(hospital, department, eucr, doctor, supervisor, potassium)

    with hospital.scope():
        with pytest.raises(verification.SelfVerificationRefused) as refused:
            verification.verify(request=request, actor=supervisor)
        assert refused.value.override_available is True


def test_a_group_manager_who_can_see_every_branch_does_count(
    hospital, department, doctor, supervisor, eucr, potassium
):
    """
    The owner role holds both lab.result.verify and branch.view_all.

    Somebody who can open any branch's reports can check this one, wherever
    they happen to be sitting, so there is no override to offer.
    """
    hospital.staff(
        "owner",
        branch=hospital.second_branch,
        first_name="Adebayo",
        last_name="Oyelaran",
    )
    request = resulted(hospital, department, eucr, doctor, supervisor, potassium)

    with hospital.scope():
        with pytest.raises(verification.SelfVerificationRefused) as refused:
            verification.verify(request=request, actor=supervisor)
        assert refused.value.override_available is False


def test_a_scientist_who_entered_it_does_not_block_a_supervisor(
    hospital, department, doctor, scientist, supervisor, eucr, potassium
):
    """The ordinary case: different people, no question to ask."""
    request = resulted(hospital, department, eucr, doctor, scientist, potassium)

    with hospital.scope():
        assert verification.entered_by_actor(request, supervisor) is False
        verification.verify(request=request, actor=supervisor)
        request.refresh_from_db()
        assert request.status == RequestStatus.VERIFIED


# --------------------------------------------------------------------------
# Amending
# --------------------------------------------------------------------------


def released(hospital, department, doctor, scientist, supervisor, panel, analyte, value="4.2"):
    request = resulted(hospital, department, panel, doctor, scientist, analyte, value=value)
    with hospital.scope():
        verification.verify(request=request, actor=supervisor)
        request.refresh_from_db()
    return request


def test_an_amendment_keeps_what_the_number_used_to_say(
    hospital, department, doctor, scientist, supervisor, eucr, potassium
):
    """
    The whole reason this table exists.

    Somebody read 4.2 and may have written something down. The record has to
    carry both numbers and the sentence that explains the change.
    """
    request = released(hospital, department, doctor, scientist, supervisor, eucr, potassium)

    with hospital.scope():
        changed = verification.amend(
            request=request,
            values={str(potassium.pk): "5.4"},
            reason="Run on the wrong dilution; repeated.",
            actor=supervisor,
        )

        assert len(changed) == 1
        row = Result.objects.get(request=request, analyte=potassium)
        assert row.printed_value() == "5.4"
        assert row.flag_level == "high"
        assert row.version == 2

        history = list(ResultVersion.objects.filter(result=row))
        assert len(history) == 1
        kept = history[0]
        assert kept.version == 1
        assert kept.printed_value() == "4.2"
        assert kept.flag_level == "normal"
        # The band travelled with the version, not just the value.
        assert kept.range_low == Decimal("3.5000")
        assert kept.range_high == Decimal("5.1000")
        assert kept.reason == "Run on the wrong dilution; repeated."
        assert kept.superseded_by_id == supervisor.pk
        assert kept.entered_by_id == scientist.pk
        # Who had released the value being replaced.
        assert kept.verified_by_id == supervisor.pk

        request.refresh_from_db()
        assert request.status == RequestStatus.VERIFIED
        assert request.amendment_count == 1


def test_an_amendment_tells_the_doctor_even_when_the_new_value_is_normal(
    hospital, department, doctor, scientist, supervisor, eucr, potassium
):
    """
    A correction downwards is still a correction.

    The doctor may have prescribed against the old number, so the reason to
    tell them is the change, not the flag.
    """
    request = released(
        hospital, department, doctor, scientist, supervisor, eucr, potassium, value="6.8"
    )

    with hospital.scope():
        verification.amend(
            request=request,
            values={str(potassium.pk): "4.4"},
            reason="Haemolysed sample; repeated on a fresh tube.",
            actor=supervisor,
        )

        alert = Alert.objects.get(kind=AlertKind.RESULT_AMENDED)
        assert alert.recipient_id == doctor.pk
        assert alert.severity == AlertSeverity.WARNING
        assert "4.4" in alert.title
        assert "Was 6.8" in alert.body
        assert "Haemolysed" in alert.body
        assert alert.acknowledged_at is None


def test_an_amendment_to_a_critical_value_is_a_critical_alert(
    hospital, department, doctor, scientist, supervisor, eucr, potassium
):
    request = released(hospital, department, doctor, scientist, supervisor, eucr, potassium)

    with hospital.scope():
        verification.amend(
            request=request,
            values={str(potassium.pk): "7.1"},
            reason="Transposed from the analyser printout.",
            actor=supervisor,
        )

        alert = Alert.objects.get(kind=AlertKind.RESULT_AMENDED)
        assert alert.severity == AlertSeverity.CRITICAL
        row = Result.objects.get(request=request, analyte=potassium)
        assert row.flag_level == "critical_high"
        assert row.flag_marker == "HH"
        # The new number has been phoned through in its own right.
        assert row.alerted_at is not None


def test_a_second_amendment_restates_the_one_open_alert(
    hospital, department, doctor, scientist, supervisor, eucr, potassium
):
    """
    Two corrections before the doctor looks at either.

    One row, because a pile gets dismissed - but saying the current value,
    because the first amendment is no longer true either.
    """
    request = released(hospital, department, doctor, scientist, supervisor, eucr, potassium)

    with hospital.scope():
        verification.amend(
            request=request,
            values={str(potassium.pk): "5.4"},
            reason="Wrong dilution.",
            actor=supervisor,
        )
        request.refresh_from_db()
        verification.amend(
            request=request,
            values={str(potassium.pk): "4.9"},
            reason="Confirmed on a repeat run.",
            actor=supervisor,
        )

        alerts = list(Alert.objects.filter(kind=AlertKind.RESULT_AMENDED))
        assert len(alerts) == 1
        assert "4.9" in alerts[0].title
        assert "Was 5.4" in alerts[0].body

        row = Result.objects.get(request=request, analyte=potassium)
        assert row.version == 3
        assert [kept.printed_value() for kept in row.versions.all()] == ["4.2", "5.4"]

        request.refresh_from_db()
        assert request.amendment_count == 2


def test_an_amendment_needs_a_reason(
    hospital, department, doctor, scientist, supervisor, eucr, potassium
):
    """An amendment with no reason is an edit, which is what this forbids."""
    request = released(hospital, department, doctor, scientist, supervisor, eucr, potassium)

    with hospital.scope():
        with pytest.raises(verification.VerificationError, match="what is being corrected"):
            verification.amend(
                request=request,
                values={str(potassium.pk): "5.4"},
                reason="   ",
                actor=supervisor,
            )
        assert ResultVersion.objects.count() == 0


def test_resubmitting_the_same_value_is_not_an_amendment(
    hospital, department, doctor, scientist, supervisor, eucr, potassium
):
    """A history full of "4.2 became 4.2" is a history nobody reads."""
    request = released(hospital, department, doctor, scientist, supervisor, eucr, potassium)

    with hospital.scope():
        with pytest.raises(verification.VerificationError, match="already on the report"):
            verification.amend(
                request=request,
                values={str(potassium.pk): "4.2000"},
                reason="Looked at it again.",
                actor=supervisor,
            )
        assert ResultVersion.objects.count() == 0
        request.refresh_from_db()
        assert request.amendment_count == 0


def test_only_a_released_report_can_be_amended(
    hospital, department, doctor, scientist, supervisor, eucr, potassium
):
    """Before release, correcting a number you just typed is ordinary work."""
    request = resulted(hospital, department, eucr, doctor, scientist, potassium)

    with hospital.scope():
        with pytest.raises(verification.VerificationError, match="Only a released report"):
            verification.amend(
                request=request,
                values={str(potassium.pk): "5.4"},
                reason="Changed my mind.",
                actor=supervisor,
            )
        # ...and that ordinary work still overwrites in place.
        results.enter(request=request, values={str(potassium.pk): "5.4"}, actor=scientist)
        assert ResultVersion.objects.count() == 0


def test_entering_results_on_a_released_report_is_refused(
    hospital, department, doctor, scientist, supervisor, eucr, potassium
):
    """The other side of the same boundary: the bench cannot quietly retype one."""
    request = released(hospital, department, doctor, scientist, supervisor, eucr, potassium)

    with hospital.scope(), pytest.raises(results.ResultError, match="amendment"):
        results.enter(request=request, values={str(potassium.pk): "5.4"}, actor=scientist)


def test_an_amendment_is_judged_against_the_catalogue_as_it_stands(
    hospital, department, doctor, scientist, supervisor, eucr, potassium
):
    """
    A fresh judgement, not the old one.

    The band was narrowed after the first release. The replacement value is
    a new measurement being judged today, so it uses today's band - while
    the version that was kept still carries the band it was judged against.
    """
    request = released(hospital, department, doctor, scientist, supervisor, eucr, potassium)

    with hospital.scope():
        band = ReferenceRange.objects.get(analyte=potassium)
        band.high = "4.5"
        catalogue.save_range(band)

        verification.amend(
            request=request,
            values={str(potassium.pk): "4.8"},
            reason="Repeated after the analyser was recalibrated.",
            actor=supervisor,
        )

        row = Result.objects.get(request=request, analyte=potassium)
        assert row.flag_level == "high"
        assert row.range_high == Decimal("4.5000")

        kept = row.versions.get(version=1)
        assert kept.flag_level == "normal"
        assert kept.range_high == Decimal("5.1000")


# --------------------------------------------------------------------------
# Over HTTP
# --------------------------------------------------------------------------


def test_the_form_tells_a_supervisor_they_may_release_it(
    hospital, department, doctor, scientist, supervisor, eucr, potassium, as_staff
):
    request = resulted(hospital, department, eucr, doctor, scientist, potassium)
    client = as_staff(supervisor, branch=hospital.main_branch, organisation=hospital.organisation)

    response = client.get(reverse("api:v1:lab-result-form", args=[request.pk]))

    assert response.status_code == 200
    body = response.json()
    assert body["may_verify"] is True
    assert body["may_amend"] is False
    assert body["self_verification"]["blocked"] is False
    assert body["verification"]["verified_at"] is None


def test_the_form_warns_a_supervisor_about_their_own_work_before_they_press_it(
    hospital, department, doctor, supervisor, eucr, potassium, as_staff
):
    request = resulted(hospital, department, eucr, doctor, supervisor, potassium)
    client = as_staff(supervisor, branch=hospital.main_branch, organisation=hospital.organisation)

    body = client.get(reverse("api:v1:lab-result-form", args=[request.pk])).json()

    assert body["may_verify"] is True
    assert body["self_verification"]["blocked"] is True
    assert body["self_verification"]["override_available"] is True
    assert "no other supervisor" in body["self_verification"]["message"]


def test_releasing_over_http_answers_with_the_released_form(
    hospital, department, doctor, scientist, supervisor, eucr, potassium, as_staff
):
    request = resulted(hospital, department, eucr, doctor, scientist, potassium)
    client = as_staff(supervisor, branch=hospital.main_branch, organisation=hospital.organisation)

    response = client.post(
        reverse("api:v1:lab-result-verify", args=[request.pk]),
        {"note": "Agrees with the run."},
        format="json",
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == RequestStatus.VERIFIED
    assert body["may_verify"] is False
    assert body["may_amend"] is True
    assert body["verification"]["verified_by_name"] == "Grace Adeyemi"
    assert body["verification"]["self_verified"] is False


def test_a_self_release_is_409_with_the_offer_in_the_body(
    hospital, department, doctor, supervisor, eucr, potassium, as_staff
):
    """
    409 rather than 400: nothing the caller sent is wrong, and the screen has
    something to offer rather than something to correct.
    """
    request = resulted(hospital, department, eucr, doctor, supervisor, potassium)
    client = as_staff(supervisor, branch=hospital.main_branch, organisation=hospital.organisation)

    refused = client.post(reverse("api:v1:lab-result-verify", args=[request.pk]), {}, format="json")

    assert refused.status_code == 409
    assert refused.json()["override_available"] is True

    accepted = client.post(
        reverse("api:v1:lab-result-verify", args=[request.pk]),
        {"release_without_second_check": True},
        format="json",
    )

    assert accepted.status_code == 200
    body = accepted.json()
    assert body["status"] == RequestStatus.VERIFIED
    assert body["verification"]["self_verified"] is True
    assert body["verification"]["self_verified_reason"] == verification.SINGLE_HANDED


def test_a_scientist_cannot_release_or_amend_a_report(
    hospital, department, doctor, scientist, supervisor, eucr, potassium, as_staff
):
    """
    Entering is not releasing.

    A scientist may type a potassium all day and may not be the person who
    says the hospital stands behind it.
    """
    request = resulted(hospital, department, eucr, doctor, scientist, potassium)
    client = as_staff(scientist, branch=hospital.main_branch, organisation=hospital.organisation)

    assert (
        client.post(
            reverse("api:v1:lab-result-verify", args=[request.pk]), {}, format="json"
        ).status_code
        == 403
    )
    assert (
        client.post(
            reverse("api:v1:lab-result-amend", args=[request.pk]),
            {"values": {str(potassium.pk): "5.4"}, "reason": "Because."},
            format="json",
        ).status_code
        == 403
    )


def test_amending_over_http_shows_the_old_value_on_the_result(
    hospital, department, doctor, scientist, supervisor, eucr, potassium, as_staff
):
    request = released(hospital, department, doctor, scientist, supervisor, eucr, potassium)
    client = as_staff(supervisor, branch=hospital.main_branch, organisation=hospital.organisation)

    response = client.post(
        reverse("api:v1:lab-result-amend", args=[request.pk]),
        {"values": {str(potassium.pk): "5.4"}, "reason": "Wrong dilution; repeated."},
        format="json",
    )

    assert response.status_code == 200
    body = response.json()
    assert body["verification"]["amendment_count"] == 1
    row = next(item for item in body["results"] if item["analyte"] == str(potassium.pk))
    assert row["value"] == "5.4"
    assert row["version"] == 2
    assert len(row["history"]) == 1
    assert row["history"][0]["value"] == "4.2"
    assert row["history"][0]["reason"] == "Wrong dilution; repeated."
    assert row["history"][0]["superseded_by_name"] == "Grace Adeyemi"


def test_an_amendment_with_an_unreadable_number_is_refused_over_http(
    hospital, department, doctor, scientist, supervisor, eucr, potassium, as_staff
):
    """The entry rules are the amendment rules. "elevated" is not a potassium."""
    request = released(hospital, department, doctor, scientist, supervisor, eucr, potassium)
    client = as_staff(supervisor, branch=hospital.main_branch, organisation=hospital.organisation)

    response = client.post(
        reverse("api:v1:lab-result-amend", args=[request.pk]),
        {"values": {str(potassium.pk): "elevated"}, "reason": "Typed it wrong."},
        format="json",
    )

    assert response.status_code == 400
    assert "not a number" in response.json()["detail"]
    with hospital.scope():
        assert ResultVersion.objects.count() == 0
