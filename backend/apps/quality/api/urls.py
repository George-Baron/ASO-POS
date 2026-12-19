from django.urls import path

from . import views as v

urlpatterns = [
    path("quality/plans/", v.PlansView.as_view()), path("quality/plans/<int:pk>/", v.PlanDetailView.as_view()),
    path("quality/inspections/", v.InspectionsView.as_view()), path("quality/inspections/<int:pk>/result/", v.InspectionResultView.as_view()),
    path("quality/ncrs/", v.NcrsView.as_view()), path("quality/ncrs/<int:pk>/close/", v.NcrCloseView.as_view()),
    path("quality/ncrs/<int:pk>/actions/", v.NcrActionsView.as_view()), path("quality/actions/<int:pk>/<str:step>/", v.ActionStepView.as_view()),
]
