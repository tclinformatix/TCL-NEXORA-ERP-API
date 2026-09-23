from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError

import logging
logger = logging.getLogger(__name__)

class SystemManager:

    @staticmethod
    def _get_content_type(model_name, app_label=None):
        try:
            if app_label:
                return ContentType.objects.get(app_label=app_label.lower(), model=model_name.lower())
            return ContentType.objects.get(model=model_name.lower())
        except ContentType.DoesNotExist:
            raise ValidationError(f"Invalid model: {model_name}")
        except ContentType.MultipleObjectsReturned:
            raise ValidationError(f"Multiple models found for '{model_name}'. Please provide app_label.")

    @staticmethod
    def _check_user_company_permission(user_companies,company_id):
        try:
            company_ids = {str(company.id) for company in user_companies}
            if str(company_id) not in company_ids:
                raise ValidationError("You do not have access to this company")
        except Exception as e:
            raise 

    @staticmethod
    def _check_user_location_permission(user_locations,location_id):
        try:
            location_ids = {str(location.id) for location in user_locations}
            if str(location_id) not in location_ids:
                raise ValidationError("You do not have access to this location")
        except Exception as e:
            raise 
    
    @staticmethod
    def validate_user_access(model, pk, user_companies, filter_kwargs=None):
        """
        Fetch `pk` only if it falls inside the caller's company scope.

        Exmple of filter_kwags: filter_kwargs={"category__company__in": user_companies}

        This used to wrap the whole body in `except Exception: return
        model.objects.filter(pk=pk).first()`. The "Permission Denied" raise was
        inside that try, so the denial was caught by its own handler and the
        record was then returned UNSCOPED — the helper could never actually deny,
        and any caller who knew a primary key read across companies. It must fail
        closed: a scope miss raises, and an unexpected error raises too rather
        than downgrading to an unscoped read.
        """
        base_filters = {"pk": pk}

        if filter_kwargs is None:
            base_filters["company__in"] = user_companies
        else:
            base_filters.update(filter_kwargs)

        try:
            instance = model.objects.filter(**base_filters).first()
        except Exception:
            logger.error(
                "Error validating user access for %s pk=%s", model.__name__, pk, exc_info=True,
            )
            raise

        if not instance:
            raise ValidationError("Permission Denied.")

        return instance