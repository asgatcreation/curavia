"""
Things a named person has to see, and say they have seen.

This is deliberately not a notification feed. A feed is a list you scroll
past; these are the handful of events where somebody being told is part of
the clinical safety of the thing, and so:

* **An alert is addressed to a person, not a role.** "The laboratory" cannot
  acknowledge a critical potassium. A queue that belongs to everybody
  belongs to nobody at three in the morning.

* **An alert is never deleted.** It is acknowledged, with a time and a name
  against it, or it stays open. The same rule as a nursing task, for the
  same reason: a list that can be tidied away gets tidied away on exactly
  the shift where that matters most.

* **An unacknowledged alert is not repeated.** Entering the same critical
  result twice, or a browser retrying, must not turn one potassium into six
  rows — a doctor who has learned to dismiss a pile stops reading it. The
  partial unique index below is what enforces that, in the database rather
  than in a check the next caller can forget.

* **Raising one never breaks the caller.** A result still saves if Redis is
  down and nothing can be pushed; the row is the alert, and the websocket is
  only how it arrives sooner. See ``service.raise_alert``.

The model is generic because the critical result is the first of these, not
the only one: 7f's interaction and allergy stops, milestone 8's waiver
approvals and the ward escalations all address a named person and all need
an acknowledgement. They differ in ``kind`` and in nothing else.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.core.models import BranchScoped


class AlertKind(models.TextChoices):
    """
    What happened. One value per thing that can address a person.

    Kept to what exists: a kind nobody raises is a kind whose screen nobody
    has tested.
    """

    CRITICAL_RESULT = "critical_result", _("Critical laboratory result")
    #: A released report whose numbers have since changed. Raised whatever
    #: the new value is, critical or not: the reason to tell the doctor is
    #: that they may have acted on what it said before, and a creatinine
    #: that has come back from 180 to 95 changes a dose just as much.
    RESULT_AMENDED = "result_amended", _("Laboratory result amended")


class AlertSeverity(models.TextChoices):
    """
    How hard the screen should press.

    ``CRITICAL`` is reserved for things that are unsafe to see late. If
    everything is critical, the word has no content, so adding a kind at this
    level is a decision to be argued rather than a default.
    """

    CRITICAL = "critical", _("Critical")
    WARNING = "warning", _("Warning")
    INFO = "info", _("For information")


class Alert(BranchScoped):
    """
    One thing one person has to acknowledge.

    ``subject_type`` / ``subject_id`` point at whatever raised it, in the
    same shape the audit log uses, rather than through a generic foreign
    key. A string pair survives the subject being in another app and keeps
    this table out of everybody else's migrations, and nothing here needs to
    join across it — the screen follows the ``kind`` to the right route.
    """

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="alerts",
        help_text=_("The person who has to see this."),
    )
    kind = models.CharField(max_length=32, choices=AlertKind, db_index=True)
    severity = models.CharField(
        max_length=10, choices=AlertSeverity, default=AlertSeverity.WARNING, db_index=True
    )

    #: One line, already written for a person. The screen does not compose
    #: these from parts: a half-rendered alert is worse than a blunt one.
    title = models.CharField(max_length=160)
    body = models.CharField(max_length=400, blank=True)

    patient = models.ForeignKey(
        "patients.Patient",
        on_delete=models.CASCADE,
        related_name="alerts",
        null=True,
        blank=True,
    )
    subject_type = models.CharField(max_length=60, blank=True)
    subject_id = models.UUIDField(null=True, blank=True)

    #: Where the screen should take the recipient. Relative, because an
    #: absolute URL baked in at raise time outlives the host it named.
    route = models.CharField(max_length=200, blank=True)

    acknowledged_at = models.DateTimeField(null=True, blank=True, db_index=True)
    acknowledged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="alerts_acknowledged",
        null=True,
        blank=True,
    )
    acknowledgement_note = models.CharField(max_length=300, blank=True)

    class Meta(BranchScoped.Meta):
        verbose_name = _("alert")
        verbose_name_plural = _("alerts")
        ordering = ("acknowledged_at", "-created_at")
        indexes = [
            # The one query the bell makes: my open alerts, worst first.
            models.Index(
                fields=["recipient", "acknowledged_at", "-created_at"],
                name="alert_recipient_open_idx",
            ),
        ]
        constraints = [
            # One open alert per person per subject. Partial, so the same
            # subject can legitimately raise a second alert once the first
            # has been dealt with — an amended result that is critical again
            # is news, where a retry of the same one is not.
            models.UniqueConstraint(
                fields=["recipient", "kind", "subject_id"],
                condition=models.Q(acknowledged_at__isnull=True),
                name="alert_one_open_per_subject",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.get_kind_display()} for {self.recipient_id}"

    @property
    def is_open(self) -> bool:
        return self.acknowledged_at is None
