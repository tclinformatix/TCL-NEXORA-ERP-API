"""
Document numbers for ERP documents: ``{COMPANY}-{CODE}-{YYMMDD}-{n}``, and running master-data
codes ``{COMPANY}-{CODE}-0001``.

Same shape as the purchase order and vendor bill numbers, but the serial comes from a locked
``DocumentSequence`` row instead of "last number + 1", so concurrent creates cannot collide.
"""
from django.db import IntegrityError, transaction
from django.utils import timezone

from system_manager.models import DocumentSequence


def company_prefix(company):
    """Short upper-case company tag used at the front of every document number."""
    short = getattr(company, 'company_short_name', None) or getattr(company, 'company_name', None) or 'DOC'
    return short.replace(' ', '')[:6].upper()


def next_document_no(company, code, on_date=None):
    """Hand out the next number for ``code`` in ``company`` on ``on_date`` (default today)."""
    on_date = on_date or timezone.localdate()
    return _next(company, code, f"{company_prefix(company)}-{code}-{on_date.strftime('%y%m%d')}-")


def next_master_code(company, code, width=4):
    """Running code for master data (customers, work centers…): ``{COMPANY}-{CODE}-0001``."""
    number = _next(company, code, f"{company_prefix(company)}-{code}-")
    prefix, serial = number.rsplit('-', 1)
    return f"{prefix}-{int(serial):0{width}d}"


def _next(company, code, prefix):
    for _ in range(3):
        try:
            with transaction.atomic():
                sequence, _ = DocumentSequence.objects.select_for_update().get_or_create(
                    company=company, code=code, prefix=prefix)
                sequence.last_number += 1
                sequence.save(update_fields=['last_number'])
                return f"{prefix}{sequence.last_number}"
        except IntegrityError:
            # Another transaction created the row between our read and insert; take it again.
            continue
    raise IntegrityError(f'Could not allocate a document number for {prefix}')
