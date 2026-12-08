import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError

from authentication.permissions import IsAuthenticated
from asset_management.models import Asset
from accounting.asset_management.models import AssetDepreciationBook
from permission_manager.decorators import require_hrm_permission

from system_manager.utils.company_scope import company_accessible, user_companies

logger = logging.getLogger(__name__)


def _flatten(e):
    if hasattr(e, 'message_dict'):
        return ' | '.join(
            f"{f}: {'; '.join(str(m) for m in msgs)}"
            for f, msgs in e.message_dict.items()
        )
    if hasattr(e, 'messages'):
        return ' '.join(str(m) for m in e.messages)
    return str(e)


def _get_asset(asset_id, companies):
    try:
        return Asset.objects.select_related('category').get(
            id=asset_id, company__in=companies
        )
    except Asset.DoesNotExist:
        raise DjangoValidationError(f"Asset {asset_id} not found.")


def _get_book(book_id, companies):
    try:
        return AssetDepreciationBook.objects.select_related('asset__category', 'asset__company').get(
            id=book_id, asset__company__in=companies
        )
    except AssetDepreciationBook.DoesNotExist:
        raise DjangoValidationError(f"Depreciation book {book_id} not found.")


def _get_period(period_id):
    from accounting.models import FiscalPeriod
    try:
        return FiscalPeriod.objects.get(id=period_id)
    except FiscalPeriod.DoesNotExist:
        raise DjangoValidationError(f"Fiscal period {period_id} not found.")


def _get_journal(journal_id):
    from accounting.models import Journal
    try:
        return Journal.objects.get(id=journal_id)
    except Journal.DoesNotExist:
        raise DjangoValidationError(f"Journal {journal_id} not found.")


class AssetEventViewSet(viewsets.ViewSet):
    """
    Handles all asset lifecycle event endpoints.
    All POST endpoints require asset_id in the request body unless noted.
    """

    # ─── Acquisition ──────────────────────────────────────────────────────────

    @require_hrm_permission('accounting-configuration', 'create')
    @action(detail=False, methods=['POST'], url_path='record-acquisition', permission_classes=[IsAuthenticated])
    def record_acquisition(self, request):
        """
        Record asset acquisition.
        Body: {asset_id, period_id, journal_id, acquisition_date, purchase_price,
               freight_cost?, installation_cost?, other_cost?,
               credit_account_id?, invoice_number?, invoice_date?, notes?,
               vendor_subsidiary_entity_id?}
        """
        try:
            companies  = user_companies(request)
            payload  = request.data.copy()
            asset    = _get_asset(payload.pop('asset_id'), companies)
            period   = _get_period(payload.pop('period_id'))
            journal  = _get_journal(payload.pop('journal_id'))

            from accounting.asset_management.utils.event_utils import AssetAcquisitionService
            from accounting.asset_management.serializers.event_serializers import AssetAcquisitionSerializer

            acq = AssetAcquisitionService(journal).record(asset, payload, period)
            return Response(AssetAcquisitionSerializer(acq).data, status=STATUS.HTTP_201_CREATED)

        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error("Error recording acquisition", exc_info=True)
            return Response({'error': 'Error recording asset acquisition'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=True, methods=['GET'], url_path='get-acquisition', permission_classes=[IsAuthenticated])
    def get_acquisition(self, request, pk=None):
        try:
            companies = user_companies(request)
            asset   = _get_asset(pk, companies)
            from accounting.asset_management.serializers.event_serializers import AssetAcquisitionSerializer
            if not hasattr(asset, 'accounting_acquisition'):
                return Response({'detail': 'No acquisition record found.'}, status=STATUS.HTTP_404_NOT_FOUND)
            return Response(AssetAcquisitionSerializer(asset.accounting_acquisition).data)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception:
            logger.error(f"Error fetching acquisition for asset {pk}", exc_info=True)
            return Response({'error': 'Error fetching acquisition'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ─── Disposal ─────────────────────────────────────────────────────────────

    @require_hrm_permission('accounting-configuration', 'create')
    @action(detail=False, methods=['POST'], url_path='record-disposal', permission_classes=[IsAuthenticated])
    def record_disposal(self, request):
        """
        Body: {asset_id, period_id, journal_id, disposal_date, disposal_type,
               proceeds?, proceeds_account_id?, notes?, buyer_subsidiary_entity_id?}
        """
        try:
            companies = user_companies(request)
            payload = request.data.copy()
            asset   = _get_asset(payload.pop('asset_id'), companies)
            period  = _get_period(payload.pop('period_id'))
            journal = _get_journal(payload.pop('journal_id'))

            from accounting.asset_management.utils.event_utils import AssetDisposalService
            from accounting.asset_management.serializers.event_serializers import AssetDisposalSerializer

            disposal = AssetDisposalService(journal).record(asset, payload, period)
            return Response(AssetDisposalSerializer(disposal).data, status=STATUS.HTTP_201_CREATED)

        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error("Error recording disposal", exc_info=True)
            return Response({'error': 'Error recording asset disposal'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=True, methods=['GET'], url_path='get-disposal', permission_classes=[IsAuthenticated])
    def get_disposal(self, request, pk=None):
        try:
            companies = user_companies(request)
            asset   = _get_asset(pk, companies)
            from accounting.asset_management.serializers.event_serializers import AssetDisposalSerializer
            if not hasattr(asset, 'accounting_disposal'):
                return Response({'detail': 'No disposal record found.'}, status=STATUS.HTTP_404_NOT_FOUND)
            return Response(AssetDisposalSerializer(asset.accounting_disposal).data)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception:
            logger.error(f"Error fetching disposal for asset {pk}", exc_info=True)
            return Response({'error': 'Error fetching disposal'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ─── Revaluation ──────────────────────────────────────────────────────────

    @require_hrm_permission('accounting-configuration', 'create')
    @action(detail=False, methods=['POST'], url_path='record-revaluation', permission_classes=[IsAuthenticated])
    def record_revaluation(self, request):
        """
        Body: {asset_id, book_id, period_id, journal_id,
               revaluation_date, new_gross_value, reason}
        """
        try:
            companies = user_companies(request)
            payload = request.data.copy()
            asset   = _get_asset(payload.pop('asset_id'), companies)
            book    = _get_book(payload.pop('book_id'), companies)
            period  = _get_period(payload.pop('period_id'))
            journal = _get_journal(payload.pop('journal_id'))

            from accounting.asset_management.utils.event_utils import AssetRevaluationService
            from accounting.asset_management.serializers.event_serializers import AssetRevaluationSerializer

            reval = AssetRevaluationService(journal).record(asset, book, payload, period)
            return Response(AssetRevaluationSerializer(reval).data, status=STATUS.HTTP_201_CREATED)

        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error("Error recording revaluation", exc_info=True)
            return Response({'error': 'Error recording asset revaluation'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=True, methods=['GET'], url_path='get-revaluations', permission_classes=[IsAuthenticated])
    def get_revaluations(self, request, pk=None):
        try:
            companies = user_companies(request)
            asset   = _get_asset(pk, companies)
            from accounting.asset_management.serializers.event_serializers import AssetRevaluationSerializer
            return Response(AssetRevaluationSerializer(asset.accounting_revaluations.all(), many=True).data)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception:
            logger.error(f"Error fetching revaluations for asset {pk}", exc_info=True)
            return Response({'error': 'Error fetching revaluations'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ─── Impairment ───────────────────────────────────────────────────────────

    @require_hrm_permission('accounting-configuration', 'create')
    @action(detail=False, methods=['POST'], url_path='record-impairment', permission_classes=[IsAuthenticated])
    def record_impairment(self, request):
        """
        Body: {asset_id, book_id, period_id, journal_id,
               impairment_date, recoverable_amount, reason}
        """
        try:
            companies = user_companies(request)
            payload = request.data.copy()
            asset   = _get_asset(payload.pop('asset_id'), companies)
            book    = _get_book(payload.pop('book_id'), companies)
            period  = _get_period(payload.pop('period_id'))
            journal = _get_journal(payload.pop('journal_id'))

            from accounting.asset_management.utils.event_utils import AssetImpairmentService
            from accounting.asset_management.serializers.event_serializers import AssetImpairmentSerializer

            imp = AssetImpairmentService(journal).record(asset, book, payload, period)
            return Response(AssetImpairmentSerializer(imp).data, status=STATUS.HTTP_201_CREATED)

        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error("Error recording impairment", exc_info=True)
            return Response({'error': 'Error recording asset impairment'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=True, methods=['GET'], url_path='get-impairments', permission_classes=[IsAuthenticated])
    def get_impairments(self, request, pk=None):
        try:
            companies = user_companies(request)
            asset   = _get_asset(pk, companies)
            from accounting.asset_management.serializers.event_serializers import AssetImpairmentSerializer
            return Response(AssetImpairmentSerializer(asset.accounting_impairments.all(), many=True).data)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception:
            logger.error(f"Error fetching impairments for asset {pk}", exc_info=True)
            return Response({'error': 'Error fetching impairments'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ─── Transfer ─────────────────────────────────────────────────────────────

    @require_hrm_permission('accounting-configuration', 'create')
    @action(detail=False, methods=['POST'], url_path='record-transfer', permission_classes=[IsAuthenticated])
    def record_transfer(self, request):
        """
        Body: {asset_id, transfer_date,
               from_location?, to_location?,
               from_department?, to_department?,
               from_custodian_name?, to_custodian_name?, notes?}
        """
        try:
            companies = user_companies(request)
            payload = request.data.copy()
            asset   = _get_asset(payload.pop('asset_id'), companies)

            from accounting.asset_management.utils.event_utils import AssetTransferService
            from accounting.asset_management.serializers.event_serializers import AssetTransferSerializer

            transfer = AssetTransferService().record(asset, payload)
            return Response(AssetTransferSerializer(transfer).data, status=STATUS.HTTP_201_CREATED)

        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error("Error recording transfer", exc_info=True)
            return Response({'error': 'Error recording asset transfer'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=True, methods=['GET'], url_path='get-transfers', permission_classes=[IsAuthenticated])
    def get_transfers(self, request, pk=None):
        try:
            companies = user_companies(request)
            asset   = _get_asset(pk, companies)
            from accounting.asset_management.serializers.event_serializers import AssetTransferSerializer
            return Response(AssetTransferSerializer(asset.accounting_transfers.order_by('-transfer_date'), many=True).data)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception:
            logger.error(f"Error fetching transfers for asset {pk}", exc_info=True)
            return Response({'error': 'Error fetching transfers'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ─── Depreciation revision ────────────────────────────────────────────────

    @require_hrm_permission('accounting-configuration', 'create')
    @action(detail=False, methods=['POST'], url_path='record-revision', permission_classes=[IsAuthenticated])
    def record_revision(self, request):
        """
        Body: {book_id, revision_date, revision_type, new_value,
               effective_from_period_id, reason, notes?}
        """
        try:
            companies = user_companies(request)
            payload = request.data.copy()
            book    = _get_book(payload.pop('book_id'), companies)

            from accounting.asset_management.utils.event_utils import AssetDepreciationRevisionService
            from accounting.asset_management.serializers.depreciation_serializers import AssetDepreciationRevisionSerializer

            revision = AssetDepreciationRevisionService().record(book, payload)
            return Response(AssetDepreciationRevisionSerializer(revision).data, status=STATUS.HTTP_201_CREATED)

        except (ValidationError, DjangoValidationError, ValueError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error("Error recording depreciation revision", exc_info=True)
            return Response({'error': 'Error recording depreciation revision'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=True, methods=['GET'], url_path='get-revisions', permission_classes=[IsAuthenticated])
    def get_revisions(self, request, pk=None):
        """pk is book_id here."""
        try:
            companies = user_companies(request)
            book    = _get_book(pk, companies)
            from accounting.asset_management.serializers.depreciation_serializers import AssetDepreciationRevisionSerializer
            return Response(AssetDepreciationRevisionSerializer(book.revisions.all(), many=True).data)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception:
            logger.error(f"Error fetching revisions for book {pk}", exc_info=True)
            return Response({'error': 'Error fetching revisions'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ─── Batch post for period (company-wide) ─────────────────────────────────

    @require_hrm_permission('accounting-configuration', 'post')
    @action(detail=False, methods=['POST'], url_path='batch-post-period', permission_classes=[IsAuthenticated])
    def batch_post_period(self, request):
        """
        Post ALL due depreciation schedule lines for the company's given period.
        Body: {period_id, journal_id}
        """
        try:
            period  = _get_period(request.data.get('period_id'))
            if not company_accessible(request, period.fiscal_year.company_id):
                raise DjangoValidationError("You do not have access to this period's company.")
            journal = _get_journal(request.data.get('journal_id'))

            from accounting.asset_management.utils.posting_service import AssetDepreciationPostingService
            from authentication.user_handler import UserHandler

            posted_by = str(UserHandler(request).get_user_display_name() or 'System')
            svc       = AssetDepreciationPostingService(journal)
            result    = svc.post_for_period(period, posted_by)
            return Response(result, status=STATUS.HTTP_200_OK)

        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error("Error in batch post period", exc_info=True)
            return Response({'error': 'Error in batch depreciation posting'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
