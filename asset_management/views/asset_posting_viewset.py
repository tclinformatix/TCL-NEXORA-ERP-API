from permission_manager.decorators import require_hrm_permission
import logging
from decimal import Decimal, InvalidOperation
from django.core.exceptions import ValidationError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from accounting.models import Account

from ..services.asset_posting_service import AssetPostingService
from ..models import Asset, AssetFuelLog, AssetWorkOrder, AssetStatus
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

logger = logging.getLogger(__name__)


def _get_asset(pk, company):
    try:
        return Asset.objects.select_related("category", "category__accounting_profile").get(
            pk=pk, company=company
        )
    except Asset.DoesNotExist:
        raise ValidationError(f"Asset with id {pk} not found.")


def _get_account(account_id):
    try:
        return Account.objects.get(pk=account_id)
    except Account.DoesNotExist:
        raise ValidationError(f"Account with id {account_id} not found.")


def _get_user_company(request):
    company = UserAccessServiceUtils(request).get_user_company()[0]
    if not company:
        raise ValidationError("No company found for this user.")
    return company


def _parse_date(value, field_name="date"):
    from dateutil import parser as dateparser
    try:
        return dateparser.parse(str(value), fuzzy=True).date()
    except Exception:
        raise ValidationError(f"Invalid {field_name} format.")


class AssetPostingViewSet(viewsets.ViewSet):
    """
    Manual GL posting triggers for asset events.
    All endpoints are scoped to a specific asset via /asset/{asset_pk}/posting/...

    Each endpoint creates a DRAFT journal entry, adds the correct debit/credit
    lines, submits it for approval, and stores the link in AssetGLLink.
    """

    def _service(self):
        return AssetPostingService(self.request)

    # ------------------------------------------------------------------
    # POST /asset/{asset_pk}/posting/post-acquisition/
    # ------------------------------------------------------------------
    @require_hrm_permission('asset', 'update')
    @action(detail=False, methods=["POST"], url_path="post-acquisition", permission_classes=[IsAuthenticated])
    def post_acquisition(self, request, asset_pk=None):
        """
        Posts the asset acquisition to the GL.

        Body:
          - credit_account (required): Account id for Cash or AP
          - post_date (required):      YYYY-MM-DD — typically the purchase date
          - amount (optional):         Decimal — defaults to asset.purchase_cost
        """
        try:
            company = _get_user_company(request)
            asset   = _get_asset(asset_pk, company)

            data            = request.data
            credit_account  = _get_account(data.get("credit_account"))
            post_date       = _parse_date(data.get("post_date"), "post_date")
            amount          = data.get("amount")
            if amount:
                try:
                    amount = Decimal(str(amount))
                except InvalidOperation:
                    raise ValidationError("amount must be a valid decimal number.")

            entry = self._service().post_acquisition(
                asset=asset,
                credit_account=credit_account,
                post_date=post_date,
                amount=amount,
            )
            return Response(
                {"message": f"Acquisition posted. Journal entry: {entry.doc_no}"},
                status=status.HTTP_201_CREATED,
            )
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error posting acquisition for asset {asset_pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ------------------------------------------------------------------
    # POST /asset/{asset_pk}/posting/post-depreciation/
    # ------------------------------------------------------------------
    @require_hrm_permission('asset', 'update')
    @action(detail=False, methods=["POST"], url_path="post-depreciation", permission_classes=[IsAuthenticated])
    def post_depreciation(self, request, asset_pk=None):
        """
        Manually posts a depreciation entry.
        (The depreciation scheduler in Chunk 7 calls AssetPostingService directly.)

        Body:
          - depreciation_amount (required): Decimal
          - post_date (required):           YYYY-MM-DD — typically month-end
        """
        try:
            company = _get_user_company(request)
            asset   = _get_asset(asset_pk, company)

            data   = request.data
            amount = data.get("depreciation_amount")
            if not amount:
                raise ValidationError("depreciation_amount is required.")
            try:
                amount = Decimal(str(amount))
            except InvalidOperation:
                raise ValidationError("depreciation_amount must be a valid decimal.")

            post_date = _parse_date(data.get("post_date"), "post_date")

            entry = self._service().post_depreciation(
                asset=asset,
                depreciation_amount=amount,
                post_date=post_date,
            )
            return Response(
                {"message": f"Depreciation posted. Journal entry: {entry.doc_no}"},
                status=status.HTTP_201_CREATED,
            )
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error posting depreciation for asset {asset_pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ------------------------------------------------------------------
    # POST /asset/{asset_pk}/posting/post-fuel/
    # ------------------------------------------------------------------
    @require_hrm_permission('asset', 'update')
    @action(detail=False, methods=["POST"], url_path="post-fuel", permission_classes=[IsAuthenticated])
    def post_fuel(self, request, asset_pk=None):
        """
        Posts a fuel log expense to the GL.

        Body:
          - fuel_log_id (required):    id of AssetFuelLog
          - credit_account (required): Account id for Cash, AP, or Inventory Issue
          - post_date (optional):      YYYY-MM-DD — defaults to fuel_log.fuel_date
        """
        try:
            company = _get_user_company(request)
            asset   = _get_asset(asset_pk, company)

            data           = request.data
            credit_account = _get_account(data.get("credit_account"))
            post_date      = _parse_date(data.get("post_date")) if data.get("post_date") else None

            fuel_log_id = data.get("fuel_log_id")
            if not fuel_log_id:
                raise ValidationError("fuel_log_id is required.")
            try:
                fuel_log = AssetFuelLog.objects.get(pk=fuel_log_id, asset=asset)
            except AssetFuelLog.DoesNotExist:
                raise ValidationError(f"Fuel log {fuel_log_id} not found for this asset.")

            # Block double-posting
            from django.contrib.contenttypes.models import ContentType
            from ..models import AssetGLLink
            ct = ContentType.objects.get_for_model(AssetFuelLog)
            if AssetGLLink.objects.filter(event_content_type=ct, event_ref_id=str(fuel_log.pk)).exists():
                raise ValidationError(
                    f"Fuel log {fuel_log_id} has already been posted to the GL."
                )

            entry = self._service().post_fuel(
                asset=asset,
                fuel_log=fuel_log,
                credit_account=credit_account,
                post_date=post_date,
            )
            return Response(
                {"message": f"Fuel expense posted. Journal entry: {entry.doc_no}"},
                status=status.HTTP_201_CREATED,
            )
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error posting fuel for asset {asset_pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ------------------------------------------------------------------
    # POST /asset/{asset_pk}/posting/post-maintenance/
    # ------------------------------------------------------------------
    @require_hrm_permission('asset', 'update')
    @action(detail=False, methods=["POST"], url_path="post-maintenance", permission_classes=[IsAuthenticated])
    def post_maintenance(self, request, asset_pk=None):
        """
        Posts a completed work order's maintenance expense to the GL.

        Body:
          - work_order_id (required):  id of AssetWorkOrder (must be COMPLETED)
          - credit_account (required): Account id for Cash or AP
          - post_date (optional):      YYYY-MM-DD — defaults to work_order.completed_at
        """
        try:
            company = _get_user_company(request)
            asset   = _get_asset(asset_pk, company)

            data           = request.data
            credit_account = _get_account(data.get("credit_account"))
            post_date      = _parse_date(data.get("post_date")) if data.get("post_date") else None

            wo_id = data.get("work_order_id")
            if not wo_id:
                raise ValidationError("work_order_id is required.")
            try:
                work_order = AssetWorkOrder.objects.get(pk=wo_id, asset=asset)
            except AssetWorkOrder.DoesNotExist:
                raise ValidationError(f"Work order {wo_id} not found for this asset.")

            # Block double-posting
            from django.contrib.contenttypes.models import ContentType
            from ..models import AssetGLLink
            ct = ContentType.objects.get_for_model(AssetWorkOrder)
            if AssetGLLink.objects.filter(event_content_type=ct, event_ref_id=str(work_order.pk)).exists():
                raise ValidationError(
                    f"Work order {wo_id} has already been posted to the GL."
                )

            entry = self._service().post_maintenance(
                asset=asset,
                work_order=work_order,
                credit_account=credit_account,
                post_date=post_date,
            )
            return Response(
                {"message": f"Maintenance expense posted. Journal entry: {entry.doc_no}"},
                status=status.HTTP_201_CREATED,
            )
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error posting maintenance for asset {asset_pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ------------------------------------------------------------------
    # POST /asset/{asset_pk}/posting/post-disposal/
    # ------------------------------------------------------------------
    @require_hrm_permission('asset', 'update')
    @action(detail=False, methods=["POST"], url_path="post-disposal", permission_classes=[IsAuthenticated])
    def post_disposal(self, request, asset_pk=None):
        """
        Posts asset disposal / sale to the GL.
        Removes cost and accumulated depreciation; books gain or loss.
        Updates asset status to DISPOSED or SOLD.

        Body:
          - post_date (required):               YYYY-MM-DD
          - accumulated_depreciation (required): Decimal — total depreciation posted to date
          - proceeds (optional):                 Decimal — sale proceeds (0 or omit for write-off)
          - credit_account (required if proceeds > 0): Account id for Cash / AR
          - final_status (optional):            DISPOSED | SOLD — defaults to DISPOSED
        """
        try:
            company = _get_user_company(request)
            asset   = _get_asset(asset_pk, company)

            data = request.data

            if asset.status in [AssetStatus.DISPOSED, AssetStatus.SOLD]:
                raise ValidationError(f"Asset is already {asset.status}.")

            post_date = _parse_date(data.get("post_date"), "post_date")

            accum_dep = data.get("accumulated_depreciation")
            if accum_dep is None:
                raise ValidationError("accumulated_depreciation is required.")
            try:
                accum_dep = Decimal(str(accum_dep))
            except InvalidOperation:
                raise ValidationError("accumulated_depreciation must be a valid decimal.")

            proceeds = Decimal(str(data.get("proceeds", "0")))
            credit_account = None
            if proceeds > 0:
                credit_account = _get_account(data.get("credit_account"))

            entry = self._service().post_disposal(
                asset=asset,
                post_date=post_date,
                accumulated_depreciation=accum_dep,
                proceeds=proceeds,
                credit_account=credit_account,
            )

            # Update asset status
            final_status = data.get("final_status", AssetStatus.DISPOSED)
            if final_status not in [AssetStatus.DISPOSED, AssetStatus.SOLD]:
                final_status = AssetStatus.DISPOSED
            asset.status = final_status
            asset.save(update_fields=["status"])

            return Response(
                {"message": f"Disposal posted. Journal entry: {entry.doc_no}. Asset marked as {final_status}."},
                status=status.HTTP_201_CREATED,
            )
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error posting disposal for asset {asset_pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ------------------------------------------------------------------
    # GET /asset/{asset_pk}/posting/gl-links/
    # ------------------------------------------------------------------
    @require_hrm_permission('asset', 'view')
    @action(detail=False, methods=["GET"], url_path="gl-links", permission_classes=[IsAuthenticated])
    def gl_links(self, request, asset_pk=None):
        """
        Returns all GL posting links for an asset.
        Useful for the accounting reconciliation view.
        """
        try:
            from ..models import AssetGLLink
            company = _get_user_company(request)
            asset   = _get_asset(asset_pk, company)

            links = (
                AssetGLLink.objects
                .filter(asset=asset)
                .select_related("journal_entry")
                .order_by("-posted_at")
            )

            data = [
                {
                    "id":                link.id,
                    "event_type":        link.event_type,
                    "event_display_name": link.event_display_name,
                    "journal_entry_id":  str(link.journal_entry_id),
                    "journal_entry_doc": link.journal_entry.doc_no,
                    "journal_entry_status": link.journal_entry.status,
                    "posted_at":         link.posted_at.isoformat(),
                }
                for link in links
            ]
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching GL links for asset {asset_pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)