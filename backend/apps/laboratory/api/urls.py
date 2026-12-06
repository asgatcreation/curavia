"""Laboratory routes, mounted under /api/v1/: the catalogue, the worklist, results."""

from __future__ import annotations

from django.urls import path

from . import result_views, views, worklist_views

urlpatterns = [
    path("lab/panels/", views.PanelListView.as_view(), name="lab-panels"),
    path("lab/panels/<uuid:pk>/", views.PanelDetailView.as_view(), name="lab-panel-detail"),
    path(
        "lab/panels/<uuid:pk>/analytes/",
        views.AnalyteListView.as_view(),
        name="lab-panel-analytes",
    ),
    path("lab/analytes/<uuid:pk>/", views.AnalyteDetailView.as_view(), name="lab-analyte-detail"),
    # Which range a patient of this age and sex would be judged against, and
    # what a value would be flagged as. See the views module docstring.
    path(
        "lab/analytes/<uuid:pk>/preview/",
        views.AnalytePreviewView.as_view(),
        name="lab-analyte-preview",
    ),
    path(
        "lab/analytes/<uuid:pk>/ranges/",
        views.RangeListView.as_view(),
        name="lab-analyte-ranges",
    ),
    path("lab/ranges/<uuid:pk>/", views.RangeDetailView.as_view(), name="lab-range-detail"),
    # ---------------------------------------------------------- the worklist
    path("lab/worklist/", worklist_views.WorklistView.as_view(), name="lab-worklist"),
    path(
        "lab/worklist/patient/<uuid:patient_id>/tubes/",
        worklist_views.CollectionPlanView.as_view(),
        name="lab-collection-plan",
    ),
    path("lab/collect/", worklist_views.CollectView.as_view(), name="lab-collect"),
    path(
        "lab/requests/<uuid:pk>/cancel/",
        worklist_views.RequestCancelView.as_view(),
        name="lab-request-cancel",
    ),
    path(
        "lab/samples/<uuid:pk>/receive/",
        worklist_views.SampleReceiveView.as_view(),
        name="lab-sample-receive",
    ),
    path(
        "lab/samples/<uuid:pk>/reject/",
        worklist_views.SampleRejectView.as_view(),
        name="lab-sample-reject",
    ),
    # Labels are PDFs. See apps.laboratory.labels for why.
    path(
        "lab/samples/<uuid:pk>/label.pdf",
        worklist_views.SampleLabelView.as_view(),
        name="lab-sample-label",
    ),
    path(
        "lab/labels.pdf",
        worklist_views.SampleLabelSheetView.as_view(),
        name="lab-label-sheet",
    ),
    # ------------------------------------------------------------- results
    # The form and the save share a path: one test's results are one thing,
    # read and written at the same URL.
    path(
        "lab/requests/<uuid:pk>/results/",
        result_views.ResultFormView.as_view(),
        name="lab-result-form",
    ),
    path(
        "lab/requests/<uuid:pk>/results/enter/",
        result_views.EnterResultsView.as_view(),
        name="lab-result-enter",
    ),
    # Releasing a report, and replacing a number on a released one. Separate
    # routes rather than a status field on the enter call: these are
    # different acts by a different person, and a PATCH that could set
    # "verified" would make releasing a report look like editing a record.
    path(
        "lab/requests/<uuid:pk>/results/verify/",
        result_views.VerifyResultsView.as_view(),
        name="lab-result-verify",
    ),
    path(
        "lab/requests/<uuid:pk>/results/amend/",
        result_views.AmendResultsView.as_view(),
        name="lab-result-amend",
    ),
    # The report as paper. A GET at a .pdf path for the same reason the label
    # routes are: a browser opens it in a tab and the print dialogue is the
    # operating system's.
    path(
        "lab/requests/<uuid:pk>/report.pdf",
        result_views.ResultReportView.as_view(),
        name="lab-result-report",
    ),
    path(
        "lab/patients/<uuid:pk>/results/",
        result_views.PatientResultsView.as_view(),
        name="lab-patient-results",
    ),
]
