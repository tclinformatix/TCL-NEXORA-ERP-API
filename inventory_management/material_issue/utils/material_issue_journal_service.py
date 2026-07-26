"""
Material Issue Journal Posting Service
======================================
Posts the automatic GL journal when a material issue is approved.

Journal structure (consumption to a cost center):
  Dr  ItemCategory.cogs_account        (expense / WIP — per category, cost-center tagged)
  Cr  ItemCategory.inventory_account   (relieve inventory — per category, cost-center tagged)

Every JournalLine carries the issue's cost_center (the GL analysis dimension); the
project is carried on the document and reachable via cost_center.cost_center_project.
Mirrors the _build_and_post_entry pattern of GRNJournalPostingService.
"""

from decimal import Decimal
from collections import defaultdict

from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType

from accounting.models import JournalEntry, JournalLine, FiscalPeriod
from accounting.journal.posting_engine import PostingEngine

_THREE = Decimal('0.001')
_ZERO = Decimal('0')


class MaterialIssueJournalPostingService:
    """Stateless service. Call post_issue_journal() from inside @transaction.atomic."""

    def post_issue_journal(self, issue):
        """
        Build and post the consumption journal for an approved material issue.
        Reads line.total_cost (set by MaterialIssueStockService.post_issue).

        Returns (JournalEntry, total_amount).
        """
        company = issue.company
        cost_center = issue.cost_center
        if not cost_center:
            raise ValidationError(
                'A cost center is required to post the material-issue journal. '
                'Set the cost center before submitting for approval.'
            )

        journal = self._get_journal(company)
        period = self._get_open_period(company, issue.issue_date)
        currency = self._get_base_currency(company)

        from inventory_management.material_issue.utils.material_issue_boq_service import (
            resolve_consumption_treatment,
        )

        # Group consumed value by (ItemCategory, treatment). The debit leg is:
        #   WIP          → Dr category.wip_account          (budgeted project consumption)
        #   DIRECT_COST  → Dr category.direct_cost_account  (non-budget project consumption,
        #                                                    project tagged as sub-ledger party)
        #   COGS         → Dr category.cogs_account         (non-project consumption)
        # The credit leg always relieves inventory (aggregated per category).
        bucket = defaultdict(Decimal)              # (category, treatment) -> amount
        inventory_by_category = defaultdict(Decimal)
        total_amount = _ZERO
        for line in issue.line_items.select_related(
            'item__sub_category__category',
            'purchase_order_line__tagged_requisition_line__boq_budgeting_line',
            'requisition_line__boq_budgeting_line',
        ).all():
            amount = line.total_cost or _ZERO
            if amount <= _ZERO:
                continue
            category = line.item.sub_category.category
            if not category.inventory_account_id:
                raise ValidationError(
                    f'Item category "{category.name}" has no inventory account configured. '
                    f'Set inventory_account on the category before approving material issues.'
                )
            treatment = resolve_consumption_treatment(issue, line)
            if treatment == 'WIP' and not category.wip_account_id:
                raise ValidationError(
                    f'Item category "{category.name}" has no WIP account configured. '
                    f'Set wip_account on the category before approving project material issues.'
                )
            if treatment == 'DIRECT_COST' and not category.direct_cost_account_id:
                raise ValidationError(
                    f'Item category "{category.name}" has no Direct Cost account configured. '
                    f'Set direct_cost_account on the category before approving non-budget '
                    f'project material issues.'
                )
            if treatment == 'COGS' and not category.cogs_account_id:
                raise ValidationError(
                    f'Item category "{category.name}" has no COGS account configured. '
                    f'Set cogs_account on the category before approving material issues.'
                )
            bucket[(category, treatment)] += amount
            inventory_by_category[category] += amount
            total_amount += amount

        if total_amount <= _ZERO:
            raise ValidationError(
                f'Material issue {issue.issue_no} has no positive-value lines. '
                'Cannot post journal entry.'
            )

        # Warehouse sub-ledger tag for the inventory-relief legs (best-effort; never blocks).
        warehouse_subsidiary = self._get_warehouse_subsidiary(issue)
        # Project sub-ledger tag for the Direct-Cost debit legs (best-effort).
        project_subsidiary = self._get_project_subsidiary(issue)

        _DEBIT_META = {
            'WIP': ('Capitalize WIP', 'wip_account', None),
            'DIRECT_COST': ('Direct cost', 'direct_cost_account', 'project'),
            'COGS': ('Consumption', 'cogs_account', None),
        }

        lines_data = []
        for (category, treatment), amount in bucket.items():
            label, account_attr, sub = _DEBIT_META[treatment]
            debit_leg = {
                'account': getattr(category, account_attr),
                'description': f'{label} {category.name} — {issue.issue_no}',
                'debit': amount,
                'credit': _ZERO,
            }
            if sub == 'project' and project_subsidiary is not None:
                debit_leg['subsidiary_entity'] = project_subsidiary
            lines_data.append(debit_leg)

        for category, amount in inventory_by_category.items():
            lines_data.append({
                'account': category.inventory_account,
                'description': f'Relieve inventory {category.name} — {issue.issue_no}',
                'debit': _ZERO,
                'credit': amount,
                # Break the inventory control account down per warehouse in the sub-ledger.
                'subsidiary_entity': warehouse_subsidiary,
            })

        entry = self._build_and_post_entry(
            issue=issue, journal=journal, period=period, currency=currency,
            cost_center=cost_center,
            narration=f'Material Issue — {issue.issue_no} | Cost center: {getattr(cost_center, "cost_center_name", "")}',
            reference=issue.issue_no,
            lines_data=lines_data,
        )
        return entry, total_amount

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _build_and_post_entry(self, issue, journal, period, currency, cost_center,
                              narration, reference, lines_data):
        from inventory_management.material_issue.models import MaterialIssue

        ct = ContentType.objects.get_for_model(MaterialIssue)

        entry = JournalEntry.objects.create(
            company=issue.company,
            journal=journal,
            date=issue.issue_date,
            period=period,
            currency=currency,
            narration=narration,
            reference=reference,
            status='SUBMITTED',
            external_model_content_type=ct,
            external_id=str(issue.pk),
        )

        line_objs = []
        for i, ld in enumerate(lines_data, start=1):
            line = JournalLine(
                entry=entry,
                line_no=i,
                account=ld['account'],
                description=ld.get('description', ''),
                debit=ld.get('debit', _ZERO),
                credit=ld.get('credit', _ZERO),
                cost_center=cost_center,
            )
            subsidiary = ld.get('subsidiary_entity')
            if subsidiary:
                line.subsidiary_entity = subsidiary
                line.subsidiary_entity_type = getattr(subsidiary, 'entity_type', '')
                line.subsidiary_code = getattr(subsidiary, 'code', '')
                line.subsidiary_name = getattr(subsidiary, 'display_name', '')
            line_objs.append(line)

        JournalLine.objects.bulk_create(line_objs)
        PostingEngine().post_entry(entry, create=True)
        # Auto-post: a fully-approved material issue's voucher is finalized to POSTED
        # (post_entry only assigns the doc-no + flips status for reversals).
        if entry.status != 'POSTED':
            entry.status = 'POSTED'
            entry.save(update_fields=['status'])
        return entry

    def _get_warehouse_subsidiary(self, issue):
        """Resolve the WAREHOUSE sub-ledger entity for the issue's warehouse (best-effort)."""
        try:
            from accounting.subsidiary_ledger_management.utils.sub_ledger_resolvers import (
                ResolversAndValidators,
            )
            return ResolversAndValidators().resolve_warehouse_subsidiary(
                issue.company, issue.warehouse
            )
        except Exception:
            return None

    def _get_project_subsidiary(self, issue):
        """Resolve the PROJECT sub-ledger entity for the issue's project (best-effort).
        Used to tag the Direct-Cost debit legs so non-budget project consumption is
        traceable per project in the sub-ledger."""
        if not getattr(issue, 'project_id', None):
            return None
        try:
            from accounting.subsidiary_ledger_management.utils.sub_ledger_resolvers import (
                ResolversAndValidators,
            )
            return ResolversAndValidators().resolve_project_subsidiary(
                issue.company, issue.project
            )
        except Exception:
            return None

    def _get_journal(self, company):
        """
        Reuse the procurement default GRN journal as the inventory posting journal.
        (Inventory movements post to the same purchase/inventory journal; a dedicated
        material-issue journal can be added to the config later.)
        """
        from procurement.purchase_payable.models import ProcurementAccountingConfig
        try:
            config = ProcurementAccountingConfig.objects.select_related(
                'default_grn_journal',
            ).get(company=company)
        except ProcurementAccountingConfig.DoesNotExist:
            raise ValidationError(
                f'No Procurement Accounting Config found for company '
                f'"{getattr(company, "company_name", company.pk)}". '
                'Configure the inventory journal before approving material issues.'
            )
        journal = config.default_grn_journal
        if not journal:
            raise ValidationError(
                'No default inventory journal configured (default_grn_journal). '
                'Set it before approving material issues.'
            )
        return journal

    def _get_open_period(self, company, date):
        period = FiscalPeriod.objects.filter(
            fiscal_year__company=company,
            start_date__lte=date,
            end_date__gte=date,
            status='OPEN',
        ).first()
        if not period:
            raise ValidationError(
                f'No OPEN fiscal period found for date {date}. '
                'Open the appropriate fiscal period before approving this material issue.'
            )
        return period

    def _get_base_currency(self, company):
        from accounting.models import CompanyAccountingConfig
        try:
            # CompanyAccountingConfig is keyed by the company FK (a CompanyModelSnapShot),
            # not a `company_reference_id` column.
            config = CompanyAccountingConfig.objects.select_related('currency').get(
                company=company
            )
            return config.currency
        except Exception:
            raise ValidationError(
                'Could not determine base currency from accounting config.'
            )
