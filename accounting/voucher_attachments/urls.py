from rest_framework.routers import DefaultRouter

from accounting.voucher_attachments.views import VoucherAttachmentViewSet

router = DefaultRouter()
router.register(r'voucher-attachments', VoucherAttachmentViewSet, basename='voucher-attachments')
