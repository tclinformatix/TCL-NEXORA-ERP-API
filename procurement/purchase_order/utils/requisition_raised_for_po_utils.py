import logging
from django.core.exceptions import ValidationError
from django.db import transaction, DatabaseError

from audit.mixins import AuditLogMixin
from audit.models import CRUDLog
from audit.utils import _format_field_name, _format_change_display
from snapshot.models import EmployeeModelSnapshot,CompanyModelSnapShot
from snapshot.serializers import CompanyModelSnapshotListSerializer,EmployeeModelSnapshotListSerializer
from authentication.user_handler import UserHandler
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from requisition_management.models import Requisition, RequisitionLineItem
from procurement.purchase_order.models import RequisitionRaisedForPO
from procurement.purchase_order.serializers.requisition_raised_for_po_serializers import (
    RequisitionRaisedForPODetailSerializer,
)
from procurement.transaction_log.utils.transaction_log_utils import TransactionLogUtils
from procurement.transaction_log.models import TransactionType
from system_manager.utils.system_manager_utils import SystemManager
from requisition_management.models import Requisition,RequisitionLineItem
from requisition_management.serializers.line_item_serializers import LineItemListSerializer
from supplier_management.models import Supplier
from accounting.models import Currency
from django.db.models import Q

logger = logging.getLogger(__name__)


class RequisitionRaisedForPOUtils:

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_company,self.user_companies = self.user_access_service_utils.get_user_company()
        self.user_locations = self.user_access_service_utils.get_user_location()[1]
        self.user_handler = UserHandler(request=self.request)

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def utility_informations(self):
        try:
            informations = {}
            company_id = self.request.query_params.get('company_id')
            requisition_id = self.request.query_params.get('requisition_id')

            informations['raised_for_po_status'] = dict(RequisitionRaisedForPO.RAISED_FOR_PO_STATUS)
            informations['companies'] = CompanyModelSnapshotListSerializer(self.user_companies, many=True).data
            if company_id:
                informations['requisitions'] = self._get_requisitions(company_id)
                informations['suppliers'] = self._get_suppliers(company_id)
                informations['employeees'] = self._get_employees(company_id)
                informations['currencies'] = self._get_currency(company_id)
                if requisition_id:
                    informations['requisition_lines'] = self._get_requisition_lines(company_id,requisition_id)

            return informations
        except Exception as e:
            logger.error(f"Error getting utility informations: {str(e)}", exc_info=True)
            raise

    def _get_requisitions(self,company_id):
        try:
            requisitions = list(Requisition.objects.filter(project__project_type__company__id=company_id,
                                                           project__project_location__in=self.user_locations,
                                                           requisition_status='APPROVED').order_by('-created_at').values('id','requisition_no'))
            return requisitions
        except Exception:
            raise

    def _get_requisition_lines(self,company_id,requisition_id):
        try:
            requisition_lines = RequisitionLineItem.objects.select_related('requisition_item').filter(requisition__id=requisition_id,requisition__project__project_type__company__id=company_id,
                                                                                                      requisition__project__project_location__in=self.user_locations).order_by('-created_at')
            return LineItemListSerializer(requisition_lines,many=True).data
        except Exception:
            raise

    def _get_suppliers(self,company_id):
        try:
            suppliers = list(Supplier.objects.filter(company__id=company_id).order_by('-created_at').values('id','supplier_name'))
            return suppliers
        except Exception:
            raise

    def fetch_user_location_ids(self):
        return [loc.reference_id for loc in self.user_locations]
    
    def _get_employees(self,company_id):
        try:
            company = CompanyModelSnapShot.objects.get(id=company_id)
            employees = EmployeeModelSnapshot.objects.filter(company_reference_id=company.reference_id,
                                                             employee_status='Active',
                                                             working_location_id__in=self.fetch_user_location_ids())
            return EmployeeModelSnapshotListSerializer(employees,many=True).data
        except Exception:
            raise

    def _get_currency(self,company_id):
        try:
            currencies = list(Currency.objects.filter(company__id=company_id).values('id','code','name'))
            return currencies
        except Exception:
            raise

    def _get_employee_snapshot(self):
        try:
            user_data = self.user_handler.prepare_user_data(user=self.request.user)
            employee = EmployeeModelSnapshot.objects.get(employee_id=user_data['user_id'])
            if not employee:
                raise ValidationError("Employee snapshot not found for user.")
            return employee
        except Exception:
            raise

    # ──────────────────────────────────────────────────────────────────────────
    # READ
    # ──────────────────────────────────────────────────────────────────────────

    def fetch_raised_for_po(self, params=None):
        """
        Fetch RequisitionRaisedForPO records with optional filters.

        Params:
            status        – comma-separated status values
            requisition   – Requisition UUID
            date_from / date_to – created_at range (YYYY-MM-DD)

        Returns:
            QuerySet ordered by -created_at
        """
        try:

            if not params.get('company_id'):
                raise ValidationError("Company ID is required")
            company_id = params.get('company_id')

            queryset = RequisitionRaisedForPO.objects.filter(
                requisition_no__project__project_type__company__id=company_id,
                requisition_no__project__project_location__in=self.user_locations).select_related(
                        'requisition_no',
                        'requisition_no__project',
                        'created_by',
                        'last_updated_by',
                    ).prefetch_related('requisition_line_items')

            if params:
                if params.get('status'):
                    statuses = [s.strip().upper() for s in params['status'].split(',')]
                    queryset = queryset.filter(status__in=statuses)

                if params.get('requisition'):
                    queryset = queryset.filter(requisition_no__id=params['requisition'])

                if params.get('date_from'):
                    try:
                        from datetime import datetime, time as dt_time
                        from django.utils.timezone import make_aware
                        date_from = datetime.strptime(params['date_from'], '%Y-%m-%d').date()
                        queryset = queryset.filter(
                            created_at__gte=make_aware(datetime.combine(date_from, dt_time.min))
                        )
                    except ValueError:
                        logger.warning(f"Invalid date_from: {params['date_from']}")

                if params.get('date_to'):
                    try:
                        from datetime import datetime, time as dt_time
                        from django.utils.timezone import make_aware
                        date_to = datetime.strptime(params['date_to'], '%Y-%m-%d').date()
                        queryset = queryset.filter(
                            created_at__lte=make_aware(datetime.combine(date_to, dt_time.max))
                        )
                    except ValueError:
                        logger.warning(f"Invalid date_to: {params['date_to']}")
                
                if params.get('search'):
                    search = params.get('search')
                    queryset = queryset.filter(
                        Q(raise_no__icontains=search)|
                        Q(requisition_no__project__project_name__icontains=search)| 
                        Q(requisition_no__project__project_code__icontains=search)| 
                        Q(requisition_no__requisition_no__icontains=search)
                    )

            return queryset.order_by('-created_at')

        except Exception as e:
            logger.error(f"Error fetching raised-for-po records: {str(e)}", exc_info=True)
            raise

    def get_raised_for_po_detail(self, pk):
        """Return detailed data for a single RequisitionRaisedForPO record."""
        try:
            instance = SystemManager.validate_user_access(RequisitionRaisedForPO,pk,self.user_companies,{"requisition_no__project__project_type__company__in":self.user_companies})
            return RequisitionRaisedForPODetailSerializer(
                instance, context={'request': self.request}
            ).data
        except RequisitionRaisedForPO.DoesNotExist:
            raise ValidationError(f"Record with ID {pk} not found.")
        except (ValueError, TypeError):
            raise ValidationError(f"Record with ID {pk} not found.")
        except Exception as e:
            logger.error(f"Error fetching raised-for-po detail: {str(e)}", exc_info=True)
            raise

    def get_fetch_statistics(self, queryset):
        """Compute summary counts for a filtered queryset."""
        from django.db.models import Count
        clean_qs = RequisitionRaisedForPO.objects.filter(pk__in=queryset.values('pk'))
        totals = clean_qs.aggregate(total_count=Count('id', distinct=True))
        status_rows = {
            row['status']: row
            for row in clean_qs.values('status').annotate(count=Count('id', distinct=True))
        }
        status_breakdown = {
            key: {
                'label': label,
                'count': status_rows.get(key, {}).get('count', 0) or 0,
            }
            for key, label in RequisitionRaisedForPO.RAISED_FOR_PO_STATUS
        }
        return {
            'total_count': totals['total_count'] or 0,
            'status_breakdown': status_breakdown,
        }

    @transaction.atomic
    def raise_for_po(self, payload):
        """
        Raise a requisition (or selected line items) for PO.

        Payload:
            requisition_id  – UUID of the Requisition (required)
            raise_entire    – bool; if True all line items are included (default True)
            line_item_ids   – list of RequisitionLineItem UUIDs (required when raise_entire=False)
            remarks         – optional string

        Business rules:
            • Requisition must be APPROVED.
            • If raise_entire=False, all supplied IDs must belong to that requisition.
            • Requisition.raised_for_purchase_order is set to True.
            • Created record defaults to PENDING status.
            • Only line items with quantity > 0 are raised; items with quantity <= 0 are
              skipped and reported back via `skipped_line_items_message`.

        Returns:
            dict: Serialized RequisitionRaisedForPO detail data
        """
        try:
            SystemManager._check_user_company_permission(self.user_companies,self.user_company.pk)
            requisition_id = payload.get('requisition_id')
            if not requisition_id:
                raise ValidationError("Requisition ID is required.")

            raise_entire = payload.get('raise_entire', True)
            # Normalise: accept boolean or string 'true'/'false'
            if isinstance(raise_entire, str):
                raise_entire = raise_entire.lower() not in ('false', '0', 'no')

            line_item_ids = payload.get('line_item_ids') or []
            remarks = payload.get('remarks', '')

            try:
                requisition = Requisition.objects.select_related(
                    'project__project_type__company'
                ).prefetch_related('line_items').get(id=requisition_id)
            except Requisition.DoesNotExist:
                raise ValidationError(f"Requisition with ID {requisition_id} not found.")

            if requisition.project.project_type.company != self.user_company:
                raise ValidationError("Requisition does not belong to your company.")

            if requisition.requisition_status != 'APPROVED':
                raise ValidationError(
                    f"Only APPROVED requisitions can be raised for PO. "
                    f"Current status: {requisition.get_requisition_status_display()}"
                )

            # Resolve which line items to include
            if raise_entire:
                line_items = list(requisition.line_items.all())
                if not line_items:
                    raise ValidationError("Requisition has no line items to raise for PO.")
            else:
                if not line_item_ids:
                    raise ValidationError(
                        "line_item_ids is required when raise_entire is False."
                    )
                line_items = list(
                    RequisitionLineItem.objects.filter(
                        id__in=line_item_ids,
                        requisition=requisition,
                    )
                )
                found_ids = {str(li.id) for li in line_items}
                missing = [str(lid) for lid in line_item_ids if str(lid) not in found_ids]
                if missing:
                    raise ValidationError(
                        f"The following line item IDs do not belong to this requisition: {missing}"
                    )

            # Only line items with quantity > 0 are eligible to be raised for PO
            skipped_line_items = [li for li in line_items if li.requisition_quantity <= 0]
            line_items = [li for li in line_items if li.requisition_quantity > 0]
            skipped_line_nos = sorted(li.line_no for li in skipped_line_items)

            if not line_items:
                raise ValidationError(
                    "No line items were raised for PO because the following line item(s) "
                    f"have quantity <= 0: {skipped_line_nos}"
                )

            requested_ids = {li.id for li in line_items}

            # Collect ALL non-cancelled raises for this requisition to check conflicts
            all_active_raises = list(
                RequisitionRaisedForPO.objects
                .select_for_update()
                .filter(requisition_no=requisition)
                .exclude(status='CANCELLED')
                .prefetch_related('requisition_line_items')
            )

            # Which active raise already holds each requested line — so the message can say
            # where the line went and in what state, not just that it is taken.
            holders = {}
            for r in all_active_raises:
                for line_id, line_no in r.requisition_line_items.values_list('id', 'line_no'):
                    if line_id in requested_ids:
                        holders.setdefault(r, []).append(line_no)

            if holders:
                details = '; '.join(
                    f"line(s) {sorted(line_nos)} in {r.raise_no} ({r.get_status_display()})"
                    for r, line_nos in holders.items()
                )
                raise ValidationError(
                    f"Requisition {requisition.requisition_no}: some line items have already been "
                    f"raised for PO — {details}. Each line item can only be raised once; cancel "
                    f"that raise to raise them again."
                )

            # Find the best target raise to append to:
            #   1. A PENDING raise — always addable.
            #   2. An RFQ-status raise where all linked RFQs are still DRAFT — addable,
            #      and the new lines will also be injected into those draft RFQs.
            #   3. Otherwise (published RFQ / PO_CREATED / PO_APPROVED) — create a new raise.
            from procurement.quotation.models import RequestForQuotation, RFQLineItem, RFQStatus
            from django.db.models import Max

            target_raise = None
            target_has_draft_rfqs = False
            for r in all_active_raises:
                if r.status == 'PENDING':
                    target_raise = r
                    break
                if r.status == 'RFQ':
                    has_published = r.rfqs.filter(status=RFQStatus.PUBLISHED).exists()
                    if not has_published:
                        target_raise = r
                        target_has_draft_rfqs = True
                        break

            employee = self._get_employee_snapshot()

            if target_raise:
                # ADD new line items to the target raise
                target_raise.requisition_line_items.add(*line_items)

                if target_has_draft_rfqs:
                    # Inject the new lines into every DRAFT RFQ linked to this raise
                    for rfq in target_raise.rfqs.filter(status=RFQStatus.DRAFT):
                        max_line_no = rfq.rfq_line_items.aggregate(Max('line_no'))['line_no__max'] or 0
                        for idx, req_line in enumerate(line_items, start=max_line_no + 1):
                            from decimal import Decimal as _D, ROUND_HALF_UP as _RHU
                            qty = _D(str(req_line.requisition_quantity)).quantize(_D('0.001'), rounding=_RHU)
                            RFQLineItem.objects.create(
                                rfq=rfq,
                                line_no=idx,
                                tagged_requisition_line=req_line,
                                quantity=qty,
                                description=getattr(req_line, 'specification', None) or '',
                            )

                if remarks:
                    target_raise.remarks = (
                        f"{target_raise.remarks or ''}\n{remarks}".strip()
                    )
                    target_raise.last_updated_by = employee
                    target_raise.save(update_fields=['remarks', 'last_updated_by', 'last_updated_at'])

                instance = target_raise
                action_type = 'UPDATE'
                log_msg = f'Added {len(line_items)} line item(s) to existing raise {target_raise.raise_no}'

            else:
                # All existing raises are locked (published RFQ / PO created) — create a new one
                instance = RequisitionRaisedForPO.objects.create(
                    requisition_no=requisition,
                    status='PENDING',
                    remarks=remarks,
                    created_by=employee,
                )
                instance.requisition_line_items.set(line_items)
                action_type = 'CREATE'
                log_msg = f'Created new raise {instance.raise_no} for {len(line_items)} line item(s)'

            # Tag the parent requisition
            if not requisition.raised_for_purchase_order:
                Requisition.objects.filter(pk=requisition.pk).update(
                    raised_for_purchase_order=True
                )

            self.audit_logger.log_action(
                request=self.request,
                action=action_type,
                instance=instance,
            )

            TransactionLogUtils.log(
                transaction_type=TransactionType.RAISED_FOR_PO,
                description=(
                    f'Requisition {requisition.requisition_no} raised for PO: {log_msg}'
                ),
                request=self.request,
                raised_for_po=instance,
                metadata={
                    'requisition_id': str(requisition.id),
                    'requisition_no': requisition.requisition_no,
                    'line_items_count': instance.requisition_line_items.count(),
                    'action': action_type,
                },
                performed_by=self._get_employee_snapshot(),
            )

            logger.info(
                f"RequisitionRaisedForPO (id={instance.pk}) {action_type.lower()}d for "
                f"requisition {requisition.requisition_no}"
            )

            result = RequisitionRaisedForPODetailSerializer(
                instance, context={'request': self.request}
            ).data

            if skipped_line_nos:
                result['skipped_line_items_message'] = (
                    "The following line item(s) were not raised for PO because their "
                    f"quantity is <= 0: {skipped_line_nos}"
                )

            return result

        except ValidationError:
            raise
        except Exception as e:
            logger.error(f"Error raising for PO: {str(e)}", exc_info=True)
            raise

    # ──────────────────────────────────────────────────────────────────────────
    # UPDATE
    # ──────────────────────────────────────────────────────────────────────────

    @transaction.atomic
    def update_raised_for_po(self, instance, payload):
        """
        Update remarks and/or the M2M line item selection of a PENDING record.

        Payload:
            remarks        – optional string
            line_item_ids  – list of UUIDs; replaces the current M2M selection

        Returns:
            tuple: (success: bool, message: str, data: dict | None)
        """
        try:
            SystemManager._check_user_company_permission(self.user_companies,instance.requisition_no.project.project_type.company.pk)
            
            if instance.status != 'PENDING':
                return (
                    False,
                    f"Only PENDING records can be edited. "
                    f"Current status: {instance.get_status_display()}",
                    None,
                )

            previous_data = RequisitionRaisedForPODetailSerializer(
                instance, context={'request': self.request}
            ).data

            employee = self._get_employee_snapshot()

            if 'remarks' in payload:
                instance.remarks = payload['remarks']

            line_item_ids = payload.get('line_item_ids')
            if line_item_ids is not None:
                # Validate line_item_ids is not empty
                if not line_item_ids:
                    raise ValidationError(
                        "line_item_ids cannot be empty. A raise must contain at least one line item."
                    )
                requisition = instance.requisition_no
                line_items = list(
                    RequisitionLineItem.objects.filter(
                        id__in=line_item_ids,
                        requisition=requisition,
                    )
                )
                found_ids = {str(li.id) for li in line_items}
                missing = [str(lid) for lid in line_item_ids if str(lid) not in found_ids]
                if missing:
                    raise ValidationError(
                        f"The following line item IDs do not belong to this requisition: {missing}"
                    )
                if not line_items:
                    raise ValidationError(
                        "No valid line items provided. Please provide at least one valid line item ID."
                    )
                current_line_item_ids = set(
                    instance.requisition_line_items.values_list('id', flat=True)
                )
                new_line_item_ids = {li.id for li in line_items}
                removed_ids = current_line_item_ids - new_line_item_ids
                
                if removed_ids:
                    removed_line_nos = RequisitionLineItem.objects.filter(
                        id__in=removed_ids
                    ).values_list('line_no', flat=True)
                    logger.info(
                        f"RequisitionRaisedForPO (id={instance.pk}) removing line items: {sorted(removed_line_nos)}"
                    )
                instance.requisition_line_items.set(line_items)

            instance.last_updated_by = employee
            instance.save(update_fields=['remarks', 'last_updated_by'])

            changed_data = RequisitionRaisedForPODetailSerializer(
                instance, context={'request': self.request}
            ).data
            
            changes = self.audit_logger._get_changes(
                new_data=changed_data, old_data=previous_data
            )
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes=changes,
            )

            logger.info(f"RequisitionRaisedForPO (id={instance.pk}) updated")

            return (
                True,
                "Record updated successfully.",
                changed_data,
            )

        except ValidationError:
            raise
        except Exception as e:
            logger.error(f"Error updating raised-for-po: {str(e)}", exc_info=True)
            raise

    # ──────────────────────────────────────────────────────────────────────────
    # DELETE
    # ──────────────────────────────────────────────────────────────────────────

    @transaction.atomic
    def delete_raised_for_po(self, instance):
        """
        Delete a PENDING record and untag the parent requisition when no other
        raise records remain for it.

        Returns:
            tuple: (success: bool, message: str)
        """
        try:
            SystemManager._check_user_company_permission(self.user_companies,instance.requisition_no.project.project_type.company.pk)
            if instance.status != 'PENDING':
                return (
                    False,
                    f"Only PENDING records can be deleted. "
                    f"Current status: {instance.get_status_display()}",
                )

            requisition = instance.requisition_no
            instance_id = instance.pk

            self.audit_logger.log_action(
                request=self.request,
                action='DELETE',
                instance=instance,
            )

            instance.delete()

            # Remove the PO flag from the requisition if no raise records remain
            remaining = RequisitionRaisedForPO.objects.filter(
                requisition_no=requisition
            ).exists()
            if not remaining and requisition.raised_for_purchase_order:
                Requisition.objects.filter(pk=requisition.pk).update(
                    raised_for_purchase_order=False
                )

            logger.info(
                f"RequisitionRaisedForPO (id={instance_id}) deleted for "
                f"requisition {requisition.requisition_no}"
            )

            return True, "Record deleted successfully."

        except Exception as e:
            logger.error(f"Error deleting raised-for-po: {str(e)}", exc_info=True)
            raise

    # ──────────────────────────────────────────────────────────────────────────
    # STATUS HISTORY / AUDIT
    # ──────────────────────────────────────────────────────────────────────────

    def get_status_history(self, pk):
        """
        Return the full audit history and a dedicated status_timeline for a record.

        The status_timeline isolates every status-field change so callers can
        backtrack the exact PENDING → RFQ → PO_CREATED → … progression with
        timestamps and the actor who triggered each transition.

        Returns:
            dict with keys:
                id, current_status, total_events,
                status_timeline, history,
                created_at, created_by,
                last_modified_at, last_modified_by  (when applicable)
        """
        try:
            instance = SystemManager.validate_user_access(RequisitionRaisedForPO,pk,self.user_companies,{"requisition_no__project__project_type__company__in":self.user_companies})
        except RequisitionRaisedForPO.DoesNotExist:
            raise ValidationError(f"Record with ID {pk} not found.")

        try:
            history_qs = CRUDLog.objects.for_object(instance).order_by('-timestamp')

            if not history_qs.exists():
                return {
                    'id': pk,
                    'current_status': instance.get_status_display(),
                    'total_events': 0,
                    'message': 'No history available for this record.',
                    'status_timeline': [],
                    'history': [],
                }

            formatted_history = []
            status_timeline = []

            for log_entry in history_qs:
                entry = {
                    'id': str(log_entry.id),
                    'timestamp': log_entry.timestamp.isoformat(),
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
                        old_value = change_data.get('old', 'N/A')
                        new_value = change_data.get('new', 'N/A')
                        changes_made.append({
                            'field': field_name,
                            'field_name': _format_field_name(field_name),
                            'old_value': str(old_value),
                            'new_value': str(new_value),
                            'display': _format_change_display(field_name, old_value, new_value),
                        })
                        if field_name == 'status':
                            status_timeline.append({
                                'timestamp': log_entry.timestamp.isoformat(),
                                'changed_by': log_entry.user_display_name,
                                'from_status': str(old_value),
                                'to_status': str(new_value),
                                'ip_address': log_entry.ip_address or 'Unknown',
                            })

                entry['changes_made'] = changes_made
                entry['changes_count'] = len(changes_made)

                if log_entry.action == 'CREATE':
                    entry['summary'] = 'Record raised for PO (PENDING)'
                elif log_entry.action == 'DELETE':
                    entry['summary'] = 'Record deleted'
                elif log_entry.action == 'UPDATE':
                    status_change = next(
                        (c for c in changes_made if c['field'] == 'status'), None
                    )
                    if status_change:
                        entry['summary'] = (
                            f"Status changed: {status_change['old_value']} "
                            f"→ {status_change['new_value']}"
                        )
                    elif changes_made:
                        entry['summary'] = f"Updated {len(changes_made)} field(s)"
                    else:
                        entry['summary'] = 'Updated (no field changes recorded)'
                else:
                    entry['summary'] = log_entry.get_action_display()

                formatted_history.append(entry)

            creation_log = history_qs.filter(action='CREATE').first()
            last_mod = history_qs.exclude(action='CREATE').first()

            response = {
                'id': pk,
                'current_status': instance.get_status_display(),
                'total_events': history_qs.count(),
                'status_timeline': status_timeline,
                'history': formatted_history,
            }

            if creation_log:
                response['created_at'] = creation_log.timestamp.isoformat()
                response['created_by'] = creation_log.user_display_name
                response['created_by_ip'] = creation_log.ip_address or "Unknown"

            if last_mod:
                response['last_modified_at'] = last_mod.timestamp.isoformat()
                response['last_modified_by'] = last_mod.user_display_name
                response['last_modified_by_ip'] = last_mod.ip_address or "Unknown"

            return response

        except DatabaseError as e:
            logger.error(f"Database error fetching status history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Error fetching status history: {str(e)}", exc_info=True)
            raise
