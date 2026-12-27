"""
Signatory steps every approvable ERP document repeats, lifted out of the vendor bill service.

    submit_for_signatory(doc, employee, title, description)   first submit or resubmit
    final_approver(doc)                                       who approved the last layer
    rejection_of(doc)                                         (who rejected, their comment)
"""
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.utils.text import capfirst


def submit_for_signatory(document, employee, title, description, context=None):
    """
    Route ``document`` into its company's signatory chain.

    A document that has been through the chain before (rejected and corrected) has its approvals
    reset and the first layer notified again; a new one gets approval rows built from the
    company's engine for its content type. No engine configured is a setup gap the user can fix,
    so it is reported as such rather than as a missing-row error.
    """
    from system_manager.signatory_layer.models import ERPSignatoryApproval, ERPSignatoryEngine

    content_type = ContentType.objects.get_for_model(document)
    model_name = capfirst(content_type.model_class()._meta.verbose_name)
    has_previous = ERPSignatoryApproval.all_objects.filter(
        task_content_type=content_type, task_object_id=str(document.pk),
    ).exists()
    if has_previous:
        ERPSignatoryApproval.reset_all_approvals(document)
        ERPSignatoryApproval.notify_current_layer(document, title, description, model_name)
        return

    company = document.company
    engine = ERPSignatoryEngine.objects.filter(
        task_content_type=content_type, company__reference_id=company.reference_id,
        is_active=True, location__isnull=True,
    ).first()
    if engine is None:
        raise ValidationError(
            f'No approval chain is configured for {model_name} in {company.company_name}. '
            f'Set one up under Signatory Settings before submitting.'
        )
    ERPSignatoryApproval.create_approvals_for_task(document, engine, context or {})


def final_approver(document):
    """Employee who approved the last layer, or None."""
    from system_manager.signatory_layer.models import ERPSignatoryApproval
    approval = ERPSignatoryApproval.get_final_approver(document)
    return approval.action_by if approval else None


def rejection_of(document):
    """(employee who rejected, their comment) from the latest rejected approval row."""
    from system_manager.signatory_layer.models import ERPSignatoryApproval
    rejection = ERPSignatoryApproval.objects.filter(
        task_content_type=ContentType.objects.get_for_model(document),
        task_object_id=str(document.pk),
        status='Rejected',
    ).order_by('-action_at').first()
    if rejection is None:
        return None, ''
    return rejection.action_by, (rejection.comments or '').strip()
