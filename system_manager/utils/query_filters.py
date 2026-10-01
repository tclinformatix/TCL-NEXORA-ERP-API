"""Refusing a filter this endpoint does not read.

Every list endpoint here reads its filters with ``query_params.get(name)``, so
a filter under any other name is not an error -- it is simply not applied, and
the caller gets every row in the company with a 200. To a person using the
screens that never matters: the screens send the right names. To another
service it is the worst kind of wrong answer. Nexora AI asked the budget list
for one BOQ under ``boq_header_code``, the endpoint reads
``boq_budgeting_header_code``, and a user was told a BOQ line had 895 budget
items.

So a call that arrives from another service (it carries ``X-Service-Name``)
and names a filter the endpoint does not read is refused with a 400 that says
which one. Browser calls are left exactly as they were: tightening those would
turn a stray cache-busting parameter into a broken page.
"""
from rest_framework import status
from rest_framework.response import Response

#: Read by pagination or by every company-scoped list, so never a mistake.
ALWAYS_ALLOWED = frozenset({'page', 'page_size', 'company_id'})

SERVICE_HEADER = 'X-Service-Name'


def unknown_filters(request, allowed):
    """The query parameters ``request`` carries that are not in ``allowed``."""
    known = ALWAYS_ALLOWED | set(allowed)
    return sorted(name for name in request.query_params.keys() if name not in known)


def is_service_call(request):
    return bool(request.headers.get(SERVICE_HEADER))


def reject_unknown_filters(request, allowed):
    """A 400 ``Response`` for a service call with an unread filter, else ``None``."""
    if not is_service_call(request):
        return None
    unknown = unknown_filters(request, allowed)
    if not unknown:
        return None
    return Response(
        {
            'error': (
                f"Unknown filter: {', '.join(unknown)}. This list accepts: "
                f"{', '.join(sorted(set(allowed)))}."
            ),
            'code': 'UNKNOWN_FILTER',
            'unknown': unknown,
            'accepted': sorted(set(allowed)),
        },
        status=status.HTTP_400_BAD_REQUEST,
    )


def first_param(request, *names):
    """The first of ``names`` the request carries a value for, or ``None``.

    For a filter that has gone by more than one name: the sibling endpoints
    disagree (``project`` here, ``project_code`` next door), and accepting both
    is cheaper than every caller learning which is which.
    """
    for name in names:
        value = request.query_params.get(name)
        if value:
            return value
    return None


def company_required(request):
    """A 400 ``Response`` when ``company_id`` is missing, else ``None``.

    The utils raise ``ValidationError`` for this, inside views whose blanket
    ``except`` turns it into a 500 -- which callers read as an outage.
    """
    if request.query_params.get('company_id'):
        return None
    return Response({'error': 'Company ID is required'},
                    status=status.HTTP_400_BAD_REQUEST)
