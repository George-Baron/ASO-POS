from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("units", views.UnitViewSet, basename="unit")
router.register("brands", views.BrandViewSet, basename="brand")
router.register("categories", views.CategoryViewSet, basename="category")
router.register("products", views.ProductViewSet, basename="product")
router.register("variants", views.VariantViewSet, basename="variant")
router.register("barcodes", views.BarcodeViewSet, basename="barcode")
router.register("packagings", views.PackagingViewSet, basename="packaging")
router.register("batches", views.BatchViewSet, basename="batch")

urlpatterns = [path("catalog/scan/", views.ScanView.as_view())] + router.urls
