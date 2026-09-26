"""
Expose this service's permission requirements to HRM.

HRM owns the Feature/Action/Permission tables but cannot see this service's
decorators — they live in a different process. Until now the only way across
that gap was `manage.py export_permission_registry --apply`, run by hand over
here; forget it and every endpoint guarded by an ERP-only feature name denies
every non-superuser, permanently and silently.

This is the same data, readable on demand, so HRM's `reconcile_permissions` can
fetch it rather than wait to be told. The push command still works and remains
the right tool for a deploy hook — both write the same snapshot on HRM's side.
"""
import logging

from django.conf import settings
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from sync_consumer.authentication import ServiceAuthentication
from sync_consumer.authentication import IsVerifiedService

from .registry import load_all_permission_modules, snapshot

logger = logging.getLogger(__name__)


class PermissionRegistryView(APIView):
    """
    Every (feature, action) pair this service's decorators enforce.

    Service-to-service only, signed with the same HMAC scheme as the sync
    webhook, so no new credential or trust relationship is involved.

    POST is what HRM uses: the signature covers the request body, and signing
    an empty GET body would be a needlessly separate path to keep working. GET
    is accepted as well, for reading it by hand during an investigation.
    """

    authentication_classes = [ServiceAuthentication]
    permission_classes = [IsVerifiedService]  # the signature is the authorisation

    # The default throttles read the Redis cache in `initial()`, before this
    # view runs at all. A cache outage therefore raised ConnectionInterrupted —
    # not an APIException, so DRF re-raised it and the error middleware turned
    # it into an opaque 500, which HRM reported as an unreachable source. Rate
    # limiting buys nothing here: the caller is a signed sibling service, not
    # the public, and the request count is one per reconcile.
    throttle_classes = []

    def get(self, request):
        return self._registry()

    def post(self, request):
        return self._registry()

    def _registry(self):
        service = getattr(settings, 'SERVICE_NAME', None) or 'erp_service'

        try:
            # Resolving the URLConf is what forces every viewset module to
            # import, which is what actually runs the decorators.
            load_all_permission_modules()
        except Exception:
            # A partial registry is worse than an honest failure: HRM would
            # read it as "these features are no longer required" and report
            # every missing one as an orphan.
            logger.exception("Could not load permission modules for registry export")
            return Response(
                {'error': 'Registry could not be loaded; refusing to return a partial snapshot.'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        payload = snapshot(service)
        payload['feature_count'] = len(payload.get('features') or {})
        return Response(payload, status=status.HTTP_200_OK)
