"""
WBS structural algorithms — pure functions over persisted schedule state.

These operate on ScheduleTask querysets/instances and return plain data; the
calling service is responsible for persisting any results. No I/O beyond reads.
"""

from collections import defaultdict
from decimal import Decimal

from .calendar_math import working_days_between


def _children_map(tasks):
    """Group tasks by parent_task_id -> [tasks], sorted by sort_order."""
    children = defaultdict(list)
    for t in tasks:
        children[t.parent_task_id].append(t)
    for pid in children:
        children[pid].sort(key=lambda t: (t.sort_order, str(t.id)))
    return children


def compute_wbs_codes(tasks):
    """
    Compute hierarchical WBS codes ("1", "1.1", "1.1.2") for a flat list of all
    tasks in a schedule. Returns {task_id: wbs_code}. Roots are tasks whose
    parent is None (or whose parent is not in the set).
    """
    task_ids = {t.id for t in tasks}
    children = _children_map(tasks)
    # Treat tasks whose parent is missing from the set as roots.
    roots = [t for t in tasks if t.parent_task_id is None or t.parent_task_id not in task_ids]
    roots.sort(key=lambda t: (t.sort_order, str(t.id)))

    codes = {}

    def walk(node, prefix):
        for index, child in enumerate(children.get(node.id, []), start=1):
            code = f"{prefix}{index}"
            codes[child.id] = code
            walk(child, f"{code}.")

    for index, root in enumerate(roots, start=1):
        code = str(index)
        codes[root.id] = code
        walk(root, f"{code}.")

    return codes


def _span_days(start, end, resolved_calendar):
    """
    Length of [start, end] in the same unit the leaves use.

    Every leaf duration in a schedule is a count of WORKING days -- that is what
    `add_working_days` consumes to place `planned_end`. Measuring a summary's
    span in calendar days therefore put two different units in one column: a
    parent spanning a single weekend read "4" above a child that read "2".
    Without a calendar (the engine is also called on bare data in tests) fall
    back to calendar days rather than guess at a working week.
    """
    if resolved_calendar is None:
        return (end - start).days + 1
    return working_days_between(start, end, resolved_calendar) or 1


def wbs_sort_key(task):
    """
    Sort key placing tasks in outline order: 1, 2, 2.1, 2.2, 2.10, 3.

    `sort_order` alone cannot do this -- it is assigned per sibling group, so a
    first child and a first root both carry 1 and a flat ``order_by`` interleaves
    the levels. Comparing the WBS code as a string is no better: "10" sorts
    before "2". Segments are compared as integers, with a non-numeric segment
    falling back to its text so a hand-edited code still sorts somewhere stable.
    Tasks with no code yet sort last, by sort_order, rather than jumping to the
    top on the empty string.
    """
    code = (getattr(task, 'wbs_code', None) or '').strip()
    if not code:
        return (1, (), getattr(task, 'sort_order', 0))
    segments = []
    for part in code.split('.'):
        segments.append((0, int(part), '') if part.isdigit() else (1, 0, part))
    return (0, tuple(segments), 0)


def rollup_summary(tasks, resolved_calendar=None):
    """
    Derive summary/parent task figures from their descendants (leaves drive
    parents). Returns {task_id: {start, end, duration_days, progress, cost}} for
    every parent (non-leaf) task. Leaf tasks are left as-is.

    Progress is duration-weighted across leaf descendants; cost is the simple sum
    of leaf budget_at_completion.
    """
    children = _children_map(tasks)
    by_id = {t.id: t for t in tasks}
    result = {}

    def is_leaf(task):
        return not children.get(task.id)

    def aggregate(task):
        # Post-order: compute children first.
        kids = children.get(task.id, [])
        if not kids:
            return  # leaf — nothing to roll up
        for kid in kids:
            aggregate(kid)

        starts, ends, dur_weight, prog_weighted, cost_sum = [], [], 0, Decimal('0'), Decimal('0')
        for kid in kids:
            agg = result.get(kid.id)
            start = agg['start'] if agg else kid.planned_start
            end = agg['end'] if agg else kid.planned_end
            duration = agg['duration_days'] if agg else (kid.planned_duration_days or 1)
            progress = Decimal(str(agg['progress'])) if agg else Decimal(str(kid.progress_percentage or 0))
            cost = Decimal(str(agg['cost'])) if agg else Decimal(str(kid.budget_at_completion or 0))

            if start:
                starts.append(start)
            if end:
                ends.append(end)
            duration = duration or 1
            dur_weight += duration
            prog_weighted += progress * Decimal(str(duration))
            cost_sum += cost

        start = min(starts) if starts else task.planned_start
        end = max(ends) if ends else task.planned_end
        duration_days = _span_days(start, end, resolved_calendar) if (start and end) \
            else (task.planned_duration_days or 1)
        progress = (prog_weighted / Decimal(str(dur_weight))) if dur_weight else Decimal('0')
        result[task.id] = {
            'start': start, 'end': end, 'duration_days': duration_days,
            'progress': round(progress, 2), 'cost': cost_sum,
        }

    task_ids = {t.id for t in tasks}
    roots = [t for t in tasks if t.parent_task_id is None or t.parent_task_id not in task_ids]
    for root in roots:
        aggregate(root)
    return result


def detect_dependency_cycle(edges, new_predecessor_id, new_successor_id):
    """
    Return True if adding the edge predecessor -> successor would create a cycle.

    ``edges`` is an iterable of (predecessor_id, successor_id) existing edges.
    A cycle exists if `new_successor` can already reach `new_predecessor`.
    """
    if new_predecessor_id == new_successor_id:
        return True

    adjacency = defaultdict(list)
    for pred, succ in edges:
        adjacency[pred].append(succ)

    # Can we reach new_predecessor starting from new_successor (following edges)?
    target = new_predecessor_id
    stack = [new_successor_id]
    seen = set()
    while stack:
        node = stack.pop()
        if node == target:
            return True
        if node in seen:
            continue
        seen.add(node)
        stack.extend(adjacency.get(node, []))
    return False
