"""
Recursive rollup over project_management's three parent/child trees.

The module has three *separate* hierarchies, and a report almost always wants to
band by one of them:

* ``WorkBreakdown.parent``     — the WBS taxonomy, hanging off a ``WorkType``
* ``ProjectWorks.parent_work`` — the operational breakdown, hanging off a ``Project``
* ``ScheduleTask.parent_task`` — the planning schedule, hanging off a ``ProjectSchedule``

All three are plain adjacency lists: no ``mptt``, no ``lft``/``rght``, no
materialised path column. (``ScheduleTask.wbs_code`` looks like a path but is
nullable and hand-maintained, so it cannot be trusted for a rollup.) That means
every ancestor walk is a Python walk, and doing it ad hoc in each report would
be both repeated and subtly different each time — so it is done once, here.

Two things this module deliberately guards:

*Cycles.* ``ProjectWorks.clean()`` blocks self-parenting and cross-project
parenting but does **not** detect a deeper A→B→C→A loop, and ``WorkBreakdown``
validates neither. A cycle in the data would hang a naive recursive walk, so
every traversal here is iterative and tracks a visited set.

*Orphans.* A node whose parent sits outside the filtered set would silently
vanish from a banded table. :func:`build_tree` re-homes those at the root and
flags them, so the numbers still add up to the grand total.
"""

from collections import defaultdict
from decimal import Decimal

from report_engine.sections import group_row, subtotal_row

ZERO = Decimal('0')


# ── traversal ────────────────────────────────────────────────────────────────

def descendant_ids(model, root_ids, parent_field, include_roots=True):
    """
    Every id at or below ``root_ids``, breadth-first.

    Used by the filter resolvers: picking a parent Work Breakdown reports the
    whole branch, which is what a user selecting a parent node means.
    """
    seen = set(root_ids)
    frontier = list(root_ids)
    while frontier:
        children = list(
            model.objects.filter(**{f'{parent_field}__in': frontier})
            .exclude(pk__in=seen)
            .values_list('pk', flat=True)
        )
        if not children:
            break
        seen.update(children)
        frontier = children
    return list(seen) if include_roots else [pk for pk in seen if pk not in set(root_ids)]


def ancestor_chain(node_by_id, node_id, parent_of):
    """
    ``[root, …, node]`` for one node. Returns the chain truncated at the first
    repeat rather than looping forever if the data contains a cycle.
    """
    chain, seen = [], set()
    current = node_id
    while current is not None and current in node_by_id and current not in seen:
        seen.add(current)
        chain.append(current)
        current = parent_of.get(current)
    chain.reverse()
    return chain


# ── tree assembly ────────────────────────────────────────────────────────────

class Node:
    """One node in a report tree: its label, its children, and the metrics
    rolled up from every leaf beneath it."""

    __slots__ = ('id', 'label', 'code', 'level', 'children', 'values', 'obj', 'is_orphan')

    def __init__(self, node_id, label, code='', level=0, obj=None):
        self.id = node_id
        self.label = label
        self.code = code
        self.level = level
        self.children = []
        self.values = {}
        self.obj = obj
        self.is_orphan = False

    def __repr__(self):  # pragma: no cover - debugging aid
        return f'<Node {self.code or self.id} {self.label!r} level={self.level}>'


def build_tree(rows, id_of, parent_of, label_of, code_of=None):
    """
    Turn a flat iterable of model instances into a list of root :class:`Node`s.

    ``parent_of(row)`` returning an id that is not in ``rows`` (because a filter
    excluded the ancestor) makes that row a root rather than dropping it — see
    the module docstring on orphans.
    """
    nodes, parents = {}, {}
    for row in rows:
        node_id = id_of(row)
        nodes[node_id] = Node(node_id, label_of(row),
                              code_of(row) if code_of else '', obj=row)
        parents[node_id] = parent_of(row)

    roots = []
    for node_id, node in nodes.items():
        parent_id = parents.get(node_id)
        parent = nodes.get(parent_id) if parent_id is not None else None
        if parent is None or parent is node:
            node.is_orphan = parent_id is not None
            roots.append(node)
        else:
            parent.children.append(node)

    _assign_levels(roots)
    _break_cycles(roots, nodes)
    return roots


def _assign_levels(roots):
    stack = [(node, 0) for node in roots]
    seen = set()
    while stack:
        node, level = stack.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        node.level = level
        stack.extend((child, level + 1) for child in node.children)


def _break_cycles(roots, nodes):
    """
    A cycle leaves its members unreachable from any root — A→B→C→A has no node
    whose parent is missing, so :func:`build_tree` finds no root for it at all.
    Re-home one member of each such ring so its numbers still reach the grand
    total instead of disappearing.

    The walk marks a node reached *before* descending, and drops any child
    already reached on another branch. That edge is the ring's closing link, and
    cutting it is what stops the promoted node appearing twice — once as a root
    and again beneath its own descendant, which would double its whole subtree
    in :func:`grand_totals`.
    """
    reachable = set()

    def walk(start):
        stack = [start]
        while stack:
            node = stack.pop()
            if node.id in reachable:
                continue
            reachable.add(node.id)
            node.children = [child for child in node.children
                             if child.id not in reachable]
            stack.extend(node.children)

    for root in roots:
        walk(root)
    for node_id, node in nodes.items():
        if node_id in reachable:
            continue
        node.is_orphan = True
        roots.append(node)
        walk(node)
    _assign_levels(roots)


def sort_tree(roots, key=None):
    """Depth-first stable sort, by ``code`` then ``label`` unless told otherwise."""
    key = key or (lambda node: (node.code or '', node.label or ''))
    roots.sort(key=key)
    for node in roots:
        sort_tree(node.children, key)
    return roots


# ── rollup ───────────────────────────────────────────────────────────────────

def rollup(roots, leaf_values, keys):
    """
    Sum ``keys`` from ``leaf_values`` (``{node_id: {key: Decimal}}``) up through
    every ancestor, so each node carries the total of its whole subtree.

    A node's own directly-attached facts and its children's totals are both
    included — an intermediate WBS node can legitimately carry cost of its own
    as well as cost beneath it.
    """
    def visit(node):
        totals = defaultdict(Decimal)
        for key, value in (leaf_values.get(node.id) or {}).items():
            if key in keys:
                totals[key] += _dec(value)
        for child in node.children:
            for key, value in visit(child).items():
                totals[key] += value
        node.values = {key: totals.get(key, ZERO) for key in keys}
        return node.values

    for root in roots:
        visit(root)
    return roots


def grand_totals(roots, keys):
    """Sum of the roots — the report's Grand Total row. Safe to call after
    :func:`rollup` only; before it, every node's ``values`` is empty."""
    totals = {key: ZERO for key in keys}
    for root in roots:
        for key in keys:
            totals[key] += _dec(root.values.get(key))
    return totals


def _dec(value):
    if value is None or value == '':
        return ZERO
    return value if isinstance(value, Decimal) else Decimal(str(value))


# ── section-spec emission ────────────────────────────────────────────────────

def as_grouped_rows(roots, keys, leaf_rows=None, max_banner_level=None,
                    label_of=None, meta_of=None, grand_label='Grand Total'):
    """
    Flatten a rolled-up tree into the ``grouped=True`` row list a
    ``table_section`` expects: a :func:`group_row` banner opening each node, its
    detail rows, then a :func:`subtotal_row` closing it at the same level.

    Both renderers already understand those markers — the PDF bands them by
    nesting level and Excel writes collapsible ``outlineLevel`` gutters with live
    ``SUBTOTAL(9, …)`` formulas — so a hierarchy report needs no renderer work.

    ``leaf_rows`` maps a node id to the plain row dicts that belong *directly* to
    it (BOQ items under a Work Breakdown, journal lines under a Cost Center).
    Nodes with no rows of their own still get a banner, because their subtotal is
    the point.

    ``max_banner_level`` stops banding past a depth, for a tree deep enough that
    a banner per level would out-number the data.
    """
    leaf_rows = leaf_rows or {}
    label_of = label_of or (lambda node: f'{node.code} — {node.label}' if node.code else node.label)
    rows = []

    def emit(node):
        if max_banner_level is not None and node.level > max_banner_level:
            rows.extend(leaf_rows.get(node.id) or [])
            for child in node.children:
                emit(child)
            return
        meta = meta_of(node) if meta_of else {}
        if node.is_orphan:
            meta = {**meta, 'note': 'parent outside filter'}
        rows.append(group_row(label_of(node), level=node.level, meta=meta))
        rows.extend(leaf_rows.get(node.id) or [])
        for child in node.children:
            emit(child)
        rows.append(subtotal_row(f'Total — {node.label}',
                                 {key: node.values.get(key, ZERO) for key in keys},
                                 level=node.level))

    for root in roots:
        emit(root)

    if rows:
        rows.append(subtotal_row(grand_label, grand_totals(roots, keys),
                                 level=0, grand=True))
    return rows


# ── the three concrete trees ─────────────────────────────────────────────────

def work_breakdown_tree(company, project=None, work_type=None, wbs_ids=None):
    """``WorkBreakdown`` rooted per work type — the WBS taxonomy."""
    from project_management.models import WorkBreakdown
    from .domain import scope_to_company

    queryset = scope_to_company(WorkBreakdown.objects.all(), company).select_related(
        'work_type', 'work_type__project', 'parent')
    if project is not None:
        queryset = queryset.filter(work_type__project=project)
    if work_type is not None:
        queryset = queryset.filter(work_type=work_type)
    if wbs_ids is not None:
        queryset = queryset.filter(pk__in=wbs_ids)
    return sort_tree(build_tree(
        queryset,
        id_of=lambda wb: wb.pk,
        parent_of=lambda wb: wb.parent_id,
        label_of=lambda wb: wb.name,
        code_of=lambda wb: wb.code or '',
    ))


def project_works_tree(company, project=None, work_ids=None):
    """``ProjectWorks`` — the operational breakdown a BOQ header hangs off."""
    from project_management.models import ProjectWorks
    from .domain import scope_to_company

    queryset = scope_to_company(ProjectWorks.objects.all(), company).select_related(
        'project', 'parent_work')
    if project is not None:
        queryset = queryset.filter(project=project)
    if work_ids is not None:
        queryset = queryset.filter(pk__in=work_ids)
    return sort_tree(build_tree(
        queryset,
        id_of=lambda w: w.pk,
        parent_of=lambda w: w.parent_work_id,
        label_of=lambda w: w.project_work_name,
        code_of=lambda w: w.project_work_id,
    ))


def schedule_task_tree(schedule):
    """``ScheduleTask`` — the planning WBS. ``wbs_code`` is used only as a
    display code; the structure comes from ``parent_task``, which is the field
    that is actually enforced."""
    from project_management.planning_and_forecasting.models import ScheduleTask

    queryset = ScheduleTask.objects.filter(schedule=schedule).select_related('parent_task')
    return sort_tree(
        build_tree(
            queryset,
            id_of=lambda t: t.pk,
            parent_of=lambda t: t.parent_task_id,
            label_of=lambda t: t.task_name,
            code_of=lambda t: t.wbs_code or '',
        ),
        key=lambda node: (getattr(node.obj, 'sort_order', 0) or 0, node.label or ''),
    )
