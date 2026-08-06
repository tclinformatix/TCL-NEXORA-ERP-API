"""
Shared pieces for the three material-issue specs.

All three are **document-shaped**: consecutive rows sharing an `Issue Ref` become one
issue, with the header columns repeated on every row of the group. `Issue Ref` is a
label the user invents — the real `issue_no` is generated on save, and asking anyone
to predict it would be absurd.

Two things here are worth reading before changing them:

* **Cost centre resolution is by name, and names are not unique.** `CostCenter` has
  no code column at all: `cost_center_name` is a plain CharField and `short_name` is
  nullable. So an ambiguous name is reported as ambiguous rather than silently
  resolved to whichever row came back first.
* **A cost centre is effectively required.** `MaterialIssueService.submit_for_approval`
  refuses an issue without one, so importing drafts that have none would produce
  documents nobody can do anything with. Each spec therefore demands it up front,
  except where a source document supplies it.
"""
from decimal import Decimal

from cost_center.models import CostCenter
from project_management.models import Project

from ...models import MaterialIssue, MaterialIssueStatus
from ....models import Item, UnitOfMeasure
from ....warehouse_management.models import BinLocation, Warehouse

_ZERO = Decimal('0')

DOCUMENT_KEY = 'issue_ref'

#: Requisition statuses an issue may be raised against — mirrors
#: `material_issue_service._ISSUABLE_REQUISITION_STATUSES`.
ISSUABLE_REQUISITION_STATUSES = {'APPROVED', 'RECIEVED'}

#: Only budgeted lines are issued from a requisition; general items go free-form.
BUDGETED_LINE_TYPE = 'BUDGETED_BOQ_ITEMS'

#: How many receipts the from-GRN template offers. `issuable_grn_lines` costs a
#: handful of queries per receipt, and a template listing every receipt a company
#: ever approved would take longer to build than it saves. Only the dropdown is
#: capped — validation resolves a receipt by number directly, so a receipt outside
#: the list still imports fine if the user types it.
GRN_REFERENCE_LIMIT = 200


# ── Reference loaders ────────────────────────────────────────────────────────

def load_warehouses(ctx):
    return [
        {'code': code, 'name': name}
        for code, name in Warehouse.objects
        .filter(project__project_type__company_id=ctx.company_id, is_active=True)
        .order_by('code')
        .values_list('code', 'name')
    ]


def load_bins(ctx):
    """Bins carry their warehouse code so the dropdown narrows by warehouse."""
    return [
        {'code': code, 'name': name, 'warehouse_code': warehouse_code}
        for code, name, warehouse_code in BinLocation.objects
        .filter(
            warehouse__project__project_type__company_id=ctx.company_id,
            is_active=True,
        )
        .order_by('warehouse__code', 'code')
        .values_list('code', 'name', 'warehouse__code')
    ]


def load_projects(ctx):
    return [
        {'code': code, 'name': name}
        for code, name in Project.objects
        .filter(project_type__company_id=ctx.company_id)
        .order_by('project_code')
        .values_list('project_code', 'project_name')
    ]


def load_cost_centers(ctx):
    """
    Active cost centres, labelled with their project so a repeated name is at least
    distinguishable by eye before the server has to reject it.
    """
    return [
        {
            'code': name,
            'name': f'{project or "no project"}  ·  {kind}',
        }
        for name, project, kind in CostCenter.objects
        .filter(company_id=ctx.company_id, is_active=True)
        .order_by('cost_center_name')
        .values_list(
            'cost_center_name', 'cost_center_project__project_name', 'center_kind',
        )
    ]


def load_items(ctx):
    return [
        {'code': sku, 'name': name}
        for sku, name in Item.objects
        .filter(sub_category__category__company_id=ctx.company_id)
        .order_by('sku')
        .values_list('sku', 'name')
    ]


def load_uoms(ctx):
    return [
        {'code': symbol, 'name': name}
        for symbol, name in UnitOfMeasure.objects
        .filter(company_id=ctx.company_id)
        .order_by('symbol')
        .values_list('symbol', 'name')
    ]


def load_requisitions(ctx):
    """Requisitions with at least one budgeted line still to issue."""
    from django.db.models import F
    from requisition_management.models import Requisition

    issuable = set(
        Requisition.objects
        .filter(
            project__project_type__company_id=ctx.company_id,
            requisition_status__in=ISSUABLE_REQUISITION_STATUSES,
            line_items__requisition_item_type=BUDGETED_LINE_TYPE,
            line_items__issued_quantity__lt=F('line_items__requisition_quantity'),
        )
        .values_list('requisition_no', flat=True)
    )
    return [
        {'code': requisition_no, 'name': project or '—'}
        for requisition_no, project in Requisition.objects
        .filter(requisition_no__in=issuable)
        .order_by('-created_at')
        .values_list('requisition_no', 'project__project_name')
    ]


def load_requisition_lines(ctx):
    """
    Budgeted requisition lines with quantity still to issue, keyed by item SKU and
    carrying `requisition_no` for the dependent dropdown.
    """
    from django.db.models import F
    from requisition_management.models import RequisitionLineItem

    rows = []
    for sku, name, wanted, issued, requisition_no in (
        RequisitionLineItem.objects
        .filter(
            requisition__project__project_type__company_id=ctx.company_id,
            requisition__requisition_status__in=ISSUABLE_REQUISITION_STATUSES,
            requisition_item_type=BUDGETED_LINE_TYPE,
            issued_quantity__lt=F('requisition_quantity'),
        )
        .order_by('requisition__requisition_no', 'requisition_item__sku')
        .values_list(
            'requisition_item__sku', 'requisition_item__name',
            'requisition_quantity', 'issued_quantity',
            'requisition__requisition_no',
        )
    ):
        pending = (wanted or _ZERO) - (issued or _ZERO)
        rows.append({
            'code': sku,
            'name': f'{name}  (pending {pending:g})',
            'requisition_no': requisition_no,
        })
    return rows


def issuable_receipts(ctx):
    """
    Approved, unreversed receipts of this company, newest first, capped.

    Shared by the from-GRN reference loaders so the receipt list and the line list
    cannot disagree about which receipts are in play.
    """
    from inventory_management.manage_material_recieve.models import (
        GoodsReceiptNote,
        GoodsReceiptNoteStatus,
    )

    return list(
        GoodsReceiptNote.objects
        .filter(
            status=GoodsReceiptNoteStatus.APPROVED,
            is_reversed=False,
            warehouse__project__project_type__company_id=ctx.company_id,
        )
        .select_related('warehouse', 'purchase_order')
        .order_by('-created_at')[:GRN_REFERENCE_LIMIT]
    )


def load_issuable_grns(ctx):
    """Receipts with at least one line that still has issuable quantity."""
    from ...utils.material_issue_grn_service import issuable_grn_lines

    rows = []
    for receipt in issuable_receipts(ctx):
        lines = [
            row for row in issuable_grn_lines(receipt)
            if row['remaining_issuable'] > _ZERO
        ]
        if not lines:
            continue
        rows.append({
            'code': receipt.grn_no,
            'name': (
                f'{getattr(receipt.warehouse, "name", "—")}  ·  '
                f'{len(lines)} line(s) issuable'
            ),
        })
    return rows


def load_issuable_grn_lines(ctx):
    """
    Issuable receipt lines, keyed by the receipt's own line number and carrying
    `grn_no` for the dependent dropdown.

    Keyed by line number rather than SKU because a receipt can carry the same item
    on two lines (two batches, two purchase order lines) — and `resolve_grn_sourced_line`
    refuses an ambiguous item for exactly that reason.
    """
    from ...utils.material_issue_grn_service import issuable_grn_lines

    rows = []
    for receipt in issuable_receipts(ctx):
        for row in issuable_grn_lines(receipt):
            if row['remaining_issuable'] <= _ZERO:
                continue
            rows.append({
                'code': str(row['line_no']),
                'name': (
                    f'{row["item_sku"]} — {row["item_name"]}  '
                    f'(issuable {row["remaining_issuable"]:g})'
                ),
                'grn_no': receipt.grn_no,
            })
    return rows


# ── Cached resolution maps ───────────────────────────────────────────────────

def _cached(ctx, key, factory):
    cache = ctx.cache.setdefault('_mi_maps', {})
    if key not in cache:
        cache[key] = factory()
    return cache[key]


def _warehouse_map(ctx):
    return _cached(ctx, 'warehouses', lambda: {
        str(warehouse.code).strip().lower(): warehouse
        for warehouse in Warehouse.objects.filter(
            project__project_type__company_id=ctx.company_id,
        )
    })


def _bin_map(ctx):
    """Keyed by `(warehouse code, bin code)` — bin codes repeat across warehouses."""
    return _cached(ctx, 'bins', lambda: {
        (
            str(row.warehouse.code).strip().lower(),
            str(row.code).strip().lower(),
        ): row
        for row in BinLocation.objects.select_related('warehouse').filter(
            warehouse__project__project_type__company_id=ctx.company_id,
        )
    })


def _project_map(ctx):
    return _cached(ctx, 'projects', lambda: {
        str(project.project_code).strip().lower(): project
        for project in Project.objects.filter(
            project_type__company_id=ctx.company_id,
        )
    })


def _cost_center_map(ctx):
    """
    Name → list of cost centres. A list, not a single object, because the name is
    not unique and pretending otherwise would silently charge the wrong centre.
    """
    def build():
        mapping = {}
        for center in CostCenter.objects.select_related('cost_center_project').filter(
            company_id=ctx.company_id, is_active=True,
        ):
            mapping.setdefault(
                str(center.cost_center_name).strip().lower(), [],
            ).append(center)
        return mapping

    return _cached(ctx, 'cost_centers', build)


def _item_map(ctx):
    return _cached(ctx, 'items', lambda: {
        str(item.sku).strip().lower(): item
        for item in Item.objects.select_related('base_uom').filter(
            sub_category__category__company_id=ctx.company_id,
        )
    })


def _uom_map(ctx):
    return _cached(ctx, 'uoms', lambda: {
        str(uom.symbol).strip().lower(): uom
        for uom in UnitOfMeasure.objects.filter(company_id=ctx.company_id)
    })


# ── Resolvers ────────────────────────────────────────────────────────────────

def resolve_warehouse(ctx, code, errors, field='warehouse_code', required=True):
    token = str(code or '').strip()
    if not token:
        if required:
            errors.add('Warehouse Code is required.', field)
        return None
    warehouse = _warehouse_map(ctx).get(token.lower())
    if warehouse is None:
        errors.add(
            f'Warehouse "{token}" was not found for this company. '
            f'Pick one from the dropdown.',
            field,
        )
    return warehouse


def resolve_bin(ctx, warehouse, code, errors, field='bin_code'):
    """A bin is optional, but a bin from another warehouse is a real mistake."""
    token = str(code or '').strip()
    if not token or warehouse is None:
        return None
    location = _bin_map(ctx).get(
        (str(warehouse.code).strip().lower(), token.lower()),
    )
    if location is None:
        errors.add(
            f'Bin "{token}" does not exist in warehouse {warehouse.code}. '
            f'Leave it blank to draw at warehouse level.',
            field,
        )
    return location


def resolve_project(ctx, code, errors, field='project_code', required=False):
    token = str(code or '').strip()
    if not token:
        if required:
            errors.add('Project Code is required.', field)
        return None
    project = _project_map(ctx).get(token.lower())
    if project is None:
        errors.add(
            f'Project "{token}" was not found for this company.', field,
        )
    return project


def resolve_cost_center(ctx, name, project, errors, field='cost_center_name',
                        required=True):
    """
    Resolve a cost centre by name and enforce the project-ownership rule.

    `MaterialIssue.clean` rejects a cost centre that belongs to a *different*
    project than the issue's, so checking it here means the user finds out at review
    time instead of watching the commit fail.
    """
    token = str(name or '').strip()
    if not token:
        if required:
            errors.add(
                'Cost Center is required — a material issue cannot be submitted '
                'for approval without one.',
                field,
            )
        return None

    matches = _cost_center_map(ctx).get(token.lower()) or []
    if not matches:
        errors.add(
            f'Cost Center "{token}" was not found for this company.', field,
        )
        return None

    if project is not None:
        owned = [
            center for center in matches
            if center.cost_center_project_id in (None, project.pk)
        ]
        if not owned:
            errors.add(
                f'Cost Center "{token}" belongs to another project, so it cannot be '
                f'charged by an issue on project {project.project_code}.',
                field,
            )
            return None
        matches = owned

    if len(matches) > 1:
        projects = ', '.join(
            str(getattr(center.cost_center_project, 'project_code', 'no project'))
            for center in matches
        )
        errors.add(
            f'Cost Center "{token}" is ambiguous — {len(matches)} centres share that '
            f'name ({projects}). Rename them or set a Project Code so only one '
            f'applies.',
            field,
        )
        return None

    return matches[0]


def resolve_item(ctx, sku, errors, field='item_sku'):
    token = str(sku or '').strip()
    if not token:
        errors.add('Item SKU is required.', field)
        return None
    item = _item_map(ctx).get(token.lower())
    if item is None:
        errors.add(
            f'Item "{token}" was not found for this company. '
            f'Pick one from the dropdown.',
            field,
        )
    return item


def resolve_batch(ctx, item, batch_number, errors, field='batch_number'):
    """
    An existing batch of this item, by batch number.

    Deliberately NOT `resolve_line_batch`, which the screens pass a `batch_number`
    to: that helper *registers* the batch if it does not exist, which is right for a
    receipt and wrong for an issue — a typo would silently create an empty batch and
    then fail at approval with nothing to draw from. An issue either names a batch
    that exists or leaves it blank for FEFO.
    """
    token = str(batch_number or '').strip()
    if not token or item is None:
        return None

    from ....models import Batch

    matches = list(
        Batch.objects.filter(
            company_id=ctx.company_id, item=item, batch_number=token,
        )[:2]
    )
    if not matches:
        errors.add(
            f'Batch "{token}" does not exist for item {item.sku}. Leave it blank to '
            f'let the earliest-expiry batch be chosen at approval.',
            field,
        )
        return None
    if len(matches) > 1:
        errors.add(
            f'Batch "{token}" is recorded more than once for item {item.sku}; '
            f'it cannot be resolved unambiguously.',
            field,
        )
        return None
    return matches[0]


def resolve_uom(ctx, symbol, errors, field='uom_symbol'):
    """The unit a quantity was entered in. Blank means "already in the base unit"."""
    token = str(symbol or '').strip()
    if not token:
        return None
    uom = _uom_map(ctx).get(token.lower())
    if uom is None:
        errors.add(
            f'Unit "{token}" was not found for this company.', field,
        )
    return uom


def check_uom_convertible(item, uom, errors, field='uom_symbol'):
    """
    Prove the entered unit can reach the item's base unit *before* commit.

    `resolve_line_quantity` raises when no `UoMConversion` exists, and a raise
    during commit costs the user the whole document. Running the same conversion
    here turns that into a row-level message at review time.
    """
    if item is None or uom is None:
        return None
    from ....stock_management.utils.uom_resolver import to_base_quantity

    try:
        to_base_quantity(item, Decimal('1'), uom)
    except Exception as exc:
        errors.add(_text(exc), field)
        return None
    return uom


def parse_issue_date(value, errors, field='issue_date'):
    """`MaterialIssue.clean` refuses a future issue date; catch it at review time."""
    from datetime import date, datetime

    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        value = value.date()
    if not isinstance(value, date):
        try:
            value = datetime.strptime(str(value).strip()[:10], '%Y-%m-%d').date()
        except (TypeError, ValueError):
            errors.add('Invalid Issue Date. Use YYYY-MM-DD.', field)
            return None
    if value > date.today():
        errors.add('Issue Date cannot be in the future.', field)
        return None
    return value


def decimal_or_none(value):
    if value in (None, ''):
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


def split_serials(value):
    """Serial numbers arrive as one cell: comma, semicolon or newline separated."""
    if value in (None, ''):
        return []
    text = str(value)
    for separator in (';', '\n', '\r', '|'):
        text = text.replace(separator, ',')
    return [token.strip() for token in text.split(',') if token.strip()]


def draft_issues(ctx):
    """
    Every draft issue of this company — the bulk-submit candidate set.

    Deliberately identical across all three specs: submission is source-independent
    (one `MaterialIssueService.submit_for_approval` handles all of them) and a user
    ticking rows in the list does not think in terms of which spec created them.
    """
    return MaterialIssue.objects.filter(
        status=MaterialIssueStatus.DRAFT,
        company_id=ctx.company_id,
    )


def submit_draft(ctx, object_id):
    """Submit one draft issue for approval. Shared by all three specs."""
    from ...utils.material_issue_service import MaterialIssueService

    issue = draft_issues(ctx).filter(pk=object_id).first()
    if issue is None:
        raise ValueError(
            'This material issue is no longer a draft for the selected company, '
            'so it cannot be submitted.'
        )
    MaterialIssueService().submit_for_approval(issue, ctx.employee)
    return f'{issue.issue_no} submitted for approval'


def _text(exc):
    try:
        from system_manager.error_flattener import flatten_error

        return str(flatten_error(exc))
    except Exception:
        return str(exc)
