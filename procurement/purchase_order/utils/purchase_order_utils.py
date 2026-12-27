import logging
from decimal import Decimal, ROUND_HALF_UP
from django.db import transaction
from django.utils import timezone
from django.core.exceptions import ValidationError

from rest_framework.response import Response
from rest_framework import status as STATUS

from system_manager.error_flattener import flatten_error
from snapshot.models import EmployeeModelSnapshot
from authentication.user_handler import UserHandler
from audit.mixins import AuditLogMixin

from procurement.purchase_order.models import (
    PurchaseOrder, PurchaseOrderLineItems, PurchaseOrderStatusChoices,
    RequisitionRaisedForPO, PurchaseOrderAdjustment, PurchaseOrderChallan,
    PurchaseOrderSettlementMode,
)
from procurement.quotation.models import RequestForQuotation
from requisition_management.models import (Requisition)
from requisition_management.serializers.line_item_serializers import LineItemListSerializer
from procurement.transaction_log.utils.transaction_log_utils import TransactionLogUtils
from procurement.transaction_log.models import TransactionType
from django.contrib.contenttypes.models import ContentType
from django.utils.text import capfirst
from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval
from snapshot.models import CompanyModelSnapShot
from snapshot.serializers import CompanyModelSnapshotListSerializer,EmployeeModelSnapshotListSerializer
from sync_consumer.utils import HRMServiceClient
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.metadata_builder import MetadataBuilder
from audit.models import CRUDLog
from django.utils.timezone import localtime
from audit.utils import _format_field_name,_format_change_display
from django.core.exceptions import ValidationError
from django.db import DatabaseError
from supplier_management.models import Supplier
from procurement.purchase_order.utils.po_amount_rules import (
    ADD, DEDUCT, POAmountError, error_response_body, grand_total_error, header_amount_errors,
    item_cost_error, line_amount_errors, line_figures, parse_adjustments, po_totals, raise_if,
    to_decimal,
)
from accounting.models import Currency
from accounting.serializers import CurrencyListSerializer
from django.db.models import Q
from inventory_management.models import Item,UnitOfMeasure
from procurement.terms_and_conditions.models import TermsandConditions
from ..serializers.purchase_order_serializers import PODetailSerializer
from procurement.purchase_order.utils.raise_line_availability import (
    open_lines, po_quantity_by_line, raises_with_open_lines,
)

NOTIFICATION_LINK_DICT = {
    'Purchase Order': 'procurement-management/purchase-order/{id}?company_id={company_id}'
}

logger = logging.getLogger(__name__)

PO_CREATION_TYPES = {'direct': 'Direct', 'from_raised_po': 'From Raised PO', 'from_requisition': 'From Requisition'}

_THREE = Decimal('0.001')
_ZERO = Decimal('0')

# A shop bill is "claimed" once it sits on any purchase that still counts — a
# cancelled PO releases its challans so a mistyped purchase can be redone.
_CLAIMING_PO_STATUSES = [
    s for s in PurchaseOrderStatusChoices.values
    if s != PurchaseOrderStatusChoices.CANCELLED
]


def _clean_doc_no(value):
    return (str(value).strip() or None) if value not in (None, '') else None


def _shop_bills_from_payload(payload):
    """Normalize the `shop_bills` list of an employee-settled purchase.

    Each row is `{ref, supplier_id, challan_no, invoice_no, challan_date, remarks}`.
    `ref` is the client-side handle the line items point at through
    `shop_bill_ref`; it never reaches the database.
    """
    rows = payload.get('shop_bills')
    if rows is None:
        return None
    if not isinstance(rows, (list, tuple)):
        raise ValidationError({'shop_bills': 'shop_bills must be a list.'})

    normalized = []
    seen = set()
    for idx, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise ValidationError({'shop_bills': f'Shop bill {idx}: expected an object.'})
        supplier_id = row.get('supplier_id') or row.get('supplier')
        if not supplier_id:
            raise ValidationError({'shop_bills': f'Shop bill {idx}: a shop is required.'})
        challan_no = _clean_doc_no(row.get('challan_no'))
        invoice_no = _clean_doc_no(row.get('invoice_no'))
        if not challan_no and not invoice_no:
            raise ValidationError({'shop_bills': (
                f'Shop bill {idx}: a challan number or an invoice number is required.'
            )})
        key = (str(supplier_id), (challan_no or '').lower(), (invoice_no or '').lower())
        if key in seen:
            raise ValidationError({'shop_bills': (
                f'Shop bill {idx}: the same shop and document number appears twice on this purchase.'
            )})
        seen.add(key)
        normalized.append({
            'ref': str(row.get('ref') or row.get('id') or idx),
            'supplier_id': supplier_id,
            'challan_no': challan_no,
            'invoice_no': invoice_no,
            'challan_date': row.get('challan_date') or None,
            'remarks': row.get('remarks') or None,
        })
    return normalized


def _duplicate_claim_error(company_id, rows, exclude_po_id=None):
    """Has one of these shop bills already been claimed on another purchase?

    Without this the same cash memo can be expensed twice — once per PO — and
    the employee is paid for it twice.
    """
    for row in rows:
        qs = PurchaseOrderChallan.objects.filter(
            purchase_order__company_id=company_id,
            purchase_order__status__in=_CLAIMING_PO_STATUSES,
            supplier_id=row['supplier_id'],
        )
        if row['challan_no']:
            qs = qs.filter(challan_no__iexact=row['challan_no'])
        else:
            qs = qs.filter(challan_no__isnull=True)
        if row['invoice_no']:
            qs = qs.filter(invoice_no__iexact=row['invoice_no'])
        else:
            qs = qs.filter(invoice_no__isnull=True)
        if exclude_po_id:
            qs = qs.exclude(purchase_order_id=exclude_po_id)
        existing = qs.select_related('purchase_order', 'supplier').first()
        if existing is not None:
            doc = existing.document_no
            return (
                f'{existing.supplier.supplier_name} — {doc} has already been claimed on '
                f'Purchase Order {existing.purchase_order.po_no}.'
            )
    return None


def _po_supplier_label(po):
    """What to show where a PO's single supplier used to be printed.

    An employee-settled purchase has no supplier: it names its shops instead,
    and collapses to a count once there are more than two.
    """
    if po.supplier_id:
        return po.supplier.supplier_name
    names = list(dict.fromkeys(
        po.shop_bills.select_related('supplier').values_list('supplier__supplier_name', flat=True)
    ))
    if not names:
        return 'No Supplier Assigned'
    if len(names) <= 2:
        return ' + '.join(names)
    return f'{len(names)} local shops'


def _settlement_mode(payload, default=PurchaseOrderSettlementMode.SUPPLIER):
    raw = payload.get('settlement_mode') or default
    raw = str(raw).upper()
    if raw not in PurchaseOrderSettlementMode.values:
        raise ValidationError({'settlement_mode': f'Unknown settlement mode: {raw}.'})
    return raw

# Raise statuses that can still take a PO for their remaining lines. PO_CREATED / PO_APPROVED
# are included because a raise can be converted piecemeal — see raise_line_availability.
_PO_CREATABLE_RAISE_STATUSES = ('PENDING', 'RFQ', 'PO_CREATED', 'PO_APPROVED')

# PO statuses that commit quantity against a requisition line ceiling
_COMMITTED_PO_STATUSES = {
    PurchaseOrderStatusChoices.PENDING_APPROVAL,
    PurchaseOrderStatusChoices.APPROVED,
    PurchaseOrderStatusChoices.SENT_TO_VENDOR,
    PurchaseOrderStatusChoices.PARTIALLY_RECEIVED,
    PurchaseOrderStatusChoices.FULLY_RECEIVED,
    PurchaseOrderStatusChoices.PARTIALLY_BILLED,
    PurchaseOrderStatusChoices.FULLY_BILLED,
}


def _check_requisition_quantity_ceiling(po, include_self=True):
    """
    For each PO line that references a requisition line item, verify that the
    total ordered quantity across all committed POs does not exceed the
    requisition line's approved quantity.

    include_self=True  — PO is already in a committed status (approval gate).
    include_self=False — PO is still DRAFT (submission gate); its lines are
                         added explicitly so the aggregate excludes this PO.

    Returns a (possibly empty) list of violation dicts.
    """
    from django.db.models import Sum

    violations = []
    lines = po.line_items.filter(
        tagged_requisition_line__isnull=False
    ).select_related(
        'tagged_requisition_line__requisition',
        'item',
    )

    for po_line in lines:
        req_line = po_line.tagged_requisition_line
        req_qty = req_line.requisition_quantity

        base_qs = PurchaseOrderLineItems.objects.filter(
            tagged_requisition_line=req_line,
            purchase_order__status__in=_COMMITTED_PO_STATUSES,
        )
        if not include_self:
            base_qs = base_qs.exclude(purchase_order=po)

        committed = base_qs.aggregate(total=Sum('ordered_quantity'))['total'] or _ZERO
        if not include_self:
            committed += po_line.ordered_quantity or _ZERO

        if committed > req_qty:
            overage = committed - req_qty
            violations.append({
                'po_line_no':      po_line.line_no,
                'item':            po_line.item.name,
                'req_no':          req_line.requisition.requisition_no,
                'req_line_no':     req_line.line_no,
                'requisition_qty': req_qty,
                'committed_qty':   committed,
                'overage':         overage,
            })

    return violations


def _format_req_qty_violation(v):
    return (
        f"Line {v['po_line_no']} — {v['item']}: "
        f"Requisition {v['req_no']} line {v['req_line_no']} allows "
        f"{v['requisition_qty']} units. "
        f"Total committed across active POs: {v['committed_qty']} "
        f"(over by {v['overage']}). "
        f"Reduce ordered quantity or cancel a conflicting PO."
    )

# â”€â”€ Standalone helpers (imported by quotation_comparison_utils) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


def recalculate_po_totals(po):
    """
    Recompute all line-level VAT/AIT amounts and line_total,
    then aggregate into the PO header using .update() to avoid recursion.

    Called after every PO line item create / update / delete.
    Also called by _generate_pos_from_cs().

    The arithmetic is shared with the write-path validation (po_amount_rules), so what is
    checked before a save is exactly what gets stored. Each addition and deduction is applied
    once: line VAT/AIT/discounts inside line_total, PO-level adjustments only in grand_total.
    The header default rates are never applied.
    """
    lines = list(po.line_items.select_related('vat_tax_code', 'ait_tax_code'))

    for line in lines:
        # Tax codes are the master: snapshot their rate onto the line's percentage so
        # historical amounts never drift if a code's rate later changes.
        f = line_figures(line)
        PurchaseOrderLineItems.objects.filter(pk=line.pk).update(
            value_added_tax_percentage=f['vat_pct'],
            advance_income_tax_percentage=f['ait_pct'],
            value_added_tax_amount=f['vat'],
            advance_income_tax_amount=f['ait'],
            line_total=f['line_total'],
        )

    # PO-level adjustments live in their own rows, so line recalcs never wipe them
    totals = po_totals(lines, po.adjustments.all())
    PurchaseOrder.objects.filter(pk=po.pk).update(**totals)
    # Keep in-memory state consistent for callers that hold this instance
    for field, value in totals.items():
        setattr(po, field, value)


# Header keys renamed to default_* — the old spelling is still accepted on writes.
_LEGACY_HEADER_KEYS = {
    'default_value_added_tax_percentage': 'value_added_tax_percentage',
    'default_advance_income_tax_percentage': 'advance_income_tax_percentage',
}

_HEADER_AMOUNT_FIELDS = {
    'default_value_added_tax_percentage': 'Default VAT %',
    'default_advance_income_tax_percentage': 'Default AIT %',
}


def _adjustments_from_payload(payload):
    """
    The ``adjustments`` list, validated. Clients built before adjustments existed send one
    "others" charge and an additional discount instead; those are turned into rows.
    Returns None when the payload says nothing about adjustments.
    """
    if 'adjustments' in payload:
        return parse_adjustments(payload.get('adjustments'))

    legacy_keys = ('others_additional_particulars_amount', 'additional_discount_amount', 'discount_amount')
    if not any(key in payload for key in legacy_keys):
        return None
    rows = []
    others = to_decimal(payload.get('others_additional_particulars_amount'), 'Other charges', default=_ZERO)
    if others:
        rows.append({
            'name': (payload.get('others_additional_particulars') or '').strip() or 'Other charges',
            'direction': ADD, 'amount': others,
        })
    # Older clients still send the header discount as discount_amount
    additional = to_decimal(
        payload.get('additional_discount_amount', payload.get('discount_amount')),
        'Additional discount', default=_ZERO,
    )
    if additional:
        rows.append({'name': 'Additional discount', 'direction': DEDUCT, 'amount': additional})
    return parse_adjustments(rows)


def _replace_adjustments(po, rows, employee):
    """Store ``rows`` (clean dicts) as the PO's adjustments, in order."""
    PurchaseOrderAdjustment.objects.filter(purchase_order=po).delete()
    PurchaseOrderAdjustment.objects.bulk_create([
        PurchaseOrderAdjustment(
            purchase_order=po, sequence=idx, name=row['name'],
            direction=row['direction'], amount=row['amount'],
            in_item_cost=row.get('in_item_cost', True), created_by=employee,
        )
        for idx, row in enumerate(rows, start=1)
    ])


def _adjustments_snapshot(adjustments):
    return [
        f"{'+' if a['direction'] == ADD else '−'} {a['name']}: {a['amount']}"
        f"{'' if a.get('in_item_cost', True) else ' (not in item cost)'}"
        for a in adjustments
    ]


def _payload_value(payload, key, legacy_key):
    """``payload[key]``, falling back to the pre-rename ``legacy_key`` older clients send."""
    value = payload.get(key)
    return value if value is not None else payload.get(legacy_key)


def _recovery_percent(value):
    """PO advance recovery %: blank → None (recover as much as is available), else 0 < % ≤ 100."""
    if value is None or value == '':
        return None
    parsed = to_decimal(value, 'Advance recovery %')
    if parsed <= _ZERO or parsed > Decimal('100'):
        raise POAmountError('Advance recovery % must be more than 0 and at most 100 (leave it blank to '
                            'recover as much as the advances allow).')
    return parsed


def _resolve_default_currency(company_snapshot=None):
    """
    Return (purchase_currency, exchange_currency, exchange_rate=1)
    using the company's configured base currency.

    Used when generating CS-approved POs where no currency was explicitly specified.
    Falls back to the first active currency if AccountingConfig is not configured.
    """
    from accounting.models import Currency

    # Try company AccountingConfig
    try:
        from accounting.models import CompanyAccountingConfig
        config = (
            CompanyAccountingConfig.objects.filter(company=company_snapshot).first()
            if company_snapshot
            else None
        )
        if config and config.currency_id:
            currency = config.currency
            return currency, currency, Decimal('1')
    except Exception:
        pass

    # Fallback: first available currency
    currency = Currency.objects.first()
    if currency:
        return currency, currency, Decimal('1')

    raise ValidationError(
        'No active currency found. Please configure currencies before creating purchase orders.'
    )


class PurchaseOrderUtils:
    """Business logic for PurchaseOrder management."""

    def __init__(self, request):
        self.request = request
        self.user_company,self.user_companies = self.user_access_service_utils.get_user_company()
        self.user_locations = self.user_access_service_utils.get_user_location()[1]

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    def utility_informations(self):
        """
        MetadataBuilder contract: ``?static=true`` for choices and companies, and
        ``?<key>=true`` for one paginated block (``<key>_page`` / ``<key>_search``).
        ``requisition_lines`` is the chosen source document's lines, so it is
        returned whole once ``po_creation_type`` and its id are given.
        """
        builder = MetadataBuilder(self.request, user_locations=self.user_locations)
        if builder.wants('static'):
            builder.add_choices('po_creation_type', PO_CREATION_TYPES)
            builder.add_choices('purchase_order_status', PurchaseOrderStatusChoices.choices)
            builder.add_companies(self.user_companies)
        if builder.wants('terms_and_conditions'):
            builder.add_list('terms_and_conditions',
                             TermsandConditions.objects.filter(company__id=builder.require_company()).order_by('-created_at'),
                             ['id', 'title', 'terms_and_conditions'], ['title'])
        if builder.wants('suppliers'):
            builder.add_list('suppliers',
                             Supplier.objects.filter(company__id=builder.require_company()).order_by('supplier_name'),
                             ['id', 'supplier_name', 'country'], ['supplier_name', 'vendor_code'])
        if builder.wants('employees'):
            builder.add_page('employees', self._employee_queryset(builder.require_company()),
                             lambda objs: EmployeeModelSnapshotListSerializer(objs, many=True).data,
                             ['employee_id', 'employee_full_name'])
        if builder.wants('currencies'):
            builder.add_page('currencies',
                             Currency.objects.filter(company__id=builder.require_company()).order_by('code'),
                             lambda objs: CurrencyListSerializer(objs, many=True).data, ['code', 'name'])
        if builder.wants('raised_for_po'):
            builder.add_page('raised_for_po', self._raised_for_po_queryset(builder.require_company()),
                             lambda objs: [{'id': r.pk, 'raised_no': r.raise_no,
                                            'requisition_no': r.requisition_no.requisition_no} for r in objs],
                             ['raise_no', 'requisition_no__requisition_no'])
        if builder.wants('requisitions'):
            builder.add_list('requisitions',
                             Requisition.objects.filter(project__project_type__company__id=builder.require_company(),
                                                        project__project_location__in=self.user_locations,
                                                        requisition_status__in=['SUBMITTED', 'APPROVED']).order_by('-created_at'),
                             ['id', 'requisition_no'], ['requisition_no'])
        if builder.wants('rfq'):
            builder.add_list('rfq',
                             RequestForQuotation.objects.filter(
                                 raised_requisition_for_po__requisition_no__project__project_type__company__id=builder.require_company(),
                                 status__in=['DRAFT', 'PUBLISHED']).order_by('-created_at'),
                             ['id', 'rfq_no'], ['rfq_no'])
        if builder.wants('items'):
            builder.add_item()
        if builder.wants('uom'):
            builder.add_unit_of_measure()
        if builder.wants('requisition_lines'):
            po_creation_type = builder.param('po_creation_type')
            requisition_pk = builder.param('requisition_pk')
            raised_for_po = builder.param('raised_for_po_id')
            if po_creation_type == 'from_requisition' and requisition_pk:
                builder.add_value('requisition_lines', self._get_requisition_lines(requisition_pk))
            elif po_creation_type == 'from_raised_po' and raised_for_po:
                builder.add_value('requisition_lines', self._get_requisition_lines_from_raised_for_po(raised_for_po))
        return builder.build()

    def _employee_queryset(self, company_id):
        company = CompanyModelSnapShot.objects.get(id=company_id)
        return EmployeeModelSnapshot.objects.filter(
            company_reference_id=company.reference_id,
            employee_status='Active',
            working_location_id__in=self.fetch_user_location_ids(),
        ).order_by('employee_full_name')

    def _raised_for_po_queryset(self, company_id):
        # RFQ raises stay out of this list: their POs come through the RFQ / CS flow.
        queryset = RequisitionRaisedForPO.objects.select_related('requisition_no').filter(
            requisition_no__project__project_type__company__id=company_id,
            requisition_no__project__project_location__in=self.user_locations,
            status__in=['PENDING', 'PO_CREATED', 'PO_APPROVED'])
        return raises_with_open_lines(queryset).order_by('-created_at')

    def _get_po_supplier_detail(self,raised_for_po):
        try:
            po = PurchaseOrder.objects.get(source_rfq__id=raised_for_po)
            return PODetailSerializer(po,many=True).data
        except Exception:
            raise

    def _get_employee_snapshot(self):
        try:
            user_data = UserHandler(self.request).prepare_user_data(self.request.user)
            employee_id = user_data.get('user_id')
            if employee_id:
                return EmployeeModelSnapshot.objects.filter(
                    employee_id=employee_id
                ).order_by('-created_at').first()
        except Exception:
            pass
        return None

    def _get_po(self, pk):
        try:
            # Scope on the PO's own company FK. The requisition chain is NULL for a
            # Direct Purchase (and the supplier may be NULL too), so dereferencing
            # it here used to exclude or crash on exactly those POs.
            instance = SystemManager.validate_user_access(PurchaseOrder,pk,self.user_companies,{"company__in":self.user_companies})
            return instance, None
        except PurchaseOrder.DoesNotExist:
            return None, 'Purchase Order not found.'
        
    def _get_requisitions(self,company_id,requisition_no):
        try:
            if not company_id:
                raise ValidationError("Company ID is required")
            if requisition_no:
                # Same location scope as _get_requisition_lines, so every result can be loaded.
                requisitions = list(Requisition.objects.filter(project__project_type__company__id=company_id,
                                                            project__project_location__in=self.user_locations,
                                                            requisition_status__in=['SUBMITTED','APPROVED'])
                                                            .filter(
                                                                Q(requisition_no__icontains=requisition_no)
                                                            )
                                                            .order_by('-created_at').values('id','requisition_no'))
                return requisitions
            return []
        except Exception:
            raise

    def _get_requisition_lines(self,requisition_id):
        try:
            requisition = Requisition.objects.get(id=requisition_id,
                                                  project__project_location__in=self.user_locations)
            return LineItemListSerializer(requisition.line_items.all(),many=True).data
        except Exception:
            raise
        
    def _get_requisition_raised_for_po(self,company_id,search=None):
        try:
            data = []
            # RFQ raises stay out of this list: their POs come through the RFQ / CS flow.
            raised_for_po = RequisitionRaisedForPO.objects.select_related('requisition_no').filter(requisition_no__project__project_type__company__id=company_id,
                                                                                                  requisition_no__project__project_location__in=self.user_locations,
                                                                                                  status__in=['PENDING', 'PO_CREATED', 'PO_APPROVED'])
            if search and search.strip():
                term = search.strip()
                raised_for_po = raised_for_po.filter(
                    Q(raise_no__icontains=term) | Q(requisition_no__requisition_no__icontains=term)
                )
            raised_for_po = raises_with_open_lines(raised_for_po).order_by('-created_at')
            for item in raised_for_po:
                data.append({
                    'id':item.pk,
                    'raised_no':item.raise_no,
                    'requisition_no':item.requisition_no.requisition_no,
                })
            return data
        except Exception:
            raise

    def _get_requisition_lines_from_raised_for_po(self,requisition_raised_for_po_pk):
        try:
            raised_for_po = RequisitionRaisedForPO.objects.get(id=requisition_raised_for_po_pk,
                                                               requisition_no__project__project_location__in=self.user_locations)
            # Only lines not yet fully on a PO, each with the quantity still to order.
            lines = list(open_lines(raised_for_po.requisition_line_items.all()).order_by('line_no'))
            data = LineItemListSerializer(lines, many=True).data
            for row, line in zip(data, lines):
                row['remaining_po_quantity'] = str(line.remaining_po_quantity)
            return data
        except Exception:
            raise

    def fetch_user_location_ids(self):
        return [loc.reference_id for loc in self.user_locations]

    def fetch_pos(self, params):
        """Return filtered queryset of PurchaseOrders."""

        if not params.get('company_id'):
            raise ValidationError("Company ID is required")
        company_id = params.get('company_id')
        # The list serializer counted each order's lines and looked up its first
        # tagged requisition line with two queries per row; both are subqueries here.
        from django.db.models import Count, IntegerField, OuterRef, Subquery
        from django.db.models.functions import Coalesce
        from procurement.purchase_order.models import PurchaseOrderLineItems
        order_lines = PurchaseOrderLineItems.objects.filter(purchase_order=OuterRef('pk'))
        qs = PurchaseOrder.objects.select_related(
            'supplier', 'requisition', 'requisition__requisition_no', 'source_rfq',
            'purchase_currency', 'created_by', 'settlement_employee',
        ).prefetch_related(
            # The list's supplier column reads the shop names of an employee purchase.
            'shop_bills__supplier',
        ).filter(company__id=company_id).annotate(
            line_items_total=Coalesce(
                Subquery(
                    order_lines.order_by().values('purchase_order')
                    .annotate(n=Count('pk')).values('n')[:1],
                    output_field=IntegerField(),
                ),
                0,
            ),
            first_tagged_requisition_no=Subquery(
                order_lines.filter(tagged_requisition_line__isnull=False)
                .order_by('line_no')
                .values('tagged_requisition_line__requisition__requisition_no')[:1]
            ),
        )

        if params.get('status'):
            qs = qs.filter(status=params['status'])
        if params.get('supplier'):
            # A shop on an employee purchase is a supplier too — filtering by it
            # must find the purchases its items were bought on.
            qs = qs.filter(
                Q(supplier_id=params['supplier'])
                | Q(shop_bills__supplier_id=params['supplier'])
            ).distinct()
        if params.get('rfq'):
            qs = qs.filter(source_rfq_id=params['rfq'])
        if params.get('raised_for_po'):
            qs = qs.filter(requisition__raise_no=params['raised_for_po'])
        if params.get('date_from'):
            qs = qs.filter(created_at__date__gte=params['date_from'])
        if params.get('date_to'):
            qs = qs.filter(created_at__date__lte=params['date_to'])
        if params.get('po_creation_type'):
            qs = qs.filter(po_creation_mode=params.get('po_creation_type'))
        if params.get('settlement_mode'):
            qs = qs.filter(settlement_mode=params['settlement_mode'])
        if params.get('search'):
            search = params.get('search')
            qs = qs.filter(
                Q(po_no__icontains=search)|
                Q(requisition__requisition_no__requisition_no__icontains=search)
            )

        return qs.order_by('-created_at')

    def get_po_detail(self, pk):
        return self._get_po(pk)

    @transaction.atomic
    def create_po(self, payload):
        employee = self._get_employee_snapshot()
        creation_type = payload.get('po_creation_type','direct')

        company_id = payload.get('company_id', None)
        if not company_id:
            return Response(
                {'error': 'Company ID is required.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        SystemManager._check_user_company_permission(self.user_companies, company_id)

        raised_for_po_id = payload.get('raised_for_po_id', None)
        raised_for_po = None
        valid_raised_po_line_ids = None

        if creation_type == 'from_raised_po':
            if not raised_for_po_id:
                return Response(
                    {'error': 'raised_for_po_id is required for from_raised_po creation type.'},
                    status=STATUS.HTTP_400_BAD_REQUEST,
                )
            try:
                raised_for_po = RequisitionRaisedForPO.objects.select_for_update().get(
                    pk=raised_for_po_id
                )
            except RequisitionRaisedForPO.DoesNotExist:
                return Response(
                    {'error': 'Raised Requisition for PO not found.'},
                    status=STATUS.HTTP_404_NOT_FOUND,
                )

            if raised_for_po.status not in _PO_CREATABLE_RAISE_STATUSES:
                return Response({
                    'error': (
                        f'A PO cannot be created from Raised Requisition {raised_for_po.raise_no}. '
                        f'Current status: {raised_for_po.get_status_display()}.'
                    )
                }, status=STATUS.HTTP_400_BAD_REQUEST)

            if not open_lines(raised_for_po.requisition_line_items.all()).exists():
                return Response({
                    'error': (
                        f'All items of Raised Requisition {raised_for_po.raise_no} have already '
                        f'been converted to Purchase Orders.'
                    )
                }, status=STATUS.HTTP_400_BAD_REQUEST)

            valid_raised_po_line_ids = set(
                str(pk) for pk in raised_for_po.requisition_line_items.values_list('id', flat=True)
            )

        try:
            settlement_mode = _settlement_mode(payload)
            shop_bill_rows = _shop_bills_from_payload(payload)
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

        is_employee_settled = settlement_mode == PurchaseOrderSettlementMode.EMPLOYEE
        settlement_employee = None

        supplier_id = payload.get('supplier_id')
        if is_employee_settled:
            # No supplier at all: the shops are document detail, the buyer is the party.
            if creation_type != 'direct':
                return Response(
                    {'error': 'Only a Direct Purchase can be settled with an employee.'},
                    status=STATUS.HTTP_400_BAD_REQUEST,
                )
            supplier_id = None
            settlement_employee_id = payload.get('settlement_employee_id') or payload.get('settlement_employee')
            if settlement_employee_id:
                settlement_employee = EmployeeModelSnapshot.objects.filter(
                    employee_id=settlement_employee_id,
                ).order_by('-created_at').first()
                if settlement_employee is None:
                    return Response(
                        {'error': f'Employee {settlement_employee_id} not found.'},
                        status=STATUS.HTTP_400_BAD_REQUEST,
                    )
            else:
                # Default to the person recording the purchase — usually the buyer.
                settlement_employee = employee
            if settlement_employee is None:
                return Response(
                    {'error': 'The employee who paid for the purchase is required.'},
                    status=STATUS.HTTP_400_BAD_REQUEST,
                )
            company = CompanyModelSnapShot.objects.filter(pk=company_id).first()
            if company is not None and settlement_employee.company_reference_id != company.reference_id:
                return Response(
                    {'error': 'The purchasing employee must belong to the same company as the purchase.'},
                    status=STATUS.HTTP_400_BAD_REQUEST,
                )
            if not shop_bill_rows:
                return Response(
                    {'error': 'At least one shop bill is required for an employee-settled purchase.'},
                    status=STATUS.HTTP_400_BAD_REQUEST,
                )
            shop_supplier_ids = {str(r['supplier_id']) for r in shop_bill_rows}
            known = set(
                str(pk) for pk in Supplier.objects.filter(
                    id__in=list(shop_supplier_ids), company_id=company_id,
                ).values_list('id', flat=True)
            )
            unknown = shop_supplier_ids - known
            if unknown:
                return Response(
                    {'error': f"Shop not found in this company: {', '.join(sorted(unknown))}."},
                    status=STATUS.HTTP_400_BAD_REQUEST,
                )
            duplicate = _duplicate_claim_error(company_id, shop_bill_rows)
            if duplicate:
                return Response({'error': duplicate}, status=STATUS.HTTP_400_BAD_REQUEST)
        elif not supplier_id:
            return Response(
                {'error': 'supplier_id is required.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        line_items_data = payload.get('line_items', [])
        if not line_items_data:
            return Response(
                {'error': 'At least one line item is required.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        # Resolve required FK fields
        purchase_currency_id = payload.get('purchase_currency_id')
        exchange_currency_id = payload.get('exchange_currency_id')
        # Header rates are defaults for new lines. Older clients send them under the
        # pre-rename keys, which are still accepted.
        default_vat_raw = _payload_value(payload, 'default_value_added_tax_percentage', 'value_added_tax_percentage')
        default_ait_raw = _payload_value(payload, 'default_advance_income_tax_percentage', 'advance_income_tax_percentage')

        if not purchase_currency_id or not exchange_currency_id:
            return Response(
                {'error': 'purchase_currency_id and exchange_currency_id are required.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        expected_delivery_date = payload.get('expected_delivery_date')
        delivery_address = payload.get('delivery_address', '')
        delivery_contact_person = payload.get('delivery_contact_person')
        if delivery_contact_person:
            delivery_contact_person = EmployeeModelSnapshot.objects.get(employee_id=delivery_contact_person)
        delivery_contact_person_contact_no = payload.get('delivery_contact_person_contact_no')
        remarks=payload.get('remarks', '')
        terms_and_conditions_id=payload.get('terms_and_conditions_id')
        terms_and_conditions_text = payload.get('terms_and_conditions_text')
        terms_and_condition = None
        if terms_and_conditions_id:
            terms_and_condition = TermsandConditions.objects.filter(id=terms_and_conditions_id).first()
            if not terms_and_condition:
                return Response(
                    {'error': f'Terms and conditions template {terms_and_conditions_id} does not exist.'},
                    status=STATUS.HTTP_400_BAD_REQUEST,
                )
            if not terms_and_conditions_text:
                terms_and_conditions_text = terms_and_condition.terms_and_conditions

        exchange_rate=Decimal(str(payload.get('exchange_rate', '1')))
        if not expected_delivery_date:
            return Response(
                {'error': 'expected_delivery_date is required.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        # Amount rules — checked on the whole projected PO before anything is written.
        try:
            default_vat = to_decimal(default_vat_raw, 'Default VAT %', default=_ZERO)
            default_ait = to_decimal(default_ait_raw, 'Default AIT %', default=_ZERO)
            recovery_percent = _recovery_percent(payload.get('advance_recovery_percent'))
            if is_employee_settled:
                # Nothing is withheld from a cash memo, and there is no supplier
                # advance to recover against.
                default_ait = _ZERO
                recovery_percent = None
            adjustments = _adjustments_from_payload(payload) or []
            errors = header_amount_errors(default_vat=default_vat, default_ait=default_ait)
            parsed_lines = []
            for idx, li_data in enumerate(line_items_data, start=1):
                label = f'Line {idx}'
                line = PurchaseOrderLineItems(
                    ordered_quantity=to_decimal(li_data.get('ordered_quantity'), f'{label}: ordered quantity', default=_ZERO),
                    unit_price=to_decimal(li_data.get('unit_price'), f'{label}: unit price', default=_ZERO),
                    value_added_tax_percentage=to_decimal(li_data.get('value_added_tax_percentage'), f'{label}: VAT %', default=_ZERO),
                    advance_income_tax_percentage=(
                        _ZERO if is_employee_settled
                        else to_decimal(li_data.get('advance_income_tax_percentage'), f'{label}: AIT %', default=_ZERO)
                    ),
                    discount_amount=to_decimal(li_data.get('discount_amount'), f'{label}: discount', default=_ZERO),
                )
                errors += line_amount_errors(line, label=label)
                parsed_lines.append(line)
            raise_if(errors)
            raise_if([
                grand_total_error(po_totals(parsed_lines, adjustments)['grand_total']),
                item_cost_error(parsed_lines, adjustments),
            ])
        except POAmountError as exc:
            return Response(error_response_body(exc), status=STATUS.HTTP_400_BAD_REQUEST)

        if creation_type == 'from_raised_po':
            quantity_error = self._raised_line_quantity_error(line_items_data, parsed_lines)
            if quantity_error:
                return Response({'error': quantity_error}, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            # Create PO header
            po = PurchaseOrder(
                company_id=company_id,
                requisition=raised_for_po,
                supplier_id=supplier_id,
                purchase_currency_id=purchase_currency_id,
                exchange_currency_id=exchange_currency_id,
                exchange_rate=exchange_rate,
                default_value_added_tax_percentage=default_vat,
                default_advance_income_tax_percentage=default_ait,
                expected_delivery_date=expected_delivery_date,
                delivery_address=delivery_address,
                delivery_contact_person=delivery_contact_person,
                delivery_contact_person_contact_no=delivery_contact_person_contact_no,
                terms_and_conditions=terms_and_condition,
                terms_and_conditions_text=terms_and_conditions_text,
                remarks=remarks,
                advance_recovery_percent=recovery_percent,
                purchaser=employee,
                created_by=employee,
                po_creation_mode = creation_type,
                settlement_mode=settlement_mode,
                settlement_employee=settlement_employee,
            )
            po.save()

            # Shop bills first: the lines point at them.
            shop_bills_by_ref = {}
            for row in (shop_bill_rows or []):
                shop_bills_by_ref[row['ref']] = PurchaseOrderChallan.objects.create(
                    purchase_order=po,
                    supplier_id=row['supplier_id'],
                    challan_no=row['challan_no'],
                    invoice_no=row['invoice_no'],
                    challan_date=row['challan_date'],
                    remarks=row['remarks'],
                    created_by=employee,
                )
            for idx, li_data in enumerate(line_items_data, start=1):
                item_id = li_data.get('item_id')
                order_unit_id = li_data.get('order_unit_id')
                ordered_quantity = li_data.get('ordered_quantity', 0)
                unit_price = li_data.get('unit_price', 0)

                if not item_id or not order_unit_id:
                    raise ValidationError(
                        f'Line {idx}: item_id and order_unit_id are required.'
                    )

                tagged_req_line_id = li_data.get('tagged_requisition_line_id')

                if creation_type == 'from_requisition' and not tagged_req_line_id:
                    raise ValidationError(
                        f'Line {idx}: tagged_requisition_line_id is required for from_requisition creation type.'
                    )

                if creation_type == 'from_raised_po':
                    if not tagged_req_line_id:
                        raise ValidationError(
                            f'Line {idx}: tagged_requisition_line_id is required for from_raised_po creation type.'
                        )
                    if str(tagged_req_line_id) not in valid_raised_po_line_ids:
                        raise ValidationError(
                            f'Line {idx}: tagged_requisition_line_id {tagged_req_line_id} does not belong to the selected Raised PO.'
                        )

                challan = None
                if is_employee_settled:
                    ref = li_data.get('shop_bill_ref')
                    if ref is None and len(shop_bills_by_ref) == 1:
                        # A single-shop purchase needs no per-line handle.
                        challan = next(iter(shop_bills_by_ref.values()))
                    else:
                        challan = shop_bills_by_ref.get(str(ref))
                    if challan is None:
                        raise ValidationError(
                            f'Line {idx}: shop_bill_ref must name one of this purchase\'s shop bills.'
                        )

                PurchaseOrderLineItems.objects.create(
                    purchase_order=po,
                    line_no=idx,
                    challan=challan,
                    item_id=item_id,
                    description=li_data.get('description', ''),
                    ordered_quantity=parsed_lines[idx - 1].ordered_quantity,
                    order_unit_id=order_unit_id,
                    unit_price=parsed_lines[idx - 1].unit_price,
                    value_added_tax_percentage=parsed_lines[idx - 1].value_added_tax_percentage,
                    advance_income_tax_percentage=parsed_lines[idx - 1].advance_income_tax_percentage,
                    discount_amount=parsed_lines[idx - 1].discount_amount,
                    tagged_requisition_line_id=tagged_req_line_id,
                    created_by=employee,
                )
            _replace_adjustments(po, adjustments, employee)
            recalculate_po_totals(po)

            # Transition raised_for_po.status â†’ PO_CREATED
            if creation_type == 'from_raised_po':
                raised_for_po.status = 'PO_CREATED'
                raised_for_po.last_updated_by = employee
                raised_for_po.save(update_fields=['status', 'last_updated_at', 'last_updated_by'])

            AuditLogMixin().log_action(
                request=self.request,
                action='CREATE',
                instance=po,
                changes={
                    'po_no': po.po_no, 'supplier': str(supplier_id),
                    'settlement_mode': settlement_mode,
                    'settlement_employee': (
                        settlement_employee.employee_id if settlement_employee else None
                    ),
                    'shop_bills': [
                        {'shop': str(r['supplier_id']), 'challan_no': r['challan_no'],
                         'invoice_no': r['invoice_no']}
                        for r in (shop_bill_rows or [])
                    ],
                    'adjustments': _adjustments_snapshot(adjustments),
                },
            )
            _tx_descriptions = {
                'direct': f'Purchase Order {po.po_no} created directly.',
                'from_raised_po': f'Purchase Order {po.po_no} created from Raised PO {raised_for_po}.',
                'from_requisition': f'Purchase Order {po.po_no} created from requisition line items.',
            }
            TransactionLogUtils.log(
                transaction_type=TransactionType.PO_CREATED_DIRECT,
                description=_tx_descriptions.get(creation_type, f'Purchase Order {po.po_no} created.'),
                request=self.request,
                raised_for_po=raised_for_po,
                purchase_order=po,
                metadata={'po_no': po.po_no, 'creation_type': creation_type},
                performed_by=employee,
            )

            # Re-fetch with totals
            po.refresh_from_db()

            from procurement.purchase_order.serializers.purchase_order_serializers import (
                PODetailSerializer
            )
            return Response({
                'message': f'Purchase Order {po.po_no} created successfully.',
                'data': PODetailSerializer(po,context={'request':self.request}).data,
            }, status=STATUS.HTTP_201_CREATED)

        except ValidationError as e:
            raise
        except Exception as e:
            logger.error('create_direct_po failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @staticmethod
    def _raised_line_quantity_error(line_items_data, parsed_lines):
        """
        A PO from a raise may only order what is still left on each requisition line, so an
        item already converted to another PO is not ordered twice.
        """
        from requisition_management.models import RequisitionLineItem

        requested = {}
        for li_data, line in zip(line_items_data, parsed_lines):
            line_id = li_data.get('tagged_requisition_line_id')
            if line_id:
                requested[str(line_id)] = requested.get(str(line_id), _ZERO) + (line.ordered_quantity or _ZERO)
        if not requested:
            return None

        req_lines = RequisitionLineItem.objects.select_related('requisition_item').filter(pk__in=list(requested))
        on_po = po_quantity_by_line(line.pk for line in req_lines)
        errors = []
        for req_line in req_lines:
            remaining = req_line.requisition_quantity - on_po.get(req_line.pk, _ZERO)
            if requested[str(req_line.pk)] > remaining:
                item_name = req_line.requisition_item.name if req_line.requisition_item_id else 'item'
                if remaining <= _ZERO:
                    errors.append(f'{item_name} (line {req_line.line_no}) has already been converted to a Purchase Order.')
                else:
                    errors.append(
                        f'{item_name} (line {req_line.line_no}): only {remaining:.3f} left to order, '
                        f'{requested[str(req_line.pk)]:.3f} requested.'
                    )
        return ' '.join(errors) or None

    @transaction.atomic
    def update_po(self, instance, payload):
        """Update DRAFT PO header fields."""
        
        SystemManager._check_user_company_permission(self.user_companies,instance.exchange_currency.company.id)
        if instance.status not in [PurchaseOrderStatusChoices.DRAFT,PurchaseOrderStatusChoices.REJECTED]:
            return Response({
                'error': f'Only DRAFT/REJECTED purchase orders can be updated. Current status: {instance.get_status_display()}.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        # Older clients send the default rates under their pre-rename keys.
        payload = {key: payload.get(key) for key in payload}
        for key, legacy_key in _LEGACY_HEADER_KEYS.items():
            if key not in payload and legacy_key in payload:
                payload[key] = payload[legacy_key]

        # Amount rules, checked against the projected PO before anything is saved.
        try:
            amounts = {
                field: to_decimal(payload[field], label, default=_ZERO)
                for field, label in _HEADER_AMOUNT_FIELDS.items()
                if field in payload
            }
            if 'advance_recovery_percent' in payload:
                recovery_percent = _recovery_percent(payload['advance_recovery_percent'])
            raise_if(header_amount_errors(
                default_vat=amounts.get('default_value_added_tax_percentage'),
                default_ait=amounts.get('default_advance_income_tax_percentage'),
            ))
            # A present `adjustments` list replaces the PO's adjustments as a whole.
            new_adjustments = _adjustments_from_payload(payload)
            old_adjustments = [
                {'name': a.name, 'direction': a.direction, 'amount': a.amount,
                 'in_item_cost': a.in_item_cost}
                for a in instance.adjustments.all()
            ]
            if new_adjustments is not None and new_adjustments != old_adjustments:
                lines = list(instance.line_items.select_related('vat_tax_code', 'ait_tax_code'))
                current = po_totals(lines, old_adjustments)
                projected = po_totals(lines, new_adjustments)
                raise_if([
                    grand_total_error(projected['grand_total'], current=current['grand_total']),
                    item_cost_error(lines, new_adjustments, current_lines=lines,
                                    current_adjustments=old_adjustments),
                ])
        except POAmountError as exc:
            return Response(error_response_body(exc), status=STATUS.HTTP_400_BAD_REQUEST)

        employee = self._get_employee_snapshot()
        try:
            if instance.is_employee_settled:
                # Switching an employee purchase onto a supplier would orphan its
                # shop bills; the purchase is cancelled and redone instead.
                if payload.get('supplier_id'):
                    return Response({
                        'error': (
                            'An employee-settled purchase cannot be given a supplier. '
                            'Cancel it and create a supplier purchase instead.'
                        )
                    }, status=STATUS.HTTP_400_BAD_REQUEST)
                payload.pop('supplier_id', None)
                new_employee_id = payload.get('settlement_employee_id') or payload.get('settlement_employee')
                if new_employee_id:
                    new_employee = EmployeeModelSnapshot.objects.filter(
                        employee_id=new_employee_id,
                    ).order_by('-created_at').first()
                    if new_employee is None:
                        return Response({'error': f'Employee {new_employee_id} not found.'},
                                        status=STATUS.HTTP_400_BAD_REQUEST)
                    if new_employee.company_reference_id != instance.company.reference_id:
                        return Response({
                            'error': 'The purchasing employee must belong to the same company as the purchase.'
                        }, status=STATUS.HTTP_400_BAD_REQUEST)
                    instance.settlement_employee = new_employee
                if 'advance_recovery_percent' in payload:
                    payload.pop('advance_recovery_percent')
                    recovery_percent = None
                    instance.advance_recovery_percent = None

            updatable = [
                'supplier_id', 'terms_and_conditions_id', 'terms_and_conditions_text','expected_delivery_date',
                'delivery_address', 'remarks', 'exchange_rate',
                'purchase_currency_id', 'exchange_currency_id',
                'delivery_contact_person_contact_no',
            ]
            for field in updatable:
                if field in payload:
                    setattr(instance, field, payload[field])
            for field, value in amounts.items():
                setattr(instance, field, value)
            if 'advance_recovery_percent' in payload:
                instance.advance_recovery_percent = recovery_percent

            # The FK's to_field is employee_id, so the column holds the employee id
            # directly. Blanking it is a legitimate edit, hence the explicit `in payload`.
            if 'delivery_contact_person' in payload:
                instance.delivery_contact_person_id = payload.get('delivery_contact_person') or None

            instance.last_updated_by = employee
            instance.save()
            if new_adjustments is not None and new_adjustments != old_adjustments:
                _replace_adjustments(instance, new_adjustments, employee)
                AuditLogMixin().log_action(
                    request=self.request,
                    action='UPDATE',
                    instance=instance,
                    changes={'adjustments': {
                        'old': _adjustments_snapshot(old_adjustments),
                        'new': _adjustments_snapshot(new_adjustments),
                    }},
                    operation=f'PO-level adjustments updated on {instance.po_no}.',
                )
            # Adjustments feed grand_total, so keep totals in sync
            recalculate_po_totals(instance)

            from procurement.purchase_order.serializers.purchase_order_serializers import (
                PODetailSerializer
            )
            return Response({
                'message': f'Purchase Order {instance.po_no} updated.',
                'data': PODetailSerializer(instance,context={'request':self.request}).data,
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('update_po failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)


    @transaction.atomic
    def submit_po(self, instance):
        """
        Transition DRAFT â†’ PENDING_APPROVAL.
        Requires: supplier set, â‰¥1 line item.
        """
        SystemManager._check_user_company_permission(self.user_companies,instance.purchase_currency.company.pk)
        if instance.status not in [PurchaseOrderStatusChoices.DRAFT,PurchaseOrderStatusChoices.REJECTED]:
            return Response({
                'error': (
                    f'Only DRAFT/REJECTED purchase orders can be submitted. '
                    f'Current status: {instance.get_status_display()}.'
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        if instance.is_employee_settled:
            # There is no supplier to check. What must hold instead is that every
            # line names the shop bill it was bought under, or the receipt cannot
            # attribute the goods and the voucher cannot describe the credit.
            if not instance.shop_bills.exists():
                return Response({
                    'error': 'At least one shop bill is required before submitting.'
                }, status=STATUS.HTTP_400_BAD_REQUEST)
            unassigned = list(
                instance.line_items.filter(challan__isnull=True)
                .values_list('line_no', flat=True)
            )
            if unassigned:
                return Response({
                    'error': (
                        'Every item must belong to a shop bill before submitting. '
                        f"Missing on line(s): {', '.join(str(n) for n in unassigned)}."
                    )
                }, status=STATUS.HTTP_400_BAD_REQUEST)
        elif not instance.supplier_id:
            return Response({
                'error': 'A supplier must be assigned before submitting the Purchase Order.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        if not instance.line_items.exists():
            return Response({
                'error': 'At least one line item is required before submitting.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        # Hard block: amounts must make sense, whoever wrote them (legacy data included).
        lines = list(instance.line_items.select_related('vat_tax_code', 'ait_tax_code'))
        amount_errors = [
            e for line in lines
            for e in line_amount_errors(line, changed={'discount_amount'}, label=f'Line {line.line_no}')
        ]
        adjustments = list(instance.adjustments.all())
        grand = po_totals(lines, adjustments)['grand_total']
        amount_errors.append(grand_total_error(grand))
        amount_errors.append(item_cost_error(lines, adjustments))
        amount_errors = [e for e in amount_errors if e]
        if amount_errors:
            return Response({
                'error': 'Purchase Order cannot be submitted: ' + ' '.join(amount_errors),
                'errors': amount_errors,
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        # Hard block: verify no PO line would exceed its requisition line quantity ceiling
        violations = _check_requisition_quantity_ceiling(instance, include_self=False)
        if violations:
            return Response({
                'error': 'Purchase Order cannot be submitted: ordered quantities exceed the approved requisition quantities.',
                'violations': [_format_req_qty_violation(v) for v in violations],
                'detail': violations,
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        employee = self._get_employee_snapshot()
        try:
            old_status = instance.status
            instance.status = PurchaseOrderStatusChoices.PENDING_APPROVAL
            instance.last_updated_by = employee
            instance.save(update_fields=['status', 'last_updated_at', 'last_updated_by'])

            # Signatory Approval
            content_type = ContentType.objects.get_for_model(instance)
            model_name = capfirst(content_type.model_class()._meta.verbose_name)
            title = f'Approval Required for {model_name}.'
            description = f'{model_name} requires approval.'

            has_previous_approvals = ERPSignatoryApproval.all_objects.filter(
                task_content_type=content_type,
                task_object_id=str(instance.pk),
            ).exists()

            if has_previous_approvals:
                ERPSignatoryApproval.reset_all_approvals(instance)
                ERPSignatoryApproval.notify_current_layer(instance, title, description, model_name)
            else:
                engine = ERPSignatoryEngine.objects.get(
                    task_content_type=content_type,
                    company=instance.company,
                    is_active=True, location__isnull=True,
                )
                ERPSignatoryApproval.create_approvals_for_task(instance, engine, {})

            AuditLogMixin().log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes={'status': {'old': old_status, 'new': instance.status}},
            )
            TransactionLogUtils.log(
                transaction_type=TransactionType.PO_SUBMITTED,
                description=f'Purchase Order {instance.po_no} submitted for approval.',
                request=self.request,
                raised_for_po=instance.requisition,
                rfq=instance.source_rfq,
                purchase_order=instance,
                metadata={'po_no': instance.po_no},
                performed_by=employee,
            )

            return Response({
                'message': f'Purchase Order {instance.po_no} submitted for approval.',
                'data': {
                    'id': str(instance.id),
                    'po_no': instance.po_no,
                    'status': instance.status,
                }
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            # Answered rather than raised, so the status saved above has to be undone by hand:
            # it would leave the PO pending approval with nobody to approve it.
            transaction.set_rollback(True)
            logger.error('submit_po failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # Assign Supplier (Flow 3)
    @transaction.atomic
    def assign_supplier_to_po(self, instance, payload):
        """
        Assign a supplier to a Flow-3 PO that currently has no supplier.
        PO must be PENDING_APPROVAL, supplier currently null, source_rfq must be set.
        Status stays PENDING_APPROVAL after assignment.
        """
        SystemManager._check_user_company_permission(self.user_companies, instance.company_id)
        if instance.is_employee_settled:
            return Response({
                'error': (
                    'An employee-settled purchase has no supplier to assign; '
                    'each shop is recorded as a shop bill.'
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)
        if instance.status != PurchaseOrderStatusChoices.PENDING_APPROVAL:
            return Response({
                'error': (
                    f'Supplier can only be assigned to a PENDING_APPROVAL purchase order. '
                    f'Current status: {instance.get_status_display()}.'
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        if instance.supplier_id:
            return Response({
                'error': f'This Purchase Order already has supplier: {instance.supplier.supplier_name}.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        if not instance.source_rfq_id:
            return Response({
                'error': 'Supplier can only be assigned this way for POs linked to an RFQ/CS.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        supplier_id = payload.get('supplier_id')
        if not supplier_id:
            return Response(
                {'error': 'supplier_id is required.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        employee = self._get_employee_snapshot()
        try:
            instance.supplier_id = supplier_id
            instance.last_updated_by = employee
            instance.save(update_fields=['supplier', 'last_updated_at', 'last_updated_by'])

            AuditLogMixin().log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes={'supplier_assigned': str(supplier_id)},
            )
            TransactionLogUtils.log(
                transaction_type=TransactionType.PO_SUPPLIER_ASSIGNED,
                description=f'Supplier assigned to Purchase Order {instance.po_no}.',
                request=self.request,
                rfq=instance.source_rfq,
                purchase_order=instance,
                metadata={
                    'po_no': instance.po_no,
                    'supplier_id': str(supplier_id),
                },
                performed_by=employee,
            )

            return Response({
                'message': f'Supplier assigned to Purchase Order {instance.po_no}.',
                'data': {
                    'id': str(instance.id),
                    'po_no': instance.po_no,
                    'supplier_id': str(supplier_id),
                    'status': instance.status,
                }
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('assign_supplier_to_po failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # Cancel PO
    @transaction.atomic
    def cancel_po(self, instance):
        """
        Cancel a PO. Blocked if:
        - Status is already CANCELLED or is in a received/billed/closed state.
        - The PO's source_rfq has an active CS (DRAFT / PENDING_APPROVAL).
        """
        SystemManager._check_user_company_permission(self.user_companies, instance.company_id)
        non_cancellable = {
            PurchaseOrderStatusChoices.CANCELLED,
            PurchaseOrderStatusChoices.PARTIALLY_RECEIVED,
            PurchaseOrderStatusChoices.FULLY_RECEIVED,
            PurchaseOrderStatusChoices.PARTIALLY_BILLED,
            PurchaseOrderStatusChoices.FULLY_BILLED,
            PurchaseOrderStatusChoices.CLOSED,
        }
        if instance.status in non_cancellable:
            return Response({
                'error': (
                    f'Purchase Order cannot be cancelled in {instance.get_status_display()} status.'
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        # Block if source RFQ has an active CS
        if instance.source_rfq_id:
            from procurement.quotation.models import SupplierQuotationComparison
            active_cs = SupplierQuotationComparison.objects.filter(
                rfq=instance.source_rfq_id,
                comparison_status__in=('DRAFT', 'PENDING_APPROVAL'),
            ).exists()
            if active_cs:
                return Response({
                    'error': (
                        'Cannot cancel this Purchase Order: it is linked to an active '
                        'Comparative Statement. Cancel the CS first.'
                    )
                }, status=STATUS.HTTP_400_BAD_REQUEST)

        employee = self._get_employee_snapshot()
        try:
            old_status = instance.status
            instance.status = PurchaseOrderStatusChoices.CANCELLED
            instance.last_updated_by = employee
            instance.save(update_fields=['status', 'last_updated_at', 'last_updated_by'])

            # Cancelled PO no longer commits quantity — roll back the requisition lines' ordered qty.
            from requisition_management.utils.fulfilment_sync import recompute_for_lines
            recompute_for_lines(
                instance.line_items.filter(tagged_requisition_line__isnull=False)
                .values_list('tagged_requisition_line_id', flat=True)
            )

            AuditLogMixin().log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes={'status': {'old': old_status, 'new': instance.status}},
            )
            TransactionLogUtils.log(
                transaction_type=TransactionType.PO_CANCELLED,
                description=f'Purchase Order {instance.po_no} cancelled.',
                request=self.request,
                raised_for_po=instance.requisition,
                purchase_order=instance,
                metadata={'po_no': instance.po_no},
                performed_by=employee,
            )

            return Response({
                'message': f'Purchase Order {instance.po_no} cancelled.',
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('cancel_po failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── Shop bills (employee-settled purchases) ──────────────────────────────

    _SHOP_BILL_EDITABLE_STATUSES = (
        PurchaseOrderStatusChoices.DRAFT,
        PurchaseOrderStatusChoices.REJECTED,
    )

    def _shop_bill_editable_error(self, instance):
        if not instance.is_employee_settled:
            return 'Shop bills exist only on an employee-settled purchase.'
        if instance.status not in self._SHOP_BILL_EDITABLE_STATUSES:
            return (
                f'Shop bills can only be changed on a DRAFT or REJECTED purchase. '
                f'Current status: {instance.get_status_display()}.'
            )
        return None

    @transaction.atomic
    def add_shop_bill(self, instance, payload):
        SystemManager._check_user_company_permission(self.user_companies, instance.company_id)
        blocked = self._shop_bill_editable_error(instance)
        if blocked:
            return Response({'error': blocked}, status=STATUS.HTTP_400_BAD_REQUEST)
        try:
            rows = _shop_bills_from_payload({'shop_bills': [payload]})
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        row = rows[0]

        if not Supplier.objects.filter(id=row['supplier_id'], company_id=instance.company_id).exists():
            return Response({'error': 'Shop not found in this company.'}, status=STATUS.HTTP_400_BAD_REQUEST)
        duplicate = _duplicate_claim_error(instance.company_id, rows, exclude_po_id=None)
        if duplicate:
            return Response({'error': duplicate}, status=STATUS.HTTP_400_BAD_REQUEST)

        employee = self._get_employee_snapshot()
        bill = PurchaseOrderChallan.objects.create(
            purchase_order=instance,
            supplier_id=row['supplier_id'],
            challan_no=row['challan_no'],
            invoice_no=row['invoice_no'],
            challan_date=row['challan_date'],
            remarks=row['remarks'],
            created_by=employee,
        )
        AuditLogMixin().log_action(
            request=self.request, action='UPDATE', instance=instance,
            changes={'shop_bill_added': f"{bill.supplier.supplier_name} — {bill.document_no}"},
        )
        from ..serializers.purchase_order_serializers import POShopBillSerializer
        return Response({
            'message': f'Shop bill {bill.document_no} added.',
            'data': POShopBillSerializer(bill).data,
        }, status=STATUS.HTTP_201_CREATED)

    @transaction.atomic
    def update_shop_bill(self, instance, shop_bill_id, payload):
        SystemManager._check_user_company_permission(self.user_companies, instance.company_id)
        blocked = self._shop_bill_editable_error(instance)
        if blocked:
            return Response({'error': blocked}, status=STATUS.HTTP_400_BAD_REQUEST)
        bill = instance.shop_bills.filter(pk=shop_bill_id).first()
        if bill is None:
            return Response({'error': 'Shop bill not found on this purchase.'},
                            status=STATUS.HTTP_404_NOT_FOUND)

        merged = {
            'supplier_id': payload.get('supplier_id', bill.supplier_id),
            'challan_no': payload.get('challan_no', bill.challan_no),
            'invoice_no': payload.get('invoice_no', bill.invoice_no),
            'challan_date': payload.get('challan_date', bill.challan_date),
            'remarks': payload.get('remarks', bill.remarks),
        }
        try:
            rows = _shop_bills_from_payload({'shop_bills': [merged]})
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        row = rows[0]
        if not Supplier.objects.filter(id=row['supplier_id'], company_id=instance.company_id).exists():
            return Response({'error': 'Shop not found in this company.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        # Same document on another purchase is still a double claim; on this one it
        # is just the row being edited, so the PO itself is excluded.
        duplicate = _duplicate_claim_error(instance.company_id, rows, exclude_po_id=instance.pk)
        if duplicate:
            return Response({'error': duplicate}, status=STATUS.HTTP_400_BAD_REQUEST)
        clash = instance.shop_bills.exclude(pk=bill.pk).filter(
            supplier_id=row['supplier_id'],
            challan_no=row['challan_no'],
            invoice_no=row['invoice_no'],
        ).exists()
        if clash:
            return Response({'error': 'This shop and document number is already on this purchase.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)

        bill.supplier_id = row['supplier_id']
        bill.challan_no = row['challan_no']
        bill.invoice_no = row['invoice_no']
        bill.challan_date = row['challan_date']
        bill.remarks = row['remarks']
        bill.save()

        AuditLogMixin().log_action(
            request=self.request, action='UPDATE', instance=instance,
            changes={'shop_bill_updated': f"{bill.supplier.supplier_name} — {bill.document_no}"},
        )
        from ..serializers.purchase_order_serializers import POShopBillSerializer
        return Response({
            'message': f'Shop bill {bill.document_no} updated.',
            'data': POShopBillSerializer(bill).data,
        }, status=STATUS.HTTP_200_OK)

    @transaction.atomic
    def delete_shop_bill(self, instance, shop_bill_id):
        SystemManager._check_user_company_permission(self.user_companies, instance.company_id)
        blocked = self._shop_bill_editable_error(instance)
        if blocked:
            return Response({'error': blocked}, status=STATUS.HTTP_400_BAD_REQUEST)
        bill = instance.shop_bills.filter(pk=shop_bill_id).first()
        if bill is None:
            return Response({'error': 'Shop bill not found on this purchase.'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        line_nos = list(bill.line_items.values_list('line_no', flat=True))
        if line_nos:
            return Response({
                'error': (
                    'This shop bill still carries item(s) on line '
                    f"{', '.join(str(n) for n in line_nos)}. Move or remove them first."
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)
        label = f"{bill.supplier.supplier_name} — {bill.document_no}"
        bill.delete()
        AuditLogMixin().log_action(
            request=self.request, action='UPDATE', instance=instance,
            changes={'shop_bill_deleted': label},
        )
        return Response({'message': f'Shop bill {label} removed.'}, status=STATUS.HTTP_200_OK)

    # ── Employee settlement view ─────────────────────────────────────────────

    def get_employee_settlement(self, instance):
        """Everything needed to settle with the buyer of an employee purchase.

        Per shop bill: what was ordered, what has been received and the VAT on it.
        Plus the vouchers the receipts posted, the payments made against this
        purchase, and the employee's balance on the employee purchase account —
        which is the settlement, since the account is a running balance.
        """
        if not instance.is_employee_settled:
            return Response(
                {'error': 'This purchase is settled with a supplier, not an employee.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        from procurement.purchase_payable.models import ProcurementAccountingConfig
        from accounting.payment_management.models import Payment, PaymentStatus

        lines = list(
            instance.line_items.select_related('challan', 'challan__supplier', 'item', 'order_unit')
        )

        shop_rows = []
        for bill in instance.shop_bills.select_related('supplier').all():
            bill_lines = [l for l in lines if l.challan_id == bill.pk]
            ordered = sum((l.line_total or _ZERO) for l in bill_lines)
            vat = sum((l.value_added_tax_amount or _ZERO) for l in bill_lines)
            received_value = _ZERO
            for l in bill_lines:
                if l.ordered_quantity:
                    share = (l.received_quantity or _ZERO) / l.ordered_quantity
                    received_value += (l.line_total or _ZERO) * share
            shop_rows.append({
                'id': str(bill.pk),
                'shop': bill.supplier.supplier_name,
                'shop_id': str(bill.supplier_id),
                'is_local_shop': bill.supplier.is_local_shop,
                'challan_no': bill.challan_no,
                'invoice_no': bill.invoice_no,
                'challan_date': bill.challan_date,
                'line_count': len(bill_lines),
                'ordered_total': ordered,
                'value_added_tax_amount': vat,
                'received_total': received_value.quantize(_THREE, rounding=ROUND_HALF_UP),
                'fully_received': all(
                    (l.received_quantity or _ZERO) >= (l.ordered_quantity or _ZERO) for l in bill_lines
                ) if bill_lines else False,
            })

        vouchers = []
        for grn in instance.goods_receipt_notes.select_related('journal_entry').all():
            if grn.journal_entry_id:
                vouchers.append({
                    'grn_id': str(grn.pk),
                    'grn_no': grn.grn_no,
                    'grn_status': grn.status,
                    'journal_entry_id': str(grn.journal_entry_id),
                    'voucher_no': grn.journal_entry.doc_no,
                    'voucher_status': grn.journal_entry.status,
                    'voucher_date': grn.journal_entry.date,
                })
            else:
                vouchers.append({
                    'grn_id': str(grn.pk), 'grn_no': grn.grn_no, 'grn_status': grn.status,
                    'journal_entry_id': None, 'voucher_no': None,
                    'voucher_status': None, 'voucher_date': None,
                })

        payments = [
            {
                'id': str(p.pk), 'payment_no': p.payment_no, 'payment_date': p.payment_date,
                'amount': p.amount, 'status': p.status, 'payment_type': p.payment_type,
                'payment_method': p.payment_method,
            }
            for p in Payment.objects.filter(related_purchase_order=instance)
            .exclude(status__in=[PaymentStatus.CANCELLED, PaymentStatus.REJECTED])
            .order_by('payment_date', 'payment_no')
        ]

        balance = None
        config = ProcurementAccountingConfig.objects.filter(company=instance.company).first()
        account = config.employee_purchase_account if config else None
        if account is not None and instance.settlement_employee_id:
            from accounting.models import JournalLine
            from django.db.models import Sum
            from accounting.payroll_accounting.utils.employee_subsidiary_resolver import (
                get_employee_subsidiary,
            )
            # The party is a GenericForeignKey, so it is resolved, never filtered on.
            try:
                entity = get_employee_subsidiary(instance.company, instance.settlement_employee)
            except ValidationError:
                entity = None
            if entity is not None:
                agg = JournalLine.objects.filter(
                    entry__company=instance.company,
                    entry__status='POSTED',
                    account=account,
                    subsidiary_entity=entity,
                ).aggregate(dr=Sum('debit'), cr=Sum('credit'))
                dr = agg['dr'] or _ZERO
                cr = agg['cr'] or _ZERO
                net = dr - cr
                balance = {
                    'account_id': str(account.pk),
                    'account_code': account.code,
                    'account_name': account.name,
                    'subsidiary_entity_id': str(entity.pk),
                    'total_debit': dr,
                    'total_credit': cr,
                    # Positive = the employee is holding company money (an advance).
                    # Negative = the company owes the employee.
                    'net_balance': net,
                    'employee_holds_advance': net > _ZERO,
                    'company_owes_employee': net < _ZERO,
                    'amount_to_settle': abs(net),
                }

        return Response({
            'po_no': instance.po_no,
            'status': instance.status,
            'settlement_mode': instance.settlement_mode,
            'settlement_employee': {
                'employee_id': instance.settlement_employee.employee_id,
                'employee_full_name': instance.settlement_employee.employee_full_name,
            } if instance.settlement_employee_id else None,
            'currency': instance.purchase_currency.name if instance.purchase_currency_id else None,
            'grand_total': instance.grand_total,
            'shop_bills': shop_rows,
            'vouchers': vouchers,
            'payments': payments,
            'employee_balance': balance,
        }, status=STATUS.HTTP_200_OK)

    # Status History
    def get_po_status_history(self, pk):
        """Return CRUDLog + TransactionLog entries for a PO."""
        from audit.models import CRUDLog
        from procurement.transaction_log.models import ProcurementTransactionLog
        from procurement.transaction_log.serializers.transaction_log_serializers import (
            TransactionLogSerializer
        )
        from django.contrib.contenttypes.models import ContentType

        try:
            po, error = self._get_po(pk)
            if error:
                return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

            ct = ContentType.objects.get_for_model(PurchaseOrder)
            crud_logs = CRUDLog.objects.filter(
                content_type=ct, object_id=str(pk)
            ).order_by('timestamp')

            history = []
            for log in crud_logs:
                history.append({
                    'timestamp': log.timestamp.isoformat(),
                    'action': log.action,
                    'changed_by': getattr(log, 'user_display_name', None),
                    'changes': getattr(log, 'changes', None),
                })

            transaction_logs = ProcurementTransactionLog.objects.filter(
                purchase_order=po
            ).order_by('performed_at')

            return Response({
                'po_no': po.po_no,
                'current_status': po.get_status_display(),
                'history': history,
                'transaction_log': TransactionLogSerializer(transaction_logs, many=True).data,
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('get_po_status_history pk=%s failed: %s', pk, e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    def get_po_history(self,pk):
        try:
            # Scoped on the PO's own company FK: the requisition chain is NULL for a
            # Direct Purchase, which made its history read as "Permission Denied".
            po = SystemManager.validate_user_access(PurchaseOrder,pk,self.user_companies,{"company__in":self.user_companies})
            history_queryset = CRUDLog.objects.for_object(po).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "po_id":str(po.id),
                    "total_changes":0,
                    "message":"No history available for this PO",
                    "history":[]
                }
            
            # formatted history
            formatted_history=[]
            
            for log_entry in history_queryset:
                # format each history entry
                entry={
                    "id":str(log_entry.id),
                    "timestamp":localtime(log_entry.timestamp).isoformat(),
                    "action":log_entry.action,
                    "action_type":log_entry.get_action_display(),
                    "performed_by":log_entry.user_display_name,
                    "user_type": log_entry.get_user_type_display_verbose(),
                    "description": log_entry.operation or f"{log_entry.get_action_display()}",
                    "ip_address": log_entry.ip_address or "Unknown",
                }
                # Process changes if any
                changes_made=[]
                if log_entry.changes:
                    for field_name,change_data in log_entry.changes.items():
                        if not isinstance(change_data, dict):
                            old_value = 'N/A'
                            new_value = str(change_data)
                        else:
                            old_value=change_data.get('old','N/A')
                            new_value=change_data.get('new','N/A')
                        
                        change_item = {
                            "field": field_name,
                            "field_name": _format_field_name(field_name),
                            "old_value": str(old_value),
                            "new_value": str(new_value),
                            "display": _format_change_display(field_name, old_value, new_value)
                        }
                        changes_made.append(change_item)
                
                entry["changes_made"] = changes_made
                entry["changes_count"] = len(changes_made)
                
                # Create summary
                if log_entry.action == 'CREATE':
                    entry["summary"] = "PO created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "PO deleted"
                elif log_entry.action == 'UPDATE':
                    if changes_made:
                        changed_fields = [c['field'] for c in changes_made]
                        if len(changed_fields) == 1:
                            entry["summary"] = f"Updated {changed_fields[0]}"
                        else:
                            entry["summary"] = f"Updated {len(changed_fields)} fields: {', '.join(changed_fields)}"
                    else:
                        entry["summary"] = "Updated (no changes recorded)"
                else:
                    entry["summary"] = log_entry.get_action_display()
                
                formatted_history.append(entry)
            # Get creation and last modification info
            creation_log = history_queryset.filter(action='CREATE').first()
            last_modification = history_queryset.exclude(action='CREATE').first()
            
            # Build response
            response_data = {
                "po_pk":po.id,
                "po_no":po.po_no,
                "requisition_no":po.requisition.requisition_no.requisition_no if po.requisition and po.requisition.requisition_no else None,
                "supplier": _po_supplier_label(po),
                "settlement_mode": po.settlement_mode,
                "settlement_employee": (
                    f"{po.settlement_employee.employee_full_name} ({po.settlement_employee.employee_id})"
                    if po.settlement_employee_id else None
                ),
                "shop_bills": [
                    {"shop": b.supplier.supplier_name, "challan_no": b.challan_no,
                     "invoice_no": b.invoice_no, "challan_date": b.challan_date}
                    for b in po.shop_bills.select_related('supplier').all()
                ],
                "terms_and_conditions": {
                    "id": str(po.terms_and_conditions.id),
                    "title": po.terms_and_conditions.title,
                    "terms_and_conditions": po.terms_and_conditions.terms_and_conditions,
                } if po.terms_and_conditions else None,
                "purchaser":f"{po.purchaser.employee_full_name} ({po.purchaser.employee_id})",
                "purchase_currency":po.purchase_currency.name,
                "exchange_rate":po.exchange_rate,
                "exchange_currency":po.exchange_currency.name,
                "subtotal":po.subtotal,
                "default_value_added_tax_percentage":po.default_value_added_tax_percentage,
                "value_added_tax_amount":po.value_added_tax_amount,
                "default_advance_income_tax_percentage":po.default_advance_income_tax_percentage,
                "advance_income_tax_amount":po.advance_income_tax_amount,

                "discount_amount":po.discount_amount,
                "adjustments":[
                    {"name":a.name,"direction":a.direction,"amount":a.amount}
                    for a in po.adjustments.all()
                ],
                "grand_total":po.grand_total,
                "status":po.get_status_display(),
                "expected_delivery_date":po.expected_delivery_date,
                "delivery_address":po.delivery_address,
                "delivery_contact_person":f"{po.delivery_contact_person.employee_full_name} ({po.delivery_contact_person.employee_id})" if po.delivery_contact_person else None,
                "delivery_contact_person_contact_no":po.delivery_contact_person_contact_no,
                "remarks":po.remarks,
                "total_changes": history_queryset.count(),
                "history": formatted_history
            }
            
            # Add creation info if available
            if creation_log:
                response_data["created_at"] = localtime(creation_log.timestamp).isoformat()
                response_data["created_by"] = creation_log.user_display_name
                response_data["created_by_type"] = creation_log.get_user_type_display_verbose()
                response_data["created_by_ip"] = creation_log.ip_address or "Unknown"
            
            # Add last modification info if available
            if last_modification:
                response_data["last_modified_at"] = localtime(last_modification.timestamp).isoformat()
                response_data["last_modified_by"] = last_modification.user_display_name
                response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
                response_data["last_modified_by_ip"] = last_modification.ip_address or "Unknown"
            
            logger.info(f"Retrieved {len(formatted_history)} history records for PO")
            
            return response_data
        
        except PurchaseOrderLineItems.DoesNotExist:
            logger.warning(f"PO with ID {pk} does not exist.")
            raise ValidationError(f"PO with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching PO history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching PO history: {str(e)}", exc_info=True)
            raise

    # ── Signatory hooks ──────────────────────────────────────────────────────

    @staticmethod
    @transaction.atomic
    def post_approval_logic(task_object_id):
        from system_manager.signatory_layer.models import ERPSignatoryApproval
        po = PurchaseOrder.objects.select_related('requisition', 'created_by').get(pk=task_object_id)

        # Defense-in-depth: block approval if quantities now exceed requisition ceiling
        # (handles race conditions where two POs were submitted concurrently)
        violations = _check_requisition_quantity_ceiling(po, include_self=True)
        if violations:
            raise ValidationError(
                'PO approval blocked: ordered quantities exceed approved requisition quantities. '
                + ' | '.join(_format_req_qty_violation(v) for v in violations)
            )

        final_approver = ERPSignatoryApproval.get_final_approver(po)
        approver_employee = final_approver.action_by if final_approver else None

        po.status = PurchaseOrderStatusChoices.APPROVED
        po.approved_at = timezone.now()
        po.approved_by = approver_employee
        po.save(update_fields=['status', 'approved_at', 'approved_by'])

        # Reflect the now-committed order quantities onto the tagged requisition lines.
        from requisition_management.utils.fulfilment_sync import recompute_for_lines
        recompute_for_lines(
            po.line_items.filter(tagged_requisition_line__isnull=False)
            .values_list('tagged_requisition_line_id', flat=True)
        )

        if po.requisition_id:
            raised_for_po = po.requisition
            # An earlier PO on the same raise may have moved past APPROVED (received,
            # billed, closed) — it is still approved for this purpose.
            all_done = not raised_for_po.purchase_orders.exclude(
                status__in=(
                    PurchaseOrderStatusChoices.APPROVED,
                    PurchaseOrderStatusChoices.SENT_TO_VENDOR,
                    PurchaseOrderStatusChoices.PARTIALLY_RECEIVED,
                    PurchaseOrderStatusChoices.FULLY_RECEIVED,
                    PurchaseOrderStatusChoices.PARTIALLY_BILLED,
                    PurchaseOrderStatusChoices.FULLY_BILLED,
                    PurchaseOrderStatusChoices.CLOSED,
                    PurchaseOrderStatusChoices.CANCELLED,
                )
            ).exists()
            if all_done:
                raised_for_po.status = 'PO_APPROVED'
                raised_for_po.save(update_fields=['status', 'last_updated_at'])

        TransactionLogUtils.log(
            transaction_type=TransactionType.PO_APPROVED,
            description=f'Purchase Order {po.po_no} approved.',
            purchase_order=po,
            raised_for_po=po.requisition,
            metadata={'po_no': po.po_no},
            performed_by=approver_employee,
        )

        PurchaseOrderUtils._notify_purchaser(
            po,
            title=f'Purchase Order {po.po_no} Approved',
            description=f'Purchase Order {po.po_no} has been approved.',
        )

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(task_object_id):
        po = PurchaseOrder.objects.select_related('requisition', 'created_by').get(pk=task_object_id)
        po.status = PurchaseOrderStatusChoices.REJECTED
        po.save(update_fields=['status'])

        # Line is no longer committed — roll back the requisition lines' ordered quantities.
        from requisition_management.utils.fulfilment_sync import recompute_for_lines
        recompute_for_lines(
            po.line_items.filter(tagged_requisition_line__isnull=False)
            .values_list('tagged_requisition_line_id', flat=True)
        )

        TransactionLogUtils.log(
            transaction_type=TransactionType.PO_REJECTED,
            description=f'Purchase Order {po.po_no} rejected.',
            purchase_order=po,
            raised_for_po=po.requisition,
            metadata={'po_no': po.po_no},
            performed_by=po.last_updated_by,
        )

        PurchaseOrderUtils._notify_purchaser(
            po,
            title=f'Purchase Order {po.po_no} Rejected',
            description=f'Purchase Order {po.po_no} has been rejected. Modify and resubmit if required.',
        )

    @staticmethod
    def _notify_purchaser(po: PurchaseOrder, title: str, description: str):
        notified_by = po.purchaser or po.created_by
        if not notified_by:
            return

        path_template = NOTIFICATION_LINK_DICT.get('Purchase Order')
        if not path_template:
            return

        company_snapshot = CompanyModelSnapShot.objects.filter(
            reference_id=notified_by.company_reference_id
        ).first()
        if not company_snapshot:
            return

        link = path_template.format(id=po.pk, company_id=company_snapshot.id)

        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': notified_by.employee_id,
            'company_id': notified_by.company_reference_id,
            'link': link,
            'title': title,
            'description': description,
        })

    @staticmethod
    def get_main_status(task_object_id):
        po = PurchaseOrder.objects.get(pk=task_object_id)
        return po.status.lower()



