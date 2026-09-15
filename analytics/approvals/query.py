"""
"Everything across every module that is waiting on me."

ERP already has a genuine generic approval engine -- one `ERPSignatoryApproval`
model with a GenericForeignKey covering ~31 entities. What it did not have is a
way to ask that question across content types: the existing read,
`ERPSignatoryApprovalUtils.fetch_approvals_for_employee_based_on_status`,
requires a single `task_content_type_id` and 400s without one, so answering
"what is waiting on me" meant looping thirty-one times.

Two queries, regardless of how many modules the caller approves for.

Why not one clever query
------------------------
The obvious approach is to push the whole predicate into SQL with correlated
subqueries. It was tried and rejected, for a reason worth writing down: the
predicate is NOT "my sequence is the lowest pending sequence for this task".

`ERPSignatoryApproval.is_previous_approved` (models.py) looks only at the
*immediately preceding* sequence and requires every row there to be exactly
`'Approved'`. Those two are equivalent only while approvals resolve strictly in
ascending order. `Overridden` rows break that -- an overridden row is not
`'Approved'`, so a layer above it stays blocked while a naive minimum-pending
filter would happily offer it. Getting that wrong means showing someone an
approval they are not actually next in line for, which is the one failure this
whole feature must not have.

So the shape here is:

  1. one query for the rows where the caller is an approver and the row is
     pending -- bounded by the caller's own workload, typically tens of rows;
  2. one query loading every sibling row of just those tasks, as bare tuples;
  3. the decision in Python, mirroring `can_be_actioned_by`'s normal branch
     line for line, against the in-memory map.

That is two queries and O(rows the caller could possibly action). It is not the
N+1 the old code had -- that issued a query *per row*. And it stays honest:
`test_query_matches_the_model_method` in the test suite asserts this agrees with
`can_be_actioned_by` in BOTH directions over every pending row in the database,
which is a check no hand-written SQL predicate could survive for long.
"""
from collections import defaultdict

from django.db.models import Q
from django.utils import timezone

from system_manager.signatory_layer.models import ERPSignatoryApproval

PENDING = 'Pending'
APPROVED = 'Approved'
REJECTED = 'Rejected'

# Aging buckets, in days. Shared with the HRM side so one Approval Center panel
# can concatenate both services' answers without re-bucketing.
AGING_BUCKETS = (
    ('0_3', 0, 3),
    ('4_7', 4, 7),
    ('8_14', 8, 14),
    ('15_plus', 15, None),
)


class PendingApprovalQuery:
    """Approvals the given employee is authorised to action right now."""

    def __init__(self, employee, company_ids=(), now=None):
        self.employee = employee
        self.company_ids = tuple(company_ids or ())
        self.now = now or timezone.now()

    # ------------------------------------------------------------------
    # step 1 - the caller's own pending rows

    def candidate_queryset(self):
        """
        Rows where the caller is a named approver and the row is still pending.

        `ERPSignatoryApproval.objects` is `CurrentRoundManager`, so
        `is_current_round=True` comes for free -- a resubmission opens a new
        round and the previous round's rows must not resurface.

        The approver match is on `role_approvers__employee_id`, a CharField
        business id. The existing code writes `role_approvers__in=[employee]`
        and passes `request.user`, an `ERPUser` whose `pk` is the HRM *user* id
        -- a different id space from `EmployeeModelSnapshot.pk`. That compiles
        to `employee_id IN ('<int>')`, which is normally empty but returns
        another person's approvals wherever an employee id happens to be
        numeric. It is a disclosure, not just a wrong result.
        """
        if self.employee is None:
            return ERPSignatoryApproval.objects.none()

        queryset = (
            ERPSignatoryApproval.objects
            .filter(status=PENDING, role_approvers__employee_id=self.employee.employee_id)
            .select_related('task_content_type', 'layer', 'layer__engine')
            .distinct()
        )
        return self._scoped(queryset)

    def _scoped(self, queryset):
        """
        Narrow to the caller's companies.

        `ERPSignatoryApproval` has no company FK -- `approver_company` is a
        denormalised *name*, not a key -- so the company is reached through the
        row's layer to its engine. Rows with no layer (submitter, project
        manager, line manager, department head, project signatory) are kept:
        they are already employee-scoped by the approver match above, so there
        is nothing further to leak, and excluding them would silently drop the
        line-manager approvals that make up much of a manager's queue.

        A nullable `company` FK on the model would make this direct; that is
        recorded as a follow-up rather than done here, because backfilling it is
        a migration on a hot table and does not belong in the same change as the
        read path.
        """
        if not self.company_ids:
            return queryset
        return queryset.filter(
            Q(layer__engine__company_id__in=self.company_ids) | Q(layer__isnull=True)
        )

    # ------------------------------------------------------------------
    # step 2 - the sibling rows of just those tasks

    #: Object ids per sibling query.
    SIBLING_BATCH_SIZE = 1000

    @classmethod
    def _sibling_map(cls, candidates):
        """
        `{(content_type_id, object_id): [(sequence, status, pk), ...]}`.

        Only the tasks that actually have a candidate row are loaded, and only
        three columns of them: one `task_object_id IN (...)` query per content
        type and batch of ids, served by the (content_type, object_id,
        is_current_round) index.

        This used to be one query OR-ing a `(content_type AND object_id)` pair
        per task. A busy approver has ~7,200 pending requisition rows, so that
        was 1.2 MB of SQL; planning it grew one Postgres backend to 1.4 GB and
        got the server OOM-killed. Batching also keeps a single content type's
        id list from becoming one unbounded statement.
        """
        object_ids_by_type = defaultdict(set)
        for row in candidates:
            object_ids_by_type[row.task_content_type_id].add(row.task_object_id)

        siblings = defaultdict(list)
        for content_type_id, object_ids in object_ids_by_type.items():
            object_ids = sorted(object_ids)
            for start in range(0, len(object_ids), cls.SIBLING_BATCH_SIZE):
                rows = (
                    ERPSignatoryApproval.objects
                    .filter(
                        task_content_type_id=content_type_id,
                        task_object_id__in=object_ids[start:start + cls.SIBLING_BATCH_SIZE],
                    )
                    .order_by()
                    .values_list('task_object_id', 'sequence', 'status', 'pk')
                )
                for object_id, sequence, status, pk in rows:
                    siblings[(content_type_id, object_id)].append((sequence, status, pk))
        return siblings

    # ------------------------------------------------------------------
    # step 3 - the decision, mirroring the model

    @staticmethod
    def _is_actionable(row, siblings):
        """
        `can_be_actioned_by`'s normal branch, evaluated in memory.

        Deliberately written to follow the model method's structure in the same
        order, so the two can be read side by side. The override branch is NOT
        reproduced: an override is a deliberate reach down into a lower layer,
        not something that is "waiting on you", and folding it into the same
        count would inflate everyone's queue with work that is not theirs. It is
        surfaced separately by `override_candidates`.
        """
        # "A signatory in this layer has already rejected."
        if any(
            sequence == row.sequence and status == REJECTED and pk != row.pk
            for sequence, status, pk in siblings
        ):
            return False

        sequences = [sequence for sequence, _, _ in siblings]
        if not sequences:
            return False

        # "Last Layer already resolved" -- a layer above this one has finished,
        # so this row is a leftover rather than live work.
        last_sequence = max(sequences)
        if last_sequence > row.sequence:
            last_layer_pending = any(
                sequence == last_sequence and status == PENDING
                for sequence, status, _ in siblings
            )
            if not last_layer_pending:
                return False

        # `is_previous_approved`: the IMMEDIATELY preceding sequence -- not the
        # lowest pending one -- must be entirely approved.
        below = [sequence for sequence in sequences if sequence < row.sequence]
        if not below:
            return True
        previous_sequence = max(below)
        return all(
            status == APPROVED
            for sequence, status, _ in siblings
            if sequence == previous_sequence
        )

    # ------------------------------------------------------------------
    # public reads

    def actionable(self):
        """The list of approvals the caller can act on right now."""
        candidates = list(self.candidate_queryset())
        if not candidates:
            return []

        siblings = self._sibling_map(candidates)
        return [
            row for row in candidates
            if self._is_actionable(row, siblings.get((row.task_content_type_id, row.task_object_id), []))
        ]

    def age_days(self, row):
        return max((self.now - row.created_at).days, 0)

    def counts_by_content_type(self, rows=None):
        """
        Per-module counts and aging, for the summary card.

        Grouped in Python from the already-materialised actionable set rather
        than as a second aggregate query, because the set is small and a
        separate `GROUP BY` would have to repeat the whole predicate -- and a
        count that disagrees with the list beneath it is worse than a slow one.
        """
        rows = self.actionable() if rows is None else rows
        grouped = defaultdict(list)
        for row in rows:
            grouped[row.task_content_type].append(row)

        summary = []
        for content_type, group in grouped.items():
            ages = [self.age_days(row) for row in group]
            summary.append({
                'content_type_id': content_type.id,
                'model': content_type.model,
                'count': len(group),
                'oldest_days': max(ages) if ages else 0,
                'aging': self._aging(ages),
            })
        return sorted(summary, key=lambda entry: (-entry['count'], entry['model']))

    @staticmethod
    def _aging(ages):
        buckets = {name: 0 for name, _, _ in AGING_BUCKETS}
        for age in ages:
            for name, low, high in AGING_BUCKETS:
                if age >= low and (high is None or age <= high):
                    buckets[name] += 1
                    break
        return buckets

    def override_candidates(self):
        """
        Rows the caller could reach via an override, kept in a separate bucket.

        An override is a deliberate act by someone senior enough to reach past a
        stalled layer. It is real capability and worth surfacing, but it is not
        "waiting on you" -- merging it into the main queue would make every
        senior approver's count meaningless.
        """
        if self.employee is None:
            return ERPSignatoryApproval.objects.none()
        return self._scoped(
            ERPSignatoryApproval.objects.filter(
                status=PENDING,
                layer__can_override=True,
                layer__engine__allow_roles_to_override=True,
                layer__signatories__employee_id=self.employee.employee_id,
            ).select_related('task_content_type', 'layer', 'layer__engine').distinct()
        )
