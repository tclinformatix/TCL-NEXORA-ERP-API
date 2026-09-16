import hashlib
import json
import re
from dataclasses import dataclass, field, asdict
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Prefetch

from ..models import DailyRequisitionSummaryHeader, DailyRequisitionSummaryLineItem, RequisitionSummaryHeader

CATEGORY_ORDER = [
    RequisitionSummaryHeader.DISEL,
    RequisitionSummaryHeader.SUB_CONTRACTOR_FOODING,
    RequisitionSummaryHeader.BOQ_ITEM,
    RequisitionSummaryHeader.STAFF_MESS_FOODING,
    RequisitionSummaryHeader.OVERHEAD,
]
CATEGORY_LABELS = dict(RequisitionSummaryHeader.choices)

PURPOSE_MAX_CHARS = 240

# Internal references that must never reach the summary.
_NOISE_PATTERNS = [
    re.compile(r"\bBOQ\s*(?:NO|No|no)?\.?\s*[:\-]?\s*[A-Z]{2,}[A-Z0-9.]*-\d{4}-\d+\b", re.IGNORECASE),
    re.compile(r"\bReference\s*[:\-]?\s*\d+\s*:?", re.IGNORECASE),
    re.compile(r"\bprev(?:ious)?\.?\s*req(?:uisition)?\.?\s*(?:no|number)?\.?\s*[:\-]?\s*[\w\-/]+", re.IGNORECASE),
    re.compile(r"\breq(?:uisition)?\.?\s*(?:no|number)\.?\s*[:\-]?\s*[\w\-/]+", re.IGNORECASE),
    re.compile(r"\b\d{6}-\d{3,}\b"),
]


def _group_indian(integer_digits):
    """1234567 -> 12,34,567 (the grouping the site teams read)."""
    if len(integer_digits) <= 3:
        return integer_digits
    head, tail = integer_digits[:-3], integer_digits[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups + [tail])


def format_money(value):
    """Amounts and rates: lakh grouping, decimals only when they carry value."""
    value = Decimal(value or 0).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    sign = "-" if value < 0 else ""
    integer, _, fraction = f"{abs(value):.2f}".partition(".")
    grouped = _group_indian(integer)
    return f"{sign}{grouped}" if fraction == "00" else f"{sign}{grouped}.{fraction}"


def format_quantity(value):
    """Quantities: up to 3 decimals, trailing zeros dropped, grouped like money (12,000)."""
    value = Decimal(value or 0).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    text = f"{value:f}".rstrip("0").rstrip(".")
    integer, dot, fraction = text.partition(".")
    return f"{_group_indian(integer)}{dot}{fraction}"


def clean_purpose(remarks):
    text = remarks or ""
    for pattern in _NOISE_PATTERNS:
        text = pattern.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip(" :;,-–—|")
    if len(text) > PURPOSE_MAX_CHARS:
        text = text[:PURPOSE_MAX_CHARS].rsplit(" ", 1)[0] + "…"
    return text


@dataclass
class ItemFact:
    id: int
    category: str
    item: str
    qty: str
    unit: str
    rate: str
    amount: str
    purpose: str

    def for_prompt(self):
        data = {"id": self.id, "item": self.item}
        if self.qty:
            data["qty"] = self.qty
            if self.unit:
                data["unit"] = self.unit
        if self.rate:
            data["rate"] = self.rate
        data["amount"] = self.amount
        if self.purpose:
            data["purpose"] = self.purpose
        return data


@dataclass
class HeaderFacts:
    header_id: int
    project_name: str
    stored_fingerprint: str
    stored_status: str
    items: list = field(default_factory=list)

    def fingerprint(self, prompt_version, model):
        payload = json.dumps(
            {"v": prompt_version, "m": model, "items": [asdict(i) for i in self.items]},
            sort_keys=True, ensure_ascii=False,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _line_fact(line_item):
    line = line_item.requisition_line
    staged = line_item.staged_quantity if line_item.staged_quantity is not None else line.requisition_quantity
    unit = ""
    if line.unit_id:
        unit = (line.unit.symbol or line.unit.name or "").strip()
    has_qty = staged is not None and Decimal(staged) > 0
    rate = line.unit_price or Decimal("0")
    if has_qty and rate > 0 and abs(Decimal(staged) * rate - (line_item.amount or 0)) >= Decimal("0.01"):
        # qty @ rate would not equal the stored amount (e.g. lines added before per-line
        # amounts were fixed); printing the rate would state a false equation.
        rate = Decimal("0")
    return ItemFact(
        id=line_item.pk,
        category=line_item.header_type,
        item=(line.requisition_item.name if line.requisition_item_id else "").strip(),
        qty=format_quantity(staged) if has_qty else "",
        unit=unit if has_qty else "",
        rate=format_money(rate) if has_qty and rate > 0 else "",
        amount=format_money(line_item.amount),
        purpose=clean_purpose(line.requisition_remarks),
    )


def build_header_facts(date, header_ids=None):
    """Every header for the date with its items, in exactly two queries."""
    lines = DailyRequisitionSummaryLineItem.objects.select_related(
        "requisition_line__requisition_item",
        "requisition_line__unit",
    ).only(
        "id", "header_type", "amount", "staged_quantity", "summary_header_id",
        "requisition_line__requisition_quantity", "requisition_line__unit_price",
        "requisition_line__requisition_remarks", "requisition_line__requisition_item_id",
        "requisition_line__unit_id",
        "requisition_line__requisition_item__name",
        "requisition_line__unit__symbol", "requisition_line__unit__name",
    ).order_by("id")

    headers = DailyRequisitionSummaryHeader.objects.filter(date=date).select_related("project").only(
        "id", "summary_fingerprint", "summary_status", "project__project_name",
    ).prefetch_related(Prefetch("summary_header", queryset=lines, to_attr="prefetched_lines")).order_by("project__project_name")
    if header_ids:
        headers = headers.filter(pk__in=header_ids)

    rank = {c: i for i, c in enumerate(CATEGORY_ORDER)}
    result = []
    for header in headers:
        items = sorted(
            (_line_fact(li) for li in header.prefetched_lines),
            key=lambda f: (rank.get(f.category, len(rank)), f.id),
        )
        result.append(HeaderFacts(
            header_id=header.pk,
            project_name=header.project.project_name,
            stored_fingerprint=header.summary_fingerprint or "",
            stored_status=header.summary_status,
            items=items,
        ))
    return result
