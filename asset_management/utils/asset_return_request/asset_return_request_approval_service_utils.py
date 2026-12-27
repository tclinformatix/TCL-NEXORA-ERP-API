from django.db import transaction
from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType
from system_manager.signatory_layer.models import ERPSignatoryApproval, ERPSignatoryEngine
from ...models import AssetReturnRequest, AssetSubCategoryApprovalLevel,AssetRequest
from django.utils.text import capfirst

class AssetReturnRequestApprovalService:

    @classmethod
    @transaction.atomic
    def build_approvals(cls, asset_return_request: AssetReturnRequest, line_managers=None):
        """
        Layer A — line_managers (personal) or project managers (project)
        Layer B — AssetSubCategoryApprovalLevel rows for the subcategory
        Layer C — ERPSignatoryEngine configured for AssetRequest ContentType

        Call this once when the request is created.
        """
        content_type = ContentType.objects.get_for_model(AssetReturnRequest)
        if ERPSignatoryApproval.objects.filter(
            task_content_type=content_type,
            task_object_id=str(asset_return_request.pk)
        ).exists():
            raise ValidationError("Approvals already exist for this request.")

        sequence = 0

        # ── Layer A ──────────────────────────────────────────────────────
        if asset_return_request.assignment.request:
            if asset_return_request.assignment.request.request_type == AssetRequest.REQUEST_PERSONAL:
                if line_managers:
                    for lm in line_managers:
                        sequence += 1
                        cls._make_row(content_type, asset_return_request, None, 'line_manager', sequence, lm)

            elif asset_return_request.assignment.request.request_type == AssetRequest.REQUEST_PROJECT:
                project_managers = cls._get_project_managers(asset_return_request)
                if project_managers:
                    for pm in project_managers:
                        sequence += 1
                        cls._make_row(content_type, asset_return_request, None, 'project_manager', sequence, pm)

        # ── Layer B ──────────────────────────────────────────────────────
        for level in AssetSubCategoryApprovalLevel.objects.filter(
            sub_category=asset_return_request.assignment.asset.sub_category
        ).order_by('level_number').prefetch_related('signatories'):
            sequence += 1
            for signatory in level.signatories.all():
                cls._make_row(content_type, asset_return_request, None, 'subcategory_signatory', sequence, signatory)

        # ── Layer C ──────────────────────────────────────────────────────
        try:
            engine = ERPSignatoryEngine.objects.get(
                company=asset_return_request.assignment.asset.company,
                task_content_type=content_type,
                is_active=True, location__isnull=True,
            )
        except ERPSignatoryEngine.DoesNotExist:
            raise ValidationError("No default asset return request signatory engine configured for this company.")

        if not engine.layers.exists():
            raise ValidationError("Default asset return request signatory engine has no layers configured.")

        for layer in engine.get_layers_ordered():
            sequence += 1
            for signatory in layer.signatories.all():
                cls._make_row(content_type, asset_return_request, layer, 'signatory', sequence, signatory)


        # ── Notify first layer ────────────────────────────────────────────
        model_name = capfirst(AssetReturnRequest._meta.verbose_name)
        ERPSignatoryApproval.notify_current_layer(
            asset_return_request,
            f"Approval Required for {model_name}.",
            f"{model_name} requires approval.",
            model_name,
        )

    @staticmethod
    def _make_row(content_type, task, layer, role_type, sequence, approver):
        approval = ERPSignatoryApproval.objects.create(
            task_content_type=content_type,
            task_object_id=str(task.pk),
            layer=layer,
            role_type=role_type,
            sequence=sequence,
            status='Pending',
            approver_employee_id=approver.employee_id,
            approver_name=approver.employee_full_name,
            approver_company=approver.company_name,
            approver_department=approver.employee_department_name,
            approver_designation=approver.employee_designation_title,
        )
        approval.role_approvers.add(approver)
        return approval

    @staticmethod
    def _get_project_managers(asset_return_request: AssetReturnRequest):
        project_manager = asset_return_request.assignment.project.manager if asset_return_request.assignment.project else None
        return [project_manager] if project_manager else None