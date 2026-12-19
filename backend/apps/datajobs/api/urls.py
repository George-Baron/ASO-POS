from django.urls import path

from . import views as v

urlpatterns = [
    path("datajobs/imports/", v.ImportsView.as_view()), path("datajobs/imports/<int:pk>/errors/", v.ImportErrorsView.as_view()),
    path("datajobs/template/", v.TemplateView.as_view()), path("datajobs/export/", v.ExportView.as_view()),
]
