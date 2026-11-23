"""Alert routes, mounted under /api/v1/."""

from __future__ import annotations

from django.urls import path

from . import views

urlpatterns = [
    path("alerts/", views.MyAlertsView.as_view(), name="alerts"),
    path(
        "alerts/<uuid:pk>/acknowledge/",
        views.AcknowledgeAlertView.as_view(),
        name="alert-acknowledge",
    ),
]
