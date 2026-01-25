from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .signatory_layer.erp_signatory_engine.views import ERPSignatoryEngineViewSet
from .signatory_layer.erp_signatory_layer.views import ERPSignatoryLayerViewSet
from .signatory_layer.erp_signatory_approval.views import ERPSignatoryApprovalViewSet

# Create a router
router = DefaultRouter()

# Register viewsets
router.register(r'signatory-engine', ERPSignatoryEngineViewSet, basename='signatory')
router.register(r'signatory-layer', ERPSignatoryLayerViewSet, basename='signatory-layer')
router.register(r'signatory-layer-approval', ERPSignatoryApprovalViewSet, basename='signatory-layer-approval')



# test export
from system_manager.export.pdf.export_pdf.views import PDFExportView
router.register(r'export',PDFExportView,basename='export')


app_name = 'project_management'

urlpatterns = [
    path('', include(router.urls)),
]