from django.urls import path

from . import views as v

urlpatterns = [
    path("integration/keys/", v.KeysView.as_view()), path("integration/keys/<int:pk>/revoke/", v.KeyRevokeView.as_view()),
    path("integration/webhooks/", v.WebhooksView.as_view()), path("integration/webhooks/<int:pk>/active/", v.WebhookActiveView.as_view()),
    path("integration/deliveries/", v.DeliveriesView.as_view()), path("integration/deliveries/<int:pk>/retry/", v.DeliveryRetryView.as_view()),
    path("integration/log/", v.LogView.as_view()),
    path("ext/ping/", v.ExtPingView.as_view()), path("ext/variants/", v.ExtVariantsView.as_view()),
]
