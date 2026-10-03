"""
Move Nexora-native voucher numbers out of KGeCom's way after a merge.

Nexora went live while KGeCom was still in use. Payroll accrual and disbursement
vouchers raised in Nexora drew numbers from ``JournalSequence.next_doc_no``,
whose high-water mark was whatever the first migration had imported. KGeCom
kept issuing the same ``PREFIX-YYMM-NNNN`` series afterwards, so the merge
re-run brings in KGeCom vouchers that carry numbers Nexora had already given to
its own vouchers (``CPV-2609-0001`` exists in both).

**KGeCom's numbers are never changed** — they are the old ERP's record. Instead
every native voucher in a journal-month that KGeCom also numbered is moved
after KGeCom's highest number in that month, in voucher-date order (the old
number, then creation time, break ties). A journal-month KGeCom never used
(``PAY-2607``) is left exactly as it is.

KGeCom's high-water mark is taken from the **source** as well as the migrated
entries: a KGeCom voucher wave 6 skips (no postable lines) still owns its
number in the old ERP, and handing it to a Nexora voucher would recreate the
ambiguity this step exists to remove.

Idempotent: a bucket whose natives already sit at their target numbers is
skipped, so a re-run writes nothing unless KGeCom has issued more numbers.

Every renumber is written to ``native_voucher_renumbering.json`` beside this
file, keyed by journal entry id. HRM keeps its own copy of each payroll
voucher's number (``ERPVoucherReference.voucher_no``, keyed by
``journal_entry_id``) and must be brought in line from that file.
"""
import json
import re
from collections import defaultdict

from django.db import transaction

MIGRATED_PREFIX = 'kgecom:'
NUMBER = re.compile(r'^(?P<prefix>[A-Z]+)-(?P<yymm>\d{4})-(?P<seq>\d+)$')


def _parse(doc_no):
    match = NUMBER.match((doc_no or '').strip())
    if not match:
        return None
    return match.group('prefix'), match.group('yymm'), int(match.group('seq'))


def _source_high_water(cursor, company_id_old):
    """``{(prefix, yymm): highest sequence}`` over every KGeCom voucher, active or not."""
    cursor.execute(
        "SELECT VoucherNo FROM dbo.Voucher WHERE CompanyId = ?", (company_id_old,))
    high = defaultdict(int)
    for (doc_no,) in cursor.fetchall():
        parsed = _parse(doc_no)
        if parsed:
            prefix, yymm, seq = parsed
            high[(prefix, yymm)] = max(high[(prefix, yymm)], seq)
    return high


def renumber_native_vouchers(cursor, config, *, dry_run=False, stdout=None,
                             artifact_path=None):
    from accounting.models import JournalEntry

    write = stdout.write if stdout else print
    company = config.COMPANY

    entries = JournalEntry.objects.filter(company=company)
    high = _source_high_water(cursor, config.COMPANY_ID_OLD)
    for doc_no in (entries.filter(external_id__startswith=MIGRATED_PREFIX)
                   .values_list('doc_no', flat=True)):
        parsed = _parse(doc_no)
        if parsed:
            prefix, yymm, seq = parsed
            high[(prefix, yymm)] = max(high[(prefix, yymm)], seq)

    buckets = defaultdict(list)
    unparsed = []
    for entry in (entries.exclude(external_id__startswith=MIGRATED_PREFIX)
                  .select_related('journal')):
        parsed = _parse(entry.doc_no)
        if parsed is None:
            unparsed.append(entry.doc_no)
            continue
        prefix, yymm, seq = parsed
        buckets[(prefix, yymm)].append((entry, seq))

    changes = []
    for (prefix, yymm), members in sorted(buckets.items()):
        base = high.get((prefix, yymm))
        if not base:
            continue
        members.sort(key=lambda m: (m[0].date, m[1], m[0].created_at, str(m[0].pk)))
        for offset, (entry, _seq) in enumerate(members, start=1):
            target = f"{prefix}-{yymm}-{base + offset:04d}"
            if entry.doc_no != target:
                changes.append((entry, entry.doc_no, target))

    totals = {
        'native_vouchers': sum(len(m) for m in buckets.values()) + len(unparsed),
        'native_vouchers_renumbered': len(changes),
    }
    if unparsed:
        write(f"  {len(unparsed)} native voucher(s) have no PREFIX-YYMM-NNNN number "
              f"and were left alone: {unparsed[:10]}")
        totals['native_vouchers_unparsed'] = len(unparsed)

    for entry, old, new in changes:
        write(f"  {'would renumber' if dry_run else 'renumbered'} {old} -> {new} "
              f"({entry.date}, {entry.system_source or entry.status})")
    if dry_run or not changes:
        return totals

    with transaction.atomic():
        for entry, _old, new in changes:
            entry.doc_no = new
            entry.save(update_fields=['doc_no'])
        # Inside the transaction, so a clash rolls every renumber back.
        taken = set(entries.exclude(pk__in=[e.pk for e, _o, _n in changes])
                    .values_list('doc_no', flat=True))
        clashes = [new for _e, _o, new in changes if new in taken]
        if clashes:
            raise RuntimeError(
                f"renumbered voucher(s) collide with existing numbers: {clashes}")

    if artifact_path is not None:
        existing = []
        if artifact_path.exists():
            existing = json.loads(artifact_path.read_text(encoding='utf-8'))
        existing.extend(
            {
                'journal_entry_id': str(entry.pk),
                'old_doc_no': old,
                'new_doc_no': new,
                'date': str(entry.date),
                'system_source': entry.system_source or '',
                'external_id': entry.external_id or '',
            }
            for entry, old, new in changes
        )
        artifact_path.parent.mkdir(parents=True, exist_ok=True)
        artifact_path.write_text(json.dumps(existing, indent=2), encoding='utf-8')
        write(f"  renumbering recorded in {artifact_path}")

    return totals
