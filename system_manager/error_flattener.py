from django.core.exceptions import ValidationError, ObjectDoesNotExist, PermissionDenied
from django.db import IntegrityError
from django.db.models import ProtectedError
from rest_framework.exceptions import APIException
from typing import Any, Iterable

def flatten_error(err: Any, field_sep: str = " | ", msg_sep: str = "; ") -> str:
    """
    Convert Django/DRF errors (ValidationError, serializer .errors, APIException, etc.)
    into a single human-readable string.
    """
    # 1) DRF APIException (has .detail)
    if isinstance(err, APIException):
        return _flatten_detail(err.detail, field_sep, msg_sep) or str(err)

    # 2) Django ValidationError (has message_dict/messages)
    if isinstance(err, ValidationError):
        if hasattr(err, "message_dict") and err.message_dict:
            return _flatten_dict(err.message_dict, field_sep, msg_sep)
        if hasattr(err, "messages") and err.messages:
            return msg_sep.join(_stringify_list(err.messages))
        return str(err)

    # 3) Serializer .errors passed directly (dict/list)
    if isinstance(err, dict):
        return _flatten_dict(err, field_sep, msg_sep)
    if isinstance(err, (list, tuple)):
        return _flatten_list(err, field_sep, msg_sep)

    # 4) Common Django exceptions
    if isinstance(err, ProtectedError):
        # Typically: cannot delete due to FK protection
        protected_count = len(getattr(err, "protected_objects", []) or [])
        base = "This item cannot be deleted because it is referenced by other records."
        if protected_count:
            return f"{base} ({protected_count} related object(s))."
        return base

    if isinstance(err, IntegrityError):
        # Try to make common DB constraint messages friendlier
        msg = str(err)
        # You can customize mappings below as needed
        replacements = {
            "UNIQUE constraint failed": "Duplicate value not allowed.",
            "unique constraint": "Duplicate value not allowed.",
            "FOREIGN KEY constraint failed": "Related object does not exist.",
            "NOT NULL constraint failed": "A required field is missing."
        }
        for k, v in replacements.items():
            if k.lower() in msg.lower():
                return v
        return msg

    if isinstance(err, ObjectDoesNotExist):
        from system_manager.signatory_layer.models import ERPSignatoryEngine
        if isinstance(err, ERPSignatoryEngine.DoesNotExist):
            return ("No active approval chain is configured for this document in its company. "
                    "Set one up under Signatory Settings before submitting.")
        return "Requested object was not found."

    if isinstance(err, PermissionDenied):
        return "You do not have permission to perform this action."

    # 5) Fallback
    return str(err)


# ---- helpers ----

def _flatten_detail(detail: Any, field_sep: str, msg_sep: str) -> str:
    """
    DRF .detail can be str | list | dict (possibly nested). Flatten it.
    """
    if isinstance(detail, dict):
        return _flatten_dict(detail, field_sep, msg_sep)
    if isinstance(detail, (list, tuple)):
        return _flatten_list(detail, field_sep, msg_sep)
    return str(detail)

def _flatten_dict(d: dict, field_sep: str, msg_sep: str, parent_key: str = "") -> str:
    """
    Flatten nested dicts like {"field": ["err1", "err2"], "nested": {"child": "msg"}}
    into "field: err1; err2 | nested.child: msg".
    """
    parts = []
    for key, value in d.items():
        dotted = f"{parent_key}.{key}" if parent_key else str(key)
        if isinstance(value, dict):
            parts.append(_flatten_dict(value, field_sep, msg_sep, dotted))
        elif isinstance(value, (list, tuple)):
            parts.append(f"{dotted}: {msg_sep.join(_stringify_list(value))}")
        else:
            parts.append(f"{dotted}: {str(value)}")
    return field_sep.join([p for p in parts if p])

def _flatten_list(items: Iterable[Any], field_sep: str, msg_sep: str) -> str:
    """
    Flatten lists like ["msg1", {"field": ["msg2"]}, ["msg3", "msg4"]]
    into "msg1 | field: msg2 | msg3; msg4"
    """
    parts = []
    for item in items:
        if isinstance(item, dict):
            parts.append(_flatten_dict(item, field_sep, msg_sep))
        elif isinstance(item, (list, tuple)):
            parts.append(msg_sep.join(_stringify_list(item)))
        else:
            parts.append(str(item))
    return field_sep.join([p for p in parts if p])

def _stringify_list(items: Iterable[Any]) -> list[str]:
    out = []
    for x in items:
        if isinstance(x, (list, tuple)):
            out.append("; ".join([str(y) for y in x]))
        elif isinstance(x, dict):
            out.append(_flatten_dict(x, " | ", "; "))
        else:
            out.append(str(x))
    return out
