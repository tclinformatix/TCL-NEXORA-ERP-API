from django.db import transaction
from django.db import models
from django.core.exceptions import ValidationError
from accounting.models import JournalEntry
from .sub_ledger_resolvers import ResolversAndValidators

class SubsidiaryLedgerUtils:
    def __init__(self):
        self.resolver_and_validator=ResolversAndValidators()