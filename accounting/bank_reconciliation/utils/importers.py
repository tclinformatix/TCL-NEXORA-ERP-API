"""
Statement importers — normalise an uploaded bank statement into a list of dicts:
    {line_date, value_date, description, bank_ref, amount(signed Decimal)}

CSV (stdlib) and Excel (openpyxl) are implemented. MT940 / CAMT.053 / OFX are
deferred (optional dependencies) and raise a clear, actionable error until enabled.
"""

import csv
import io
from datetime import datetime
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError


def _parse_date(value):
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if hasattr(value, 'year') and hasattr(value, 'month'):  # date
        return value
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(str(value).strip(), fmt).date()
        except ValueError:
            continue
    raise ValidationError(f"Unrecognised date format: {value!r}")


def _to_decimal(value):
    if value in (None, ""):
        return Decimal("0")
    try:
        return Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        raise ValidationError(f"Invalid amount: {value!r}")


def _signed_amount(row):
    """Support either a single signed 'amount' column or separate debit/credit columns."""
    if row.get("amount") not in (None, ""):
        return _to_decimal(row.get("amount"))
    credit = _to_decimal(row.get("credit"))   # money into bank (+)
    debit = _to_decimal(row.get("debit"))     # money out of bank (-)
    return credit - debit


def _normalise_rows(rows):
    out = []
    for row in rows:
        lower = {(k or "").strip().lower(): v for k, v in row.items()}
        line_date = _parse_date(lower.get("date") or lower.get("line_date") or lower.get("transaction date"))
        if not line_date:
            continue
        out.append({
            "line_date": line_date,
            "value_date": _parse_date(lower.get("value_date") or lower.get("value date")) or line_date,
            "description": (lower.get("description") or lower.get("narration") or lower.get("particulars") or "").strip(),
            "bank_ref": (lower.get("ref") or lower.get("bank_ref") or lower.get("reference") or lower.get("cheque no") or "").strip(),
            "amount": _signed_amount(lower),
        })
    return out


def parse_csv(file_obj):
    raw = file_obj.read()
    text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw
    reader = csv.DictReader(io.StringIO(text))
    return _normalise_rows(reader)


def parse_excel(file_obj):
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise ValidationError("openpyxl is required for Excel import.")
    wb = load_workbook(file_obj, read_only=True, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return []
    headers = [str(h).strip().lower() if h is not None else "" for h in rows[0]]
    dict_rows = [dict(zip(headers, r)) for r in rows[1:]]
    return _normalise_rows(dict_rows)


def _read_text(file_obj):
    raw = file_obj.read()
    return raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw


def parse_mt940(file_obj):
    """SWIFT MT940 — :61: statement line (+ optional :86: narrative). Stdlib parser."""
    import re
    text = _read_text(file_obj)
    out = []
    pending = None
    # :61:YYMMDD[MMDD](C|D|RC|RD)amount...   amount uses comma decimal
    line_re = re.compile(r"^:61:(\d{6})(\d{4})?(RC|RD|C|D)([0-9,]+)")
    for raw_line in text.splitlines():
        line = raw_line.strip()
        m = line_re.match(line)
        if m:
            if pending:
                out.append(pending)
            ymd, mmdd, cd, amt = m.groups()
            value_date = datetime.strptime(ymd, "%y%m%d").date()
            amount = Decimal(amt.replace(",", "."))
            if cd in ("D", "RD"):
                amount = -amount
            pending = {"line_date": value_date, "value_date": value_date,
                       "description": "", "bank_ref": "", "amount": amount}
        elif line.startswith(":86:") and pending is not None:
            pending["description"] = line[4:].strip()
        elif pending is not None and line and not line.startswith(":"):
            pending["description"] = (pending["description"] + " " + line).strip()
    if pending:
        out.append(pending)
    return out


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def parse_camt053(file_obj):
    """ISO 20022 CAMT.053 — namespace-agnostic ElementTree parse of <Ntry> elements."""
    import xml.etree.ElementTree as ET
    text = _read_text(file_obj)
    root = ET.fromstring(text)
    out = []
    for ntry in root.iter():
        if _local(ntry.tag) != "Ntry":
            continue
        amount = Decimal("0")
        cd = "CRDT"
        line_date = None
        desc = ""
        ref = ""
        for el in ntry.iter():
            t = _local(el.tag)
            if t == "Amt" and el.text:
                amount = Decimal(el.text.strip())
            elif t == "CdtDbtInd" and el.text:
                cd = el.text.strip()
            elif t == "Dt" and el.text and line_date is None:
                try:
                    line_date = datetime.strptime(el.text.strip()[:10], "%Y-%m-%d").date()
                except ValueError:
                    pass
            elif t in ("Ustrd", "AddtlNtryInf") and el.text and not desc:
                desc = el.text.strip()
            elif t in ("AcctSvcrRef", "EndToEndId") and el.text and not ref:
                ref = el.text.strip()
        if line_date is None:
            continue
        if cd == "DBIT":
            amount = -amount
        out.append({"line_date": line_date, "value_date": line_date,
                    "description": desc, "bank_ref": ref, "amount": amount})
    return out


def parse_ofx(file_obj):
    """OFX (SGML/XML) — minimal stdlib parser of <STMTTRN> blocks."""
    import re
    text = _read_text(file_obj)
    out = []
    for block in re.findall(r"<STMTTRN>(.*?)</STMTTRN>", text, re.DOTALL | re.IGNORECASE):
        def tag(name):
            m = re.search(rf"<{name}>([^<\r\n]+)", block, re.IGNORECASE)
            return m.group(1).strip() if m else ""
        amt = tag("TRNAMT")
        dt = tag("DTPOSTED")[:8]
        if not amt or not dt:
            continue
        out.append({
            "line_date": datetime.strptime(dt, "%Y%m%d").date(),
            "value_date": datetime.strptime(dt, "%Y%m%d").date(),
            "description": tag("NAME") or tag("MEMO"),
            "bank_ref": tag("FITID"),
            "amount": Decimal(amt),
        })
    return out


def parse_statement(file_obj, source_format):
    fmt = (source_format or "").upper()
    if fmt == "CSV":
        return parse_csv(file_obj)
    if fmt == "EXCEL":
        return parse_excel(file_obj)
    if fmt == "MT940":
        return parse_mt940(file_obj)
    if fmt == "CAMT053":
        return parse_camt053(file_obj)
    if fmt == "OFX":
        return parse_ofx(file_obj)
    raise ValidationError(f"Unsupported statement format: {source_format!r}")
