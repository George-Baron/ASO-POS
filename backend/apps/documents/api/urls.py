from django.urls import path

from . import views as v

urlpatterns = [
    path("documents/", v.DocumentsView.as_view()), path("documents/retention/", v.RetentionView.as_view()),
    path("documents/<int:pk>/", v.DocumentDetailView.as_view()), path("documents/<int:pk>/download/", v.DocumentDownloadView.as_view()),
]
