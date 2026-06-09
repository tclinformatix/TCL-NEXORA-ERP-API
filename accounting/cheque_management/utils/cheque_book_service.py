"""Cheque book + leaf management."""

from django.db import transaction
from django.utils import timezone
from django.core.exceptions import ValidationError

from accounting.bank_management.models import BankAccount
from accounting.cheque_management.models import (
    ChequeBook, ChequeLeaf, ChequeLeafStatus, ChequeBookStatus,
)


class ChequeBookService:

    @transaction.atomic
    def create_book(self, payload: dict) -> ChequeBook:
        bank_account = BankAccount.objects.get(pk=payload['bank_account'])
        first = int(payload['first_page_number'])
        last = int(payload['last_page_number'])
        if last < first:
            raise ValidationError("last_page_number must be >= first_page_number.")
        book = ChequeBook.objects.create(
            bank_account=bank_account,
            cheque_book_no=payload['cheque_book_no'],
            cheque_book_name=payload.get('cheque_book_name', ''),
            prefix=payload.get('prefix', ''),
            first_page_number=first,
            last_page_number=last,
            description=payload.get('description', ''),
            status=ChequeBookStatus.ACTIVE,
        )
        leaves = [
            ChequeLeaf(
                cheque_book=book,
                cheque_page_number=f"{book.prefix}{n}",
                numeric_number=n,
                status=ChequeLeafStatus.AVAILABLE,
            ) for n in range(first, last + 1)
        ]
        ChequeLeaf.objects.bulk_create(leaves)
        return book

    @transaction.atomic
    def consume_leaf(self, leaf: ChequeLeaf) -> ChequeLeaf:
        if leaf.status != ChequeLeafStatus.AVAILABLE:
            raise ValidationError(f"Leaf {leaf.cheque_page_number} is not AVAILABLE.")
        leaf.status = ChequeLeafStatus.USED
        leaf.used_at = timezone.now()
        leaf.save(update_fields=['status', 'used_at'])
        return leaf

    @transaction.atomic
    def void_leaf(self, leaf: ChequeLeaf) -> ChequeLeaf:
        if leaf.status == ChequeLeafStatus.USED:
            raise ValidationError("Cannot void a USED leaf.")
        leaf.status = ChequeLeafStatus.VOID
        leaf.save(update_fields=['status'])
        return leaf

    @transaction.atomic
    def close_book(self, book: ChequeBook) -> ChequeBook:
        book.status = ChequeBookStatus.CLOSED
        book.save(update_fields=['status'])
        return book

    def next_available_leaf(self, book: ChequeBook):
        return book.leaves.filter(status=ChequeLeafStatus.AVAILABLE).order_by('numeric_number').first()
