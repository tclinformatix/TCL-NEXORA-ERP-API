from django.db.models import Q, FloatField, Value
from django.db.models.functions import Greatest, Coalesce
from django.contrib.postgres.search import TrigramWordSimilarity
from django.utils.dateparse import parse_datetime, parse_date
from datetime import datetime, timedelta, time
from django.utils import timezone
from django.utils.timezone import make_aware
from django.utils.dateparse import parse_datetime

import logging

logger = logging.getLogger(__name__)


def _parse_to_date(value):
    """
    Accept either a plain date string (YYYY-MM-DD) or a full ISO 8601
    datetime string (e.g. 2026-05-18T15:54:00.000+06:00) and return
    a date object.  Raises ValueError if neither format is recognised.
    """
    dt = parse_datetime(value)
    if dt is not None:
        return dt.date()
    d = parse_date(value)
    if d is not None:
        return d
    raise ValueError(f"Unrecognised date format: {value!r}")

# ── Fuzzy search configuration ────────────────────────────────────────────────
# Minimum trigram similarity score (0.0–1.0) used only in single-token mode.
# 0.3 keeps fuzzy results focused — catches one-character typos without
# surfacing unrelated records.
_FUZZY_THRESHOLD = 0.3


class RequisitionFilter:
    """
    Dynamic filter class for Requisition queryset.

    Supported filters:
        - project: Filter by project code
        - cost_center: Filter by cost center ID
        - status: Filter by requisition status (comma-separated for multiple)
        - priority: Filter by priority (comma-separated for multiple)
        - from_store: Filter by source warehouse ID
        - to_store: Filter by destination warehouse ID
        - requested_by: Filter by requester employee ID
        - created_by: Filter by creator employee ID
        - search: Fuzzy search on requisition_no and description (pg_trgm),
                  plus icontains on requisition_no, description,
                  project_name, and requisition item name.
        - date_from: Filter by created_at >= date
        - date_to: Filter by created_at <= date
        - required_by_from: Filter by required_by_date >= date
        - required_by_to: Filter by required_by_date <= date
        - raised_for_po: Filter by raised_for_purchase_order flag
        - approval_date_from: Filter by requisition_approval_date >= date
        - approval_date_to: Filter by requisition_approval_date <= date

    After apply_filters(), check self.fuzzy_search_applied to know whether
    the queryset carries a _relevance annotation suitable for ordering.
    """

    def __init__(self, queryset, params):
        self.queryset = queryset
        self.params = params
        # True when _apply_fuzzy_search annotated the queryset with _relevance.
        self.fuzzy_search_applied = False

    def apply_filters(self):
        """Apply all filters and return filtered queryset"""
        
        # Project filter
        if self.params.get('project'):
            self.queryset = self.queryset.filter(project__project_code=self.params['project'])
        
        # Cost center filter
        if self.params.get('cost_center'):
            self.queryset = self.queryset.filter(cost_center__id=self.params['cost_center'])
        
        # Status filter (supports multiple comma-separated values)
        if self.params.get('status'):
            statuses = [s.strip().upper() for s in self.params['status'].split(',')]
            self.queryset = self.queryset.filter(requisition_status__in=statuses)
        
        # Priority filter (supports multiple comma-separated values)
        if self.params.get('priority'):
            priorities = [p.strip().upper() for p in self.params['priority'].split(',')]
            self.queryset = self.queryset.filter(priority__in=priorities)
        
        # Warehouse filters
        if self.params.get('from_store'):
            self.queryset = self.queryset.filter(from_store__id=self.params['from_store'])
        
        if self.params.get('to_store'):
            self.queryset = self.queryset.filter(to_store__id=self.params['to_store'])
        
        # Employee filters
        if self.params.get('requested_by'):
            self.queryset = self.queryset.filter(requested_by__employee_id=self.params['requested_by'])
        
        if self.params.get('created_by'):
            self.queryset = self.queryset.filter(created_by__employee_id=self.params['created_by'])
        
        # Search filter — fuzzy on requisition_no / description, exact on the rest
        if self.params.get('search'):
            search_term = self.params['search'].strip()
            if search_term:
                self._apply_fuzzy_search(search_term)
        
        # Date range filters for created_at
        # Use explicit timezone-aware datetime ranges instead of __date lookup.
        # The __date lookup requires PostgreSQL timezone data for TIME_ZONE
        # conversion (Asia/Dhaka), which can silently return empty results if
        # that data is unavailable. make_aware() uses Django's TIME_ZONE setting
        # to produce correct UTC-equivalent boundaries.
        if self.params.get('date_from'):
            try:
                date_from = datetime.strptime(self.params['date_from'], '%Y-%m-%d').date()
                self.queryset = self.queryset.filter(
                    created_at__gte=make_aware(datetime.combine(date_from, time.min))
                )
            except ValueError:
                logger.warning(f"Invalid date_from format: {self.params['date_from']}")

        if self.params.get('date_to'):
            try:
                date_to = datetime.strptime(self.params['date_to'], '%Y-%m-%d').date()
                self.queryset = self.queryset.filter(
                    created_at__lte=make_aware(datetime.combine(date_to, time.max))
                )
            except ValueError:
                logger.warning(f"Invalid date_to format: {self.params['date_to']}")
        
        # Date range filters for required_by_date
        if self.params.get('required_by_from'):
            try:
                req_from = datetime.strptime(self.params['required_by_from'], '%Y-%m-%d')
                self.queryset = self.queryset.filter(required_by_date__gte=req_from.date())
            except ValueError:
                logger.warning(f"Invalid required_by_from format: {self.params['required_by_from']}")
        
        if self.params.get('required_by_to'):
            try:
                req_to = datetime.strptime(self.params['required_by_to'], '%Y-%m-%d')
                self.queryset = self.queryset.filter(required_by_date__lte=req_to.date())
            except ValueError:
                logger.warning(f"Invalid required_by_to format: {self.params['required_by_to']}")
        
        # Date range filters for requisition_approval_date
        if self.params.get('approval_date_from'):
            try:
                parsed = parse_datetime(self.params['approval_date_from'])
                if parsed is None:
                    raise ValueError
                self.queryset = self.queryset.filter(
                    requisition_approval_date__gte=make_aware(datetime.combine(parsed.date(), time.min))
                )
            except ValueError:
                logger.warning(f"Invalid approval_date_from format: {self.params['approval_date_from']}")

        if self.params.get('approval_date_to'):
            try:
                parsed = parse_datetime(self.params['approval_date_to'])
                if parsed is None:
                    raise ValueError
                self.queryset = self.queryset.filter(
                    requisition_approval_date__lte=make_aware(datetime.combine(parsed.date(), time.max))
                )
            except ValueError:
                logger.warning(f"Invalid approval_date_to format: {self.params['approval_date_to']}")

        # Purchase order flag filter
        if self.params.get('raised_for_po') is not None:
            raised_for_po = self.params['raised_for_po'].lower() in ('true', '1', 'yes')
            self.queryset = self.queryset.filter(raised_for_purchase_order=raised_for_po)

        return self.queryset

    def _apply_fuzzy_search(self, search_term):
        """
        Two-mode search strategy selected by whether the query has whitespace.

        ── Multi-token mode (query contains spaces) ─────────────────────────
        Split on whitespace and apply AND semantics: every token must appear
        in at least one searchable field via icontains.

        Example: "JLB 333"
          → token "JLB"  must match requisition_no / description / project / item name
          → token "333"  must match requisition_no / description / project / item name
          → result: only records that contain BOTH parts are returned.

        This is intentionally strict so structured searches on requisition
        numbers do not produce false positives.  Default chronological
        ordering is preserved (no relevance annotation needed).

        ── Single-token mode (no spaces) ────────────────────────────────────
        icontains on requisition_no / description / project_name / item name,
        plus TrigramWordSimilarity on requisition_no for one-character typo
        tolerance in project codes (e.g. JLP → JLB ≈ 0.50).
        TrigramWordSimilarity on description is annotated only for ordering.
        Results are annotated with _relevance and ordered best-match-first.

        Item name is matched through the line_items reverse relation, so both
        modes finish with .distinct() to collapse the row-per-line-item
        duplication the join introduces.
        """
        tokens = search_term.split()

        if len(tokens) > 1:
            # AND semantics — chain .filter() calls so each narrows the set.
            for token in tokens:
                self.queryset = self.queryset.filter(
                    Q(requisition_no__icontains=token) |
                    Q(description__icontains=token) |
                    Q(project__project_code__icontains=token) |
                    Q(line_items__requisition_item__name__icontains=token)
                )
            self.queryset = self.queryset.distinct()
            # fuzzy_search_applied stays False → caller uses default ordering.

        else:
            # Single token: icontains + word-level trigram for typo tolerance.
            # TrigramWordSimilarity compares the token against each word segment
            # of the req number (words split on hyphens by pg_trgm), giving a
            # meaningful score for short codes:
            #   word_similarity('JLP', 'JLB-GREQ-260331-333') ≈ 0.50  ✓
            #   word_similarity('AWT', 'ST2-GREQ-260224-1')   = 0.00  ✓
            token = tokens[0]

            exact_match = self.queryset.filter(requisition_no__iexact=token)
            if exact_match.exists():
                self.queryset = exact_match
                return

            self.queryset = self.queryset.annotate(
                _req_no_sim=TrigramWordSimilarity(token, 'requisition_no'),
                _desc_word_sim=TrigramWordSimilarity(
                    token,
                    Coalesce('description', Value('')),
                ),
            ).filter(
                Q(requisition_no__icontains=token) |
                Q(description__icontains=token) |
                Q(project__project_code__icontains=token) |
                Q(line_items__requisition_item__name__icontains=token) |
                Q(_req_no_sim__gte=_FUZZY_THRESHOLD)
            ).annotate(
                _relevance=Greatest(
                    '_req_no_sim',
                    '_desc_word_sim',
                    output_field=FloatField(),
                )
            ).distinct()

            self.fuzzy_search_applied = True


class RequisitionLineItemFilter:
    """
    Dynamic filter class for RequisitionLineItem queryset.
    
    Supported filters:
        - requisition: Filter by requisition ID
        - item: Filter by item ID
        - item_type: Filter by item type (comma-separated for multiple)
        - order_status: Filter by order status
        - receive_status: Filter by receive status
        - issue_status: Filter by store-issue (consumption) status
        - transfer_status: Filter by store-transfer (delivery) status
        - project_work: Filter by project work ID
        - search: Search in item name, specification, remarks
    """

    def __init__(self, queryset, params):
        self.queryset = queryset
        self.params = params

    def apply_filters(self):
        """Apply all filters and return filtered queryset"""
        
        # Requisition filter
        if self.params.get('requisition'):
            self.queryset = self.queryset.filter(requisition__id=self.params['requisition'])
        
        # Item filter
        if self.params.get('item'):
            self.queryset = self.queryset.filter(requisition_item__id=self.params['item'])
        
        # Item type filter (supports multiple)
        if self.params.get('item_type'):
            item_types = [t.strip().upper() for t in self.params['item_type'].split(',')]
            self.queryset = self.queryset.filter(requisition_item_type__in=item_types)
        
        # Order status filter
        if self.params.get('order_status'):
            order_statuses = [s.strip().upper() for s in self.params['order_status'].split(',')]
            self.queryset = self.queryset.filter(order_status__in=order_statuses)
        
        # Receive status filter
        if self.params.get('receive_status'):
            receive_statuses = [s.strip().upper() for s in self.params['receive_status'].split(',')]
            self.queryset = self.queryset.filter(receive_status__in=receive_statuses)

        # Store-issue (consumption) status filter
        if self.params.get('issue_status'):
            issue_statuses = [s.strip().upper() for s in self.params['issue_status'].split(',')]
            self.queryset = self.queryset.filter(issue_status__in=issue_statuses)

        # Store-transfer (delivery) status filter
        if self.params.get('transfer_status'):
            transfer_statuses = [s.strip().upper() for s in self.params['transfer_status'].split(',')]
            self.queryset = self.queryset.filter(transfer_status__in=transfer_statuses)

        # Project work filter
        if self.params.get('project_work'):
            self.queryset = self.queryset.filter(project_work__project_work_id=self.params['project_work'])
        
        # Search filter
        if self.params.get('search'):
            search_term = self.params['search']
            self.queryset = self.queryset.filter(
                Q(requisition_item__name__icontains=search_term) |
                Q(specification__icontains=search_term) |
                Q(requisition_remarks__icontains=search_term)
            )
        
        return self.queryset


class AnalyticsFilter:
    """
    Filter class for analytics queries.
    
    Supports:
        - Company-wide or project-specific analytics
        - Date range filtering
        - Multiple project selection
    """

    def __init__(self, params):
        self.params = params

    def get_date_range(self):
        """Get date range from params or default to last 30 days"""
        date_from = None
        date_to = None
        
        if self.params.get('date_from'):
            try:
                date_from = datetime.strptime(self.params['date_from'], '%Y-%m-%d')
            except ValueError:
                date_from = timezone.now() - timedelta(days=30)
        else:
            date_from = timezone.now() - timedelta(days=30)
        
        if self.params.get('date_to'):
            try:
                date_to = datetime.strptime(self.params['date_to'], '%Y-%m-%d')
            except ValueError:
                date_to = timezone.now()
        else:
            date_to = timezone.now()
        
        return date_from, date_to

    def get_project_filter(self):
        """Get project codes for filtering (supports multiple)"""
        if self.params.get('projects'):
            return [p.strip() for p in self.params['projects'].split(',')]
        elif self.params.get('project'):
            return [self.params['project']]
        return None

    def get_grouping(self):
        """Get grouping preference (daily, weekly, monthly)"""
        return self.params.get('group_by', 'monthly')