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
# Each purpose of a merged item is kept shorter, so several of them still fit one phrase.
MERGED_PURPOSE_MAX_CHARS = 120

# A shortened text must still read as finished: never an ellipsis, never a dangling connector.
_ELLIPSIS = re.compile(r"\s*(?:…|\.{2,})\s*")
TRAILING_CONNECTOR = re.compile(r"(?:\s+(?:for|of|and|or|the|to|with|in|on|at|by|from|per|&|@|=))+\s*$", re.IGNORECASE)
# A comma/semicolon, or a full stop that ends a sentence (not "Ltd.)" or "3.58"), a spaced
# dash, or an opening bracket.
_CLAUSE_BREAK = re.compile(r"[,;](?=\s|[.,;]|[A-Z])|\.(?=\s+[A-Z]|[A-Z,;])|\s+-\s+|\s+\(")

# Catalogue stand-ins for "nothing specific": the item "other" with the unit
# "Not Applicable - N/A". The real item is in the remarks, and neither word may reach the sheet.
PLACEHOLDER = re.compile(
    r"^\s*(?:n\s*/\s*a|not\s+applicable(?:\s*-\s*n\s*/\s*a)?|none|nil|other|others|misc(?:ellaneous)?|general|-+)\s*$",
    re.IGNORECASE,
)
# "Diesel for Excavator", "Diesel for Dump truck": one item bought for several things.
_ITEM_FOR = re.compile(r"^(.+?)\s+for\s+(.+)$", re.IGNORECASE)


def split_item(name):
    """'Diesel for Excavator' -> ('Diesel', 'Excavator'); anything else -> (name, '')."""
    match = _ITEM_FOR.match(name or "")
    if match and match.group(1).strip() and match.group(2).strip():
        return match.group(1).strip(), match.group(2).strip()
    return (name or "").strip(), ""


def _unit_key(unit):
    return re.sub(r"[^a-z0-9]", "", unit.lower())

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


def shorten(text, limit):
    """
    Fit text into about limit characters so it still reads as complete: cut at a clause
    break, never inside one where it can be helped, then drop whatever connector or open
    bracket was left hanging. No ellipsis — the summary line is printed as is, and a
    trailing "…" reads as a cut-off entry.

    Preference: the last break within the limit (if it keeps at least half), else the
    first break a little past it ("from 16 Aug 2026 to 31 Aug 2026", not "... to 31"),
    else a word boundary.
    """
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= limit:
        return text
    breaks = [m.start() for m in _CLAUSE_BREAK.finditer(text)]
    within = [b for b in breaks if limit // 2 <= b <= limit]
    past = [b for b in breaks if limit < b <= limit + limit // 4]
    if within:
        head = text[:within[-1]]
    elif past:
        head = text[:past[0]]
    else:
        head = text[:limit].rsplit(" ", 1)[0]
    if head.count("(") > head.count(")"):
        head = head[:head.rfind("(")]
    return TRAILING_CONNECTOR.sub("", head).strip(" ,;:-–—/&.")


def clean_purpose(remarks, limit=PURPOSE_MAX_CHARS):
    text = _ELLIPSIS.sub(" ", remarks or "")
    for pattern in _NOISE_PATTERNS:
        text = pattern.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip(" :;,-–—|")
    return shorten(text, limit)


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
    # Distinct purposes of the lines merged into this fact; purpose holds them joined.
    purposes: list = field(default_factory=list)
    lines: int = 1
    # What a merged item was bought for, taken from item names: diesel for each machine.
    used_for: list = field(default_factory=list)

    def for_prompt(self):
        data = {"id": self.id}
        if self.item:
            data["item"] = self.item
        if self.used_for:
            data["used_for"] = self.used_for
        if self.qty:
            data["qty"] = self.qty
            if self.unit:
                data["unit"] = self.unit
        if self.rate:
            data["rate"] = self.rate
        data["amount"] = self.amount
        if len(self.purposes) > 1:
            data["purposes"] = self.purposes
        elif self.purpose:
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


@dataclass
class _Line:
    id: int
    category: str
    item_id: int
    item: str
    unit_id: int
    unit: str
    qty: Decimal      # None when the line carries no quantity
    rate: Decimal     # 0 when it can't be printed
    amount: Decimal
    remarks: str


def _line(line_item):
    line = line_item.requisition_line
    staged = line_item.staged_quantity if line_item.staged_quantity is not None else line.requisition_quantity
    unit = ""
    if line.unit_id:
        unit = (line.unit.symbol or line.unit.name or "").strip()
    qty = Decimal(staged) if staged is not None and Decimal(staged) > 0 else None
    amount = line_item.amount or Decimal("0")
    rate = line.unit_price or Decimal("0")
    if qty and rate > 0 and abs(qty * rate - amount) >= Decimal("0.01"):
        # qty @ rate would not equal the stored amount (e.g. lines added before per-line
        # amounts were fixed); printing the rate would state a false equation.
        rate = Decimal("0")
    item = (line.requisition_item.name if line.requisition_item_id else "").strip()
    if PLACEHOLDER.match(item):
        item = ""
    if PLACEHOLDER.match(unit):
        unit = ""
        if qty == 1:
            # "1 @ 400 = (400)" says nothing the amount doesn't; a count like 4 still does.
            qty, rate = None, Decimal("0")
    return _Line(
        id=line_item.pk, category=line_item.header_type,
        item_id=line.requisition_item_id, item=item,
        unit_id=line.unit_id, unit=unit, qty=qty, rate=rate if qty else Decimal("0"), amount=amount,
        remarks=line.requisition_remarks,
    )


def _merge_key(line):
    """
    Lines of one item in one unit, within a category, become one phrase. The item is
    matched by name before any "for …": Diesel for Excavator and Diesel for Dump truck are
    separate catalogue entries but the same diesel. A line with no real item (a
    placeholder like "other") only merges with another whose purpose reads the same,
    since its remarks are all that says what it was.
    """
    if line.item:
        return (line.category, "item", split_item(line.item)[0].lower(), _unit_key(line.unit))
    purpose = clean_purpose(line.remarks).lower()
    return (line.category, "text", purpose) if purpose else (line.category, "line", line.id)


def _fact(group):
    first = group[0]
    merged = len(group) > 1
    amount = sum((line.amount for line in group), Decimal("0"))
    qty = sum((line.qty for line in group), Decimal("0")) if all(line.qty for line in group) else None
    rates = {line.rate for line in group}
    rate = rates.pop() if qty and len(rates) == 1 else Decimal("0")
    if rate and abs(qty * rate - amount) >= Decimal("0.01"):
        rate = Decimal("0")

    limit = MERGED_PURPOSE_MAX_CHARS if merged else PURPOSE_MAX_CHARS
    purposes = {}
    for line in group:
        purpose = clean_purpose(line.remarks, limit)
        if purpose:
            purposes.setdefault(purpose.lower(), purpose)
    purposes = list(purposes.values())

    names = list(dict.fromkeys(line.item for line in group))
    item, used_for = first.item, []
    if len(names) > 1:
        item = split_item(first.item)[0]
        targets = {}
        for name in names:
            target = split_item(name)[1]
            if target:
                targets.setdefault(target.lower(), target)
        used_for = list(targets.values())
    return ItemFact(
        id=first.id,
        category=first.category,
        item=item,
        used_for=used_for,
        qty=format_quantity(qty) if qty else "",
        unit=first.unit if qty else "",
        rate=format_money(rate) if rate > 0 else "",
        amount=format_money(amount),
        purpose="; ".join(purposes),
        purposes=purposes,
        lines=len(group),
    )


def merge_lines(lines):
    """Group repeated items (figures summed here, never by the model), keeping each group
    where its first line sat."""
    groups = {}
    for line in lines:
        groups.setdefault(_merge_key(line), []).append(line)
    return [_fact(group) for group in groups.values()]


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
            merge_lines(_line(li) for li in header.prefetched_lines),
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
