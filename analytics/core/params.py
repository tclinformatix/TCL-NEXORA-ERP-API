"""
Query-parameter parsing for analytics endpoints.

Kept byte-identical to `HRM Backend/dashboard/core/params.py` on purpose: the
two services answer the same query parameters for the same dashboard, and a
parser that disagrees between them would make `?date_from=` mean one thing on
the HR tab and another on the Inventory tab. If you change one, change both.

Every function raises `BadParameter` rather than returning a default when the
caller sent something unparseable. That is the whole point: the code this
replaces did `int(request.query_params.get('x', 0))` and `parse_date(...)`
without checking, so `?page=abc` became a `ValueError` 500 and `?date=nonsense`
silently became "today" -- a chart labelled March showing December.

A parameter that is *absent* still gets its default. Only a parameter that is
present and wrong is an error.
"""
from datetime import date, datetime

from .errors import BadParameter

TRUE_VALUES = frozenset({'true', '1', 'yes', 'on'})
FALSE_VALUES = frozenset({'false', '0', 'no', 'off', ''})


def _raw(params, name):
    value = params.get(name)
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def get_str(params, name, default=None, choices=None, max_length=200):
    """A trimmed string, optionally constrained to `choices`."""
    value = _raw(params, name)
    if value is None:
        return default
    if len(value) > max_length:
        raise BadParameter(f"'{name}' is too long.")
    if choices is not None and value not in choices:
        allowed = ', '.join(sorted(choices))
        raise BadParameter(f"'{name}' must be one of: {allowed}.")
    return value


def get_int(params, name, default=None, minimum=None, maximum=None):
    """An integer, bounded. Used for ids, page sizes and depths."""
    value = _raw(params, name)
    if value is None:
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        raise BadParameter(f"'{name}' must be a whole number.")
    if minimum is not None and parsed < minimum:
        raise BadParameter(f"'{name}' must be at least {minimum}.")
    if maximum is not None and parsed > maximum:
        raise BadParameter(f"'{name}' must be at most {maximum}.")
    return parsed


def get_bool(params, name, default=False):
    """A boolean flag. Anything outside the known spellings is an error, not a False."""
    value = _raw(params, name)
    if value is None:
        return default
    lowered = value.lower()
    if lowered in TRUE_VALUES:
        return True
    if lowered in FALSE_VALUES:
        return False
    raise BadParameter(f"'{name}' must be true or false.")


def get_date(params, name, default=None):
    """
    An ISO-8601 date (YYYY-MM-DD).

    `datetime.date.fromisoformat` rather than Django's `parse_date`, because
    `parse_date` returns `None` for a malformed value and callers then use it as
    a date. Here a malformed value is a 400.
    """
    value = _raw(params, name)
    if value is None:
        return default
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        pass
    # Tolerate a full timestamp, which the frontend date pickers sometimes send.
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00')).date()
    except (TypeError, ValueError):
        raise BadParameter(f"'{name}' must be a date in YYYY-MM-DD format.")


def get_id_list(params, name, maximum=200):
    """
    A repeated or comma-separated list of integer ids.

    Accepts both `?location=1&location=2` and `?location=1,2` because the two
    frontend filter components in the codebase emit different shapes.
    """
    if hasattr(params, 'getlist'):
        raw_values = params.getlist(name)
    else:
        raw_values = params.get(name)
        raw_values = [raw_values] if raw_values is not None else []

    tokens = []
    for entry in raw_values:
        tokens.extend(str(entry).split(','))

    ids = []
    for token in tokens:
        token = token.strip()
        if not token:
            continue
        try:
            ids.append(int(token))
        except ValueError:
            raise BadParameter(f"'{name}' must be a list of whole numbers.")

    if len(ids) > maximum:
        raise BadParameter(f"'{name}' accepts at most {maximum} values.")
    # Order-preserving de-duplication: the id order can matter for a ranking.
    return list(dict.fromkeys(ids))


def get_uuid(params, name, default=None):
    """
    A UUID, returned as its canonical string form.

    ERP-only, and the reason this file is not quite identical to HRM's after
    all: ERP's `CompanyModelSnapShot` and `LocationModelSnapshot` have UUID
    primary keys, while HRM's `Company` and `CompanyLocation` use integers. The
    two dashboards therefore send the same parameter name with different value
    types, and parsing a UUID with `get_int` would 400 every ERP request.

    Returned as a string rather than a `UUID` so it can be compared against ids
    that arrive as strings from the cache without either side remembering to
    coerce.
    """
    import uuid as uuid_module

    value = _raw(params, name)
    if value is None:
        return default
    try:
        return str(uuid_module.UUID(value))
    except (TypeError, ValueError):
        raise BadParameter(f"'{name}' must be a valid identifier.")


def get_pagination(params, default_size=25, max_size=200):
    """(limit, offset) for the operational lists -- attention queues, approvals."""
    limit = get_int(params, 'limit', default=default_size, minimum=1, maximum=max_size)
    offset = get_int(params, 'offset', default=0, minimum=0)
    return limit, offset
