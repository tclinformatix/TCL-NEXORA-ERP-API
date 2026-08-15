"""
Shared accounting constants.

Canonical home for values that must agree across every module that touches the general
ledger. Duplicating them locally is how two reports come to disagree about the same number.
"""

# Journal entry statuses that count towards a derived GL balance.
#
# REVERSED belongs here. A reversal posts a mirror voucher (status POSTED, debits and credits
# swapped) and flips the original to REVERSED. Both must be summed for the pair to net to
# zero — count only POSTED and the mirror is included while the original is dropped, leaving
# a phantom balance of exactly the reversed amount on every account the voucher touched.
#
# Use this anywhere a balance, opening balance or period movement is summed from JournalLine.
# Do NOT use it to *select* live entries — matching a bank statement line, for example, must
# see POSTED alone, because a reversed voucher is not something to match against.
BALANCE_STATUSES = ('POSTED', 'REVERSED')
