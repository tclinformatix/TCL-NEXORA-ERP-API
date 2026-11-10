"""The conversion rate a work center charges on a date: the latest rate that has started by then."""
from django.utils import timezone

from production.production_setup.models import WorkCenterRate


def rate_on(work_center, on_date=None):
    """The WorkCenterRate in force on ``on_date`` (today by default), or None if none has started."""
    on_date = on_date or timezone.localdate()
    return (WorkCenterRate.objects.filter(work_center=work_center, valid_from__lte=on_date)
            .order_by('-valid_from').first())
