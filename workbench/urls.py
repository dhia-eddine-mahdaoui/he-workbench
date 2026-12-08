from django.conf import settings
from django.contrib.auth import views as auth_views
from django.urls import include, path
from django.views.generic import RedirectView
from wagtail.admin import urls as wagtail_admin_urls

from reports import api, comparison_views, identity, import_views, member_views, metadata_views, publication_views, views, workspace_views
from workbench import health

urlpatterns = [
    path("workspace/", workspace_views.workspace, name="workspace"),
    path("workspace/reports/<slug:report_id>/", workspace_views.report_overview, name="workspace-report"),
    path("healthz/", health.live, name="live"),
    path("readyz/", health.ready, name="ready"),
    path("accounts/login/", auth_views.LoginView.as_view(
        template_name="reports/login.html", extra_context={"oidc_enabled": settings.OIDC_ENABLED},
    ), name="login"),
    path("accounts/institution/", identity.institutional_login, name="institutional-login"),
    path("accounts/institution/callback/", identity.institutional_callback, name="institutional-callback"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("reports/<slug:report_id>/imports/", import_views.imports, name="imports"),
    path("reports/<slug:report_id>/imports/sources/<int:source_id>/", import_views.map_source, name="map-source"),
    path("reports/<slug:report_id>/imports/<int:job_id>/", import_views.import_job, name="import-job"),
    path("reports/<slug:report_id>/imports/<int:job_id>/retry/", import_views.retry_import, name="retry-import"),
    path("reports/<slug:report_id>/comparisons/", comparison_views.comparisons, name="comparisons"),
    path("reports/<slug:report_id>/metadata/tableau/", metadata_views.tableau_inventory, name="tableau-inventory"),
    path("reports/<slug:report_id>/metadata/tableau/<int:entry_id>/", metadata_views.tableau_entry, name="tableau-entry"),
    path("reports/<slug:report_id>/metadata/tableau/<int:entry_id>/review/", metadata_views.review_tableau_entry, name="review-tableau-entry"),
    path("reports/<slug:report_id>/reconcile/<slug:release_id>/", comparison_views.reconcile_report, name="reconcile"),
    path("reports/<slug:report_id>/compare/<slug:release_id>/", comparison_views.compare_candidate, name="compare-candidate"),
    path("reports/<slug:report_id>/comparisons/<int:comparison_id>/", comparison_views.comparison_detail, name="comparison"),
    path("reports/<slug:report_id>/comparisons/<int:comparison_id>/findings/<int:finding_id>/accept/", comparison_views.accept_finding, name="accept-finding"),
    path("cms/", include(wagtail_admin_urls)),
    path("reports/<slug:report_id>/releases/", publication_views.releases, name="releases"),
    path("reports/<slug:report_id>/releases/queue-source/", publication_views.queue_shared_release, name="queue-shared-release"),
    path("reports/<slug:report_id>/comparisons/<int:comparison_id>/publish/", publication_views.publish_release, name="publish"),
    path("reports/<slug:report_id>/releases/<slug:release_id>/rollback/", publication_views.rollback_release, name="rollback"),
    path("reports/<slug:report_id>/releases/<slug:release_id>/withdraw/", publication_views.withdraw_release, name="withdraw"),
    path("", RedirectView.as_view(pattern_name="demo-report")),
    path("reports/he-student-enrolments/", views.report_page, name="demo-report"),
    path("reports/he-student-enrolments/verification/", views.report_page, {"dashboard_view": "verification"}, name="demo-verification"),
    path("reports/he-student-enrolments/downloads/", views.report_page, {"dashboard_view": "downloads"}, name="demo-downloads"),
    path("reports/<slug:report_id>/workbook.xlsx", views.workbook_download, name="workbook"),
    path("reports/<slug:report_id>/query.m", views.query_download, name="query"),
    path("api/v1/imports/<int:job_id>", api.get_import, name="api-import"),
    path("api/v1/comparisons/<int:comparison_id>", api.get_comparison, name="api-comparison"),
    path("api/v1/comparisons/<int:comparison_id>/decisions", api.create_decision, name="api-decision"),
    path("api/v1/reports/<slug:report_id>/", include([
        path("imports", api.create_import, name="api-create-import"),
        path("comparisons", api.create_comparison, name="api-create-comparison"),
        path("publish", api.publish_release, name="api-publish"),
        path("rollback", api.rollback_release, name="api-rollback"),
        path("member/current.csv", member_views.member_csv, name="member-current-csv"),
        path("member/releases/<slug:release_id>/data.csv", member_views.member_csv, name="member-pinned-csv"),
        path("member/releases/<slug:release_id>/manifest.json", member_views.member_manifest, name="member-manifest"),
        path("member/releases/<slug:release_id>/package.zip", member_views.member_package, name="member-package"),
        path("member/sources/<int:source_id>/source.csv", member_views.member_source, name="member-source"),
        path("releases/<slug:release_id>/package.zip", member_views.public_package, name="public-package"),
        path("current.csv", views.current_csv, name="current-csv"),
        path("releases/<slug:release_id>/data.csv", views.pinned_csv, name="pinned-csv"),
        path("releases/<slug:release_id>/manifest.json", views.manifest, name="manifest"),
    ])),
]
