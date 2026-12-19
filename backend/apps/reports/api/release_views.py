from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api.lite import company_of
from apps.reports.selectors import release


class ReleaseCheckView(APIView):
    @extend_schema(operation_id="release_check", parameters=[OpenApiParameter("company", int, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company", ""), "reports.release.view", any_branch=True)
        items = release.checks(c.pk)
        return Response({"items": items, **release.summary(items)})
