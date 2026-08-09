from django.urls import path
from .views import WebhookReceiverView
from .company_views import CompanyLookupView
from .hrm_signatory_views import (
    HRMSignatoryCreateApprovalsView,
    HRMSignatoryApproveView,
    HRMSignatoryRejectView,
    HRMSignatoryOverrideApproveView,
    HRMSignatoryOverrideRejectView,
    HRMSignatoryDetailsView,
    HRMSignatoryHistoryView,
    HRMSignatoryCanActView,
    HRMSignatoryDeleteApprovalsView,
    HRMSignatoryImportApprovalsView,
    HRMSignatoryResetApprovalsView,
    HRMSignatoryCheckExistingLayersView
)

urlpatterns = [
    path('webhook/', WebhookReceiverView.as_view(), name='sync-webhook'),
    path('company/lookup/', CompanyLookupView.as_view(), name='company-lookup'),

    path('hrm-signatory/create-approvals/', HRMSignatoryCreateApprovalsView.as_view(), name='hrm-signatory-create-approvals'),
    path('hrm-signatory/import-approvals/', HRMSignatoryImportApprovalsView.as_view(), name='hrm-signatory-import-approvals'),
    path('hrm-signatory/approve/', HRMSignatoryApproveView.as_view(), name='hrm-signatory-approve'),
    path('hrm-signatory/reject/', HRMSignatoryRejectView.as_view(), name='hrm-signatory-reject'),
    path('hrm-signatory/override-approve/', HRMSignatoryOverrideApproveView.as_view(), name='hrm-signatory-override-approve'),
    path('hrm-signatory/override-reject/', HRMSignatoryOverrideRejectView.as_view(), name='hrm-signatory-override-reject'),
    path('hrm-signatory/check-existing-layers/', HRMSignatoryCheckExistingLayersView.as_view(), name='hrm-signatory-check-existing-layers'),
    path('hrm-signatory/reset-approvals/', HRMSignatoryResetApprovalsView.as_view(), name='hrm-signatory-reset-approvals'),
    path('hrm-signatory/signatory-details/', HRMSignatoryDetailsView.as_view(), name='hrm-signatory-details'),
    path('hrm-signatory/signatory-history/', HRMSignatoryHistoryView.as_view(), name='hrm-signatory-history'),
    path('hrm-signatory/can-employee-action/', HRMSignatoryCanActView.as_view(), name='hrm-signatory-can-act'),
    path('hrm-signatory/delete-approvals/', HRMSignatoryDeleteApprovalsView.as_view(), name='hrm-signatory-delete-approvals'),
]