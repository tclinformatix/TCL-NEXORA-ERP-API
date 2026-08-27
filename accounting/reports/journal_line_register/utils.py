"""
Journal Line Register — one flat row per journal line.

Deliberately the least opinionated report in the set. No hierarchy, no bands, no running
balance: every line the filters select, carrying every dimension it has, so the workbook can be
pivoted into whatever shape the question needs. It is the report to reach for when someone wants
an answer no catalogue entry anticipates.

Because it is flat and ungrouped, the Excel export gets an auto-filter over the whole detail
range and its totals are plain ``=SUM(…)``, so filtering the sheet leaves the totals showing the
full population — which is what ``SUM`` means and what a pivot source should do.
"""

from django.db.models import Q

from ..base import (
    BASE_CURRENCY_NOTE, FMT_DATE, FMT_MONEY, PROVISIONAL_NOTE, ZERO,
    AccountTree, BaseAccountingReport, GLQuery,
    card, cards_section, chart, breakdown_section, column, fmt_date, fmt_int, fmt_number,
    info_section, note_section, sumif, table_section,
)

DETAIL_COLUMNS = [
    column('date', 'Date', FMT_DATE, width=0.85, excel_width=13),
    column('doc_no', 'Voucher No', width=1.15, excel_width=20),
    column('journal', 'Voucher Type', width=1.1, excel_width=18),
    column('status', 'Status', width=0.8, align='center', excel_width=13),
    column('account_code', 'Account Code', width=0.9, excel_width=15),
    column('account_name', 'Account', width=1.9, excel_width=34),
    column('account_type', 'Type', width=1.0, excel_width=18),
    column('cost_center', 'Cost Center', width=1.2, excel_width=22),
    column('project', 'Project', width=1.1, excel_width=20),
    column('party_type', 'Party Type', width=0.9, excel_width=14),
    column('party', 'Party', width=1.3, excel_width=24),
    column('reference', 'Reference', width=1.1, excel_width=20),
    column('narration', 'Narration', width=2.0, excel_width=38),
    column('debit', 'Debit', FMT_MONEY, width=1.0),
    column('credit', 'Credit', FMT_MONEY, width=1.0),
    # Always correct on a flat table, and it makes the sheet recompute when a debit is edited.
    column('net', 'Net (Dr − Cr)', FMT_MONEY, width=1.0, formula='={debit}-{credit}'),
]

BREAKDOWN_COLUMNS = [
    column('account_type', 'Account Type', width=1.6, excel_width=24),
    column('debit', 'Debit', FMT_MONEY, width=1.2,
           excel_agg=sumif('account_type', 'account_type', 'debit')),
    column('credit', 'Credit', FMT_MONEY, width=1.2,
           excel_agg=sumif('account_type', 'account_type', 'credit')),
]


class JournalLineRegisterReport(BaseAccountingReport):

    REPORT_NAME = 'Journal Line Register'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Journal Lines'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        scope = ctx.resolve_coa_scope(params, company)
        date_from, date_to = ctx.date_range(params, company)
        include_unposted = ctx.include_unposted(params)
        account_types = ctx.resolve_account_types(params)
        account = ctx.resolve_account(params, company, scope)
        cost_center = ctx.resolve_cost_center(params, company)
        project = ctx.resolve_project(params, company)
        party = ctx.resolve_subsidiary_entity(params, company)
        journal = ctx.resolve_journal(params, company)
        search = (params.get('search') or '').strip()

        gl = GLQuery(
            company, scope, cost_center=cost_center, project=project, subsidiary_entity=party,
            journal=journal, account_types=account_types, include_unposted=include_unposted,
        )

        account_ids = None
        if account:
            tree = AccountTree(company, scope, account_types=account_types)
            account_ids = sorted(tree.descendants_of(account.id))

        queryset = gl.lines_for(account_ids, date_from, date_to)
        if search:
            queryset = queryset.filter(
                Q(entry__doc_no__icontains=search) | Q(entry__reference__icontains=search)
                | Q(entry__narration__icontains=search) | Q(description__icontains=search))

        rows, totals, by_type = self._rows(queryset)

        info = {
            'company': company.company_name,
            'chart_of_accounts': ctx.coa_scope_label(scope),
            'period': f'{fmt_date(date_from)} → {fmt_date(date_to)}',
            'account': (f'{account.code} — {account.name}' if account else 'All Accounts'),
            'account_type': ', '.join(account_types) if account_types else 'All Types',
            'cost_center': cost_center.cost_center_name if cost_center else 'All Cost Centers',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'party': party.display_name if party else 'All Parties',
            'voucher_type': journal.name if journal else 'All Voucher Types',
            'search': search or '—',
            'basis': ('Posted + unposted (PROVISIONAL)' if include_unposted
                      else 'Posted and reversed vouchers only'),
        }

        sections = [
            cards_section([
                card('Journal Lines', fmt_int(len(rows)), color='primary', fmt='int'),
                card('Vouchers', fmt_int(totals['vouchers']), color='info', fmt='int'),
                card('Total Debit', fmt_number(totals['debit']), color='success',
                     excel_sum='debit'),
                card('Total Credit', fmt_number(totals['credit']), color='warning',
                     excel_sum='credit'),
            ]),
            info_section(info),
            breakdown_section(
                header='By Account Type',
                rows=by_type,
                columns=BREAKDOWN_COLUMNS,
                chart=chart('bar', 'account_type', 'debit', title='Debit value by account type'),
                share_column='debit',
                totals={'debit': 'sum', 'credit': 'sum'},
            ),
            table_section(
                header='Journal Lines',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'debit': 'sum', 'credit': 'sum', 'net': 'sum'},
                empty_text='No journal line matches the selected filters.',
            ),
            note_section(
                'Every row is one journal line, so a voucher appears once per line it carries. '
                'Total debit and total credit are equal across an unfiltered run — a difference '
                'means the filters have split vouchers across dimensions, not that the ledger is '
                'wrong.',
                header='Reading this report'),
            note_section(BASE_CURRENCY_NOTE),
        ]
        if include_unposted:
            sections.insert(0, note_section(PROVISIONAL_NOTE, header='Provisional'))

        return {
            'company': company,
            'sub_title': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'sections': sections,
        }

    @staticmethod
    def _rows(queryset):
        rows, vouchers = [], set()
        totals = {'debit': ZERO, 'credit': ZERO, 'vouchers': 0}
        by_type = {}

        for line in queryset:
            debit = line.debit or ZERO
            credit = line.credit or ZERO
            account_type = line.account.account_type
            project = getattr(line.cost_center, 'cost_center_project', None)

            rows.append({
                'date': line.entry.date,
                'doc_no': line.entry.doc_no or '',
                'journal': getattr(line.entry.journal, 'name', '') or '',
                'status': line.entry.status,
                'account_code': line.account.code or '',
                'account_name': line.account.name,
                'account_type': account_type,
                'cost_center': getattr(line.cost_center, 'cost_center_name', '') or '',
                'project': _project_label(project),
                'party_type': line.subsidiary_entity_type or '',
                'party': line.subsidiary_name or '',
                'reference': line.entry.reference or '',
                'narration': line.description or line.entry.narration or '',
                'debit': debit,
                'credit': credit,
                'net': debit - credit,
            })
            vouchers.add(line.entry_id)
            totals['debit'] += debit
            totals['credit'] += credit

            bucket = by_type.setdefault(account_type, {'account_type': account_type,
                                                       'debit': ZERO, 'credit': ZERO})
            bucket['debit'] += debit
            bucket['credit'] += credit

        totals['vouchers'] = len(vouchers)
        return rows, totals, sorted(by_type.values(), key=lambda entry: -entry['debit'])


def _project_label(project):
    if not project:
        return ''
    return project.short_name or project.project_name or ''
