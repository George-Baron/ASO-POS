from django.urls import path

from . import views as v

urlpatterns = [path("planning/mrp/", v.MrpRunsView.as_view())]
