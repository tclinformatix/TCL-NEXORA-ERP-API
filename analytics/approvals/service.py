"""
The Approval Center's ERP half.

Produces exactly the envelope HRM's half produces, so the frontend panel can
concatenate the two services' `groups` and sum their `total` without knowing
which module a row came from. `service` on the envelope tells it which host to
send the approve action back to.

No mutating endpoint lives here. Approving still goes through
`system-manager/signatory-layer-approval/<pk>/approve/`, which re-runs
`can_be_actioned_by` inside a transaction. This module decides what to *show*;
the engine decides what may be *done*, and it does not trust this module's
opinion.
"""
from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from . import links
from .query import PendingApprovalQuery

SERVICE = 'erp'

# Content-type model name -> the module a user thinks of it as belonging to.
# Grouping by module rather than by model keeps the panel readable: "Inventory
# (7)" is useful, seven separate one-row groups are not.
MODULE_BY_MODEL = {
    'requisition': 'Requisition',
    'purchaseorder': 'Procurement',
    'vendorbill': 'Procurement',
    'procurementdebitnote': 'Procurement',
    'supplierquotationcomparison': 'Procurement',
    'goodsreceiptnote': 'Inventory',
    'qcinspection': 'Inventory',
    'materialissue': 'Inventory',
    'stocktransfer': 'Inventory',
    'stockadjustment': 'Inventory',
    'openingstock': 'Inventory',
    'inventoryglreconciliation': 'Inventory',
    'journalentry': 'Accounting',
    'payment': 'Accounting',
    'assetrequest': 'Asset Management',
    'assetreturnrequest': 'Asset Management',
    'boqbudgetversion': 'Project Management',
    'budgetversion': 'Project Management',
    'scopebaseline': 'Project Management',
    'scopechangerequest': 'Project Management',
    'risk': 'Project Management',
    'riskresponse': 'Project Management',
    'decisionlog': 'Project Management',
    'nonconformancereport': 'Project Management',
    'auditfinding': 'Project Management',
    'contract': 'Project Management',
    'variationorder': 'Project Management',
    'interimpaymentcertificate': 'Project Management',
    'subcontractorrabill': 'Project Management',
    'wipreliefdocument': 'Project Management',
    'hrmtasksnapshot': 'HR',
}

QUEUE_PATH = '/api/analytics/approvals/queue/'


class ApprovalCenterService:
    """Summary and queue reads for one caller."""

    def __init__(self, context):
        self.context = context
        self.query = PendingApprovalQuery(
            employee=context.employee,
            company_ids=context.scoped_company_ids,
        )

    # ------------------------------------------------------------------

    def summary(self):
        """Counts and aging per module. The number on the tab badge."""
        rows = self.query.actionable()
        by_content_type = self.query.counts_by_content_type(rows)

        groups = []
        for entry in by_content_type:
            content_type = ContentType.objects.get_for_id(entry['content_type_id'])
            groups.append({
                'key': content_type.model,
                'label': links.label_for(content_type),
                'module': MODULE_BY_MODEL.get(content_type.model, 'Other'),
                'count': entry['count'],
                'oldest_days': entry['oldest_days'],
                'aging': entry['aging'],
                'queue_url': f"{QUEUE_PATH}?content_type={content_type.id}",
            })

        return self._envelope({
            'total': len(rows),
            'groups': groups,
            'override_available': self.query.override_candidates().count(),
        })

    def queue(self, content_type_id=None, limit=25, offset=0, sort='age'):
        """One page of actionable approvals, newest-problem-first by default."""
        rows = self.query.actionable()
        if content_type_id is not None:
            rows = [row for row in rows if row.task_content_type_id == content_type_id]

        if sort == 'age':
            rows.sort(key=lambda row: row.created_at)
        else:
            rows.sort(key=lambda row: row.created_at, reverse=True)

        total = len(rows)
        page = rows[offset:offset + limit]

        return self._envelope({
            'total': total,
            'limit': limit,
            'offset': offset,
            'rows': self._serialise(page),
        })

    # ------------------------------------------------------------------

    def _serialise(self, rows):
        titles = self._titles_for(rows)
        company_id = self.context.company_id

        serialised = []
        for row in rows:
            content_type = row.task_content_type
            key = (row.task_content_type_id, row.task_object_id)
            serialised.append({
                'source': SERVICE,
                'module': MODULE_BY_MODEL.get(content_type.model, 'Other'),
                'workflow': content_type.model,
                'label': links.label_for(content_type),
                'approval_id': row.pk,
                'record_id': row.task_object_id,
                'title': titles.get(key) or f"{links.label_for(content_type)} {row.task_object_id}",
                'subtitle': row.layer.name if row.layer else (row.role_type or ''),
                'sequence': row.sequence,
                'requested_at': row.created_at.isoformat() if row.created_at else None,
                'age_days': self.query.age_days(row),
                'deep_link': links.deep_link(content_type, row.task_object_id, company_id),
                'actions': {
                    # Advisory only. The engine re-authorises on POST.
                    'approve': f"/api/system-manager/signatory-layer-approval/{row.pk}/approve/",
                    'reject': f"/api/system-manager/signatory-layer-approval/{row.pk}/reject/",
                },
            })
        return serialised

    @staticmethod
    def _titles_for(rows):
        """
        A readable title per row, batched one query per content type.

        Worth the extra queries: "Requisition 7f3a1c2e-..." tells a user nothing,
        and a queue they cannot recognise is a queue they will not act on. The
        cost is bounded by the number of DISTINCT content types on the page --
        at most a handful -- not by the number of rows, so this is not the
        per-row fetch the old dashboard did.
        """
        by_content_type = {}
        for row in rows:
            by_content_type.setdefault(row.task_content_type, set()).add(row.task_object_id)

        titles = {}
        for content_type, object_ids in by_content_type.items():
            model_class = content_type.model_class()
            if model_class is None:
                continue
            try:
                objects = model_class.objects.filter(pk__in=object_ids)
                for obj in objects:
                    titles[(content_type.id, str(obj.pk))] = str(obj)
            except Exception:
                # A content type whose pk type does not accept these strings, or
                # a model that has been removed. The caller falls back to
                # "<Label> <id>", which is still navigable.
                continue
        return titles

    @staticmethod
    def _envelope(data):
        """
        The shape both services return, matching ERP's existing cockpit
        envelope so the frontend has one contract.

        `is_stale` is always false here: the approval queue is never cached.
        Serving a cached authorisation decision is how someone ends up looking
        at an approve button for work that is no longer theirs.
        """
        return {
            'service': SERVICE,
            'generated_at': timezone.now().isoformat(),
            'is_stale': False,
            'cache': 'bypass',
            **data,
        }
