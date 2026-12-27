from django.core.exceptions import ValidationError as DjangoValidationError
import logging
from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from django.core.exceptions import ValidationError
from authentication.permissions import (IsAuthenticated)
from permission_manager.decorators import require_any_permission, require_hrm_permission
from project_management.models import ProjectWorks
from project_management.boq_management.models import BOQHeader,BOQHeaderLineItem
from ..utils.requisition_utils import RequisitionUtils
from ..utils.line_item_utils import LineItemUtils
from ..utils.analytics_utils import RequisitionAnalyticsUtils
from ..serializers.line_item_serializers import LineItemSlimSerializer
from ..pagination import CustomPageNumberPagination
from ..requisition_summary.utils.daily_requisition_summary_header_utils import DailyRequisitionSummaryHeaderUtils
from ..requisition_summary.utils.daily_requisition_summary_line_item_utils import DailyRequisitionSummaryLineItemUtils
from system_manager.error_flattener import flatten_error

logger=logging.getLogger(__name__)

# ── Helpers ────────────────────────────────────────────────────────────────────

# Each lookup is open only to the pages that load it.

# Filters and the create form of the requisition list, and filters of the approved list.
REQUISITION_FILTER_PAGES = [('requisition-list', 'view'), ('approved-requisitions', 'view')]

# Requisition summarizer, with its daily site requisitions and top sheet views.
SUMMARY_PAGES = [('requisition-summarizer', 'view'), ('daily-site-requisitions', 'view'), ('top-sheet', 'view')]


def _item_to_dict(item):
    """Serialize an inventory Item to a plain dict for dropdown responses."""
    cat = item.sub_category.category if item.sub_category else None
    return {
        'id': str(item.id),
        'sku': item.sku,
        'name': item.name,
        'category': cat.name if cat else '',
        'sub_category': item.sub_category.name if item.sub_category else '',
        'base_uom': {
            'id': str(item.base_uom.id),
            'name': item.base_uom.name,
            'symbol': item.base_uom.symbol,
        },
        'is_stock_item': item.is_stock_item,
        'is_consumable': item.is_consumable,
        'is_service': item.is_service,
        'is_tool': item.is_tool,
        'boq_budgeting_line_id':''
    }

class RequisitionManagementUtilityViewset(viewsets.ViewSet):
    @property
    def requisition_utils(self):
        return RequisitionUtils(self.request)
    
    @property
    def requisition_line_item_utils(self):
        return LineItemUtils(self.request)
    
    @property
    def requisition_analytics_utils(self):
        return RequisitionAnalyticsUtils(self.request)
    
    @property
    def summary_line_utils(self):
        return DailyRequisitionSummaryLineItemUtils(self.request)
    
    @property
    def summary_header_utils(self):
        return DailyRequisitionSummaryHeaderUtils(self.request)
        
    @require_any_permission(REQUISITION_FILTER_PAGES)
    @action(detail=False,methods=['GET'],url_path='informations/utils',permission_classes=[IsAuthenticated])
    def get_requisition_informations(self,request):
        try:
            informations=self.requisition_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error(f"Error fetching requisition management utility informations: {flatten_error(e)}",exc_info=True)
            return Response({'error':f"Error while requisition management utility informations: {flatten_error(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False,methods=['GET'],url_path='lines/informations/utils',permission_classes=[IsAuthenticated])
    def get_requisition_lines_informations(self,request):
        try:
            informations=self.requisition_line_item_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error(f"Error fetching requisition management line item utility informations: {flatten_error(e)}",exc_info=True)
            return Response({'error':f"Error while requisition management line item utility informations: {flatten_error(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_any_permission(SUMMARY_PAGES)
    @action(detail=False,methods=['GET'],url_path='summary-lines/informations/utils',permission_classes=[IsAuthenticated])
    def get_summary_lines_informations(self,request):
        try:
            informations=self.summary_line_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error(f"Error fetching summary line item utility informations: {flatten_error(e)}",exc_info=True)
            return Response({'error':f"Error while summary line item utility informations: {flatten_error(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_any_permission(SUMMARY_PAGES)
    @action(detail=False,methods=['GET'],url_path='summary-header/informations/utils',permission_classes=[IsAuthenticated])
    def get_summary_header_informations(self,request):
        try:
            informations=self.summary_header_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error(f"Error fetching summary header item utility informations: {flatten_error(e)}",exc_info=True)
            return Response({'error':f"Error while summary header item utility informations: {flatten_error(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False,methods=['GET'],url_path='requisition-item-types',permission_classes=[IsAuthenticated])
    def fetch_requisition_item_type(self,request):
        try:
            from ..models import RequisitionLineItem
            data = [{'value': value, 'label': label} for value, label in RequisitionLineItem.ITEM_TYPE]
            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f'Error fetching requisition item types: {flatten_error(e)}', exc_info=True)
            return Response(
                {'error': f'Error fetching requisition item types. {flatten_error(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False, methods=['GET'], url_path='cost-centers', permission_classes=[IsAuthenticated])
    def fetch_cost_centers(self, request):
        """
        Fetch cost centers for dropdown use.

        Query Parameters:
            - project: Filter by project UUID (optional)
        """
        try:
            from cost_center.models import CostCenter

            project_id = request.query_params.get('project')
            queryset = CostCenter.objects.order_by('cost_center_name')
            if project_id:
                queryset = queryset.filter(cost_center_project__project_code=project_id)

            data = [
                {
                    'id': str(cc.id),
                    'cost_center_name': cc.cost_center_name,
                    'short_name': cc.short_name,
                }
                for cc in queryset
            ]
            return Response(data, status=status.HTTP_200_OK)

        except Exception as e:
            logger.error(f'Error fetching cost centers: {flatten_error(e)}', exc_info=True)
            return Response(
                {'error': f'Error fetching cost centers. {flatten_error(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False, methods=['GET'], url_path='project-works', permission_classes=[IsAuthenticated])
    def fetch_project_works(self, request):
        """
        Fetch project works for a given project, scoped to the current user's company.

        Query Parameters:
            - project: Project code (required)
        """
        try:
            project_code = request.query_params.get('project')
            if not project_code:
                return Response(
                    {'error': "'project' query parameter is required."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            company = self.requisition_utils._get_user_company()

            from project_management.models import ProjectWorks

            queryset = ProjectWorks.objects.filter(
                project__project_type__company=company,
                project__project_code=project_code,
            ).order_by('project_work_name').values(
                'project_work_id', 'project_work_name', 'project_work_status'
            )

            return Response(list(queryset), status=status.HTTP_200_OK)

        except Exception as e:
            logger.error(f'Error fetching project works: {flatten_error(e)}', exc_info=True)
            return Response(
                {'error': f'Error fetching project works. {flatten_error(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
    
    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False,methods=['GET'],url_path='boq-headers',permission_classes=[IsAuthenticated])
    def fetch_boq_headers_by_project_works(self,request):
        """Fetch BOQ Headers by selected Project works."""
        try:
            project_work_id=request.query_params.get('project_work_id')
            try:
                project_work=ProjectWorks.objects.get(project_work_id=project_work_id)
            except ProjectWorks.DoesNotExist as e:
                logger.error(f'Error fetching project works: {flatten_error(e)}', exc_info=True)
                return Response(
                    {'error': f'Can not find project works with id {project_work_id}. {flatten_error(e)}'},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                )
            queryset=BOQHeader.objects.filter(project_work=project_work).values(
                'id','code','title'
            )
            return Response(list(queryset),status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f'Error fetching BOQ Headers: {flatten_error(e)}', exc_info=True)
            return Response(
                    {'error': f'Error fetching BOQ Headers. {flatten_error(e)}'},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                )
    
    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False,methods=['GET'],url_path='boq-header-line-items',permission_classes=[IsAuthenticated])
    def fetch_boq_header_line_item_by_boq_headers(self,request):
        """Fetch BOQ Header Line items by selected BOQ headers."""
        try:
            boq_header_id=request.query_params.get('boq_header_id')
            try:
                boq_header=BOQHeader.objects.get(id=boq_header_id)
            except BOQHeader.DoesNotExist as e:
                logger.error(f'Error fetching BOQ Header: {flatten_error(e)}', exc_info=True)
                return Response(
                    {'error': f'Can not find BOQ Header with id {boq_header_id}. {flatten_error(e)}'},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                )
            queryset=BOQHeaderLineItem.objects.filter(boq_header=boq_header).values(
                'id','item_name','reference_to_client_BOQ'
            )
            return Response(list(queryset),status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f'Error fetching BOQ Line Items: {flatten_error(e)}', exc_info=True)
            return Response(
                    {'error': f'Error fetching BOQ Line Items. {flatten_error(e)}'},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                )

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False, methods=['GET'], url_path='projects', permission_classes=[IsAuthenticated])
    def fetch_projects(self, request):
        """Fetch projects for the current user's company."""
        try:
            company = self.requisition_utils._get_user_company()
            from project_management.models import Project
            projects = list(
                Project.objects.filter(
                    project_type__company=company
                ).order_by('project_name').values(
                    'project_code', 'project_name', 'short_name'
                )
            )
            return Response(projects, status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f'Error fetching projects: {flatten_error(e)}', exc_info=True)
            return Response(
                {'error': f'Error fetching projects. {flatten_error(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False, methods=['GET'], url_path='employees', permission_classes=[IsAuthenticated])
    def fetch_employees(self, request):
        """
        Fetch active employees for the current user's company.

        Search is on-demand and typo-tolerant so the whole employee list is
        never shipped to the client:
            - no `search`  → first ~25 employees by name (convenience default)
            - multi-token  → AND of icontains across name / employee_id
            - single token → icontains OR trigram word-similarity on name
                             (>= 0.3), ordered best-match-first
        Results are always capped.
        """
        try:
            from django.db.models import Q
            from django.contrib.postgres.search import TrigramWordSimilarity
            from snapshot.models import EmployeeModelSnapshot

            _FUZZY_THRESHOLD = 0.3
            _RESULT_LIMIT = 30
            _DEFAULT_LIMIT = 25

            company = self.requisition_utils._get_user_company()
            qs = EmployeeModelSnapshot.objects.filter(
                company_reference_id=company.reference_id,
                health='active',
            )

            search = (request.query_params.get('search') or '').strip()

            if not search:
                qs = qs.order_by('employee_full_name')[:_DEFAULT_LIMIT]
            else:
                tokens = search.split()
                if len(tokens) > 1:
                    # AND semantics — every token must appear in name or id.
                    for token in tokens:
                        qs = qs.filter(
                            Q(employee_full_name__icontains=token) |
                            Q(employee_id__icontains=token)
                        )
                    qs = qs.order_by('employee_full_name')[:_RESULT_LIMIT]
                else:
                    token = tokens[0]
                    qs = qs.annotate(
                        _name_sim=TrigramWordSimilarity(token, 'employee_full_name'),
                    ).filter(
                        Q(employee_full_name__icontains=token) |
                        Q(employee_id__icontains=token) |
                        Q(_name_sim__gte=_FUZZY_THRESHOLD)
                    ).order_by('-_name_sim', 'employee_full_name')[:_RESULT_LIMIT]

            employees = list(
                qs.values(
                    'employee_id',
                    'employee_full_name',
                    'employee_designation_title',
                    'employee_department_name',
                )
            )
            return Response(employees, status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f'Error fetching employees: {flatten_error(e)}', exc_info=True)
            return Response(
                {'error': f'Error fetching employees. {flatten_error(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        
    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False, methods=['GET'], url_path='budgeting-headers', permission_classes=[IsAuthenticated])
    def fetch_budgeting_headers(self, request):
        try:
            from project_management.budgeting_and_estimation.models import BOQBudgetingHeader

            boq_line_pk=request.query_params.get('boq_line_pk')
            qs = list(BOQBudgetingHeader.objects.filter(boq_header_line__pk=boq_line_pk).order_by('-created_at').values(
                'id','title','status'
            ))
            return qs

        except Exception as e:
            logger.error(f'Error fetching budgeting headers: {flatten_error(e)}', exc_info=True)
            return Response(
                {'error': f'Error fetching budgeting headers. {flatten_error(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        
    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False, methods=['GET'], url_path='budgeting-header-items', permission_classes=[IsAuthenticated])
    def fetch_budgeting_header_items(self, request):
        try:
            from project_management.budgeting_and_estimation.models import BOQBudgetingLine
            budgeting_header_pk = request.query_params.get('budgeting_header_pk')
            qs = list(BOQBudgetingLine.objects.filter(boq_budgeting_header__pk=budgeting_header_pk).order_by('-created_at').values(
                'id','version_id','boq_item'
            ))
            return qs
        except Exception as e:
            logger.error(f'Error fetching budgeting header items: {flatten_error(e)}', exc_info=True)
            return Response(
                {'error': f'Error fetching budgeting header items. {flatten_error(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False, methods=['GET'], url_path='items-by-type', permission_classes=[IsAuthenticated])
    def fetch_items_by_type_and_boq_line(self, request):
        """
        Return the selectable items for a requisition line, driven by item type.

        Query Parameters:
            - item_type          : BUDGETED_BOQ_ITEMS | GENERAL_ITEMS  (required)
            - boq_header_line_item: BOQHeaderLineItem id (required for BUDGETED_BOQ_ITEMS)

        Rules:
            BUDGETED_BOQ_ITEMS → every submitted/approved BOQBudgetingLine under the
                                 selected BOQ header line item; each carries budget
                                 stats + boq_budgeting_line_id for tracking.
            GENERAL_ITEMS      → all active inventory Items for the company, with no
                                 budget linkage (boq_budgeting_line_id = '').
        """
        try:
            item_type = request.query_params.get('item_type', '').upper().strip()
            boq_header_line_item = request.query_params.get('boq_header_line_item', '').strip()

            if not item_type:
                return Response(
                    {'error': "'item_type' query parameter is required."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            company = self.requisition_utils._get_user_company()
            from inventory_management.models import Item

            # ── Budgeted BOQ items → pick from the project's approved budget ────
            if item_type == 'BUDGETED_BOQ_ITEMS':
                if not boq_header_line_item:
                    return Response(
                        {'error': "'boq_header_line_item' is required for budgeted BOQ items."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

                from project_management.budgeting_and_estimation.models import BOQBudgetingLine

                boq_qs = BOQBudgetingLine.objects.filter(
                    boq_budgeting_header__boq_header_line__id=boq_header_line_item,
                    boq_budgeting_header__status__in=['submitted', 'approved'],
                ).select_related(
                    'boq_item',
                    'boq_item__sub_category',
                    'boq_item__sub_category__category',
                    'boq_item__base_uom',
                    'unit',
                )

                # Deduplicate by item — keep the first BOQ line per item
                seen, result = set(), []
                for line in boq_qs:
                    item = line.boq_item
                    iid = str(item.id)
                    if iid in seen:
                        continue
                    seen.add(iid)
                    d = _item_to_dict(item)
                    # `_item_to_dict` defaults base_uom to the item's own UOM, but a
                    # budgeted line may have been planned against a different unit
                    # (see BOQBudgetingLineCreateSerializer) — that's the unit a
                    # requisition against this budget should default to.
                    if line.unit:
                        d['base_uom'] = {
                            'id': str(line.unit.id),
                            'name': line.unit.name,
                            'symbol': line.unit.symbol,
                        }
                    d['boq_planned_quantity'] = float(line.planned_quantity)
                    d['boq_planned_rate'] = float(line.planned_rate)
                    d['boq_item_type'] = line.boq_item_type
                    d['boq_budgeting_line_id'] = line.id
                    try:
                        d['budget_stats'] = self.requisition_line_item_utils.get_line_item_budget_values(budget_line=line)
                    except Exception:
                        d['budget_stats'] = None
                    result.append(d)

                return Response(result, status=status.HTTP_200_OK)

            # ── General items → any active inventory item, no budget linkage ───
            elif item_type == 'GENERAL_ITEMS':
                items = Item.objects.filter(
                    company=company, is_active=True
                ).select_related(
                    'sub_category', 'sub_category__category', 'base_uom'
                ).order_by('name')
                return Response([_item_to_dict(i) for i in items], status=status.HTTP_200_OK)

            else:
                return Response(
                    {'error': f"Invalid item_type '{item_type}'. Use BUDGETED_BOQ_ITEMS or GENERAL_ITEMS."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        except Exception as e:
            logger.error(f'Error fetching items by type: {flatten_error(e)}', exc_info=True)
            return Response(
                {'error': f'Error fetching items. {flatten_error(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
    
    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False, methods=['GET'], url_path='budget-commitment-breakdown', permission_classes=[IsAuthenticated])
    def get_budget_commitment_breakdown(self, request):
        """
        Show how the committed quantity is split between APPROVED and SUBMITTED
        requisitions for a given (project_work, item) pair.

        Query Parameters:
            project_work_id  – ProjectWorks.project_work_id (required)
            item_id          – Item UUID (required)

        Response fields:
            approved_quantity             – total across APPROVED requisitions
            submitted_quantity            – total across SUBMITTED (pending) requisitions
            total_committed_quantity      – approved + submitted
            budget_quantity               – BOQ planned quantity (null if no budget line)
            remaining_quantity_on_budget  – budget_quantity - total_committed_quantity
            planned_rate                  – BOQ planned rate
            unit                          – unit symbol
            boq_budgeting_line_id         – UUID of matched BOQBudgetingLine
        """
        try:
            project_work_id = request.query_params.get('project_work_id', '').strip()
            item_id = request.query_params.get('item_id', '').strip()

            if not project_work_id or not item_id:
                return Response(
                    {'error': "'project_work_id' and 'item_id' query parameters are required."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            breakdown = self.requisition_line_item_utils.get_commitment_breakdown_for_item(
                project_work_id=project_work_id,
                item_id=item_id,
            )
            return Response(breakdown, status=status.HTTP_200_OK)

        except Exception as e:
            logger.error(f'Error fetching commitment breakdown: {flatten_error(e)}', exc_info=True)
            return Response(
                {'error': f'Error fetching commitment breakdown. {flatten_error(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-by-params', permission_classes=[IsAuthenticated])
    def fetch_requisitions_by_params(self, request):
        """
        Fetch requisitions and their details by cross-model query parameters.

        Query Parameters:
            item_id                  – inventory Item UUID
            project_code             – project code
            project_work_id          – ProjectWorks.project_work_id
            boq_header_line_item_id  – BOQHeaderLineItem UUID
            budgeting_line_item_id   – BOQBudgetingLine UUID
            status                   – comma-separated: DRAFT,SUBMITTED,APPROVED,REJECTED,RECIEVED
            priority                 – comma-separated: LOW,MEDIUM,HIGH,URGENT
            date_from / date_to      – YYYY-MM-DD (filters on created_at)
            order_status             – line item order status (comma-separated)
            receive_status           – line item receive status (comma-separated)
            include_line_items       – true/false; when true each result includes
                                       only the line items that matched the filter

        All filters are optional and ANDed together.
        Results are paginated (page / page_size).
        """
        try:
            params = request.query_params

            requisitions_qs = self.requisition_utils.fetch_requisitions_by_params(params)
            line_items_qs = self.requisition_utils.get_line_items_for_params(requisitions_qs, params)

            paginator = CustomPageNumberPagination()
            page = paginator.paginate_queryset(line_items_qs, request)

            return paginator.get_paginated_response(LineItemSlimSerializer(page, many=True).data)

        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f'Error fetching requisitions by params: {flatten_error(e)}', exc_info=True)
            return Response(
                {'error': f'Error fetching requisitions by params. {flatten_error(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False, methods=['GET'], url_path='item-history-summary', permission_classes=[IsAuthenticated])
    def item_history_summary(self, request):
        """
        Aggregated summary + filter facets for the Item Requisition History view.

        Accepts the same query params as `fetch-by-params`. Summary totals respect
        all applied filters; facet lists are scoped to item_id + project_code so the
        drill-down dropdowns always expose every context the item appears in.

        Response: { "summary": {...}, "facets": {...} }
        """
        try:
            data = self.requisition_utils.get_item_history_summary(request.query_params)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f'Error building item history summary: {flatten_error(e)}', exc_info=True)
            return Response(
                {'error': f'Error building item history summary. {flatten_error(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False, methods=['GET'], url_path='budget-stats-for-item', permission_classes=[IsAuthenticated])
    def get_budget_stats_for_item(self, request):
        """
        Return the five key budget variables for a specific (project_work, item)
        pair before creating a RequisitionLineItem.

        Query Parameters:
            project_work_id  – ProjectWorks.project_work_id (required)
            item_id          – Item UUID (required)

        Response fields:
            budget_quantity               – BOQ planned quantity for the item
            total_committed_quantity      – sum of SUBMITTED + APPROVED req. quantities
            approved_quantity             – APPROVED req. quantities only
            submitted_quantity            – SUBMITTED (pending) req. quantities
            remaining_quantity_on_budget  – budget_quantity - total_committed_quantity
            planned_rate                  – BOQ planned rate
            unit                          – unit symbol
            boq_budgeting_line_id         – UUID of the matched BOQBudgetingLine
        """
        try:
            project_work_id = request.query_params.get('project_work_id', '').strip()
            item_id = request.query_params.get('item_id', '').strip()

            if not project_work_id or not item_id:
                return Response(
                    {'error': "'project_work_id' and 'item_id' query parameters are required."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            stats = self.requisition_line_item_utils.get_budget_stats_for_item(
                project_work_id=project_work_id,
                item_id=item_id,
            )

            if stats is None:
                return Response(
                    {'budget_stats': None, 'message': 'No approved budget line found for this item.'},
                    status=status.HTTP_200_OK,
                )

            return Response({'budget_stats': stats}, status=status.HTTP_200_OK)

        except Exception as e:
            logger.error(f'Error fetching budget stats for item: {flatten_error(e)}', exc_info=True)
            return Response(
                {'error': f'Error fetching budget stats. {flatten_error(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

