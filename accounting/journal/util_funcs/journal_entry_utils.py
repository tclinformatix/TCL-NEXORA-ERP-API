from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import ProtectedError
from dateutil import parser

from audit.mixins import AuditLogMixin
from ...models import Journal,JournalSequence
from ...utility_funcs.utils import AccountingUtils
import re

import logging

logger=logging.getLogger(__name__)

class JournalEntryUtils:
    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.accounting_utils = AccountingUtils(request)

    def extract_year_from_date_string(self,date_str):
        """
        Safely extract the year (int) from any date-like string.
        Works with formats like:
        - '2025-11-05'
        - '05/11/2025'
        - 'Nov 5, 2025'
        - '11.05.2025'
        - '2025'
        """
        if not date_str:
            raise ValidationError("No date provided to extract year.")

        try:
            parsed_date = parser.parse(str(date_str), fuzzy=True)
            return parsed_date.year
        except Exception:
            raise ValidationError(f"Invalid date format: {date_str}")
    
    def _derive_prefix(self, name: str) -> str:
        """
        Fallback when journal.sequence_prefix is blank.
        Same idea as your model: first 3 alnum chars of UPPER(name), pad if short.
        """
        txt = re.sub(r"[^A-Za-z0-9]", "", (name or "").upper())
        if len(txt) < 3:
            txt = (txt + "XXX")[:3]
        return txt[:3]

    def get_next_doc_no_for_journal(self, journal: Journal, tx_year: int) -> str:
        """
        Returns the *suggested* next document number for the given journal & year
        WITHOUT mutating the JournalSequence.

        Logic:
          - If reset == YEAR and last_reset_year != tx_year => next_no = 1
          - Else => next_no = current_no + 1
          - Prefix = journal.sequence_prefix or derived from name
          - Format = "{prefix}-{tx_year}-{next_no:06d}"
        """
        # ---- sanity checks ----
        if not isinstance(tx_year, int) or tx_year < 1900 or tx_year > 9999:
            raise ValidationError("Invalid tx_year. Provide a 4-digit year (e.g., 2025).")

        user_company = self.accounting_utils.get_user_company()
        
        if journal.company.id != getattr(user_company, "id", None):
            raise ValidationError("Journal does not belong to the current user's company.")

        try:
            seq = JournalSequence.objects.select_related('journal').get(journal=journal)
        except JournalSequence.DoesNotExist:
            prefix = journal.sequence_prefix or self._derive_prefix(journal.name)
            logger.warning(
                "Sequence missing for journal %s (%s). Suggesting first number without persisting.",
                journal.id, journal.code or journal.name
            )
            return f"{prefix}-{tx_year}-000001"
        except Exception as e:
            logger.error("Unable to get next document no for Journal. %s", str(e), exc_info=True)
            raise

        if seq.reset == 'YEAR' and seq.last_reset_year != tx_year:
            next_no = 1
        else:
            next_no = (seq.current_no or 0) + 1

        prefix = journal.sequence_prefix or self._derive_prefix(journal.name)
        doc_no = f"{prefix}-{tx_year}-{next_no:06d}"
        return doc_no