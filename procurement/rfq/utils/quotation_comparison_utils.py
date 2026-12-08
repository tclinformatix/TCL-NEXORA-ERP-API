import logging
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from django.db import transaction, DatabaseError
from django.db.models import Max
from django.utils import timezone
from django.utils.timezone import localtime
from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType
from django.utils.text import capfirst
from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval

from rest_framework.response import Response
from rest_framework import status as STATUS

from system_manager.error_flattener import flatten_error
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.models import EmployeeModelSnapshot
from snapshot.serializers import CompanyModelSnapshotListSerializer
from authentication.user_handler import UserHandler
from audit.mixins import AuditLogMixin
from audit.models import CRUDLog
from audit.utils import _format_field_name, _format_change_display

from procurement.quotation.models import (
    RequestForQuotation, SupplierQuotation, SupplierQuotationStatus,
    SupplierQuotationComparison, ComparisonLineAward, QuotationComparisonStatus, RFQStatus
)
from procurement.purchase_order.models import PurchaseOrder, PurchaseOrderLineItems,PurchaseOrderStatusChoices
from procurement.transaction_log.utils.transaction_log_utils import TransactionLogUtils
from procurement.transaction_log.models import TransactionType
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.company_scope import company_of_project
from snapshot.models import CompanyModelSnapShot
from sync_consumer.utils import HRMServiceClient
from django.db.models import Q

logger = logging.getLogger(__name__)

_THREE = Decimal('0.001')
_ZERO = Decimal('0')


NOTIFICATION_LINK_DICT = {
    'Supplier Quotation Comparison': 'procurement-management/comparative-statement/{id}?company_id={company_id}',
}

class QuotationComparisonUtils:
    """
    Business logic for SupplierQuotationComparison (Comparative Statement / CS).

    Handles: Create, View, Award Lines, Submit, Approve (with multi-PO generation),
    Reject, Re-draft, Cancel.
    """

    def __init__(self, request):
        self.request = request
        self.user_company,self.user_companies = self.user_access_service_utils.get_user_company()
        self.user_locations = self.user_access_service_utils.get_user_location()[1]

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    def utility_information(self):
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')
            rfq_id = self.request.query_params.get('rfq_id')
            information['status'] = dict(QuotationComparisonStatus.choices)
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            if company_id:
                information['request_for_quotations'] = self._get_rfqs(company_id)
                if rfq_id:
                    information['supplier_quotations'] = self._get_supplier_quotations(company_id,rfq_id)

            return information
        except Exception:
            raise

    def _get_rfqs(self,company_id):
        try:
            rfqs = list(RequestForQuotation.objects.filter(raised_requisition_for_po__requisition_no__project__project_type__company__id=company_id,
                                                           raised_requisition_for_po__requisition_no__project__project_location__in=self.user_locations,
                                                           status=RFQStatus.PUBLISHED).order_by('-created_at').values('id','rfq_no'))
            return rfqs
        except Exception:
            raise

    def _get_supplier_quotations(self,company_id,rfq_id):
        try:
            data = []
            sq = SupplierQuotation.objects.select_related('supplier').filter(rfq__id=rfq_id,rfq__raised_requisition_for_po__requisition_no__project__project_type__company__id=company_id,
                                                    rfq__raised_requisition_for_po__requisition_no__project__project_location__in=self.user_locations,
                                                    quotation_status=SupplierQuotationStatus.SUBMITTED).order_by('-created_at')
            for item in sq:
                data.append({
                    'id':item.pk,
                    'quotation_no':item.quotation_no,
                    'supplier_name':item.supplier.supplier_name
                })
            return data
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

    def _get_comparison(self, pk):
        try:
            instance = SystemManager.validate_user_access(SupplierQuotationComparison,pk,self.user_companies,{"rfq__raised_requisition_for_po__requisition_no__project__project_type__company__in":self.user_companies})
            return instance,None
        except SupplierQuotationComparison.DoesNotExist:
            return None, 'Comparative Statement not found.'

    def _get_user_company(self):
        company, _ = self.user_access_service_utils.get_user_company()
        return company

    # ── Fetch & Detail ────────────────────────────────────────────────────────────

    def fetch_comparisons(self, params):
        if not params.get('company_id'):
            raise ValidationError("Company ID is required")
        company_id = params.get('company_id')
        qs = SupplierQuotationComparison.objects.select_related(
            'rfq', 'created_by'
        ).prefetch_related('compared_quotations', 'line_awards').filter(rfq__raised_requisition_for_po__requisition_no__project__project_type__company__id=company_id,
                                                                        rfq__raised_requisition_for_po__requisition_no__project__project_location__in=self.user_locations)

        if params.get('rfq'):
            qs = qs.filter(rfq_id=params['rfq'])
        if params.get('status'):
            qs = qs.filter(comparison_status=params['status'])
        if params.get('date_from'):
            qs = qs.filter(created_at__date__gte=params['date_from'])
        if params.get('date_to'):
            qs = qs.filter(created_at__date__lte=params['date_to'])
        search = params.get('search')
        if search:
            qs = qs.filter(Q(comparison_no__icontains=search)|
                           Q(comparison_status__icontains=search)|
                           Q(rfq__rfq_no__icontains=search))

        return qs.order_by('-created_at')

    def get_comparison_detail(self, pk):
        return self._get_comparison(pk)

    def build_comparison_grid(self, comparison):
        """
        Build the per-line × per-supplier comparison grid for a CS.

        Returns a dict:
        {
          "rfq_line_items": [
            {
              "rfq_line_item_id": ...,
              "line_no": ...,
              "item_name": ...,
              "quantity": ...,
              "supplier_prices": {
                "supplier_uuid": {"quotation_line_id": ..., "unit_price": ..., "line_total": ...}
              },
              "current_award": {"award_id": ..., "awarded_to_supplier_id": ..., "name": ...} or null
            }
          ],
          "supplier_summary": [
            {"supplier_id": ..., "supplier_name": ..., "total_awarded_lines": ..., "awarded_grand_total": ...}
          ]
        }
        """
        rfq = comparison.rfq
        rfq_lines = rfq.rfq_line_items.order_by('line_no').select_related(
            'tagged_requisition_line__requisition_item',
            'tagged_po_line__item',
        )

        # Build lookup: rfq_line_item_id → {supplier_id → SQ line info}
        from procurement.quotation.models import SupplierQuotationLineItems
        sq_lines = SupplierQuotationLineItems.objects.filter(
            rfq_line_item__rfq=rfq,
            supplier_quotation__in=comparison.compared_quotations.all(),
        ).select_related('supplier_quotation__supplier', 'rfq_line_item')

        price_grid = defaultdict(dict)  # {rfq_line_id: {supplier_id: {info}}}
        for sq_line in sq_lines:
            rfq_line_id = sq_line.rfq_line_item_id
            supplier_id = str(sq_line.supplier_quotation.supplier_id)
            price_grid[rfq_line_id][supplier_id] = {
                'quotation_line_id': sq_line.pk,
                'unit_price': str(sq_line.unit_price),
                'line_total': str(sq_line.line_total),
                'vat_pct': str(sq_line.value_added_tax_percentage),
                'ait_pct': str(sq_line.advance_income_tax_percentage),
                'discount': str(sq_line.discount_amount),
            }

        # Build award lookup: rfq_line_item_id → award info
        award_lookup = {}
        for award in comparison.line_awards.all():
            if award.awarded_quotation_line_id:
                supplier = award.awarded_quotation_line.supplier_quotation.supplier
                award_lookup[award.rfq_line_item_id] = {
                    'award_id': award.pk,
                    'awarded_to_supplier_id': str(supplier.id),
                    'awarded_to_supplier_name': supplier.supplier_name,
                }
            else:
                award_lookup[award.rfq_line_item_id] = None

        # Assemble the grid rows
        grid_rows = []
        for rfq_line in rfq_lines:
            item = rfq_line.item
            item_name = getattr(item, 'name', 'N/A') if item else 'N/A'
            grid_rows.append({
                'rfq_line_item_id': rfq_line.pk,
                'line_no': rfq_line.line_no,
                'item_name': item_name,
                'quantity': str(rfq_line.quantity),
                'description': rfq_line.description,
                'supplier_prices': price_grid.get(rfq_line.pk, {}),
                'current_award': award_lookup.get(rfq_line.pk),
            })

        # Supplier summary (awarded lines and their totals)
        supplier_summary = defaultdict(lambda: {'lines': 0, 'total': _ZERO})
        for award in comparison.line_awards.all():
            if award.awarded_quotation_line_id:
                supplier = award.awarded_quotation_line.supplier_quotation.supplier
                supplier_summary[str(supplier.id)]['supplier_name'] = supplier.supplier_name
                supplier_summary[str(supplier.id)]['lines'] += 1
                supplier_summary[str(supplier.id)]['total'] += award.awarded_quotation_line.line_total

        return {
            'rfq_line_items': grid_rows,
            'supplier_summary': [
                {
                    'supplier_id': sid,
                    'supplier_name': v.get('supplier_name', ''),
                    'total_awarded_lines': v['lines'],
                    'awarded_grand_total': str(v['total'].quantize(_THREE, ROUND_HALF_UP)),
                }
                for sid, v in supplier_summary.items()
            ]
        }

    @staticmethod
    def _rfq_company(rfq):
        """The company an RFQ buys for: its requisition's project company, else its PO's."""
        from inventory_management.manage_material_recieve.utils.grn_creation_service import GRNCreationService

        if rfq.raised_requisition_for_po_id:
            return company_of_project(rfq.raised_requisition_for_po.requisition_no.project)
        return GRNCreationService.resolve_po_company(rfq.po)

    # ── Create ────────────────────────────────────────────────────────────────────

    @transaction.atomic
    def create_comparison(self, payload):
        """
        Create a new CS for a PUBLISHED RFQ.

        Preconditions:
        - RFQ must be PUBLISHED.
        - All compared_quotation_ids must be SUBMITTED and belong to the RFQ.
        - No active (DRAFT/PENDING_APPROVAL) CS may exist for the same RFQ.

        Side effect: Auto-creates one ComparisonLineAward per RFQLineItem (all null initially).
        """
        employee = self._get_employee_snapshot()

        rfq_id = payload.get('rfq_id')
        compared_quotation_ids = payload.get('compared_quotation_ids', [])
        recommendation_notes = payload.get('recommendation_notes', '')

        if not rfq_id:
            return Response({'error': 'rfq_id is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)
        if not compared_quotation_ids:
            return Response({'error': 'At least one supplier quotation must be included.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            rfq = RequestForQuotation.objects.get(pk=rfq_id)
        except RequestForQuotation.DoesNotExist:
            return Response({'error': 'RFQ not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        owner = self._rfq_company(rfq)
        if owner is not None and str(owner.pk) not in {str(c.pk) for c in self.user_companies}:
            return Response({'error': 'You do not have access to this company.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        if rfq.status != RFQStatus.PUBLISHED:
            return Response({
                'error': f'A CS can only be created for a PUBLISHED RFQ. Current RFQ status: {rfq.get_status_display()}.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        # Validate quotations
        quotations = list(SupplierQuotation.objects.filter(
            id__in=compared_quotation_ids, rfq=rfq
        ))
        if len(quotations) != len(set(compared_quotation_ids)):
            return Response({
                'error': 'One or more supplier quotation IDs are invalid or do not belong to this RFQ.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        non_submitted = [sq.quotation_no for sq in quotations if sq.quotation_status != SupplierQuotationStatus.SUBMITTED]
        if non_submitted:
            return Response({
                'error': f'The following quotations are not in SUBMITTED status: {", ".join(non_submitted)}.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        # Check for existing active CS
        existing_active = SupplierQuotationComparison.objects.filter(
            rfq=rfq, comparison_status__in=('DRAFT', 'PENDING_APPROVAL','APPROVED')
        ).exists()
        if existing_active:
            if not PurchaseOrder.objects.filter(source_rfq=rfq).order_by('-created_at').first().status == PurchaseOrderStatusChoices.REJECTED:
                return Response({
                    'error': (
                        'An active Comparative Statement (DRAFT or PENDING_APPROVAL) already exists for this RFQ. '
                        'Cancel or approve it before creating a new one.'
                    )
                }, status=STATUS.HTTP_400_BAD_REQUEST)

        if not employee:
            return Response({'error': 'Could not resolve employee snapshot.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            cs = SupplierQuotationComparison(
                rfq=rfq,
                recommendation_notes=recommendation_notes,
                comparison_status=QuotationComparisonStatus.DRAFT,
                created_by=employee,
            )
            cs.save()
            cs.compared_quotations.set(quotations)

            # Auto-create one ComparisonLineAward per RFQ line item (all null)
            rfq_line_items = rfq.rfq_line_items.all()
            for rfq_line in rfq_line_items:
                ComparisonLineAward.objects.create(
                    comparison=cs,
                    rfq_line_item=rfq_line,
                    awarded_quotation_line=None,
                    created_by=employee,
                )

            AuditLogMixin().log_action(
                request=self.request,
                action='CREATE',
                instance=cs,
                changes={
                    'comparison_no': cs.comparison_no,
                    'rfq': rfq.rfq_no,
                    'quotations_included': len(quotations),
                },
            )
            TransactionLogUtils.log(
                transaction_type=TransactionType.CS_CREATED,
                description=f'Comparative Statement {cs.comparison_no} created for RFQ {rfq.rfq_no}.',
                request=self.request,
                rfq=rfq,
                comparison=cs,
                raised_for_po=rfq.raised_requisition_for_po,
                purchase_order=rfq.po,
                metadata={
                    'comparison_no': cs.comparison_no,
                    'rfq_no': rfq.rfq_no,
                    'quotations_included': len(quotations),
                    'line_awards_created': rfq_line_items.count(),
                },
                performed_by=employee,
            )

            return Response({
                'message': f'Comparative Statement {cs.comparison_no} created successfully.',
                'data': {'id': str(cs.id), 'comparison_no': cs.comparison_no},
            }, status=STATUS.HTTP_201_CREATED)

        except Exception as e:
            logger.error('create_comparison failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── Award Line ────────────────────────────────────────────────────────────────

    @transaction.atomic
    def award_line(self, comparison_id, payload):
        """
        Set or clear the award for a specific RFQ line within a DRAFT CS.

        payload:
            rfq_line_item_id: UUID
            supplier_quotation_line_id: UUID | null (null = clear award)
        """
        cs, error = self._get_comparison(comparison_id)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

        if cs.comparison_status != QuotationComparisonStatus.DRAFT:
            return Response({
                'error': f'Line awards can only be set on DRAFT comparisons. Current status: {cs.get_comparison_status_display()}.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        rfq_line_item_id = payload.get('rfq_line_item_id')
        sq_line_id = payload.get('supplier_quotation_line_id')

        if not rfq_line_item_id:
            return Response({'error': 'rfq_line_item_id is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        employee = self._get_employee_snapshot()

        try:
            award = ComparisonLineAward.objects.get(comparison=cs, rfq_line_item_id=rfq_line_item_id)
        except ComparisonLineAward.DoesNotExist:
            return Response({'error': 'No award record found for this RFQ line in this CS.'}, status=STATUS.HTTP_404_NOT_FOUND)

        try:
            if sq_line_id:
                from procurement.quotation.models import SupplierQuotationLineItems
                try:
                    sq_line = SupplierQuotationLineItems.objects.select_related(
                        'supplier_quotation__supplier', 'rfq_line_item'
                    ).get(pk=sq_line_id)
                except SupplierQuotationLineItems.DoesNotExist:
                    return Response({'error': 'Supplier quotation line not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

                # Validate: SQ line must reference the same RFQ line item
                if sq_line.rfq_line_item_id != award.rfq_line_item_id:
                    return Response({
                        'error': 'The selected supplier quotation line does not correspond to this RFQ line item.'
                    }, status=STATUS.HTTP_400_BAD_REQUEST)

                # Validate: SQ must be in the CS's compared_quotations
                if not cs.compared_quotations.filter(pk=sq_line.supplier_quotation_id).exists():
                    return Response({
                        'error': "The supplier quotation is not in this CS's compared quotations."
                    }, status=STATUS.HTTP_400_BAD_REQUEST)

                old_supplier = award.awarded_supplier
                award.awarded_quotation_line = sq_line
                awarded_supplier = sq_line.supplier_quotation.supplier
            else:
                old_supplier = award.awarded_supplier
                award.awarded_quotation_line = None
                awarded_supplier = None

            award.last_updated_by = employee
            award.save()

            TransactionLogUtils.log(
                transaction_type=TransactionType.LINE_AWARDED,
                description=(
                    f'CS {cs.comparison_no}: RFQ line {award.rfq_line_item.line_no} '
                    f'awarded to {awarded_supplier.supplier_name if awarded_supplier else "cleared"}.'
                ),
                request=self.request,
                rfq=cs.rfq,
                comparison=cs,
                raised_for_po=cs.rfq.raised_requisition_for_po,
                metadata={
                    'comparison_no': cs.comparison_no,
                    'rfq_line_no': award.rfq_line_item.line_no,
                    'awarded_supplier': awarded_supplier.supplier_name if awarded_supplier else None,
                    'previous_supplier': old_supplier.supplier_name if old_supplier else None,
                },
                performed_by=employee,
            )

            return Response({
                'message': f'Line {award.rfq_line_item.line_no} award updated.',
                'data': {
                    'rfq_line_item_id': str(rfq_line_item_id),
                    'awarded_supplier': awarded_supplier.supplier_name if awarded_supplier else None,
                }
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('award_line failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def award_all_to_supplier(self, comparison_id, payload):
        """
        Shortcut: award ALL RFQ lines to a single supplier's quotation.
        Maps each RFQ line to the matching SupplierQuotationLineItem in the given SQ.
        """
        cs, error = self._get_comparison(comparison_id)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

        if cs.comparison_status != QuotationComparisonStatus.DRAFT:
            return Response({'error': 'Only DRAFT comparisons can be awarded.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        sq_id = payload.get('supplier_quotation_id')
        if not sq_id:
            return Response({'error': 'supplier_quotation_id is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        if not cs.compared_quotations.filter(pk=sq_id).exists():
            return Response({'error': 'Supplier quotation is not in this CS.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        employee = self._get_employee_snapshot()
        try:
            sq = SupplierQuotation.objects.get(pk=sq_id)
            sq_lines_by_rfq_line = {
                line.rfq_line_item_id: line
                for line in sq.line_items.filter(rfq_line_item__rfq=cs.rfq)
            }

            updated_count = 0
            not_found_lines = []
            for award in cs.line_awards.all():
                sq_line = sq_lines_by_rfq_line.get(award.rfq_line_item_id)
                if sq_line:
                    award.awarded_quotation_line = sq_line
                    award.last_updated_by = employee
                    award.save(update_fields=['awarded_quotation_line', 'last_updated_at', 'last_updated_by'])
                    updated_count += 1
                else:
                    not_found_lines.append(award.rfq_line_item.line_no)

            TransactionLogUtils.log(
                transaction_type=TransactionType.LINE_AWARDED,
                description=f'All lines in CS {cs.comparison_no} awarded to {sq.supplier.supplier_name}.',
                request=self.request,
                rfq=cs.rfq,
                comparison=cs,
                raised_for_po=cs.rfq.raised_requisition_for_po,
                metadata={
                    'supplier_name': sq.supplier.supplier_name,
                    'lines_awarded': updated_count,
                    'lines_not_found': not_found_lines,
                },
                performed_by=employee,
            )

            return Response({
                'message': f'{updated_count} lines awarded to {sq.supplier.supplier_name}.',
                'data': {
                    'lines_awarded': updated_count,
                    'lines_without_sq_match': not_found_lines,
                }
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('award_all_to_supplier failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── Submit ────────────────────────────────────────────────────────────────────

    @transaction.atomic
    def submit_comparison(self, instance):
        """Transition CS from DRAFT → PENDING_APPROVAL. Requires ≥1 awarded line."""
        employee = self._get_employee_snapshot()

        if instance.comparison_status != QuotationComparisonStatus.DRAFT:
            return Response({
                'error': f'Only DRAFT comparisons can be submitted. Current: {instance.get_comparison_status_display()}.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        if not instance.line_awards.filter(awarded_quotation_line__isnull=False).exists():
            return Response(
                {'error': 'At least one line must be awarded before submitting the CS for approval.'},
                status=STATUS.HTTP_400_BAD_REQUEST
            )

        
        old_status = instance.comparison_status
        instance.comparison_status = QuotationComparisonStatus.PENDING_APPROVAL
        instance.last_updated_by = employee
        instance.save(update_fields=['comparison_status', 'last_updated_at', 'last_updated_by'])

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
                company=self._rfq_company(instance.rfq),
            )
            ERPSignatoryApproval.create_approvals_for_task(instance, engine, {})

        AuditLogMixin().log_action(
            request=self.request, action='UPDATE', instance=instance,
            changes={'status': {'old': old_status, 'new': QuotationComparisonStatus.PENDING_APPROVAL}},
        )
        TransactionLogUtils.log(
            transaction_type=TransactionType.CS_SUBMITTED,
            description=f'CS {instance.comparison_no} submitted for approval.',
            request=self.request, rfq=instance.rfq, comparison=instance,
            raised_for_po=instance.rfq.raised_requisition_for_po,
            metadata={'comparison_no': instance.comparison_no},
            performed_by=employee,
        )

        return Response({
            'message': f'CS {instance.comparison_no} submitted for approval.',
            'data': {'id': str(instance.id), 'status': instance.comparison_status},
        }, status=STATUS.HTTP_200_OK)

        

    # ── Approve (with multi-PO generation) ───────────────────────────────────────

    @transaction.atomic
    def approve_comparison(self, instance):
        """
        Approve CS (PENDING_APPROVAL → APPROVED) and trigger multi-PO generation.

        All ComparisonLineAwards must have a non-null awarded_quotation_line.
        POs are generated grouped by supplier:
          - Flow 2 (source = raised_requisition_for_po): creates new POs per supplier group
          - Flow 3 (source = po): assigns supplier(s) to the existing PO
        """
        employee = self._get_employee_snapshot()

        if instance.comparison_status != QuotationComparisonStatus.PENDING_APPROVAL:
            return Response({
                'error': f'Only PENDING_APPROVAL comparisons can be approved. Current: {instance.get_comparison_status_display()}.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        # All lines must be awarded
        unawarded = instance.line_awards.filter(awarded_quotation_line__isnull=True)
        if unawarded.exists():
            unawarded_nos = list(
                unawarded.values_list('rfq_line_item__line_no', flat=True)
            )
            return Response({
                'error': (
                    f'Cannot approve: {len(unawarded_nos)} RFQ line(s) have no award. '
                    f'Unawarded line numbers: {unawarded_nos}'
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        if not employee:
            return Response({'error': 'Could not resolve employee snapshot.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            # Approve the CS
            old_status = instance.comparison_status
            instance.comparison_status = QuotationComparisonStatus.APPROVED
            instance.approved_at = timezone.now()
            instance.approved_by = employee
            instance.last_updated_by = employee
            instance.save(update_fields=[
                'comparison_status', 'approved_at', 'approved_by',
                'last_updated_at', 'last_updated_by'
            ])

            AuditLogMixin().log_action(
                request=self.request, action='APPROVE', instance=instance,
                changes={'status': {'old': old_status, 'new': QuotationComparisonStatus.APPROVED}},
            )
            TransactionLogUtils.log(
                transaction_type=TransactionType.CS_APPROVED,
                description=f'CS {instance.comparison_no} approved.',
                request=self.request, rfq=instance.rfq, comparison=instance,
                raised_for_po=instance.rfq.raised_requisition_for_po,
                purchase_order=instance.rfq.po,
                metadata={'comparison_no': instance.comparison_no},
                performed_by=employee,
            )

            # Generate POs
            generated_pos = QuotationComparisonUtils._generate_pos_from_cs(instance, employee, self.request)

            return Response({
                'message': f'CS {instance.comparison_no} approved. {len(generated_pos)} Purchase Order(s) generated.',
                'data': {
                    'id': str(instance.id),
                    'comparison_no': instance.comparison_no,
                    'status': instance.comparison_status,
                    'generated_purchase_orders': [
                        {'id': str(po.id), 'po_no': po.po_no, 'supplier': po.supplier.supplier_name if po.supplier_id else None}
                        for po in generated_pos
                    ],
                }
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('approve_comparison failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @staticmethod
    def _generate_pos_from_cs(comparison, employee, request=None):
        """
        Internal: Generate POs from a fully-awarded CS.

        Groups ComparisonLineAwards by supplier:
          - Flow 2 (rfq.raised_requisition_for_po): creates a new PO per supplier group.
          - Flow 3 (rfq.po): assigns supplier to existing PO and links line awards.

        Returns list of PurchaseOrder instances (created or updated).
        """
        rfq = comparison.rfq

        awards = list(comparison.line_awards.select_related(
            'rfq_line_item__tagged_requisition_line',
            'rfq_line_item__tagged_po_line',
            'awarded_quotation_line__supplier_quotation__supplier',
            'awarded_quotation_line__supplier_quotation',
        ).all())

        # Group awards by supplier
        supplier_to_awards = defaultdict(list)
        for award in awards:
            supplier = award.awarded_quotation_line.supplier_quotation.supplier
            supplier_to_awards[supplier].append(award)

        generated_pos = []

        if rfq.po:
            # ── Flow 3: RFQ raised from existing PO ──
            # There should be exactly one PO (rfq.po); assign supplier and update line awards.
            # If multiple suppliers (split award), assign the supplier who won the most lines,
            # or handle by creating separate POs for each supplier group.
            existing_po = PurchaseOrder.objects.select_for_update().get(pk=rfq.po_id)
            existing_po.po_creation_mode = 'from_raised_po'
            existing_po.save(update_fields=['po_creation_mode'])

            for supplier, supplier_awards in supplier_to_awards.items():
                if len(supplier_to_awards) == 1:
                    # Single supplier → assign to existing PO
                    existing_po.supplier = supplier
                    existing_po.source_rfq = rfq
                    existing_po.last_updated_by = employee
                    existing_po.save(update_fields=['supplier', 'source_rfq', 'last_updated_at', 'last_updated_by'])

                    # Link source_comparison_award on PO line items
                    for award in supplier_awards:
                        if award.rfq_line_item.tagged_po_line_id:
                            PurchaseOrderLineItems.objects.filter(
                                pk=award.rfq_line_item.tagged_po_line_id
                            ).update(source_comparison_award=award)

                    AuditLogMixin().log_action(
                        request=request,
                        action='UPDATE',
                        instance=existing_po,
                        changes={
                            'supplier': supplier.supplier_name,
                            'source_rfq': rfq.rfq_no,
                            'po_creation_mode': existing_po.po_creation_mode,
                        },
                        operation=f'Supplier assigned to PO {existing_po.po_no} via CS {comparison.comparison_no}.',
                    )
                    TransactionLogUtils.log(
                        transaction_type=TransactionType.PO_SUPPLIER_ASSIGNED,
                        description=f'Supplier {supplier.supplier_name} assigned to PO {existing_po.po_no} via CS {comparison.comparison_no}.',
                        request=request,
                        rfq=rfq, comparison=comparison,
                        purchase_order=existing_po,
                        raised_for_po=existing_po.requisition,
                        metadata={
                            'supplier_name': supplier.supplier_name,
                            'po_no': existing_po.po_no,
                            'comparison_no': comparison.comparison_no,
                        },
                        performed_by=employee,
                    )
                    generated_pos.append(existing_po)
                else:
                    # Multiple suppliers in a Flow 3 scenario:
                    # Assign the existing PO to the first supplier, create new POs for others.
                    if not generated_pos:
                        # First supplier group → update existing PO
                        existing_po.supplier = supplier
                        existing_po.source_rfq = rfq
                        existing_po.last_updated_by = employee
                        existing_po.save(update_fields=['supplier', 'source_rfq', 'last_updated_at', 'last_updated_by'])
                        for award in supplier_awards:
                            if award.rfq_line_item.tagged_po_line_id:
                                PurchaseOrderLineItems.objects.filter(
                                    pk=award.rfq_line_item.tagged_po_line_id
                                ).update(source_comparison_award=award)
                        AuditLogMixin().log_action(
                            request=request,
                            action='UPDATE',
                            instance=existing_po,
                            changes={
                                'supplier': supplier.supplier_name,
                                'source_rfq': rfq.rfq_no,
                                'po_creation_mode': existing_po.po_creation_mode,
                            },
                            operation=f'Supplier assigned to existing PO {existing_po.po_no} via CS {comparison.comparison_no} (split award).',
                        )
                        TransactionLogUtils.log(
                            transaction_type=TransactionType.PO_SUPPLIER_ASSIGNED,
                            description=f'Supplier {supplier.supplier_name} assigned to existing PO {existing_po.po_no}.',
                            request=request, rfq=rfq, comparison=comparison,
                            purchase_order=existing_po, raised_for_po=existing_po.requisition,
                            metadata={'supplier_name': supplier.supplier_name, 'po_no': existing_po.po_no},
                            performed_by=employee,
                        )
                        generated_pos.append(existing_po)
                    else:
                        # Additional supplier groups → create new POs
                        new_po = QuotationComparisonUtils._create_po_from_awards(
                            raised_for_po=existing_po.requisition,
                            supplier=supplier,
                            awards=supplier_awards,
                            rfq=rfq,
                            employee=employee,
                            comparison=comparison,
                            request=request,
                        )
                        generated_pos.append(new_po)

        else:
            # ── Flow 2: RFQ raised from RequisitionRaisedForPO ──
            raised_for_po = rfq.raised_requisition_for_po
            for supplier, supplier_awards in supplier_to_awards.items():
                new_po = QuotationComparisonUtils._create_po_from_awards(
                    raised_for_po=raised_for_po,
                    supplier=supplier,
                    awards=supplier_awards,
                    rfq=rfq,
                    employee=employee,
                    comparison=comparison,
                    request=request,
                )
                generated_pos.append(new_po)

            # Update raised_for_po status → PO_CREATED
            if generated_pos:
                raised_for_po.status = 'PO_CREATED'
                raised_for_po.last_updated_by = employee
                raised_for_po.save(update_fields=['status', 'last_updated_at', 'last_updated_by'])

        return generated_pos

    @staticmethod
    @transaction.atomic
    def _create_po_from_awards(raised_for_po, supplier, awards, rfq, employee, comparison, request=None):
        """Create a new PurchaseOrder (DRAFT) from a supplier's group of CS line awards."""
        from procurement.purchase_order.utils.purchase_order_utils import _resolve_default_currency

        company = QuotationComparisonUtils._rfq_company(rfq)
        purchase_currency, exchange_currency, _ = _resolve_default_currency(company)

        po, created = PurchaseOrder.objects.get_or_create(
            requisition=raised_for_po,
            source_rfq=rfq,
            supplier=supplier,
            defaults={
                "company": company,
                "purchaser": employee,
                "purchase_currency": purchase_currency,
                "exchange_currency": exchange_currency,
                "exchange_rate": Decimal("1.000"),
                "expected_delivery_date": (
                    rfq.item_required_delivery_date
                    or (timezone.now().date() + timezone.timedelta(days=30))
                ),
                "delivery_address": rfq.delivery_location or "",
                "status": "DRAFT",
                "created_by": employee,
                "po_creation_mode":'from_raised_po'
            },
        )
        if not created:
            # Update PO header
            po.purchaser = employee
            po.purchase_currency = purchase_currency
            po.exchange_currency = exchange_currency
            po.exchange_rate = Decimal("1.000")
            po.expected_delivery_date = (
                rfq.item_required_delivery_date
                or (timezone.now().date() + timezone.timedelta(days=30))
            )
            po.delivery_address = rfq.delivery_location or ""
            po.status = "DRAFT"
            po.save()

            # Remove existing PO lines
            PurchaseOrderLineItems.objects.filter(purchase_order=po).delete()

        line_no = 1
        for award in awards:
            sq_line = award.awarded_quotation_line
            rfq_line = award.rfq_line_item
            item = rfq_line.item

            # Determine unit from requisition line or PO line
            unit = None
            if rfq_line.tagged_requisition_line_id:
                unit = rfq_line.tagged_requisition_line.unit
            elif rfq_line.tagged_po_line_id:
                unit = rfq_line.tagged_po_line.order_unit

            if unit is None:
                # Fallback: use item's default UOM if available
                unit = getattr(item, 'unit_of_measure', None)

            po_line = PurchaseOrderLineItems(
                purchase_order=po,
                line_no=line_no,
                tagged_requisition_line=rfq_line.tagged_requisition_line,
                source_comparison_award=award,
                item=item,
                description=rfq_line.description or '',
                ordered_quantity=rfq_line.quantity,
                order_unit=unit,
                unit_price=sq_line.unit_price,
                value_added_tax_percentage=sq_line.value_added_tax_percentage,
                advance_income_tax_percentage=sq_line.advance_income_tax_percentage,
                discount_amount=sq_line.discount_amount,
                created_by=employee,
            )
            po_line.save()
            line_no += 1

        # Recalculate PO totals
        from procurement.purchase_order.utils.purchase_order_utils import recalculate_po_totals
        recalculate_po_totals(po)
        
        action = "created" if created else "updated"
        AuditLogMixin().log_action(
            request=request,
            action='CREATE' if created else 'UPDATE',
            instance=po,
            changes={
                'po_no': po.po_no,
                'supplier': supplier.supplier_name,
                'source_rfq': rfq.rfq_no,
                'line_count': line_no - 1,
            },
            operation=f'PO {po.po_no} {action} for supplier {supplier.supplier_name} from CS {comparison.comparison_no}.',
        )
        TransactionLogUtils.log(
            transaction_type=TransactionType.PO_CREATED_FROM_CS,
            description=f'PO {po.po_no} {action} for supplier {supplier.supplier_name} from CS {comparison.comparison_no}.',
            request=request,
            rfq=rfq,
            comparison=comparison,
            purchase_order=po,
            raised_for_po=raised_for_po,
            metadata={
                'po_no': po.po_no,
                'supplier_name': supplier.supplier_name,
                'line_count': line_no - 1,
                'comparison_no': comparison.comparison_no,
            },
            performed_by=employee,
        )

        return po

    # ── Reject ────────────────────────────────────────────────────────────────────

    @transaction.atomic
    def reject_comparison(self, instance, rejection_reason):
        """Transition CS PENDING_APPROVAL → REJECTED."""
        employee = self._get_employee_snapshot()

        if instance.comparison_status != QuotationComparisonStatus.PENDING_APPROVAL:
            return Response({'error': 'Only PENDING_APPROVAL comparisons can be rejected.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        if not rejection_reason or not rejection_reason.strip():
            return Response({'error': 'rejection_reason is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            instance.comparison_status = QuotationComparisonStatus.REJECTED
            instance.rejected_at = timezone.now()
            instance.rejected_by = employee
            instance.rejection_reason = rejection_reason
            instance.last_updated_by = employee
            instance.save(update_fields=[
                'comparison_status', 'rejected_at', 'rejected_by',
                'rejection_reason', 'last_updated_at', 'last_updated_by'
            ])

            TransactionLogUtils.log(
                transaction_type=TransactionType.CS_REJECTED,
                description=f'CS {instance.comparison_no} rejected. Reason: {rejection_reason}',
                request=self.request, rfq=instance.rfq, comparison=instance,
                raised_for_po=instance.rfq.raised_requisition_for_po,
                metadata={'comparison_no': instance.comparison_no, 'rejection_reason': rejection_reason},
                performed_by=employee,
            )

            return Response({
                'message': f'CS {instance.comparison_no} rejected.',
                'data': {'id': str(instance.id), 'status': instance.comparison_status},
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── Re-draft ──────────────────────────────────────────────────────────────────

    @transaction.atomic
    def redraft_comparison(self, instance):
        """Return a REJECTED CS to DRAFT for modifications."""
        employee = self._get_employee_snapshot()

        if instance.comparison_status != QuotationComparisonStatus.REJECTED:
            return Response({'error': 'Only REJECTED comparisons can be re-drafted.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            instance.comparison_status = QuotationComparisonStatus.DRAFT
            instance.rejected_at = None
            instance.rejected_by = None
            instance.rejection_reason = None
            instance.last_updated_by = employee
            instance.save(update_fields=[
                'comparison_status', 'rejected_at', 'rejected_by',
                'rejection_reason', 'last_updated_at', 'last_updated_by'
            ])

            return Response({
                'message': f'CS {instance.comparison_no} returned to DRAFT.',
                'data': {'id': str(instance.id), 'status': instance.comparison_status},
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── History ───────────────────────────────────────────────────────────────────

    def get_comparison_history(self, pk):
        """Return CRUDLog audit history for a SupplierQuotationComparison."""
        try:
            instance = SystemManager.validate_user_access(SupplierQuotationComparison,pk,self.user_companies,{"rfq__raised_requisition_for_po__requisition_no__project__project_type__company__in":self.user_companies})
            history_queryset = CRUDLog.objects.for_object(instance).order_by('-timestamp')

            if not history_queryset.exists():
                return {
                    'comparison_id': str(instance.id),
                    'total_changes': 0,
                    'message': 'No history available for this Comparative Statement.',
                    'history': [],
                }

            formatted_history = []
            for log_entry in history_queryset:
                entry = {
                    'id': str(log_entry.id),
                    'timestamp': localtime(log_entry.timestamp).isoformat(),
                    'action': log_entry.action,
                    'action_type': log_entry.get_action_display(),
                    'performed_by': log_entry.user_display_name,
                    'user_type': log_entry.get_user_type_display_verbose(),
                    'description': log_entry.operation or log_entry.get_action_display(),
                    'ip_address': log_entry.ip_address or 'Unknown',
                }

                changes_made = []
                if log_entry.changes:
                    for field_name, change_data in log_entry.changes.items():
                        if not isinstance(change_data, dict):
                            old_value = 'N/A'
                            new_value = str(change_data)
                        else:
                            old_value = change_data.get('old', 'N/A')
                            new_value = change_data.get('new', 'N/A')

                        changes_made.append({
                            'field': field_name,
                            'field_name': _format_field_name(field_name),
                            'old_value': str(old_value),
                            'new_value': str(new_value),
                            'display': _format_change_display(field_name, old_value, new_value),
                        })

                entry['changes_made'] = changes_made
                entry['changes_count'] = len(changes_made)

                if log_entry.action == 'CREATE':
                    entry['summary'] = 'Comparative Statement created'
                elif log_entry.action == 'DELETE':
                    entry['summary'] = 'Comparative Statement deleted'
                elif log_entry.action == 'UPDATE':
                    if changes_made:
                        changed_fields = [c['field'] for c in changes_made]
                        if len(changed_fields) == 1:
                            entry['summary'] = f'Updated {changed_fields[0]}'
                        else:
                            entry['summary'] = f'Updated {len(changed_fields)} fields: {", ".join(changed_fields)}'
                    else:
                        entry['summary'] = 'Updated (no changes recorded)'
                else:
                    entry['summary'] = log_entry.get_action_display()

                formatted_history.append(entry)

            creation_log = history_queryset.filter(action='CREATE').first()
            last_modification = history_queryset.exclude(action='CREATE').first()

            response_data = {
                'comparison_id': str(instance.id),
                'comparison_no': instance.comparison_no,
                'rfq_no': instance.rfq.rfq_no,
                'comparison_status': instance.get_comparison_status_display(),
                'recommendation_notes': instance.recommendation_notes,
                'approved_at': instance.approved_at.isoformat() if instance.approved_at else None,
                'rejected_at': instance.rejected_at.isoformat() if instance.rejected_at else None,
                'rejection_reason': instance.rejection_reason,
                'total_changes': history_queryset.count(),
                'history': formatted_history,
            }

            if creation_log:
                response_data['created_at'] = localtime(creation_log.timestamp).isoformat()
                response_data['created_by'] = creation_log.user_display_name
                response_data['created_by_type'] = creation_log.get_user_type_display_verbose()
                response_data['created_by_ip'] = creation_log.ip_address or "Unknown"

            if last_modification:
                response_data['last_modified_at'] = localtime(last_modification.timestamp).isoformat()
                response_data['last_modified_by'] = last_modification.user_display_name
                response_data['last_modified_by_type'] = last_modification.get_user_type_display_verbose()
                response_data['last_modified_by_ip'] = last_modification.ip_address or "Unknown"

            logger.info('Retrieved %d history records for Comparative Statement %s', len(formatted_history), instance.comparison_no)
            return response_data

        except ValidationError:
            raise
        except DatabaseError as e:
            logger.error('Database error fetching CS history: %s', e, exc_info=True)
            raise
        except Exception as e:
            logger.error('Unexpected error fetching CS history: %s', e, exc_info=True)
            raise

    # ── Cancel ────────────────────────────────────────────────────────────────────

    @transaction.atomic
    def cancel_comparison(self, instance):
        """Cancel a DRAFT or PENDING_APPROVAL CS."""
        employee = self._get_employee_snapshot()

        if instance.comparison_status not in (
            QuotationComparisonStatus.DRAFT, QuotationComparisonStatus.PENDING_APPROVAL
        ):
            return Response({
                'error': f'Cannot cancel a {instance.get_comparison_status_display()} comparison.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            instance.comparison_status = QuotationComparisonStatus.CANCELLED
            instance.last_updated_by = employee
            instance.save(update_fields=['comparison_status', 'last_updated_at', 'last_updated_by'])

            TransactionLogUtils.log(
                transaction_type=TransactionType.CS_CANCELLED,
                description=f'CS {instance.comparison_no} cancelled.',
                request=self.request, rfq=instance.rfq, comparison=instance,
                raised_for_po=instance.rfq.raised_requisition_for_po,
                metadata={'comparison_no': instance.comparison_no},
                performed_by=employee,
            )

            return Response({
                'message': f'CS {instance.comparison_no} cancelled.',
                'data': {'id': str(instance.id), 'status': instance.comparison_status},
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── Signatory hooks ───────────────────────────────────────────────────────

    @staticmethod
    @transaction.atomic
    def post_approval_logic(task_object_id):
        """Called by signatory engine when all layers approve the CS."""
        cs = SupplierQuotationComparison.objects.select_related(
            'rfq__raised_requisition_for_po', 'created_by'
        ).prefetch_related(
            'line_awards__awarded_quotation_line__supplier_quotation__supplier',
            'line_awards__rfq_line_item__tagged_requisition_line',
            'line_awards__rfq_line_item__tagged_po_line',
        ).get(pk=task_object_id)

        final_approver = ERPSignatoryApproval.get_final_approver(cs)
        approver_employee = final_approver.action_by if final_approver else cs.created_by

        cs.comparison_status = QuotationComparisonStatus.APPROVED
        cs.approved_at = timezone.now()
        cs.approved_by = approver_employee
        cs.last_updated_by = approver_employee
        cs.save(update_fields=['comparison_status', 'approved_at', 'approved_by', 'last_updated_at', 'last_updated_by'])

        TransactionLogUtils.log(
            transaction_type=TransactionType.CS_APPROVED,
            description=f'CS {cs.comparison_no} approved via signatory workflow.',
            rfq=cs.rfq,
            comparison=cs,
            raised_for_po=cs.rfq.raised_requisition_for_po,
            purchase_order=cs.rfq.po,
            metadata={'comparison_no': cs.comparison_no},
            performed_by=approver_employee,
        )

        QuotationComparisonUtils._generate_pos_from_cs(cs, approver_employee)

        QuotationComparisonUtils._notify_receiver(
            cs,
            title=f'Quotation Comparison {cs.comparison_no} Approved',
            description=f'Supplier Quotation Comparison {cs.comparison_no} has been approved.',
        )

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(task_object_id):
        """Called by signatory engine when any layer rejects the CS."""
        cs = SupplierQuotationComparison.objects.select_related('rfq__raised_requisition_for_po').get(pk=task_object_id)

        cs.comparison_status = QuotationComparisonStatus.REJECTED
        cs.rejected_at = timezone.now()
        cs.last_updated_by = cs.created_by
        cs.save(update_fields=['comparison_status', 'rejected_at', 'last_updated_at', 'last_updated_by'])

        TransactionLogUtils.log(
            transaction_type=TransactionType.CS_REJECTED,
            description=f'CS {cs.comparison_no} rejected via signatory workflow.',
            rfq=cs.rfq,
            comparison=cs,
            raised_for_po=cs.rfq.raised_requisition_for_po,
            metadata={'comparison_no': cs.comparison_no},
            performed_by=cs.created_by,
        )

        QuotationComparisonUtils._notify_receiver(
            cs,
            title=f'Quotation Comparison {cs.comparison_no} Rejected',
            description=f'Supplier Quotation Comparison {cs.comparison_no} has been rejected.',
        )

    @staticmethod
    def get_main_status(task_object_id):
        cs = SupplierQuotationComparison.objects.get(pk=task_object_id)
        return cs.comparison_status.lower()
    
    @staticmethod
    def _notify_receiver(sqc: SupplierQuotationComparison, title: str, description: str):
        notified_by = sqc.created_by
        if not notified_by:
            return

        path_template = NOTIFICATION_LINK_DICT.get('Supplier Quotation Comparison')
        if not path_template:
            return

        company_snapshot = CompanyModelSnapShot.objects.filter(
            reference_id=notified_by.company_reference_id
        ).first()
        if not company_snapshot:
            return

        link = path_template.format(id=sqc.pk, company_id=company_snapshot.id)

        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': notified_by.employee_id,
            'company_id': notified_by.company_reference_id,
            'link': link,
            'title': title,
            'description': description,
        })



