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
from collections import defaultdict

from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from . import hrm_tasks, links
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
    'vendoradjustment': 'Procurement',
    'goodsreceiptnote': 'Inventory',
    'qcinspection': 'Inventory',
    'materialissue': 'Inventory',
    'stocktransfer': 'Inventory',
    'stockadjustment': 'Inventory',
    'openingstock': 'Inventory',
    'inventoryglreconciliation': 'Inventory',
    'journalentry': 'Accounting',
    'payment': 'Accounting',
    'receipt': 'Accounting',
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
    # Every bridged HRM workflow shares this one content type. It is kept here
    # for the rows that arrive before their snapshot can be read; `hrm_tasks`
    # is what actually names and groups them.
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
        """Counts and aging per workflow. The number on the tab badge."""
        rows = self.query.actionable()
        snapshots = hrm_tasks.snapshots_for(rows)

        grouped = defaultdict(list)
        for row in rows:
            grouped[self._group_of(row, snapshots)].append(row)

        groups = []
        for (content_type_id, task_type_key), group in grouped.items():
            content_type = ContentType.objects.get_for_id(content_type_id)
            ages = [self.query.age_days(row) for row in group]
            groups.append({
                **self._identity(content_type, task_type_key, group, snapshots),
                'count': len(group),
                'oldest_days': max(ages) if ages else 0,
                'aging': self.query._aging(ages),
            })

        groups.sort(key=lambda entry: (-entry['count'], entry['label']))

        return self._envelope({
            'total': len(rows),
            'groups': groups,
            'override_available': self.query.override_candidates().count(),
        })

    def _group_of(self, row, snapshots):
        """
        What a row is grouped and labelled BY.

        A content type, except for the bridge: every HRM workflow shares one
        `HRMTaskSnapshot` content type, so grouping on that alone collapsed five
        distinct queues -- payroll runs, loans, salary advances, attendance
        regularizations, payment collections -- into a single chip reading
        "Hrm task snapshot". The task type is the real distinction and the
        snapshot already carries it.
        """
        if row.task_content_type.model != hrm_tasks.SNAPSHOT_MODEL:
            return (row.task_content_type_id, None)
        snapshot = snapshots.get(row.task_object_id)
        task_type = getattr(snapshot, 'task_type', None) if snapshot else None
        return (row.task_content_type_id, getattr(task_type, 'key', None))

    @staticmethod
    def _identity(content_type, task_type_key, group, snapshots):
        """A group's key, label, module and queue URL, for either kind of row."""
        if task_type_key is None:
            return {
                'key': content_type.model,
                'label': links.label_for(content_type),
                'module': MODULE_BY_MODEL.get(content_type.model, 'Other'),
                'queue_url': f"{QUEUE_PATH}?content_type={content_type.id}",
            }

        # Any row in the group names the same task type, so the first one that
        # resolved is enough to read its configured label from.
        snapshot = next(
            (snapshots.get(row.task_object_id) for row in group
             if snapshots.get(row.task_object_id) is not None),
            None,
        )
        return {
            'key': hrm_tasks.group_key(task_type_key),
            'label': hrm_tasks.label_of(snapshot) if snapshot else (
                task_type_key.replace('_', ' ').title()
            ),
            'module': hrm_tasks.MODULE,
            'queue_url': (
                f"{QUEUE_PATH}?content_type={content_type.id}"
                f"&task_type={task_type_key}"
            ),
        }

    def queue(self, content_type_id=None, task_type=None, limit=25, offset=0, sort='age'):
        """One page of actionable approvals, newest-problem-first by default."""
        rows = self.query.actionable()
        if content_type_id is not None:
            rows = [row for row in rows if row.task_content_type_id == content_type_id]

        snapshots = hrm_tasks.snapshots_for(rows)

        # `task_type` narrows a bridge group to its own workflow. Without it the
        # five bridged queues shared one `content_type`, so clicking "Salary
        # Advance" listed payroll runs and loans underneath it.
        if task_type is not None:
            rows = [
                row for row in rows
                if self._group_of(row, snapshots)[1] == task_type
            ]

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
            'rows': self._serialise(page, snapshots),
        })

    # ------------------------------------------------------------------

    def _serialise(self, rows, snapshots=None):
        titles = self._titles_for(rows)
        snapshots = hrm_tasks.snapshots_for(rows) if snapshots is None else snapshots
        company_id = self.context.company_id

        serialised = []
        for row in rows:
            content_type = row.task_content_type
            key = (row.task_content_type_id, row.task_object_id)
            snapshot = (
                snapshots.get(row.task_object_id)
                if content_type.model == hrm_tasks.SNAPSHOT_MODEL else None
            )

            # The layer's name is the right subtitle for an ERP entity -- it
            # says which approval step this is. A bridged row's payload says
            # something the approver cannot get anywhere else on the panel: the
            # amount, the period, the reason.
            layer_name = row.layer.name if row.layer else (row.role_type or '')

            if snapshot is not None:
                label = hrm_tasks.label_of(snapshot)
                title = hrm_tasks.title_of(snapshot)
                subtitle = hrm_tasks.subtitle_of(snapshot) or layer_name
                workflow = hrm_tasks.group_key(snapshot.task_type.key)
                module = hrm_tasks.MODULE
                record_id = snapshot.hrm_object_id
                deep_link = links.render(
                    hrm_tasks.link_template(snapshot), hrm_tasks.link_values(snapshot),
                )
            else:
                label = links.label_for(content_type)
                title = titles.get(key) or f"{label} {row.task_object_id}"
                subtitle = layer_name
                workflow = content_type.model
                module = MODULE_BY_MODEL.get(content_type.model, 'Other')
                record_id = row.task_object_id
                deep_link = links.deep_link(content_type, row.task_object_id, company_id)

            serialised.append({
                'source': SERVICE,
                'module': module,
                'workflow': workflow,
                'label': label,
                'approval_id': row.pk,
                'record_id': record_id,
                'title': title,
                'subtitle': subtitle,
                'sequence': row.sequence,
                'requested_at': row.created_at.isoformat() if row.created_at else None,
                'age_days': self.query.age_days(row),
                'deep_link': deep_link,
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
            # Bridged rows are named by `hrm_tasks` from a snapshot that is
            # already loaded; `str(snapshot)` here would only produce
            # "salary_advance:412 (pending)" for it to discard.
            if row.task_content_type.model == hrm_tasks.SNAPSHOT_MODEL:
                continue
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
