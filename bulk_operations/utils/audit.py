"""
Audit logging from inside a job body, where there is no HTTP request.

`AuditLogMixin.log_action` needs a request for exactly three things: the user,
the client IP and the user agent. A tiny stand-in supplies all three, which means
bulk-created records get the same audit trail as UI-created ones with no changes
to `audit/mixins.py`.

The stub's `.user` is the job's `EmployeeModelSnapshot`. That is not a shortcut:
`UserTypeHandler.get_user_type` classifies anything with `employee_id` +
`employee_full_name` + `employee_status` as an HRM user, and
`get_user_content_type`/`get_user_id` then resolve the generic FK against a real
table — so the audit row points at a durable record rather than a JWT payload
that no longer exists.
"""
import logging

logger = logging.getLogger(__name__)


class BulkAuditRequestStub:
    """Minimal request-shaped object accepted by `AuditLogMixin.log_action`."""

    __slots__ = ('user', 'META', 'path', 'method', 'data', 'query_params')

    def __init__(self, user):
        self.user = user
        # Empty META is fine: `_get_client_ip` returns None and `ip_address` is
        # nullable on CRUDLog. Marking the agent makes bulk rows obvious.
        self.META = {'HTTP_USER_AGENT': 'bulk_operations/job-runner'}
        self.path = '/bulk-operations/job'
        self.method = 'JOB'
        self.data = {}
        self.query_params = {}


def audit_request_stub(job):
    """Build the stand-in request for a job."""
    return BulkAuditRequestStub(user=getattr(job, 'created_by', None))


def log_bulk_action(job, action, instance, changes=None, operation=None, extra=None):
    """
    Audit one record created/updated by a bulk job.

    Every entry is tagged with the job id, so "where did this row come from?" is
    answerable from the audit trail alone. Never raises — `log_action` already
    swallows its own errors, and this must not be able to fail an import.
    """
    try:
        from audit.mixins import AuditLogMixin

        context = {'bulk_job_id': str(job.pk), 'bulk_spec': job.spec_key}
        if extra:
            context.update(extra)

        AuditLogMixin().log_action(
            request=audit_request_stub(job),
            action=action,
            instance=instance,
            changes=changes,
            operation=operation or f'Bulk {action.lower()} via job {job.pk}',
            additional_context=context,
        )
    except Exception:
        logger.exception('Bulk audit logging failed for job %s', job.pk)
