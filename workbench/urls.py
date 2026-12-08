from django.urls import include, path
from django.views.generic import RedirectView

from reports import views

urlpatterns = [
    path("", RedirectView.as_view(pattern_name="demo-report")),
    path("reports/he-student-enrolments/", views.report_page, name="demo-report"),
    path("reports/<slug:report_id>/workbook.xlsx", views.workbook_download, name="workbook"),
    path("reports/<slug:report_id>/query.m", views.query_download, name="query"),
    path("api/v1/reports/<slug:report_id>/", include([
        path("current.csv", views.current_csv, name="current-csv"),
        path("releases/<slug:release_id>/data.csv", views.pinned_csv, name="pinned-csv"),
        path("releases/<slug:release_id>/manifest.json", views.manifest, name="manifest"),
    ])),
]
