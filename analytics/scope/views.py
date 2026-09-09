"""
Who this caller is, in ERP's own identifiers.

## The problem this solves

HRM and ERP do not agree on what a company *is called*. HRM's `Company` has an
integer primary key; ERP's `CompanyModelSnapShot` has a UUID primary key and
keeps the HRM id beside it as `reference_id`:

    id           618e41db-f484-490e-ac7d-a7fe62c9e1ba   (ERP)
    reference_id '1'                                    (HRM)

Every ERP endpoint scopes on the UUID -- `SystemManager._check_user_company_permission`
compares `str(company.id)` against what the caller sent. So the dashboard shell,
which knows companies by their HRM integer ids because HRM serves the manifest,
cannot call a single ERP endpoint correctly. Passing HRM's `company_id=1`
produces exactly one thing:

    HTTP 400 {"error": "You do not have access to this company"}

which reads like a permission problem and is really a vocabulary problem. Worse
are the endpoints that take an unknown parameter and quietly ignore it: the
widget then renders the whole company's data under a filtered heading, which is
the one failure mode the scoping rules exist to prevent.

## Why it is solved here rather than in HRM

HRM does not know the ERP UUID and has nowhere to keep it. It could ask ERP
while building the manifest, but that would put every dashboard's first paint
behind ERP's availability -- and `signatory_bridge` has a circuit breaker
precisely so that ERP being down degrades one card rather than the page.

So the translation is published by the service that owns it, and the frontend
asks for it once. That is also what every existing ERP page already does: they
populate their company dropdown from ERP's own `utils/` endpoints rather than
from HRM's, and this endpoint is the same idea with the HRM link included so a
selection made in the shell can be carried across.

## Why there is no feature gate

This returns no business data. It returns the identity of the companies and
locations the caller *already holds* -- the same list `UserAccessServiceUtils`
resolves for them on every other request, and the same companies HRM's own
manifest has already named. The only thing added is ERP's identifier for a
company the caller can already see. Gating it on a feature would mean picking
one arbitrarily, and any tab could then fail to resolve its own scope for
somebody who legitimately holds that tab's feature but not the arbitrary one.
"""

import logging

from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from snapshot.models import CompanyModelSnapShot, LocationModelSnapshot
from system_manager.error_flattener import flatten_error
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

logger = logging.getLogger(__name__)


class AnalyticsScopeViewSet(viewsets.ViewSet):
    """`GET /api/analytics/scope/`"""

    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=['GET'], url_path='')
    def scope(self, request):
        try:
            access = UserAccessServiceUtils(request)
            _, companies = access.get_user_company()
            companies = list(companies or [])

            # Locations are matched by their company's HRM id rather than by a
            # foreign key: `LocationModelSnapshot` carries `company_reference_id`
            # (the HRM company id as a string) and no relation to the company
            # snapshot at all. Filtering on the references the caller actually
            # holds is what keeps this from listing every location in the group.
            company_references = {
                str(company.reference_id) for company in companies
                if company.reference_id
            }
            locations = (
                LocationModelSnapshot.objects
                .filter(company_reference_id__in=company_references)
                .order_by('location_name')
                if company_references else LocationModelSnapshot.objects.none()
            )

            return Response({
                'data': {
                    'companies': [{
                        'id': str(company.id),
                        # The HRM `Company.pk`, as a string. This is the join key
                        # the dashboard shell matches its own selection against.
                        'reference_id': str(company.reference_id or ''),
                        'name': company.company_name,
                        'short_name': company.company_short_name,
                    } for company in companies],
                    'locations': [{
                        'id': str(location.id),
                        'reference_id': str(location.reference_id or ''),
                        'name': location.location_name,
                        'code': location.location_code,
                        'company_reference_id': str(location.company_reference_id or ''),
                    } for location in locations],
                },
                'service': 'erp',
            }, status=STATUS.HTTP_200_OK)
        except Exception as exc:
            logger.error('Error building analytics scope. %s', flatten_error(exc),
                         exc_info=True)
            return Response(
                {'error': 'The dashboard could not resolve your access scope.'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
