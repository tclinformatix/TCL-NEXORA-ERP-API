"""
Company-scoped record lookups for views that take a primary key.

Many accounting/treasury actions did ``Model.objects.get(pk=pk)``. The feature
permission said the user may, say, update bank accounts — but not whose, so any
user with the permission in one company could read or change another company's
records by id. ``scoped_get`` is a drop-in for that call: same lookup, same
``DoesNotExist`` when nothing matches, but a record outside the caller's
companies does not match.

The model's route to its company is found from its foreign keys (``company``,
or one hop away such as ``bank_account__company``). A model with no route is
looked up unscoped, exactly as before, and logged once so the gap is visible.
"""

import logging
from functools import lru_cache

from django.db import models

from snapshot.models import CompanyModelSnapShot

logger = logging.getLogger(__name__)

MAX_DEPTH = 2


@lru_cache(maxsize=None)
def company_path(model):
    """ORM path from ``model`` to its CompanyModelSnapShot, e.g. 'bank_account__company'."""
    if model is CompanyModelSnapShot:
        return 'pk'

    def search(current, prefix, depth):
        fks = [
            field for field in current._meta.get_fields()
            if isinstance(field, models.ForeignKey) and not field.auto_created
        ]
        for field in fks:
            if field.related_model is CompanyModelSnapShot and field.name == 'company':
                return prefix + field.name
        for field in fks:
            if field.related_model is CompanyModelSnapShot:
                return prefix + field.name
        if depth >= MAX_DEPTH:
            return None
        for field in fks:
            if field.related_model is current or field.related_model is None:
                continue
            found = search(field.related_model, f"{prefix}{field.name}__", depth + 1)
            if found:
                return found
        return None

    path = search(model, '', 1)
    if path is None:
        logger.warning("No company path for %s; lookups are not company-scoped", model.__name__)
    return path


def user_companies(request):
    """Companies the caller may act in (all of them for a superuser); memoised per request."""
    from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

    _, companies = UserAccessServiceUtils(request).get_user_company()
    return companies


def scoped_queryset(request, model, queryset=None):
    queryset = model.objects.all() if queryset is None else queryset
    path = company_path(model)
    if path is None or request is None:
        return queryset
    company_ids = [getattr(company, 'pk', company) for company in user_companies(request)]
    return queryset.filter(**{f"{path}__in": company_ids})


def scoped_get(request, model, **lookup):
    """``model.objects.get(**lookup)``, limited to the caller's companies."""
    return scoped_queryset(request, model).get(**lookup)


def company_accessible(request, company_id):
    """True if ``company_id`` (a CompanyModelSnapShot pk) is one of the caller's companies."""
    if company_id in (None, ''):
        return False
    return any(str(company.pk) == str(company_id) for company in user_companies(request))
