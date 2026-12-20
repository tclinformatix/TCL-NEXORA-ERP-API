"""Company checks shared by the movement endpoints and their PDF exports."""
from django.core.exceptions import ValidationError
from rest_framework.exceptions import PermissionDenied

from system_manager.utils.company_scope import company_accessible, user_companies


def require_company_access(request, company_id):
    """Refuse (403) a company the caller may not act in."""
    if not company_accessible(request, company_id):
        raise PermissionDenied("You do not have access to this company.")


def accessible_company_id(request, company):
    """
    The id of one of the caller's companies, named by its id or by its short reference
    (the links written into the reports carry the reference). Any other is refused (403).
    """
    companies = user_companies(request)
    for field in ('pk', 'reference_id'):
        for candidate in companies:
            if str(getattr(candidate, field)) == str(company):
                return str(candidate.pk)
    raise PermissionDenied("You do not have access to this company.")


def company_record(model, pk, company_id, label):
    """The record, which must belong to the company asked for."""
    record = model.objects.filter(pk=pk, company__id=company_id).first()
    if record is None:
        raise ValidationError(f"{label} not found in this company.")
    return record
