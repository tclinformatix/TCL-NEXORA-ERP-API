"""
Material Issue Utils
====================
Request-scoped CRUD + lifecycle utility class for MaterialIssue.
Follows the same pattern as GRNUtils / QCUtils. Lifecycle actions delegate to
MaterialIssueService.
"""

import logging
from decimal import Decimal

from django.db import transaction
from django.db.models import Q
from django.core.exceptions import ValidationError
from django.utils import timezone

from rest_framework.response import Response
from rest_framework import status as STATUS

from authentication.user_handler import UserHandler
from audit.mixins import AuditLogMixin
from snapshot.models import EmployeeModelSnapshot, CompanyModelSnapShot
from system_manager.error_flattener import flatten_error

from inventory_management.material_issue.models import (
    MaterialIssue, MaterialIssueLineItem, MaterialIssueStatus, SourceLinkBasis,
)
from inventory_management.material_issue.utils.material_issue_service import (
    MaterialIssueService,
)
from requisition_management.models import Requisition,RequisitionLineItem
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from inventory_management.stock_management.utils.uom_resolver import resolve_line_quantity
from inventory_management.stock_management.utils.bin_resolver import resolve_bin
from inventory_management.stock_management.utils.batch_service import resolve_line_batch
from inventory_management.stock_management.utils.serial_service import validate_line_serials
from snapshot.serializers import CompanyModelSnapshotListSerializer
from inventory_management.models import Item,UnitOfMeasure, Batch
from inventory_management.warehouse_management.models import BinLocation
from requisition_management.serializers.line_item_serializers import LineItemListSerializer
from inventory_management.material_issue.serializers.material_issue_serializers import (
                MaterialIssueDetailSerializer,MaterialIssueLineSerializer
            )
from system_manager.utils.pagination_utils import Pagination

logger = logging.getLogger(__name__)

_ZERO = Decimal('0')

_EDITABLE_STATUSES = {MaterialIssueStatus.DRAFT}


class MaterialIssueUtils:

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self._service = MaterialIssueService()
        self.user_company,self.user_companies = self.user_access_service_utils.get_user_company()

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    

    # ── Context helpers ─────────────────────────────────────────────────────────

    def _get_employee(self):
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

    def _get_company(self, employee):
        if employee and employee.company_reference_id:
            return CompanyModelSnapShot.objects.filter(
                reference_id=employee.company_reference_id
            ).first()
        return None

    def _utility_information(self):
        from inventory_management.warehouse_management.models import Warehouse
        from project_management.models import Project
        from cost_center.models import CostCenter

        information = {'material_issue_status': dict(MaterialIssueStatus.choices)}
        information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
        company_id = self.request.query_params.get('company_id')
        project_code = self.request.query_params.get('project_code')
        warehouse_id = self.request.query_params.get('warehouse_id')
        requisition_id = self.request.query_params.get('requisition_id')
        item_id=self.request.query_params.get('item_id')

        if company_id:
            information['uom'] = list(UnitOfMeasure.objects.filter(company__id=company_id).values('id','name','symbol'))
            information['projects'] = list(
                Project.objects.filter(
                    project_type__company__id=company_id
                ).values('project_code', 'project_name')
            )
            information['items'] = list(Item.objects.filter(sub_category__category__company__id=company_id).values('id','sku','name'))
            if item_id:
                information['batch'] = [{'id':item.id,'item':item.item.name,'batch_number':item.batch_number} for item in Batch.objects.select_related('item').filter(company__id=company_id,
                                                                                                                                                                      item__id=item_id)]
            if project_code:
                information['requisitions'] = list(Requisition.objects.filter(project__project_type__company__id=company_id,
                                                                              project__project_code=project_code,
                                                                              requisition_status='APPROVED').values('id','requisition_no'))
                information['warehouses'] = list(
                    Warehouse.objects.filter(
                        project__project_type__company__id=company_id,
                        project__project_code=project_code
                    ).values('id', 'code', 'name')
                )
                information['cost_centers'] = list(
                    CostCenter.objects.filter(
                        cost_center_project__project_type__company__id=company_id,
                        cost_center_project__project_code=project_code
                    ).values('id', 'cost_center_name')
                )
            if requisition_id:
                # From-requisition issues cover BUDGETED (BOQ) items only. General items are
                # issued free-form (they live in stock once received), so they are not offered
                # here — keeps the requisition picker aligned with what the seeder creates.
                lines = RequisitionLineItem.objects.filter(
                    requisition__id=requisition_id,
                    requisition_item_type='BUDGETED_BOQ_ITEMS',
                )
                information['requisition_lines'] = LineItemListSerializer(lines,many=True).data
                # Per-line issue availability: pending-issue plus live AVAILABLE stock in the
                # chosen warehouse (budgeted issuable is budget-driven = pending).
                information['requisition_line_availability'] = [
                    self._line_issue_availability(l, warehouse_id)
                    for l in lines.select_related('requisition_item')
                ]
            if warehouse_id:
                information['bin_locations'] = list(BinLocation.objects.filter(warehouse__project__project_type__company__id=company_id,
                                                                               warehouse__id=warehouse_id)
                                                .values('id','code','name'))
        return information

    def _line_issue_availability(self, req_line, warehouse_id):
        """Issue availability for a requisition line: pending-issue, live AVAILABLE stock in the
        chosen warehouse, and the issuable ATP (stock-capped for general items)."""
        from decimal import Decimal
        from django.db.models import Sum
        from inventory_management.stock_management.models import WarehouseStockBalance, StockStatus

        _ZERO = Decimal('0')
        pending = (req_line.requisition_quantity or _ZERO) - (req_line.issued_quantity or _ZERO)
        available = _ZERO
        if warehouse_id and req_line.requisition_item_id:
            available = WarehouseStockBalance.objects.filter(
                item_id=req_line.requisition_item_id, warehouse_id=warehouse_id,
                stock_status=StockStatus.AVAILABLE,
            ).aggregate(q=Sum('quantity'))['q'] or _ZERO
        is_general = req_line.requisition_item_type == 'GENERAL_ITEMS'
        issuable = min(pending, available) if is_general else pending
        return {
            'requisition_line_id': str(req_line.id),
            'item_id': str(req_line.requisition_item_id) if req_line.requisition_item_id else None,
            'requisition_item_type': req_line.requisition_item_type,
            'pending_issue': pending,
            'available_stock': available,
            'issuable_atp': issuable,
        }

    def _resolve_budgeted_requisition_line(self, issue, item, payload):
        """Resolve & validate the BUDGETED requisition line an added item belongs to for a
        from-requisition issue. Prefers an explicit ``requisition_line_id`` (disambiguates the
        same item on two lines), else matches by item. Raises when the item is not a budgeted
        line on the issue's requisition."""
        qs = RequisitionLineItem.objects.filter(
            requisition_id=issue.requisition_id,
            requisition_item_type='BUDGETED_BOQ_ITEMS',
        )
        req_line_id = payload.get('requisition_line_id')
        if req_line_id:
            req_line = qs.filter(pk=req_line_id).first()
        else:
            req_line = qs.filter(requisition_item_id=item.pk).first()
        if req_line is None:
            raise ValidationError(
                "This item is not a budgeted item on the issue's requisition. "
                'From-requisition issues can only add budgeted requisition items.'
            )
        return req_line

    # ── Fetch ─────────────────────────────────────────────────────────────────

    def fetch_issues(self, params):
        company_id = params.get('company_id')
        if not company_id:
            raise ValidationError('Company ID is required')

        qs = MaterialIssue.objects.select_related(
            'company', 'warehouse', 'project', 'cost_center', 'issued_by', 'created_by',
            'requisition', 'purchase_order', 'source_grn',
        ).prefetch_related(
            'line_items__item',
        ).filter(company__id=company_id).order_by('-created_at')

        if params.get('status'):
            qs = qs.filter(status=params['status'])
        if params.get('warehouse'):
            qs = qs.filter(warehouse_id=params['warehouse'])
        if params.get('project'):
            qs = qs.filter(project_id=params['project'])
        if params.get('requisition'):
            qs = qs.filter(requisition_id=params['requisition'])
        if params.get('cost_center'):
            qs = qs.filter(cost_center_id=params['cost_center'])
        if params.get('purchase_order'):
            qs = qs.filter(purchase_order_id=params['purchase_order'])
        if params.get('source_grn'):
            qs = qs.filter(source_grn_id=params['source_grn'])
        if params.get('grn'):
            # Match an issue raised against the GRN *or* one that merely consumed stock
            # traced back to it — both are legitimate answers to "what came off this GRN?".
            qs = qs.filter(
                Q(source_grn_id=params['grn']) | Q(line_items__grn_line__grn_id=params['grn'])
            ).distinct()
        if params.get('item'):
            qs = qs.filter(line_items__item_id=params['item']).distinct()
        if params.get('source_link_basis'):
            qs = qs.filter(line_items__source_link_basis=params['source_link_basis']).distinct()
        if params.get('date_from'):
            qs = qs.filter(issue_date__gte=params['date_from'])
        if params.get('date_to'):
            qs = qs.filter(issue_date__lte=params['date_to'])
        if params.get('is_reversed') is not None:
            qs = qs.filter(is_reversed=params['is_reversed'])
        if params.get('search'):
            search = params['search']
            qs = qs.filter(
                Q(issue_no__icontains=search)
                | Q(status__icontains=search)
                | Q(purpose__icontains=search)
                | Q(requisition__requisition_no__icontains=search)
                | Q(purchase_order__po_no__icontains=search)
                | Q(source_grn__grn_no__icontains=search)
                | Q(line_items__item__name__icontains=search)
                | Q(line_items__item__sku__icontains=search)
            ).distinct()
        return qs

    def get_issue(self, pk):
        try:
            return MaterialIssue.objects.select_related(
                'company', 'warehouse', 'project', 'cost_center', 'requisition',
                'issued_by', 'approved_by', 'rejected_by', 'created_by',
                'last_updated_by', 'journal_entry', 'purchase_order', 'source_grn',
            ).prefetch_related(
                'line_items__item',
                'line_items__grn_line__grn',
                'line_items__purchase_order_line__purchase_order',
                'line_items__sources__grn_line__grn',
                'line_items__sources__grn_line__po_line_item__purchase_order',
            ).get(pk=pk), None
        except MaterialIssue.DoesNotExist:
            return None, 'Material Issue not found.'

    def get_line(self, issue, line_id):
        try:
            return issue.line_items.select_related(
                'item', 'grn_line__grn', 'purchase_order_line__purchase_order',
            ).prefetch_related('sources__grn_line__grn').get(pk=line_id), None
        except MaterialIssueLineItem.DoesNotExist:
            return None, 'Material Issue line item not found.'

    # ── Create ────────────────────────────────────────────────────────────────

    @transaction.atomic
    def create_issue(self, payload):
        """Free-form material issue create with optional bulk lines."""
        from inventory_management.warehouse_management.models import Warehouse
        from inventory_management.models import Item

        employee = self._get_employee()
        company = self._get_company(employee)
        if not company:
            return Response({'error': 'Could not resolve company for the current user.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            warehouse = Warehouse.objects.get(pk=payload['warehouse_id'])
            issue = MaterialIssue(
                company=company,
                warehouse=warehouse,
                project_id=payload.get('project_code'),
                cost_center_id=payload.get('cost_center_id'),
                requisition_id=payload.get('requisition_id'),
                status=MaterialIssueStatus.DRAFT,
                issue_date=payload.get('issue_date') or timezone.now().date(),
                issued_by=employee,
                purpose=payload.get('purpose'),
                remarks=payload.get('remarks'),
                created_by=employee,
                last_updated_by=employee,
            )
            issue.save()

            for idx, ld in enumerate(payload.get('lines', []), start=1):
                item = Item.objects.get(pk=ld['item_id'])
                base_qty, entered_qty, entered_uom = resolve_line_quantity(item, ld)
                MaterialIssueLineItem(
                    material_issue=issue,
                    line_no=idx,
                    item=item,
                    requisition_line_id=ld.get('requisition_line_id'),
                    quantity=base_qty,
                    entered_quantity=entered_qty,
                    entered_uom=entered_uom,
                    bin=resolve_bin(warehouse, ld.get('bin_id')),
                    batch=resolve_line_batch(item, ld),
                    serial_numbers=validate_line_serials(item, base_qty, ld.get('serial_numbers')),
                    remarks=ld.get('remarks'),
                    created_by=employee,
                    last_updated_by=employee,
                ).save()

            AuditLogMixin().log_action(request=self.request, action='CREATE', instance=issue,
                                       operation='Material Issue created (DRAFT)')
            from inventory_management.material_issue.serializers.material_issue_serializers import (
                MaterialIssueDetailSerializer,
            )
            return Response({'message': f'Material Issue {issue.issue_no} created.',
                             'data': MaterialIssueDetailSerializer(issue,context={'request':self.request}).data},
                            status=STATUS.HTTP_201_CREATED)
        except (ValidationError, KeyError) as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def create_from_requisition(self, payload):
        from requisition_management.models import Requisition

        employee = self._get_employee()
        company = self._get_company(employee)
        if not company:
            return Response({'error': 'Could not resolve company for the current user.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        try:
            requisition = Requisition.objects.get(pk=payload['requisition_id'])
            issue = self._service.create_from_requisition(
                requisition, company, employee,
                issue_date=payload.get('issue_date'),
                cost_center=None,
                purpose=payload.get('purpose'),
            )
            AuditLogMixin().log_action(request=self.request, action='CREATE', instance=issue,
                                       operation='Material Issue created (DRAFT) from Requisition')
            return Response({'message': f'Material Issue {issue.issue_no} created from requisition.',
                             'data': MaterialIssueDetailSerializer(issue,context={'request':self.request}).data},
                            status=STATUS.HTTP_201_CREATED)
        except (ValidationError, KeyError, Requisition.DoesNotExist) as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── Creation from GRN ───────────────────────────────────────────────────────

    def fetch_issuable_grn_lines(self, params):
        """Remaining-issuable feed for one GRN, for the create-from-GRN picker."""
        from inventory_management.manage_material_recieve.models import GoodsReceiptNote
        from inventory_management.material_issue.utils.material_issue_grn_service import (
            issuable_grn_lines,
        )

        grn_id = params.get('grn') or params.get('grn_id')
        if not grn_id:
            return Response({'error': 'grn is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)
        try:
            grn = GoodsReceiptNote.objects.select_related('warehouse', 'purchase_order').get(pk=grn_id)
        except (GoodsReceiptNote.DoesNotExist, ValidationError, ValueError):
            return Response({'error': 'GRN not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

        return Response({'data': {
            'grn_id': str(grn.pk),
            'grn_no': grn.grn_no,
            'warehouse_id': str(grn.warehouse_id),
            'warehouse_name': getattr(grn.warehouse, 'name', None),
            'purchase_order_id': str(grn.purchase_order_id) if grn.purchase_order_id else None,
            'po_no': getattr(grn.purchase_order, 'po_no', None),
            'lines': issuable_grn_lines(grn),
        }})

    @transaction.atomic
    def create_from_grn(self, payload):
        from inventory_management.manage_material_recieve.models import GoodsReceiptNote
        from inventory_management.material_issue.utils.material_issue_grn_service import (
            MaterialIssueGrnService,
        )

        employee = self._get_employee()
        company = self._get_company(employee)
        if not company:
            return Response({'error': 'Could not resolve company for the current user.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        try:
            grn = GoodsReceiptNote.objects.select_related(
                'warehouse', 'purchase_order').get(pk=payload['grn_id'])
            issue = MaterialIssueGrnService().create_from_grn(
                grn, company, employee,
                lines=payload.get('lines') or [],
                issue_date=payload.get('issue_date'),
                project_id=payload.get('project_code'),
                cost_center_id=payload.get('cost_center_id'),
                purpose=payload.get('purpose'),
                remarks=payload.get('remarks'),
            )
            AuditLogMixin().log_action(request=self.request, action='CREATE', instance=issue,
                                       operation='Material Issue created (DRAFT) from GRN')
            return Response({'message': f'Material Issue {issue.issue_no} created from GRN {grn.grn_no}.',
                             'data': MaterialIssueDetailSerializer(issue, context={'request': self.request}).data},
                            status=STATUS.HTTP_201_CREATED)
        except (ValidationError, KeyError, GoodsReceiptNote.DoesNotExist) as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── Update / Delete (DRAFT only) ────────────────────────────────────────────

    @transaction.atomic
    def update_issue(self, issue, payload):
        if issue.status not in _EDITABLE_STATUSES:
            return Response({'error': 'Only DRAFT material issues can be updated.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        old_data = MaterialIssueDetailSerializer(issue,context={'request':self.request}).data
        employee = self._get_employee()
        for field in ('issue_date', 'purpose', 'remarks'):
            if field in payload:
                setattr(issue, field, payload[field])
        for fk in ('project_code', 'cost_center_id', 'requisition_id', 'warehouse_id'):
            if fk in payload:
                attr = {'project_code': 'project_id', 'cost_center_id': 'cost_center_id',
                        'requisition_id': 'requisition_id', 'warehouse_id': 'warehouse_id'}[fk]
                setattr(issue, attr, payload[fk])
        issue.last_updated_by = employee
        try:
            issue.save()
            new_data = MaterialIssueDetailSerializer(issue,context={'request':self.request}).data
            changes = self.audit_logger._get_changes(new_data=new_data,old_data=old_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=issue,
                changes=changes
            )
            return Response({'message': 'Material Issue updated.'})
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def delete_issue(self, issue):
        if issue.status not in _EDITABLE_STATUSES:
            return Response({'error': 'Only DRAFT material issues can be deleted.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        self.audit_logger.log_action(
            request=self.request,
            action='DELETE',
            instance=issue
        )
        issue.delete()
        return Response({'message': 'Material Issue deleted.'}, status=STATUS.HTTP_200_OK)

    # ── Line items (DRAFT only) ──────────────────────────────────────────────────

    @transaction.atomic
    def fetch_line_item(self, issue_pk):
        try:
            issue = MaterialIssue.objects.get(pk=issue_pk)
            search = self.request.query_params.get('search')
            queryset = MaterialIssueLineItem.objects.filter(
                material_issue=issue
            ).select_related(
                # The line serializer resolves item, receipt and PO labels — without these
                # a page of lines would issue several queries per row.
                'item', 'item__base_uom', 'item__sub_category__category',
                'entered_uom', 'bin', 'batch',
                'grn_line__grn', 'purchase_order_line__purchase_order',
            ).prefetch_related(
                'sources__grn_line__grn',
                'sources__grn_line__po_line_item__purchase_order',
            ).order_by('-created_at')
            if search:
                queryset = queryset.filter(
                    Q(line_no__icontains=search)|
                    Q(item__sku__icontains=search)|
                    Q(item__name__icontains=search)|
                    Q(grn_line__grn__grn_no__icontains=search)|
                    Q(purchase_order_line__purchase_order__po_no__icontains=search)
                )
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            # Live moving-average cost per item in this issue's warehouse, in one query —
            # the serializer previews it as the indicative cost for lines not yet costed
            # (draft lines carry unit_cost 0 until approval).
            moving_avg = self._moving_avg_by_item(
                issue.warehouse_id, {l.item_id for l in page})
            serializer = MaterialIssueLineSerializer(
                page, many=True, context={'moving_avg': moving_avg})
            data = paginator.get_paginated_response(serializer.data)
            return data
        except Exception:
            raise

    def _moving_avg_by_item(self, warehouse_id, item_ids):
        """Σ(total_value)/Σ(quantity) of AVAILABLE stock per item in a warehouse (one query)."""
        from django.db.models import Sum
        from inventory_management.stock_management.models import WarehouseStockBalance
        if not warehouse_id or not item_ids:
            return {}
        rows = (
            WarehouseStockBalance.objects
            .filter(warehouse_id=warehouse_id, item_id__in=item_ids, stock_status='AVAILABLE')
            .values('item_id')
            .annotate(qty=Sum('quantity'), value=Sum('total_value'))
        )
        out = {}
        for r in rows:
            qty = r['qty'] or 0
            if qty:
                out[r['item_id']] = (r['value'] or 0) / qty
        return out

    @transaction.atomic
    def add_line_item(self, issue, payload):
        from inventory_management.models import Item
        if issue.status not in _EDITABLE_STATUSES:
            return Response({'error': 'Lines can only be added to DRAFT material issues.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        employee = self._get_employee()
        try:
            next_no = (issue.line_items.count() or 0) + 1
            # GRN-sourced issues may only add items this GRN received, capped at the GRN
            # line's remaining-issuable. The helper resolves the GRN line (or raises) and
            # we stamp provenance exactly like create_from_grn. Free-form / from-requisition
            # issues (no source_grn) keep the open item picker below.
            grn_line = None
            if issue.source_grn_id:
                from inventory_management.material_issue.utils.material_issue_grn_service import (
                    resolve_grn_sourced_line,
                )
                grn_line, grn_row = resolve_grn_sourced_line(
                    issue,
                    item_id=payload.get('item_id'),
                    grn_line_id=payload.get('grn_line_id'),
                    qty=payload.get('quantity') or payload.get('entered_quantity') or 0,
                )
                item = grn_line.po_line_item.item
                # Default bin/batch from the GRN line when the client did not override.
                payload = dict(payload)
                if not payload.get('bin_id') and grn_row.get('bin_id'):
                    payload['bin_id'] = grn_row['bin_id']
                if not payload.get('batch_id') and grn_row.get('batch_id'):
                    payload['batch_id'] = grn_row['batch_id']
            else:
                item = Item.objects.get(pk=payload['item_id'])
            # From-requisition issues may only add BUDGETED (BOQ) requisition items; resolve &
            # validate the requisition line so the added line is stamped for budget/WIP and
            # fulfilment resolution. General items are consumed via a free-form issue instead.
            req_line_for_stamp = None
            if issue.requisition_id and not issue.source_grn_id:
                req_line_for_stamp = self._resolve_budgeted_requisition_line(issue, item, payload)
            base_qty, entered_qty, entered_uom = resolve_line_quantity(item, payload)
            line = MaterialIssueLineItem(
                material_issue=issue,
                line_no=next_no,
                item=item,
                requisition_line_id=(
                    req_line_for_stamp.id if req_line_for_stamp
                    else payload.get('requisition_line_id')
                ),
                quantity=base_qty,
                entered_quantity=entered_qty,
                entered_uom=entered_uom,
                bin=resolve_bin(issue.warehouse, payload.get('bin_id')),
                batch=resolve_line_batch(item, payload),
                serial_numbers=validate_line_serials(item, base_qty, payload.get('serial_numbers')),
                remarks=payload.get('remarks'),
                created_by=employee,
                last_updated_by=employee,
            )
            if grn_line is not None:
                line.grn_line = grn_line
                line.purchase_order_line = grn_line.po_line_item
                line.requisition_line = getattr(
                    grn_line.po_line_item, 'tagged_requisition_line', None
                )
                line.source_link_basis = SourceLinkBasis.EXPLICIT
            line.save()
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=line
            )
            return Response({'message': 'Line item added.'}, status=STATUS.HTTP_201_CREATED)
        except (ValidationError, KeyError) as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def update_line_item(self, issue, line, payload):
        if issue.status not in _EDITABLE_STATUSES:
            return Response({'error': 'Lines can only be updated on DRAFT material issues.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        old_data = MaterialIssueLineSerializer(line).data
        employee = self._get_employee()
        # The whole mutation (incl. resolve_line_quantity, which raises when there is no
        # UoM conversion to the base unit) must be inside the try — otherwise that
        # ValidationError escapes the view and the permission decorator reports it as a
        # generic "Permission check failed" instead of the real message. Matches the
        # create / add_line_item pattern.
        try:
            if any(k in payload for k in ('quantity', 'entered_quantity', 'entered_uom_id', 'entered_uom')):
                base_qty, entered_qty, entered_uom = resolve_line_quantity(line.item, payload)
                # GRN-sourced issues: the new quantity may not exceed the line's GRN line
                # remaining-issuable (net of sibling draft lines on the same GRN line). Item
                # is locked on edit, so this is purely the per-GRN over-issue cap.
                if issue.source_grn_id and line.grn_line_id:
                    from inventory_management.material_issue.utils.material_issue_grn_service import (
                        resolve_grn_sourced_line,
                    )
                    resolve_grn_sourced_line(
                        issue, grn_line_id=line.grn_line_id, qty=base_qty, exclude_line=line,
                    )
                line.quantity = base_qty
                line.entered_quantity = entered_qty
                line.entered_uom = entered_uom
            if 'bin_id' in payload:
                line.bin = resolve_bin(issue.warehouse, payload.get('bin_id'))
            if 'remarks' in payload:
                line.remarks = payload['remarks']
            line.last_updated_by = employee
            line.save()
            new_data = MaterialIssueLineSerializer(line).data
            changes = self.audit_logger._get_changes(new_data=new_data,old_data=old_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=line,
                changes=changes
            )
            return Response({'message': 'Line item updated.'})
        except (ValidationError, KeyError) as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def delete_line_item(self, issue, line):
        if issue.status not in _EDITABLE_STATUSES:
            return Response({'error': 'Lines can only be deleted from DRAFT material issues.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        self.audit_logger.log_action(
            request=self.request,
            action='DELETE',
            instance=line
        )
        line.delete()
        return Response({'message': 'Line item removed.'}, status=STATUS.HTTP_200_OK)

    # ── Lifecycle ────────────────────────────────────────────────────────────────

    @transaction.atomic
    def submit_for_approval(self, issue):
        employee = self._get_employee()
        try:
            self._service.submit_for_approval(issue, employee)
            return Response({'message': f'Material Issue {issue.issue_no} submitted for approval.'})
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('submit_for_approval failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def reject(self, issue, payload):
        rejectable = {MaterialIssueStatus.DRAFT, MaterialIssueStatus.PENDING_APPROVAL}
        if issue.status not in rejectable:
            return Response({'error': f'Material Issue cannot be rejected from status: '
                                      f'{issue.get_status_display()}.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        reason = (payload.get('rejection_reason') or '').strip()
        if not reason:
            return Response({'error': 'rejection_reason is required.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        employee = self._get_employee()
        from inventory_management.stock_management.utils import reservation_service
        reservation_service.release_for_source(issue)  # free any soft-committed stock
        MaterialIssue.objects.filter(pk=issue.pk).update(
            status=MaterialIssueStatus.REJECTED,
            rejected_by=employee,
            rejected_at=timezone.now(),
            rejection_reason=reason,
            last_updated_by=employee,
        )
        return Response({'message': f'Material Issue {issue.issue_no} rejected.'})

    @transaction.atomic
    def reverse(self, issue, payload):
        reason = (payload.get('reversal_reason') or '').strip()
        if not reason:
            return Response({'error': 'reversal_reason is required.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        old_data = MaterialIssueDetailSerializer(issue,context={'request':self.request}).data
        employee = self._get_employee()
        try:
            self._service.reverse(issue, reversed_by=employee, reason=reason)
            issue.refresh_from_db()
            new_data = MaterialIssueDetailSerializer(issue,context={'request':self.request}).data
            changes = self.audit_logger._get_changes(new_data=new_data,old_data=old_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=issue,
                changes=changes
            )
            return Response({'message': f'Material Issue {issue.issue_no} reversed.'})
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('reverse failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
