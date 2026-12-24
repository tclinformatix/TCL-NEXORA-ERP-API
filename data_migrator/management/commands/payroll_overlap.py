"""
Decide which KGeCom payroll vouchers Nexora's own payroll already recorded.

    python manage.py payroll_overlap --build          # match, write the file + review CSVs
    python manage.py payroll_overlap --show           # what the file on disk says
    python manage.py payroll_overlap --approve NAME   # after review: stamp it for live runs

``--build`` reads KGeCom and the target and writes nothing to either; its output
is ``payroll_overlap_decisions.json`` (the contract wave 6 and wave 12 apply)
and, beside it, ``payroll_overlap_review.csv`` and
``payroll_overlap_decisions.csv`` for people to read. A rebuild that produces
exactly the approved decisions keeps the approval; any difference drops it.

Lines a reviewer decides to leave alone go in ``payroll_overlap_overrides.json``
as ``{"<VoucherDetailId>": "keep"}``; the next ``--build`` honours them.

See ``migration_plans/22_PAYROLL_OVERLAP_2026_12.md``.
"""
import csv
import json
from datetime import datetime, timezone

from django.core.management.base import BaseCommand, CommandError
from django.db import connection as target_connection

from ...accounting_migrator.voucher_migrator.payroll_overlap import matcher
from ...accounting_migrator.voucher_migrator.payroll_overlap.decisions import (
    DECISIONS_FILE, DecisionSet, canonical_hash,
)
from ...config import DataMigratorConfiguration
from ...connection import MSSM

OVERRIDES_FILE = DECISIONS_FILE.with_name('payroll_overlap_overrides.json')
REVIEW_CSV = DECISIONS_FILE.with_name('payroll_overlap_review.csv')
DECISIONS_CSV = DECISIONS_FILE.with_name('payroll_overlap_decisions.csv')


class Command(BaseCommand):
    help = "Match KGeCom payroll vouchers against Nexora's payroll and manage the decisions file"

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument('--build', action='store_true', help='Match and write the decisions file')
        group.add_argument('--show', action='store_true', help='Summarise the decisions file')
        group.add_argument('--approve', metavar='NAME', help='Approve the decisions file as NAME')
        parser.add_argument('--remove-bank-cleared', action='store_true',
                            help='With --build: remove duplicates even when KGeCom cleared their bank '
                                 'line on a statement (decision 2026-12-23)')

    def handle(self, *args, **options):
        if options['build']:
            return self._build(remove_bank_cleared=options['remove_bank_cleared'])
        if options['approve']:
            return self._approve(options['approve'])
        return self._show(DecisionSet.load())

    # ------------------------------------------------------------------ build

    def _build(self, *, remove_bank_cleared=False):
        company = DataMigratorConfiguration.COMPANY
        cursor = MSSM().get_old_db_connection().cursor()
        self.stdout.write(f"Source : {MSSM().describe()}")
        self.stdout.write(f"Target : {target_connection.settings_dict['NAME']} — {company.company_name}")

        cursor.execute("SELECT MAX(VoucherId), MAX(CreateDate) FROM dbo.Voucher WHERE CompanyId = ?",
                       (DataMigratorConfiguration.COMPANY_ID_OLD,))
        max_id, max_created = cursor.fetchone()
        kg_vouchers, bank_ticked = matcher.collect_kgecom(cursor, DataMigratorConfiguration.COMPANY_ID_OLD)
        nx_entries, nexora_ticked = matcher.collect_nexora(company, [v['voucher_id'] for v in kg_vouchers])
        overrides = json.loads(OVERRIDES_FILE.read_text(encoding='utf-8')) if OVERRIDES_FILE.exists() else {}

        document = matcher.match(kg_vouchers, nx_entries, bank_ticked=bank_ticked,
                                 nexora_ticked=nexora_ticked, overrides=overrides,
                                 remove_bank_cleared=remove_bank_cleared)
        document['inputs'] = {
            'kgecom': MSSM().describe(), 'kgecom_max_voucher_id': max_id,
            'kgecom_latest_voucher_created': str(max_created),
            'target_database': target_connection.settings_dict['NAME'],
            'company': str(company.pk), 'overrides': len(overrides),
            'nexora_entries': len(nx_entries), 'kgecom_vouchers_scanned': len(kg_vouchers),
        }

        previous = DecisionSet.load()
        # Compared at the new hash version, so an approval made under version 1
        # survives the Nexora renumbering a run causes (decisions.HASH_VERSION).
        previous_now = canonical_hash(previous.document.get('decisions') or [], document['hash_version'])
        if previous.approved and previous_now == document['sha256']:
            document['approval'] = {**previous.approval, 'sha256': document['sha256']}
            if previous.sha256 != document['sha256']:
                document['approval']['rehashed_from'] = previous.sha256
            self.stdout.write(self.style.SUCCESS('Decisions identical to the approved set — approval kept.'))
        elif previous.approval.get('approved_by'):
            self.stdout.write(self.style.WARNING(
                f"Decisions differ from the set {previous.approval['approved_by']} approved "
                f"({previous.sha256[:12]} -> {document['sha256'][:12]}) — approval dropped."))

        DECISIONS_FILE.write_text(json.dumps(document, indent=1, default=str), encoding='utf-8')
        self._write_csvs(document)
        self._show(DecisionSet(document, path=DECISIONS_FILE), document)
        self.stdout.write(f"\nWrote {DECISIONS_FILE.name}, {DECISIONS_CSV.name}, {REVIEW_CSV.name}")

    def _write_csvs(self, document):
        with DECISIONS_CSV.open('w', newline='', encoding='utf-8-sig') as handle:
            out = csv.writer(handle)
            out.writerow(['voucher_no', 'voucher_date', 'kind', 'action', 'detail_id', 'op', 'side',
                          'amount', 'of_source_amount', 'head', 'particular', 'tier', 'nexora_matched'])
            for d in document['decisions']:
                for line in d['lines']:
                    out.writerow([d['voucher_no'], d['voucher_date'], line.get('kind') or d['kind'],
                                  d['action'], line['detail_id'], line['op'], line['side'],
                                  line['amount'], line['source_amount'], line['head'], line['particular'],
                                  line.get('tier', ''),
                                  '; '.join(f"{m['doc_no']} {m.get('emp_name', '')} {m.get('amount', '')}".strip()
                                            for m in line.get('matched', []))])
        with REVIEW_CSV.open('w', newline='', encoding='utf-8-sig') as handle:
            out = csv.writer(handle)
            out.writerow(['status', 'kind', 'voucher_no', 'date', 'detail_id', 'head', 'debit', 'credit',
                          'particular', 'reason', 'nexora_candidates'])
            for status, rows in (('REVIEW', document['review']), ('KEPT', document['kept'])):
                for r in rows:
                    out.writerow([status, r['kind'], r['voucher_no'], r['date'], r['detail_id'], r['head'],
                                  r['debit'], r['credit'], r['particular'], r['reason'],
                                  '; '.join(f"{c['doc_no']} {c['emp_name']} {c['amount']}"
                                            for c in r.get('candidates', []))])
            for u in document['nexora_unclaimed']:
                out.writerow(['NEXORA_ONLY', u['kind'], u['doc_no'], u['date'], '', u['emp_code'],
                              u['amount'], '', u['emp_name'], 'Nexora voucher line with no KGeCom duplicate', ''])

    # ---------------------------------------------------------------- approve

    def _approve(self, name):
        decisions = DecisionSet.load()
        if not decisions:
            raise CommandError(f'no decisions in {DECISIONS_FILE.name} — run --build first')
        document = decisions.document
        if canonical_hash(document['decisions'], decisions.hash_version) != document.get('sha256'):
            raise CommandError('the decisions were edited by hand after --build; rebuild instead')
        document['approval'] = {
            'approved_by': name, 'sha256': decisions.sha256,
            'approved_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
            'decisions': len(decisions), 'review_left_alone': len(document.get('review', [])),
        }
        DECISIONS_FILE.write_text(json.dumps(document, indent=1, default=str), encoding='utf-8')
        self.stdout.write(self.style.SUCCESS(
            f"Approved {len(decisions)} decisions as {name} (sha256 {decisions.sha256[:12]})."))

    # ------------------------------------------------------------------- show

    def _show(self, decisions, document=None):
        document = document or decisions.document
        if not decisions:
            self.stdout.write('No decisions.')
            return
        actions = {}
        for d in document['decisions']:
            actions[(d['kind'], d['action'])] = actions.get((d['kind'], d['action']), 0) + 1
        self.stdout.write(self.style.MIGRATE_HEADING(f"\n{len(decisions)} decisions  sha256 {decisions.sha256[:12]}"))
        for (kind, action), n in sorted(actions.items()):
            self.stdout.write(f"  {kind:<9} {action:<16} {n:>4}")
        self.stdout.write(f"  review (left in the ledger): {len(document.get('review', []))} lines"
                          f" · kept as pre-Nexora: {len(document.get('kept', []))}"
                          f" · Nexora-only lines: {len(document.get('nexora_unclaimed', []))}")
        self.stdout.write(self.style.MIGRATE_LABEL('\nBy month'))
        for month, values in document.get('summary', {}).items():
            self.stdout.write(f"  {month}  " + '  '.join(f"{k}={v}" for k, v in values.items()))
        approval = document.get('approval') or {}
        if decisions.approved:
            self.stdout.write(self.style.SUCCESS(
                f"\nApproved by {approval['approved_by']} at {approval['approved_at']}"))
        else:
            self.stdout.write(self.style.WARNING('\nNOT APPROVED — live runs will refuse it'))
