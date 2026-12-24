"""
Wave 15 checks on the general ledger that know about the payroll-overlap decisions.

Since 2026-12 some KGeCom vouchers are *meant* to be missing from the ledger, or
present with fewer or smaller lines: Nexora's own payroll already recorded them
(``22_PAYROLL_OVERLAP_2026_12.md``). A check that compared the raw source with
the target would either fail on every one of them or need a tolerance big
enough to hide a real defect. Neither is acceptable, so these re-derive what
KGeCom *effectively* says — its lines, with the approved decisions applied —
and compare that, exactly, with what the ledger holds.

Independence is kept the way the rest of wave 15 keeps it: the source is read
with SQL written here, not through the migrator, and the only thing shared with
wave 6 is the decisions file itself, which is the contract both sides are held
to. Migrated entries are told apart from Nexora's own by ``external_id``.
"""
from collections import defaultdict
from decimal import Decimal

from .quantities import ZERO, dec, money

#: Wave 6's own rule for an unbalanced voucher, restated: a plug line, and
#: DRAFT above this.
MATERIAL_IMBALANCE = Decimal('10000')
BALANCE_STATUSES = ('POSTED', 'REVERSED')
PLUG_PREFIX = 'Migration balancing entry for KGeCom voucher'

SOURCE_SQL = """
SELECT v.VoucherId, v.IsSubmit, d.VoucherDetailId, d.AccountHeadId,
       d.DebitAmount, d.CreditAmount
FROM dbo.Voucher v
JOIN dbo.VoucherDetail d ON d.VoucherId = v.VoucherId AND d.IsActive = 1
     AND (ISNULL(d.DebitAmount,0) <> 0 OR ISNULL(d.CreditAmount,0) <> 0)
WHERE v.CompanyId = ?
ORDER BY v.VoucherId, d.VoucherDetailId
"""

_cache = {}


def _source():
    """``{voucher_id: (is_submit, [effective lines])}`` — read once per process."""
    if 'source' not in _cache:
        from ..accounting_migrator.voucher_migrator.payroll_overlap.decisions import DecisionSet
        from ..config import DataMigratorConfiguration
        from ..connection import MSSM

        cursor = MSSM().get_old_db_connection().cursor()
        cursor.execute(SOURCE_SQL, (DataMigratorConfiguration.COMPANY_ID_OLD,))
        raw = defaultdict(list)
        submit = {}
        for vid, is_submit, did, head, debit, credit in cursor.fetchall():
            vid = int(vid)
            submit[vid] = bool(is_submit)
            raw[vid].append({'VoucherDetailId': int(did), 'AccountHeadId': head,
                             'DebitAmount': debit, 'CreditAmount': credit})
        decisions = DecisionSet.load()
        _cache['decisions'] = decisions
        _cache['source'] = {vid: (submit[vid], decisions.apply(vid, lines))
                            for vid, lines in raw.items()}
    return _cache['source']


def _decisions():
    _source()
    return _cache['decisions']


def _accounts():
    """Old ``HeadGL.Id`` -> Nexora account pk, from wave 1's mappings."""
    if 'accounts' not in _cache:
        from .mapping_store import MappingStore
        store = MappingStore('accounting_foundation')
        store.load('accounts')
        _cache['accounts'] = {int(k): str(v) for k, v in store.as_dict('accounts').items() if v}
    return _cache['accounts']


def _entries():
    """old VoucherId -> (entry pk, status) for every mapped voucher."""
    if 'entries' not in _cache:
        from accounting.models import JournalEntry
        from ..models import MigrationMap
        mapped = dict(MigrationMap.objects.filter(module='journal', entity='journal_entries')
                      .values_list('old_pk', 'new_pk'))
        status = dict(JournalEntry.objects.filter(pk__in=[p for p in mapped.values() if p])
                      .values_list('id', 'status'))
        _cache['entries'] = {int(old): (str(new), status.get(_uuid(new)))
                             for old, new in mapped.items() if new}
    return _cache['entries']


def _uuid(value):
    import uuid
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return value


def _effective_debit(lines):
    """
    Debits once a line carrying both sides is netted to one, exactly as wave 6
    nets it: only when debit and credit are both positive (Nexora refuses a line
    with both). CPV-2602-0010 (1 / 5,000) and CPV-2512-0279 (1,660 / 1,660) are
    the two that exist. A lone negative amount (MRV-1515's credit of -1) is
    carried as it stands. Balances are not affected either way.
    """
    total = ZERO
    for l in lines:
        debit, credit = dec(l['DebitAmount']), dec(l['CreditAmount'])
        if debit > ZERO and credit > ZERO:
            debit = max(debit - credit, ZERO)
        total += debit
    return total


def _imbalance(lines):
    return sum((dec(l['DebitAmount']) - dec(l['CreditAmount']) for l in lines), ZERO)


# ---------------------------------------------------------------- the checks

def live_entries_expected():
    """Vouchers that, after the decisions, still have a line — each should be a live entry."""
    return sum(1 for _submit, lines in _source().values() if lines)


def live_entries_actual():
    return sum(1 for _pk, status in _entries().values() if status and status != 'ARCHIVED')


def withdrawn_still_live():
    """Mapped vouchers with nothing left in the source (deleted, or superseded) that are not ARCHIVED."""
    source = _source()
    return sum(1 for vid, (_pk, status) in _entries().items()
               if not source.get(vid, (None, []))[1] and status != 'ARCHIVED')


def superseded_created():
    """Vouchers the decisions exclude that were never migrated before and yet exist now."""
    decisions = _decisions()
    from accounting.models import JournalEntry
    ids = [f'kgecom:voucher:{vid}' for vid, d in decisions.by_voucher.items()
           if d['action'] == 'EXCLUDE_VOUCHER']
    return JournalEntry.objects.filter(external_id__in=ids).exclude(status='ARCHIVED').count()


def effective_source_debit():
    return sum((_effective_debit(lines) for _s, lines in _source().values() if lines), ZERO)


def migrated_live_debit():
    """Debits on live migrated entries, Suspense plugs left out — they have no source line."""
    from django.db.models import Sum
    from accounting.models import JournalLine
    return (JournalLine.objects
            .filter(entry__external_id__startswith='kgecom:voucher:')
            .exclude(entry__status='ARCHIVED')
            .exclude(description__startswith=PLUG_PREFIX)
            .aggregate(v=Sum('debit'))['v'] or ZERO)


def edited_vouchers_off():
    """Entries a decision edited whose lines are not exactly the effective source lines."""
    from accounting.models import JournalLine
    decisions = _decisions()
    accounts, entries, source = _accounts(), _entries(), _source()
    edited = [vid for vid, d in decisions.by_voucher.items() if d['action'] == 'EDIT_LINES']
    off = 0
    stored = defaultdict(list)
    pks = [entries[vid][0] for vid in edited if vid in entries]
    for row in (JournalLine.objects.filter(entry_id__in=pks)
                .exclude(description__startswith=PLUG_PREFIX)
                .values_list('entry_id', 'account_id', 'debit', 'credit')):
        stored[str(row[0])].append((str(row[1]), money(row[2]), money(row[3])))
    for vid in edited:
        if vid not in entries:
            off += 1
            continue
        expected = sorted((accounts.get(int(l['AccountHeadId']) if l['AccountHeadId'] else -1, '?'),
                           dec(l['DebitAmount']), dec(l['CreditAmount']))
                          for l in source.get(vid, (None, []))[1])
        if sorted(stored.get(entries[vid][0], [])) != expected:
            off += 1
    return off


def accounts_out_of_balance():
    """
    Accounts whose balance on migrated, balance-counting entries differs from
    KGeCom's effective lines on the vouchers wave 6 posts.

    Wave 6 posts a voucher when KGeCom submitted it and it is not materially
    out of balance; anything else is DRAFT and outside every balance. A voucher
    someone in Nexora reversed or archived since is still compared: a
    difference there is real and worth seeing. Suspense plugs have no source
    line and are left out on both sides.
    """
    from accounting.models import JournalLine
    accounts, entries = _accounts(), _entries()
    expected = defaultdict(lambda: ZERO)
    for vid, (submit, lines) in _source().items():
        if not lines or not submit or abs(_imbalance(lines)) > MATERIAL_IMBALANCE:
            continue
        for l in lines:
            account = accounts.get(int(l['AccountHeadId'])) if l['AccountHeadId'] else None
            expected[account] += dec(l['DebitAmount']) - dec(l['CreditAmount'])
    actual = defaultdict(lambda: ZERO)
    live = [pk for pk, status in entries.values() if status in BALANCE_STATUSES]
    for start in range(0, len(live), 2000):
        for account_id, debit, credit in (JournalLine.objects
                                          .filter(entry_id__in=live[start:start + 2000])
                                          .exclude(description__startswith=PLUG_PREFIX)
                                          .values_list('account_id', 'debit', 'credit')):
            actual[str(account_id)] += money(debit) - money(credit)
    _cache['account_differences'] = {
        a: (expected.get(a, ZERO), actual.get(a, ZERO))
        for a in set(expected) | set(actual)
        if abs(expected.get(a, ZERO) - actual.get(a, ZERO)) > Decimal('0.0005')}
    return len(_cache['account_differences'])


def account_differences():
    """``{account pk: (expected, actual)}`` after accounts_out_of_balance ran."""
    return _cache.get('account_differences', {})
