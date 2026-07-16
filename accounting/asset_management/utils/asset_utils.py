"""
Asset Accounting Utilities
==========================
Thin service layer between views and models.

AssetCategoryGLConfigUtils  – CRUD for GL account mappings per category
DepreciationBookUtils        – Depreciation books + schedules for a given asset

Asset and AssetCategory CRUD lives in the asset_management app (not here).
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

import logging

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Internal helper: resolve company from request
# ─────────────────────────────────────────────────────────────────────────────

def _get_company(request):
    from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
    company = UserAccessServiceUtils(request).get_user_company()[0]
    if not company:
        raise ValidationError("User company not found.")
    return company


# ─────────────────────────────────────────────────────────────────────────────
# AssetCategoryGLConfigUtils
# ─────────────────────────────────────────────────────────────────────────────

class AssetCategoryGLConfigUtils:
    """
    Manage GL account mappings for asset_management.AssetCategory instances.
    One GL config per category — created here, category itself managed in
    the asset_management app.
    """

    def __init__(self, request):
        from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
        self.request = request
        # Honor the company selector (?company=/company_uuid=/company_id= or body),
        # falling back to the user's own company. Enables the accounting-configuration
        # hub to manage asset GL configs for the selected company (not just the session one).
        self.company = UserAccessServiceUtils(request).get_scoped_company()

    def fetch_configs(self, filters: dict = None):
        from accounting.asset_management.models import AssetCategoryGLConfig
        from accounting.asset_management.serializers.asset_category_serializers import AssetCategoryGLConfigListSerializer

        qs = AssetCategoryGLConfig.objects.filter(
            category__company=self.company
        ).select_related(
            'category',
            'asset_account', 'accumulated_depreciation_account',
            'depreciation_expense_account',
        )
        if filters and filters.get('search'):
            from django.db.models import Q
            qs = qs.filter(
                Q(category__name__icontains=filters['search']) |
                Q(category__code_prefix__icontains=filters['search'])
            )

        return AssetCategoryGLConfigListSerializer(qs.order_by('category__name'), many=True).data

    def get_config(self, config_id: str):
        from accounting.asset_management.models import AssetCategoryGLConfig
        from accounting.asset_management.serializers.asset_category_serializers import AssetCategoryGLConfigDetailSerializer

        try:
            cfg = AssetCategoryGLConfig.objects.select_related(
                'category',
                'asset_account', 'accumulated_depreciation_account',
                'depreciation_expense_account', 'impairment_loss_account',
                'gain_on_disposal_account', 'loss_on_disposal_account',
                'revaluation_surplus_account',
            ).get(id=config_id, category__company=self.company)
            return AssetCategoryGLConfigDetailSerializer(cfg).data
        except AssetCategoryGLConfig.DoesNotExist:
            raise ValidationError(f"GL config {config_id} not found.")

    def get_config_for_category(self, category_id: str):
        from accounting.asset_management.models import AssetCategoryGLConfig
        from accounting.asset_management.serializers.asset_category_serializers import AssetCategoryGLConfigDetailSerializer

        try:
            cfg = AssetCategoryGLConfig.objects.select_related(
                'category',
                'asset_account', 'accumulated_depreciation_account',
                'depreciation_expense_account', 'impairment_loss_account',
                'gain_on_disposal_account', 'loss_on_disposal_account',
                'revaluation_surplus_account',
            ).get(category_id=category_id, category__company=self.company)
            return AssetCategoryGLConfigDetailSerializer(cfg).data
        except AssetCategoryGLConfig.DoesNotExist:
            raise ValidationError(f"No GL config found for category {category_id}.")

    @transaction.atomic
    def create_config(self, payload: dict):
        from accounting.asset_management.serializers.asset_category_serializers import (
            AssetCategoryGLConfigCreateSerializer, AssetCategoryGLConfigDetailSerializer,
        )
        ser = AssetCategoryGLConfigCreateSerializer(
            data=payload, context={'company': self.company}
        )
        ser.is_valid(raise_exception=True)
        cfg = ser.save()
        return AssetCategoryGLConfigDetailSerializer(cfg).data

    @transaction.atomic
    def update_config(self, config_id: str, payload: dict):
        from accounting.asset_management.models import AssetCategoryGLConfig
        from accounting.asset_management.serializers.asset_category_serializers import (
            AssetCategoryGLConfigUpdateSerializer, AssetCategoryGLConfigDetailSerializer,
        )
        try:
            cfg = AssetCategoryGLConfig.objects.get(
                id=config_id, category__company=self.company
            )
        except AssetCategoryGLConfig.DoesNotExist:
            raise ValidationError(f"GL config {config_id} not found.")

        ser = AssetCategoryGLConfigUpdateSerializer(cfg, data=payload, partial=True)
        ser.is_valid(raise_exception=True)
        cfg = ser.save()
        return AssetCategoryGLConfigDetailSerializer(cfg).data


# ─────────────────────────────────────────────────────────────────────────────
# DepreciationBookUtils
# ─────────────────────────────────────────────────────────────────────────────

class DepreciationBookUtils:

    def __init__(self, request):
        self.request = request
        self.company = _get_company(request)

    def _get_asset(self, asset_id: str):
        from asset_management.models import Asset
        try:
            return Asset.objects.select_related('category').get(
                id=asset_id, company=self.company
            )
        except Asset.DoesNotExist:
            raise ValidationError(f"Asset {asset_id} not found.")

    def _get_book(self, book_id: str):
        from accounting.asset_management.models import AssetDepreciationBook
        try:
            return AssetDepreciationBook.objects.select_related(
                'asset__company', 'asset__category',
            ).get(id=book_id, asset__company=self.company)
        except AssetDepreciationBook.DoesNotExist:
            raise ValidationError(f"Depreciation book {book_id} not found.")

    def fetch_books(self, asset_id: str):
        from accounting.asset_management.models import AssetDepreciationBook
        from accounting.asset_management.serializers.depreciation_serializers import AssetDepreciationBookListSerializer

        asset = self._get_asset(asset_id)
        qs = AssetDepreciationBook.objects.filter(asset=asset).order_by('book_type', 'book_name')
        return AssetDepreciationBookListSerializer(qs, many=True).data

    @transaction.atomic
    def create_book(self, asset_id: str, payload: dict):
        from accounting.asset_management.serializers.depreciation_serializers import (
            AssetDepreciationBookCreateSerializer, AssetDepreciationBookDetailSerializer,
        )
        asset = self._get_asset(asset_id)

        if not asset.category.default_is_depreciable:
            raise ValidationError(
                f"Asset category '{asset.category.name}' is marked non-depreciable."
            )

        ser = AssetDepreciationBookCreateSerializer(data=payload, context={'asset': asset})
        ser.is_valid(raise_exception=True)
        book = ser.save(asset=asset)
        return AssetDepreciationBookDetailSerializer(book).data

    @transaction.atomic
    def generate_schedule(self, book_id: str):
        from accounting.asset_management.utils.schedule_generator import DepreciationScheduleGenerator

        book = self._get_book(book_id)
        if not book.asset.category.default_is_depreciable:
            raise ValidationError("Asset category is non-depreciable.")

        gen  = DepreciationScheduleGenerator(book)
        rows = gen.generate()
        return {
            'message':       f"Schedule generated with {len(rows)} period(s).",
            'total_periods': len(rows),
            'end_date':      str(rows[-1].period_end_date) if rows else None,
        }

    def get_schedule(self, book_id: str):
        from accounting.asset_management.models import AssetDepreciationSchedule
        from accounting.asset_management.serializers.depreciation_serializers import AssetDepreciationScheduleSerializer

        book  = self._get_book(book_id)
        lines = AssetDepreciationSchedule.objects.filter(book=book).order_by('sequence_no')
        return AssetDepreciationScheduleSerializer(lines, many=True).data

    @transaction.atomic
    def post_period(self, book_id: str, payload: dict, posted_by_name: str = 'System'):
        """Post a single schedule line identified by sequence_no."""
        from accounting.asset_management.models import AssetDepreciationSchedule
        from accounting.asset_management.utils.posting_service import AssetDepreciationPostingService
        from accounting.models import FiscalPeriod, Journal

        book     = self._get_book(book_id)
        seq_no   = payload.get('sequence_no')
        period   = FiscalPeriod.objects.get(id=payload['period_id'])
        journal  = Journal.objects.get(id=payload['journal_id'])

        if seq_no:
            line = AssetDepreciationSchedule.objects.get(book=book, sequence_no=seq_no)
            svc  = AssetDepreciationPostingService(journal)
            entry = svc.post_single_line(line, period, posted_by_name)
            return {'message': 'Posted.', 'journal_entry_id': str(entry.id)}

        # Batch: all due lines for the period
        svc    = AssetDepreciationPostingService(journal)
        result = svc.post_for_period(period, posted_by_name)
        return result

    def get_book_detail(self, book_id: str):
        from accounting.asset_management.serializers.depreciation_serializers import AssetDepreciationBookDetailSerializer
        book = self._get_book(book_id)
        return AssetDepreciationBookDetailSerializer(book).data
