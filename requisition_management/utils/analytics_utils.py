from django.db.models import Sum, Count, Avg
from django.db.models.functions import TruncMonth, TruncWeek, TruncDay, Coalesce
from django.utils import timezone
from decimal import Decimal
from django.core.exceptions import ValidationError
from snapshot.models import CompanyModelSnapShot
from requisition_management.models import Requisition, RequisitionLineItem
from requisition_management.filters import AnalyticsFilter
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

import logging

logger = logging.getLogger(__name__)


class RequisitionAnalyticsUtils:
    """Utils for Requisition Analytics"""

    def __init__(self, request):
        self.request = request

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def _get_user_companies(self):
        """
        The companies these analytics answer for.

        `get_user_company()` returns `(own_company, permitted_companies)` and
        this used to read `[0]` alone. That is `None` for a superuser -- of
        either service -- so every endpoint in this module raised "User company
        not found" for an administrator, which is the caller most likely to open
        them.

        So: the caller's own company where they have one, and otherwise the
        companies they are permitted to see. This never widens what an ordinary
        user sees -- their own company is still exactly one company -- it only
        stops the superuser case from being an error.
        """
        own, permitted = self.user_access_service_utils.get_user_company()
        if own is not None:
            return [own]
        if permitted:
            return list(permitted)
        raise ValidationError("User company not found.")

    def _get_user_company(self):
        """The single company these analytics answer for, where one is needed."""
        return self._get_user_companies()[0]

    def scope_description(self):
        """
        Which companies the figures cover.

        Reported on the payload because this module takes no company parameter:
        it answers for whoever is asking. A dashboard that lets the reader pick
        a company would otherwise show one company's requisitions under
        another's heading, with nothing on the page to say so.
        """
        companies = self._get_user_companies()
        return {
            'companies': [
                {'id': str(company.id), 'name': company.company_name}
                for company in companies
            ],
            'note': (
                'Requisition analytics cover the company you belong to. This '
                'module takes no company parameter, so a company selected '
                'elsewhere on the dashboard does not narrow them.'
            ),
        }


    def owns_project(self, project_code):
        """
        Whether `project_code` belongs to a company the caller may see.

        The same `project__project_type__company` route every queryset in this
        module scopes by -- nullable the whole way down, so a project with no
        project_type reaches no company and is correctly refused rather than
        waved through.
        """
        from project_management.models import Project

        if not project_code:
            return False
        return Project.objects.filter(
            project_code=project_code,
            project_type__company__in=self._get_user_companies(),
        ).exists()


    def _get_base_queryset(self, params=None):
        """Get base queryset with optional date and project filters"""
        companies = self._get_user_companies()
        
        queryset = Requisition.objects.filter(
            project__project_type__company__in=companies
        )
        
        if params:
            analytics_filter = AnalyticsFilter(params)
            
            # Date range filter
            date_from, date_to = analytics_filter.get_date_range()
            if date_from:
                queryset = queryset.filter(created_at__gte=date_from)
            if date_to:
                queryset = queryset.filter(created_at__lte=date_to)
            
            # Project filter
            projects = analytics_filter.get_project_filter()
            if projects:
                queryset = queryset.filter(project__project_code__in=projects)
        
        return queryset

    def _get_line_item_queryset(self, params=None):
        """Get base line item queryset"""
        companies = self._get_user_companies()
        
        queryset = RequisitionLineItem.objects.filter(
            requisition__project__project_type__company__in=companies
        )
        
        if params:
            analytics_filter = AnalyticsFilter(params)
            
            # Date range filter
            date_from, date_to = analytics_filter.get_date_range()
            if date_from:
                queryset = queryset.filter(requisition__created_at__gte=date_from)
            if date_to:
                queryset = queryset.filter(requisition__created_at__lte=date_to)
            
            # Project filter
            projects = analytics_filter.get_project_filter()
            if projects:
                queryset = queryset.filter(requisition__project__project_code__in=projects)
        
        return queryset

    def get_status_analytics(self, params=None):
        """
        Get requisition count and amounts by status.
        Chart-ready data for pie/bar charts.
        """
        try:
            queryset = self._get_base_queryset(params)
            
            status_data = queryset.values('requisition_status').annotate(
                count=Count('id'),
                total_amount=Coalesce(Sum('total_amount'), Decimal('0'))
            ).order_by('requisition_status')
            
            # Format for charts
            labels = []
            counts = []
            amounts = []
            
            status_map = dict(Requisition.REQUISITION_STATUS)
            
            for item in status_data:
                status_key = item['requisition_status']
                labels.append(status_map.get(status_key, status_key))
                counts.append(item['count'])
                amounts.append(float(item['total_amount']))
            
            return {
                'chart_type': 'pie_or_bar',
                'labels': labels,
                'datasets': {
                    'counts': counts,
                    'amounts': amounts
                },
                'raw_data': list(status_data),
                'summary': {
                    'total_requisitions': sum(counts),
                    'total_amount': sum(amounts)
                }
            }
            
        except Exception as e:
            logger.error(f"Error getting status analytics: {str(e)}", exc_info=True)
            raise

    def get_priority_analytics(self, params=None):
        """
        Get requisition count and amounts by priority.
        Chart-ready data for pie/bar charts.
        """
        try:
            queryset = self._get_base_queryset(params)
            
            priority_data = queryset.values('priority').annotate(
                count=Count('id'),
                total_amount=Coalesce(Sum('total_amount'), Decimal('0'))
            ).order_by('priority')
            
            # Format for charts
            labels = []
            counts = []
            amounts = []
            
            priority_map = dict(Requisition.PRIORITY_CHOICES)
            
            for item in priority_data:
                priority_key = item['priority']
                labels.append(priority_map.get(priority_key, priority_key))
                counts.append(item['count'])
                amounts.append(float(item['total_amount']))
            
            return {
                'chart_type': 'pie_or_bar',
                'labels': labels,
                'datasets': {
                    'counts': counts,
                    'amounts': amounts
                },
                'raw_data': list(priority_data)
            }
            
        except Exception as e:
            logger.error(f"Error getting priority analytics: {str(e)}", exc_info=True)
            raise

    def get_project_analytics(self, params=None):
        """
        Get requisition analytics by project.
        Chart-ready data for bar charts.
        """
        try:
            queryset = self._get_base_queryset(params)
            
            # `total_amount=Sum('total_amount')` shadows the model field, so the
            # `Avg('total_amount')` that followed it resolved to the annotation
            # and raised `FieldError: 'total_amount' is an aggregate`. This
            # endpoint had never returned a response at all.
            #
            # The mean is derived from the two figures already here rather than
            # aggregated a second time: `total_amount` is non-null with a default
            # of 0, so sum over count is exactly what `Avg` would have produced,
            # and it cannot collide with an alias.
            project_data = list(queryset.values(
                'project__project_code',
                'project__project_name'
            ).annotate(
                count=Count('id'),
                total_amount=Coalesce(Sum('total_amount'), Decimal('0')),
            ).order_by('-total_amount')[:20])  # Top 20 projects

            for item in project_data:
                item['avg_amount'] = (
                    item['total_amount'] / item['count'] if item['count']
                    else Decimal('0')
                )
            
            # Format for charts
            labels = []
            counts = []
            amounts = []
            
            for item in project_data:
                labels.append(item['project__project_name'] or item['project__project_code'])
                counts.append(item['count'])
                amounts.append(float(item['total_amount']))
            
            return {
                'chart_type': 'horizontal_bar',
                'labels': labels,
                'datasets': {
                    'counts': counts,
                    'amounts': amounts
                },
                'raw_data': list(project_data)
            }
            
        except Exception as e:
            logger.error(f"Error getting project analytics: {str(e)}", exc_info=True)
            raise

    def get_item_type_analytics(self, params=None):
        """
        Get line item analytics by item type.
        Chart-ready data for pie/bar charts.
        """
        try:
            queryset = self._get_line_item_queryset(params)
            
            type_data = queryset.values('requisition_item_type').annotate(
                count=Count('id'),
                total_quantity=Coalesce(Sum('requisition_quantity'), Decimal('0')),
                total_amount=Coalesce(Sum('line_total'), Decimal('0'))
            ).order_by('-total_amount')
            
            # Format for charts
            labels = []
            counts = []
            amounts = []
            
            type_map = dict(RequisitionLineItem.ITEM_TYPE)
            
            for item in type_data:
                type_key = item['requisition_item_type']
                labels.append(type_map.get(type_key, type_key))
                counts.append(item['count'])
                amounts.append(float(item['total_amount']))
            
            return {
                'chart_type': 'pie_or_doughnut',
                'labels': labels,
                'datasets': {
                    'counts': counts,
                    'amounts': amounts
                },
                'raw_data': list(type_data)
            }
            
        except Exception as e:
            logger.error(f"Error getting item type analytics: {str(e)}", exc_info=True)
            raise

    def get_top_items_analytics(self, params=None, limit=20):
        """
        Get top spent items.
        Chart-ready data for bar charts.
        """
        try:
            queryset = self._get_line_item_queryset(params)
            
            top_items = queryset.values(
                'requisition_item__id',
                'requisition_item__name',
                'requisition_item__sku'
            ).annotate(
                order_count=Count('id'),
                total_quantity=Coalesce(Sum('requisition_quantity'), Decimal('0')),
                total_amount=Coalesce(Sum('line_total'), Decimal('0')),
                avg_unit_price=Coalesce(Avg('unit_price'), Decimal('0'))
            ).order_by('-total_amount')[:limit]
            
            # Format for charts
            labels = []
            quantities = []
            amounts = []
            
            for item in top_items:
                labels.append(item['requisition_item__name'])
                quantities.append(float(item['total_quantity']))
                amounts.append(float(item['total_amount']))
            
            return {
                'chart_type': 'horizontal_bar',
                'labels': labels,
                'datasets': {
                    'quantities': quantities,
                    'amounts': amounts
                },
                'raw_data': list(top_items)
            }
            
        except Exception as e:
            logger.error(f"Error getting top items analytics: {str(e)}", exc_info=True)
            raise

    def get_category_analytics(self, params=None):
        """
        Get analytics by item category.
        Chart-ready data for pie/treemap charts.
        """
        try:
            queryset = self._get_line_item_queryset(params)
            
            category_data = queryset.values(
                'requisition_item__sub_category__category__id',
                'requisition_item__sub_category__category__name'
            ).annotate(
                item_count=Count('requisition_item', distinct=True),
                line_count=Count('id'),
                total_quantity=Coalesce(Sum('requisition_quantity'), Decimal('0')),
                total_amount=Coalesce(Sum('line_total'), Decimal('0'))
            ).order_by('-total_amount')
            
            # Format for charts
            labels = []
            amounts = []
            
            for item in category_data:
                labels.append(item['requisition_item__sub_category__category__name'])
                amounts.append(float(item['total_amount']))
            
            return {
                'chart_type': 'pie_or_treemap',
                'labels': labels,
                'datasets': {
                    'amounts': amounts
                },
                'raw_data': list(category_data)
            }
            
        except Exception as e:
            logger.error(f"Error getting category analytics: {str(e)}", exc_info=True)
            raise

    def get_trend_analytics(self, params=None):
        """
        Get requisition trends over time (monthly/weekly/daily).
        Chart-ready data for line/area charts.
        """
        try:
            queryset = self._get_base_queryset(params)
            
            # Determine grouping
            group_by = 'monthly'
            if params:
                group_by = params.get('group_by', 'monthly')
            
            if group_by == 'daily':
                trunc_func = TruncDay('created_at')
                date_format = '%Y-%m-%d'
            elif group_by == 'weekly':
                trunc_func = TruncWeek('created_at')
                date_format = '%Y-W%W'
            else:  # monthly
                trunc_func = TruncMonth('created_at')
                date_format = '%Y-%m'
            
            trend_data = queryset.annotate(
                period=trunc_func
            ).values('period').annotate(
                count=Count('id'),
                total_amount=Coalesce(Sum('total_amount'), Decimal('0'))
            ).order_by('period')
            
            # Format for charts
            labels = []
            counts = []
            amounts = []
            
            for item in trend_data:
                if item['period']:
                    labels.append(item['period'].strftime(date_format))
                    counts.append(item['count'])
                    amounts.append(float(item['total_amount']))
            
            return {
                'chart_type': 'line_or_area',
                'group_by': group_by,
                'labels': labels,
                'datasets': {
                    'counts': counts,
                    'amounts': amounts
                },
                'raw_data': [
                    {
                        'period': item['period'].isoformat() if item['period'] else None,
                        'count': item['count'],
                        'total_amount': float(item['total_amount'])
                    }
                    for item in trend_data
                ]
            }
            
        except Exception as e:
            logger.error(f"Error getting trend analytics: {str(e)}", exc_info=True)
            raise

    def get_order_receive_analytics(self, params=None):
        """
        Get order vs receive statistics.
        Chart-ready data for stacked bar charts.
        """
        try:
            queryset = self._get_line_item_queryset(params)
            
            # Order status breakdown
            order_status_data = queryset.values('order_status').annotate(
                count=Count('id'),
                total_quantity=Coalesce(Sum('requisition_quantity'), Decimal('0')),
                total_ordered=Coalesce(Sum('ordered_quantity'), Decimal('0'))
            )
            
            # Receive status breakdown
            receive_status_data = queryset.values('receive_status').annotate(
                count=Count('id'),
                total_quantity=Coalesce(Sum('requisition_quantity'), Decimal('0')),
                total_received=Coalesce(Sum('received_quantity'), Decimal('0'))
            )
            
            # Store-issue (consumption) status breakdown
            issue_status_data = queryset.values('issue_status').annotate(
                count=Count('id'),
                total_quantity=Coalesce(Sum('requisition_quantity'), Decimal('0')),
                total_issued=Coalesce(Sum('issued_quantity'), Decimal('0'))
            )

            # Store-transfer (delivery) status breakdown
            transfer_status_data = queryset.values('transfer_status').annotate(
                count=Count('id'),
                total_quantity=Coalesce(Sum('requisition_quantity'), Decimal('0')),
                total_transferred=Coalesce(Sum('transferred_quantity'), Decimal('0'))
            )

            # Overall summary
            summary = queryset.aggregate(
                total_lines=Count('id'),
                total_requisition_qty=Coalesce(Sum('requisition_quantity'), Decimal('0')),
                total_ordered_qty=Coalesce(Sum('ordered_quantity'), Decimal('0')),
                total_received_qty=Coalesce(Sum('received_quantity'), Decimal('0')),
                total_issued_qty=Coalesce(Sum('issued_quantity'), Decimal('0')),
                total_transferred_qty=Coalesce(Sum('transferred_quantity'), Decimal('0')),
                total_amount=Coalesce(Sum('line_total'), Decimal('0'))
            )

            # Calculate percentages
            total_req = float(summary['total_requisition_qty']) or 1
            order_percentage = (float(summary['total_ordered_qty']) / total_req) * 100
            receive_percentage = (float(summary['total_received_qty']) / total_req) * 100
            # Delivery is the combined issue + transfer quantity — material reaches the site
            # either way, so both count towards the same demand (see fulfilment_sync).
            total_delivered = float(summary['total_issued_qty'] + summary['total_transferred_qty'])
            delivered_percentage = (total_delivered / total_req) * 100

            return {
                'chart_type': 'stacked_bar',
                'order_status_data': list(order_status_data),
                'receive_status_data': list(receive_status_data),
                'issue_status_data': list(issue_status_data),
                'transfer_status_data': list(transfer_status_data),
                'summary': {
                    'total_lines': summary['total_lines'],
                    'total_requisition_quantity': float(summary['total_requisition_qty']),
                    'total_ordered_quantity': float(summary['total_ordered_qty']),
                    'total_received_quantity': float(summary['total_received_qty']),
                    'total_issued_quantity': float(summary['total_issued_qty']),
                    'total_transferred_quantity': float(summary['total_transferred_qty']),
                    'total_delivered_quantity': total_delivered,
                    'total_amount': float(summary['total_amount']),
                    'order_percentage': round(order_percentage, 2),
                    'receive_percentage': round(receive_percentage, 2),
                    'delivered_percentage': round(delivered_percentage, 2),
                    'pending_order_quantity': float(summary['total_requisition_qty'] - summary['total_ordered_qty']),
                    'pending_receive_quantity': float(summary['total_ordered_qty'] - summary['total_received_qty']),
                    'pending_delivery_quantity': float(summary['total_requisition_qty']) - total_delivered
                }
            }
            
        except Exception as e:
            logger.error(f"Error getting order/receive analytics: {str(e)}", exc_info=True)
            raise

    def get_pending_requisitions_summary(self, params=None):
        """
        Get summary of pending/actionable requisitions.
        """
        try:
            queryset = self._get_base_queryset(params)
            
            # Draft requisitions (need to be submitted)
            draft_count = queryset.filter(requisition_status='DRAFT').count()
            
            # Submitted requisitions (awaiting approval)
            submitted_count = queryset.filter(requisition_status='SUBMITTED').count()
            
            # Approved but not raised for PO
            pending_po = queryset.filter(
                requisition_status='APPROVED',
                raised_for_purchase_order=False
            ).count()
            
            # High priority/Urgent pending
            urgent_pending = queryset.filter(
                requisition_status__in=['DRAFT', 'SUBMITTED'],
                priority__in=['HIGH', 'URGENT']
            ).count()
            
            # Overdue requisitions
            today = timezone.now().date()
            # Overdue is only answerable where a required-by date exists, and on
            # this deployment not one of the 15,293 requisitions has one. A bare
            # `overdue_count: 0` then reads as "nothing is late" when the truth is
            # that nothing can be late or early -- so the number of open
            # requisitions that HAVE a date is reported beside it, and a caller
            # showing zero out of zero can say which of the two it is.
            open_statuses = ['DRAFT', 'SUBMITTED', 'APPROVED']
            open_qs = queryset.filter(requisition_status__in=open_statuses)
            open_with_required_date = open_qs.filter(
                required_by_date__isnull=False).count()
            overdue = open_qs.filter(required_by_date__lt=today).count()
            
            return {
                'draft_count': draft_count,
                'submitted_count': submitted_count,
                'pending_po_count': pending_po,
                'urgent_pending_count': urgent_pending,
                'overdue_count': overdue,
                'open_with_required_date': open_with_required_date,
                'total_pending': draft_count + submitted_count + pending_po
            }
            
        except Exception as e:
            logger.error(f"Error getting pending requisitions summary: {str(e)}", exc_info=True)
            raise

    def get_warehouse_analytics(self, params=None):
        """
        Get analytics by warehouse (from_store / to_store).
        """
        try:
            queryset = self._get_base_queryset(params)
            
            # By source warehouse
            # Vendor-purchase requisitions have no source store to group by.
            from_store_data = queryset.filter(from_store__isnull=False).values(
                'from_store__id',
                'from_store__name',
                'from_store__warehouse_type'
            ).annotate(
                count=Count('id'),
                total_amount=Coalesce(Sum('total_amount'), Decimal('0'))
            ).order_by('-count')
            
            # By destination warehouse
            to_store_data = queryset.values(
                'to_store__id',
                'to_store__name',
                'to_store__warehouse_type'
            ).annotate(
                count=Count('id'),
                total_amount=Coalesce(Sum('total_amount'), Decimal('0'))
            ).order_by('-count')
            
            return {
                'from_store_analytics': list(from_store_data),
                'to_store_analytics': list(to_store_data)
            }
            
        except Exception as e:
            logger.error(f"Error getting warehouse analytics: {str(e)}", exc_info=True)
            raise

    def get_dashboard_summary(self, params=None):
        """
        Get comprehensive dashboard summary.
        Combines multiple analytics for dashboard display.
        """
        try:
            return {
                'scope': self.scope_description(),
                'status_analytics': self.get_status_analytics(params),
                'priority_analytics': self.get_priority_analytics(params),
                'pending_summary': self.get_pending_requisitions_summary(params),
                'item_type_analytics': self.get_item_type_analytics(params),
                'top_items': self.get_top_items_analytics(params, limit=10),
                'trend': self.get_trend_analytics(params),
                'order_receive': self.get_order_receive_analytics(params)
            }
            
        except Exception as e:
            logger.error(f"Error getting dashboard summary: {str(e)}", exc_info=True)
            raise