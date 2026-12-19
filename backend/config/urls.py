from django.urls import include, path, re_path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from apps.core.api.health import health, ready
from config.spa import spa

urlpatterns = [
    path("health/", health),
    path("ready/", ready),
    path("api/v1/", include("apps.core.api.urls")),
    path("api/v1/", include("apps.catalog.api.urls")),
    path("api/v1/", include("apps.inventory.api.urls")),
    path("api/v1/", include("apps.accounting.api.urls")),
    path("api/v1/", include("apps.sales.api.urls")),
    path("api/v1/", include("apps.purchasing.api.urls")),
    path("api/v1/", include("apps.manufacturing.api.urls")),
    path("api/v1/", include("apps.quality.api.urls")),
    path("api/v1/", include("apps.suppliers.api.urls")),
    path("api/v1/", include("apps.maintenance.api.urls")),
    path("api/v1/", include("apps.planning.api.urls")),
    path("api/v1/", include("apps.hr.api.urls")),
    path("api/v1/", include("apps.documents.api.urls")),
    path("api/v1/", include("apps.integration.api.urls")),
    path("api/v1/", include("apps.datajobs.api.urls")),
    path("api/v1/", include("apps.payroll.api.urls")),
    path("api/v1/", include("apps.reports.api.urls")),
    path("api/v1/", include("apps.customers.api.urls")),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
    re_path(r"^(?!api/|health|ready|static/)(?P<path>.*)$", spa),
]
