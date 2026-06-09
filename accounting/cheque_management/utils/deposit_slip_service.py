"""Deposit slip — batch received cheques for bank deposit."""

from django.db import transaction
from django.core.exceptions import ValidationError

from accounting.bank_management.models import BankAccount
from accounting.cheque_management.models import (
    DepositSlip, DepositSlipItem, Cheque, ChequeDirection, ChequeStatus,
)
from accounting.cheque_management.utils.cheque_service import ChequeService


class DepositSlipService:

    def __init__(self):
        self._cheques = ChequeService()

    @transaction.atomic
    def create_slip(self, payload: dict, user=None, user_name="") -> DepositSlip:
        bank_account = BankAccount.objects.get(pk=payload['bank_account'])
        slip = DepositSlip.objects.create(
            company_id=payload['company'],
            bank_account_id=bank_account,
            slip_number=payload['slip_number'],
            deposit_date=payload['deposit_date'],
            remarks=payload.get('remarks', ''),
        )
        for cheque_id in payload.get('cheques', []) or []:
            self._add_cheque(slip, cheque_id, user, user_name)
        return slip

    @transaction.atomic
    def add_cheques(self, slip: DepositSlip, cheque_ids, user=None, user_name=""):
        for cheque_id in cheque_ids:
            self._add_cheque(slip, cheque_id, user, user_name)
        return slip

    def _add_cheque(self, slip, cheque_id, user, user_name):
        cheque = Cheque.objects.get(pk=cheque_id)
        if cheque.direction != ChequeDirection.RECEIVED:
            raise ValidationError(f"Cheque {cheque.cheque_number} is not an incoming cheque.")
        if cheque.status not in (ChequeStatus.RECEIVED,):
            raise ValidationError(f"Cheque {cheque.cheque_number} must be RECEIVED to deposit.")
        DepositSlipItem.objects.create(deposit_slip=slip, cheque=cheque)
        self._cheques.deposit(cheque, user=user, user_name=user_name)
