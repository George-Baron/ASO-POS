from django.urls import path

from . import views as v

urlpatterns = [
    path("suppliers/profiles/", v.ProfilesView.as_view()), path("suppliers/profiles/<int:pk>/", v.ProfileDetailView.as_view()),
    path("suppliers/profiles/<int:pk>/documents/", v.ProfileDocsView.as_view()), path("suppliers/profiles/<int:pk>/contracts/", v.ProfileContractsView.as_view()),
    path("suppliers/profiles/<int:pk>/<str:step>/", v.ProfileStepView.as_view()),
    path("suppliers/scorecard/<int:supplier_id>/", v.ScorecardView.as_view()), path("suppliers/expiring-documents/", v.ExpiringDocsView.as_view()),
    path("suppliers/receipts/<int:receipt_id>/inspect/", v.InspectReceiptView.as_view()),
]
