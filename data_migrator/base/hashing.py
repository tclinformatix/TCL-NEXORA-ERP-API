"""
Stable hashing of a source row.

The hash is what tells a re-run "this row has not changed, skip it" versus
"this row changed, diff it". It must therefore be stable across processes and
across Python restarts — ``hash()`` is not (PYTHONHASHSEED), and neither is
``str(dict)`` for a pyodbc Row.
"""
import datetime
import decimal
import hashlib
import json
import uuid


def normalise(value):
    """Convert a driver-native value into something json.dumps can render deterministically."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, decimal.Decimal):
        # normalize() collapses 5.00 and 5.0 to the same representation, so a
        # column type change in the source does not look like a data change.
        return format(value.normalize(), 'f')
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    if isinstance(value, (int, float, str)):
        return value
    if isinstance(value, (list, tuple)):
        return [normalise(v) for v in value]
    if isinstance(value, dict):
        return {str(k): normalise(v) for k, v in sorted(value.items())}
    return str(value)


def hash_row(row, *, exclude=()):
    """
    Deterministic SHA-256 of a source row (dict).

    ``exclude`` drops columns that churn without meaning — typically
    ModifiedDate, which the old application stamps on writes that changed
    nothing we care about.
    """
    if not isinstance(row, dict):
        raise TypeError(f"hash_row expects a dict, got {type(row).__name__}")

    payload = {
        str(k): normalise(v)
        for k, v in sorted(row.items())
        if k not in exclude
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(',', ':'), default=str)
    return hashlib.sha256(encoded.encode('utf-8')).hexdigest()


def hash_payload(payload, *, exclude=()):
    """Same contract as ``hash_row`` — kept separate for readability at call sites."""
    return hash_row(payload, exclude=exclude)
