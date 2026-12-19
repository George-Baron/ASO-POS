from django.urls import path

from . import views as v

urlpatterns = [
    path("maintenance/work-orders/", v.WorkOrdersView.as_view()), path("maintenance/work-orders/<int:pk>/<str:step>/", v.WorkOrderStepView.as_view()),
    path("maintenance/schedules/", v.SchedulesView.as_view()), path("maintenance/schedules/generate-due/", v.GenerateDueView.as_view()),
]
