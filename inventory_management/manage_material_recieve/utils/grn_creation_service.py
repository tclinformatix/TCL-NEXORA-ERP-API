"""
GRN Creation Service
====================
Request-free creation of a DRAFT Goods Receipt Note, for both sources
(PURCHASE_ORDER and REQUISITION_GENERAL).

Why this exists
---------------
`GRNUtils` is request-scoped and every method returns a DRF ``Response``. A
background job — bulk upload — has no request and cannot use a ``Response``, so
the choice was either to duplicate the receipt rules or to lift them out. They are
lifted out here, and `GRNUtils.create_grn` / `create_from_requisition` /
`bulk_add_line_items` / `bulk_add_requisition_lines` became thin wrappers that add
the HTTP shape back on. There is exactly one implementation of the rules.

Contract
--------
* Every method either returns a plain object or raises ``ValidationError`` with a
  message written for the person who filled in the form or the spreadsheet.
* Nothing here touches ``request``, ``self.user_companies`` or company-permission
  checks. Scope is the caller's job: the viewset checks it per request, and a bulk
  job's company is fixed at upload time.
* Line creation is *collecting*, not fail-fast: ``add_po_lines`` returns
  ``(created, errors)`` so the UI can report per-line problems the way it always
  has. Bulk callers pass ``strict=True``, which turns any line error into a raise —
  and because a document commits inside its own transaction, that rolls the whole
  receipt back rather than leaving a GRN missing two lines.
"""

import logging
from datetime import date, datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction

from audit.mixins import AuditLogMixin

from ..models import (
    GoodsReceiptNote,
    GoodsReceiptNoteLineItem,
    GoodsReceiptNoteSource,
    GoodsReceiptNoteStatus,
)

logger = logging.getLogger(__name__)

_ZERO = Decimal('0')
_THREE = Decimal('0.001')

#: PO statuses that allow GRN creation. PARTIALLY_BILLED belongs here: a bill needs an approved
#: receipt, so billed quantity never exceeds received, and "partially billed" still means more
#: may arrive (a second delivery after the first bill posted was otherwise refused).
GRN_ALLOWED_PO_STATUSES = {'APPROVED', 'SENT_TO_VENDOR', 'PARTIALLY_RECEIVED', 'PARTIALLY_BILLED'}

#: Requisition statuses that allow a general-items receipt against them.
RECEIVABLE_REQUISITION_STATUSES = {'APPROVED', 'RECIEVED'}

#: GRN statuses that allow line items to be added.
LINE_EDITABLE_STATUSES = {GoodsReceiptNoteStatus.DRAFT}


class GRNCreationService:
    """The single implementation of "create a draft goods receipt"."""

    def __init__(self, employee=None, audit_request=None):
        #: Who is receiving. Required — the model derives the GRN number's company
        #: prefix from ``received_by.company_reference_id``.
        self.employee = employee
        #: Anything ``AuditLogMixin.log_action`` accepts as a request. A bulk job
        #: passes `bulk_operations.utils.audit.audit_request_stub(job)`; pass None
        #: to skip audit logging entirely.
        self.audit_request = audit_request

    # ── Header primitives (safe to call in a validate-only pass) ──────────────

    @staticmethod
    def parse_receive_date(value, *, required=True):
        """``YYYY-MM-DD`` (or a real date) → ``date``. Refuses the future."""
        if value in (None, ''):
            if required:
                raise ValidationError('Receive date is required.')
            return None
        if isinstance(value, datetime):
            value = value.date()
        if isinstance(value, date):
            parsed = value
        else:
            try:
                parsed = datetime.strptime(str(value).strip()[:10], '%Y-%m-%d').date()
            except (ValueError, TypeError):
                raise ValidationError('Invalid receive date. Use YYYY-MM-DD.')
        if parsed > date.today():
            raise ValidationError('Receive Date cannot be a future date.')
        return parsed

    @staticmethod
    def resolve_purchase_order(po_id):
        from procurement.purchase_order.models import PurchaseOrder

        if not po_id:
            raise ValidationError('A purchase order is required.')
        try:
            return PurchaseOrder.objects.select_related('supplier', 'purchaser').get(pk=po_id)
        except (PurchaseOrder.DoesNotExist, ValueError, TypeError):
            raise ValidationError('Purchase Order not found.')

    @staticmethod
    def resolve_purchase_order_by_no(po_no, company_id=None):
        """PO by its human number — what a spreadsheet carries instead of a UUID."""
        from procurement.purchase_order.models import PurchaseOrder

        token = str(po_no or '').strip()
        if not token:
            raise ValidationError('A purchase order number is required.')
        queryset = PurchaseOrder.objects.select_related('supplier', 'purchaser')
        if company_id:
            queryset = queryset.filter(company_id=company_id)
        po = queryset.filter(po_no=token).first()
        if po is None:
            raise ValidationError(
                f'Purchase Order "{token}" was not found for this company.'
            )
        return po

    @staticmethod
    def ensure_po_receivable(po):
        if po.status not in GRN_ALLOWED_PO_STATUSES:
            raise ValidationError(
                f'GRN can only be created for APPROVED, SENT_TO_VENDOR, '
                f'PARTIALLY_RECEIVED, or PARTIALLY_BILLED purchase orders. Current PO status: '
                f'{po.get_status_display()}.'
            )

    @staticmethod
    def ensure_challan_unused(po, challan_no):
        """One supplier may not deliver the same challan number twice.

        Uniqueness is per supplier, not global: two unrelated suppliers both
        numbering a challan "001" is ordinary, and a global unique index on the
        column rejected the second one outright. A reversed receipt releases its
        number, since that delivery was undone.
        """
        token = str(challan_no or '').strip()
        if not token or po is None or not po.supplier_id:
            return
        clash = (
            GoodsReceiptNote.objects
            .filter(
                purchase_order__supplier_id=po.supplier_id,
                challan_no__iexact=token,
            )
            .exclude(status=GoodsReceiptNoteStatus.REVERSED)
            .select_related('purchase_order')
            .first()
        )
        if clash is not None:
            raise ValidationError(
                f'Challan {token} has already been received from this supplier on '
                f'{clash.grn_no}.'
            )

    @staticmethod
    def resolve_requisition(requisition_id):
        from requisition_management.models import Requisition

        if not requisition_id:
            raise ValidationError('A requisition is required.')
        try:
            return Requisition.objects.get(pk=requisition_id)
        except (Requisition.DoesNotExist, ValueError, TypeError):
            raise ValidationError('Requisition not found.')

    @staticmethod
    def resolve_requisition_by_no(requisition_no, company_id=None):
        from requisition_management.models import Requisition

        token = str(requisition_no or '').strip()
        if not token:
            raise ValidationError('A requisition number is required.')
        queryset = Requisition.objects.all()
        if company_id:
            queryset = queryset.filter(project__project_type__company_id=company_id)
        requisition = queryset.filter(requisition_no=token).first()
        if requisition is None:
            raise ValidationError(
                f'Requisition "{token}" was not found for this company.'
            )
        return requisition

    @staticmethod
    def ensure_requisition_receivable(requisition):
        if requisition.requisition_status not in RECEIVABLE_REQUISITION_STATUSES:
            raise ValidationError(
                f'General items can only be received against an APPROVED requisition. '
                f'Current status: {requisition.requisition_status}.'
            )

    @staticmethod
    def company_po_grns_q(company_id, user_locations=None, prefix=''):
        """
        ``Q`` for PO receipts that belong to ``company_id``, the queryset twin of
        ``resolve_grn_company``: a PO raised from a requisition belongs to that
        requisition's project company (and is limited to ``user_locations`` when given);
        a PO with no requisition — direct, RFQ, or mirrored inter-company — belongs to
        its purchaser's company. ``prefix`` is the path to the GRN, e.g. ``'grn__'``.
        """
        from django.db.models import Q
        from snapshot.models import CompanyModelSnapShot
        req = f'{prefix}purchase_order__requisition__requisition_no__project__'
        via_requisition = Q(**{f'{req}project_type__company__id': company_id})
        if user_locations is not None:
            via_requisition &= Q(**{f'{req}project_location__in': user_locations})
        reference_id = CompanyModelSnapShot.objects.filter(pk=company_id).values_list('reference_id', flat=True).first()
        no_requisition = Q(**{f'{prefix}purchase_order__isnull': False,
                              f'{prefix}purchase_order__requisition__isnull': True,
                              f'{prefix}purchase_order__purchaser__company_reference_id': reference_id})
        return via_requisition | no_requisition if reference_id else via_requisition

    @staticmethod
    def resolve_grn_company(grn):
        """
        The ``CompanyModelSnapShot`` a receipt belongs to, whatever its source.

        Lives here because three callers need it and each one that reinvented it
        got it wrong for one source or the other: a requisition-general receipt
        has no ``purchase_order``, so ``grn.purchase_order.purchaser`` raises
        ``AttributeError``, and a purchase order without a linked requisition has
        no project chain to walk. Both paths are tried, in the order that gives
        the most specific answer first, and ``None`` is a legitimate result the
        caller must handle.
        """
        from snapshot.models import CompanyModelSnapShot

        if grn.source_type == GoodsReceiptNoteSource.REQUISITION_GENERAL:
            try:
                return grn.requisition.project.project_type.company
            except AttributeError:
                return None

        po = grn.purchase_order
        requisition = getattr(po, 'requisition', None)
        # `PurchaseOrder.requisition` is the requisition *wrapper*; the header it
        # points at is `.requisition_no`.
        header = getattr(requisition, 'requisition_no', None) if requisition else None
        if header is not None:
            try:
                return header.project.project_type.company
            except AttributeError:
                pass

        purchaser = getattr(po, 'purchaser', None)
        company_ref_id = getattr(purchaser, 'company_reference_id', None)
        if company_ref_id:
            company = CompanyModelSnapShot.objects.filter(
                reference_id=company_ref_id,
            ).first()
            if company is not None:
                return company

        # Last resort: where the goods physically landed. Reached by a PO with no
        # linked requisition whose purchaser has no company snapshot — rare, but
        # returning None there would leave the receipt's QC inspection with no
        # company and therefore invisible to every company-scoped list.
        return _warehouse_company(grn)

    @staticmethod
    def resolve_transport_rate(company, currency_id, as_of):
        """
        Transport-cost currency → company base currency, from Accounting → FX Rates.

        The GRN's exchange rate is never typed: it is the latest ``FxRate`` dated on
        or before the receive date (the stored pair, else the inverse of the reverse
        pair). No transport currency, or the base currency itself, is 1. Only the
        transport / handling costs use it — goods are valued at the PO's rate.
        """
        if not currency_id:
            return Decimal('1')
        from accounting.models import CompanyAccountingConfig, Currency, FxRate

        currency = Currency.objects.filter(pk=currency_id).first()
        if currency is None:
            raise ValidationError('The selected transport cost currency does not exist.')
        config = (
            CompanyAccountingConfig.objects.select_related('currency')
            .filter(company=company).first()
        ) if company is not None else None
        base = getattr(config, 'currency', None)
        if base is None:
            raise ValidationError(
                'The company has no base currency. Set it in Accounting → Configuration '
                'before receiving goods.'
            )
        if base.pk == currency.pk:
            return Decimal('1')

        rates = FxRate.objects.filter(company=company, date__lte=as_of).order_by('-date')
        direct = rates.filter(from_currency=currency, to_currency=base).first()
        if direct is not None and direct.rate:
            return direct.rate
        inverse = rates.filter(from_currency=base, to_currency=currency).first()
        if inverse is not None and inverse.rate:
            # Quantised to the column's precision so the in-memory value is what is stored.
            return (Decimal('1') / inverse.rate).quantize(Decimal('0.001'))
        raise ValidationError(
            f'No exchange rate for {currency.code} → {base.code} on or before {as_of}. '
            'Add one in Accounting → FX Rates.'
        )

    @staticmethod
    def moving_avg_unit_cost(item_id, warehouse_id):
        """
        Live moving-average unit cost of AVAILABLE stock for (item, warehouse).

        A convenience default for a general-items receipt's unit cost. Returns 0
        when there is no stock to average.
        """
        if not item_id or not warehouse_id:
            return _ZERO
        from inventory_management.stock_management.models import (
            StockStatus,
            WarehouseStockBalance,
        )

        agg = WarehouseStockBalance.objects.filter(
            item_id=item_id, warehouse_id=warehouse_id,
            stock_status=StockStatus.AVAILABLE,
        ).aggregate(q=models.Sum('quantity'), v=models.Sum('total_value'))
        qty = agg['q'] or _ZERO
        value = agg['v'] or _ZERO
        if qty <= _ZERO:
            return _ZERO
        return (value / qty).quantize(_THREE)

    # ── Line primitives ──────────────────────────────────────────────────────

    @staticmethod
    def resolve_po_line(po, po_line_id):
        from procurement.purchase_order.models import PurchaseOrderLineItems

        if not po_line_id:
            return None, 'po_line_item_id is required.'
        try:
            po_line = PurchaseOrderLineItems.objects.select_related(
                'item', 'purchase_order',
            ).get(pk=po_line_id)
        except (PurchaseOrderLineItems.DoesNotExist, ValueError, TypeError):
            return None, f'PO line item {po_line_id} not found.'
        if po is not None and po_line.purchase_order_id != po.pk:
            return None, (
                f'PO line item {po_line_id} does not belong to this GRN\'s '
                f'purchase order.'
            )
        return po_line, None

    @staticmethod
    def resolve_po_line_by_no(po, line_no):
        """
        PO line by its line number within the PO — the identifier a spreadsheet
        can carry, since a PO can list the same item on two lines.
        """
        from procurement.purchase_order.models import PurchaseOrderLineItems

        try:
            number = int(str(line_no).strip())
        except (TypeError, ValueError):
            return None, f'"{line_no}" is not a valid PO line number.'
        po_line = (
            PurchaseOrderLineItems.objects
            .select_related('item', 'order_unit', 'purchase_order')
            .filter(purchase_order=po, line_no=number)
            .first()
        )
        if po_line is None:
            return None, (
                f'Purchase order {po.po_no} has no line {number}. '
                f'Pick a line number from the reference list.'
            )
        return po_line, None

    @staticmethod
    def po_line_remaining(po_line):
        """Ordered minus already-received (across all approved GRNs)."""
        already = po_line.received_quantity or _ZERO
        return (po_line.ordered_quantity or _ZERO) - already

    @classmethod
    def check_po_line_quantity(cls, po_line, quantity, *, drafted=_ZERO):
        """
        Partial-receipt ceiling. ``drafted`` covers sibling lines in the same
        not-yet-approved receipt, which the PO's own counter cannot see.
        """
        remaining = cls.po_line_remaining(po_line) - (drafted or _ZERO)
        if quantity > remaining:
            return (
                f'Received quantity ({quantity}) exceeds remaining quantity '
                f'({remaining}) for item "{po_line.item.name}". '
                f'Ordered: {po_line.ordered_quantity}, '
                f'Already received: {po_line.received_quantity or _ZERO}.'
            )
        return None

    @staticmethod
    def resolve_requisition_receipt_line(requisition, requisition_line_id, received_qty,
                                         *, drafted=_ZERO):
        """
        Validate a general-items receipt line against its requisition line.

        Enforces: the line belongs to this requisition, is GENERAL_ITEMS, qty > 0,
        and the cumulative received (approved receipts + ``drafted`` siblings)
        stays within the line's pending-receive.

        Returns ``((req_line, qty), None)`` or ``(None, message)``.
        """
        from requisition_management.models import RequisitionLineItem

        if not requisition_line_id:
            return None, 'requisition_line_id is required.'
        try:
            qty = Decimal(str(received_qty if received_qty is not None else 0))
        except Exception:
            return None, 'received_quantity must be a valid number.'
        if qty <= _ZERO:
            return None, 'received_quantity must be greater than 0.'

        try:
            req_line = RequisitionLineItem.objects.select_related(
                'requisition_item',
            ).get(pk=requisition_line_id)
        except (RequisitionLineItem.DoesNotExist, ValueError, TypeError):
            return None, f'Requisition line {requisition_line_id} not found.'

        if req_line.requisition_id != getattr(requisition, 'pk', requisition):
            return None, "Requisition line does not belong to this receipt's requisition."
        if req_line.requisition_item_type != 'GENERAL_ITEMS':
            return None, 'Only GENERAL_ITEMS requisition lines can be received this way.'

        pending = (
            (req_line.requisition_quantity or _ZERO) - (req_line.received_quantity or _ZERO)
        )
        headroom = pending - (drafted or _ZERO)
        if qty > headroom:
            return None, (
                f'Received quantity ({qty}) exceeds the pending-receive quantity '
                f'({headroom}) for item '
                f'"{getattr(req_line.requisition_item, "name", "")}".'
            )
        return (req_line, qty), None

    @staticmethod
    def resolve_requisition_line_by_item(requisition, item_sku):
        """
        The GENERAL_ITEMS requisition line for an item SKU — how a spreadsheet
        names a line, since requisition line ids are UUIDs.
        """
        from requisition_management.models import RequisitionLineItem

        token = str(item_sku or '').strip()
        if not token:
            return None, 'Item SKU is required.'
        matches = list(
            RequisitionLineItem.objects
            .select_related('requisition_item')
            .filter(
                requisition=requisition,
                requisition_item_type='GENERAL_ITEMS',
                requisition_item__sku__iexact=token,
            )
        )
        if not matches:
            return None, (
                f'Requisition {requisition.requisition_no} has no general-items line '
                f'for item "{token}".'
            )
        if len(matches) > 1:
            return None, (
                f'Requisition {requisition.requisition_no} has {len(matches)} '
                f'general-items lines for item "{token}". Receive it through the '
                f'screen so you can pick the right line.'
            )
        return matches[0], None

    # ── Creation ─────────────────────────────────────────────────────────────

    @transaction.atomic
    def create_po_grn(self, *, po, warehouse_id, challan_no, receive_date, lines=None,
                      transport_cost_currency_id=None,
                      landed_cost_allocation_method=None, remarks='', strict=False):
        """
        Create a DRAFT GRN against a purchase order, with its lines.

        The transport exchange rate is derived (``resolve_transport_rate``), never
        taken from the caller.

        Returns ``(grn, line_errors)``. With ``strict=True`` a line error raises
        instead, so nothing partial survives.
        """
        self._require_employee()
        self.ensure_po_receivable(po)

        challan = str(challan_no or '').strip()
        if po.is_employee_settled:
            # One receipt covers every shop of the purchase, so there is no single
            # header challan; each line carries its own through its PO line.
            challan = ''
        elif not challan:
            raise ValidationError('Challan number is required.')
        if challan:
            self.ensure_challan_unused(po, challan)
        if not warehouse_id:
            raise ValidationError('A warehouse is required.')

        receive_date = self.parse_receive_date(receive_date)

        fields = dict(
            source_type=GoodsReceiptNoteSource.PURCHASE_ORDER,
            purchase_order=po,
            warehouse_id=warehouse_id,
            challan_no=challan or None,
            receive_date=receive_date,
            received_by=self.employee,
            transport_cost_currency_id=transport_cost_currency_id or None,
            remarks=remarks or '',
            created_by=self.employee,
            last_updated_by=self.employee,
            status=GoodsReceiptNoteStatus.DRAFT,
        )
        if landed_cost_allocation_method:
            fields['landed_cost_allocation_method'] = landed_cost_allocation_method

        grn = GoodsReceiptNote(**fields)
        grn.transport_cost_exchange_rate = self.resolve_transport_rate(
            self.resolve_grn_company(grn), grn.transport_cost_currency_id, receive_date,
        )
        grn.save()

        self._audit('CREATE', grn, {'grn_no': grn.grn_no, 'po_no': po.po_no})

        _created, errors = self.add_po_lines(grn, lines or [], strict=strict)
        return grn, errors

    def add_po_lines(self, grn, lines, *, strict=False):
        """
        Add PO receipt lines to a DRAFT GRN.

        Returns ``(created_lines, errors)`` where each error is
        ``{'index': int, 'error': str}``. ``strict=True`` raises on the first
        problem instead of collecting.
        """
        self._require_employee()
        self._ensure_line_editable(grn)

        if not isinstance(lines, list) or not lines:
            message = 'At least one line item is required.'
            if strict:
                raise ValidationError(message)
            return [], [{'index': None, 'error': message}]

        created, errors = [], []
        # Quantities already drafted on THIS receipt, per PO line. The PO's own
        # received_quantity only counts approved receipts, so without this two
        # rows of the same upload could each pass and together over-receive.
        drafted = {}
        counter = _LineNumbers(grn)

        for index, payload in enumerate(lines):
            try:
                line = self._build_po_line(grn, payload, created, drafted, counter)
            except ValidationError as exc:
                if strict:
                    raise
                errors.append({'index': index, 'error': _message(exc)})
                continue
            except _LineError as exc:
                if strict:
                    raise ValidationError(str(exc))
                errors.append({'index': index, 'error': str(exc)})
                continue
            created.append(line)

        return created, errors

    def _build_po_line(self, grn, payload, created, drafted, counter):
        po_line = payload.get('po_line')
        if po_line is None:
            po_line, error = self.resolve_po_line(
                grn.purchase_order, payload.get('po_line_item_id'),
            )
            if error:
                raise _LineError(error)

        try:
            quantity = Decimal(str(payload.get('received_quantity', 0)))
        except Exception:
            raise _LineError('received_quantity must be a valid number.')
        if quantity <= _ZERO:
            raise _LineError('received_quantity must be greater than 0.')

        if grn.line_items.filter(po_line_item=po_line).exists() or any(
            line.po_line_item_id == po_line.pk for line in created
        ):
            raise _LineError(
                f'A line item for PO line {po_line.line_no} '
                f'({po_line.item.name}) already exists in this GRN.'
            )

        error = self.check_po_line_quantity(
            po_line, quantity, drafted=drafted.get(po_line.pk, _ZERO),
        )
        if error:
            raise _LineError(error)

        line = GoodsReceiptNoteLineItem(
            grn=grn,
            line_no=counter.next(),
            po_line_item=po_line,
            received_quantity=quantity,
            challan_quantity=_optional_decimal(payload.get('challan_quantity'), 'challan_quantity'),
            transport_cost=_decimal(payload.get('transport_cost')),
            load_unload_cost=_decimal(payload.get('load_unload_cost')),
            bin_id=payload.get('bin_id') or None,
            remarks=payload.get('remarks') or '',
            created_by=self.employee,
            last_updated_by=self.employee,
        )
        line.save()
        drafted[po_line.pk] = drafted.get(po_line.pk, _ZERO) + quantity
        self._audit('CREATE', line, {})
        return line

    @transaction.atomic
    def create_requisition_grn(self, *, requisition, warehouse_id, receive_date,
                               lines=None, remarks='', strict=False):
        """
        Create a DRAFT GRN receiving a requisition's GENERAL (non-budget) items
        straight into stock — no PO, no supplier, no payable.

        Returns ``(grn, line_errors)``. An empty receipt is never left behind: if
        every line failed, this raises (rolling the header back) rather than
        saving a GRN with no lines.
        """
        self._require_employee()
        self.ensure_requisition_receivable(requisition)

        if not warehouse_id:
            raise ValidationError('A warehouse is required.')
        receive_date = self.parse_receive_date(receive_date)

        grn = GoodsReceiptNote(
            source_type=GoodsReceiptNoteSource.REQUISITION_GENERAL,
            requisition=requisition,
            warehouse_id=warehouse_id,
            receive_date=receive_date,
            received_by=self.employee,
            remarks=remarks or '',
            created_by=self.employee,
            last_updated_by=self.employee,
            status=GoodsReceiptNoteStatus.DRAFT,
        )
        grn.save()

        self._audit('CREATE', grn, {
            'grn_no': grn.grn_no, 'requisition_no': requisition.requisition_no,
        })

        created, errors = self.add_requisition_lines(grn, lines or [], strict=strict)
        if not created:
            # Nothing landed — do not leave an empty receipt behind.
            raise ValidationError(
                errors[0]['error'] if errors
                else 'At least one line item is required.'
            )
        return grn, errors

    def add_requisition_lines(self, grn, lines, *, strict=False):
        """Add general-items receipt lines. Returns ``(created_lines, errors)``."""
        self._require_employee()
        self._ensure_line_editable(grn)

        if not isinstance(lines, list) or not lines:
            message = 'At least one line item is required.'
            if strict:
                raise ValidationError(message)
            return [], [{'index': None, 'error': message}]

        created, errors = [], []
        # Seeded from the lines already on this receipt, not just the ones this call
        # creates: a second add against the same requisition line must still be
        # capped, and the requisition's own received_quantity only counts approved
        # receipts.
        drafted = self._existing_requisition_claims(grn)
        counter = _LineNumbers(grn)

        for index, payload in enumerate(lines):
            try:
                line = self._build_requisition_line(grn, payload, drafted, counter)
            except ValidationError as exc:
                if strict:
                    raise
                errors.append({'index': index, 'error': _message(exc)})
                continue
            except _LineError as exc:
                if strict:
                    raise ValidationError(str(exc))
                errors.append({'index': index, 'error': str(exc)})
                continue
            created.append(line)

        return created, errors

    @staticmethod
    def _existing_requisition_claims(grn):
        """`{requisition_line_id: quantity}` already drafted on this receipt."""
        claims = {}
        for line_id, quantity in grn.line_items.exclude(
            requisition_line__isnull=True,
        ).values_list('requisition_line_id', 'received_quantity'):
            claims[line_id] = claims.get(line_id, _ZERO) + (quantity or _ZERO)
        return claims

    def _build_requisition_line(self, grn, payload, drafted, counter):
        req_line = payload.get('requisition_line')
        line_id = getattr(req_line, 'pk', None) or payload.get('requisition_line_id')

        resolved, error = self.resolve_requisition_receipt_line(
            grn.requisition, line_id, payload.get('received_quantity'),
            drafted=drafted.get(line_id, _ZERO),
        )
        if error:
            raise _LineError(error)
        req_line, quantity = resolved

        unit_cost = _decimal(payload.get('received_unit_cost'))
        # Fall back to the requisition line's own price, then to live stock value.
        if unit_cost <= _ZERO:
            unit_cost = req_line.unit_price or _ZERO
        if unit_cost <= _ZERO:
            unit_cost = self.moving_avg_unit_cost(
                req_line.requisition_item_id, grn.warehouse_id,
            )
        if unit_cost <= _ZERO:
            raise _LineError(
                f'A positive received unit cost is required (no stock exists to '
                f'default from) for item '
                f'"{getattr(req_line.requisition_item, "name", "")}".'
            )

        line = GoodsReceiptNoteLineItem(
            grn=grn,
            line_no=counter.next(),
            requisition_line=req_line,
            item=req_line.requisition_item,
            received_quantity=quantity,
            challan_quantity=_optional_decimal(payload.get('challan_quantity'), 'challan_quantity'),
            received_unit_cost=unit_cost.quantize(_THREE),
            bin_id=payload.get('bin_id') or None,
            remarks=payload.get('remarks') or '',
            created_by=self.employee,
            last_updated_by=self.employee,
        )
        line.save()
        drafted[req_line.pk] = drafted.get(req_line.pk, _ZERO) + quantity
        self._audit('CREATE', line, {})
        return line

    # ── Internals ────────────────────────────────────────────────────────────

    def _require_employee(self):
        if self.employee is None:
            raise ValidationError(
                'The receiving employee could not be resolved, so no receipt can '
                'be created. Check that your HRM employee record exists.'
            )

    @staticmethod
    def _ensure_line_editable(grn):
        if grn.status not in LINE_EDITABLE_STATUSES:
            raise ValidationError(
                f'Line items can only be added to DRAFT GRNs. Current status: '
                f'{grn.get_status_display()}.'
            )

    def _audit(self, action, instance, changes):
        if self.audit_request is None:
            return
        try:
            AuditLogMixin().log_action(
                request=self.audit_request, action=action, instance=instance,
                changes=changes,
            )
        except Exception:
            # Audit must never be the reason a receipt fails.
            logger.debug('GRN audit logging failed', exc_info=True)


def _warehouse_company(grn):
    """The company owning the warehouse a receipt landed in, if it has one."""
    try:
        return grn.warehouse.project.project_type.company
    except AttributeError:
        return None


class _LineError(Exception):
    """A per-line problem, phrased for the user. Internal to this module."""


class _LineNumbers:
    """
    Hands out `line_no` values for a receipt.

    Worth its own type because the obvious expression is wrong: lines are saved as
    they are built, so `grn.line_items.count() + len(created) + 1` counts each
    already-saved line twice and numbers a two-line receipt 1, 3. Every multi-line
    GRN in the database was numbered that way. Seeding once and incrementing is both
    correct and one query instead of one per line.
    """

    def __init__(self, grn):
        self._next = (grn.line_items.count() or 0) + 1

    def next(self):
        value = self._next
        self._next += 1
        return value


def _decimal(value, default=_ZERO):
    if value in (None, ''):
        return default
    try:
        return Decimal(str(value))
    except Exception:
        return default


def _message(exc):
    try:
        from system_manager.error_flattener import flatten_error

        return str(flatten_error(exc))
    except Exception:
        return str(exc)


def _optional_decimal(value, field):
    """A non-negative number, or None when left blank (an optional quantity)."""
    if value in (None, ''):
        return None
    try:
        number = Decimal(str(value))
    except Exception:
        raise _LineError(f'{field} must be a valid number.')
    if number < _ZERO:
        raise _LineError(f'{field} cannot be negative.')
    return number
