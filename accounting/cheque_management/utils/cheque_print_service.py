"""
Cheque print service — industry-standard overlay printing.

We render ONLY the variable fields (date, payee, amount in words/figures, crossing,
signatory) at exact millimetre coordinates onto a blank page sized like the cheque;
the pre-printed cheque paper supplies the background + MICR. A per-template
calibration offset nudges the whole layout to match a specific printer.
"""

import io
from decimal import Decimal

from django.utils import timezone
from reportlab.pdfgen import canvas
from reportlab.lib.units import mm

from accounting.cheque_management.models import (
    Cheque, ChequePrintTemplate, ChequePrintLog, DEFAULT_CHEQUE_FIELDS, ChequeDirection,
)
from accounting.cheque_management.utils.amount_to_words import amount_to_words


def _currency_code(cheque):
    try:
        return getattr(cheque.bank_account.currency, "code", None) or "BDT"
    except Exception:
        return "BDT"


def _split_words(text, max_chars=58):
    """Split the amount-in-words across at most two cheque lines on a word boundary."""
    if len(text) <= max_chars:
        return text, ""
    cut = text.rfind(" ", 0, max_chars)
    if cut == -1:
        cut = max_chars
    return text[:cut].strip(), text[cut:].strip()


class ChequePrintService:

    # ── field text resolution ────────────────────────────────────────────────
    def field_values(self, cheque):
        issued = cheque.direction == ChequeDirection.ISSUED
        words = amount_to_words(cheque.amount, _currency_code(cheque))
        l1, l2 = _split_words(words)
        figures = f"**{Decimal(str(cheque.amount)):,.2f}**"
        the_date = cheque.cheque_date.strftime("%d   %m   %Y") if cheque.cheque_date else ""
        # DDMMYYYY digits for the per-box date layout (Bangladeshi cheque style)
        date_digits = cheque.cheque_date.strftime("%d%m%Y") if cheque.cheque_date else ""
        return {
            "date": the_date,
            "date_digits": date_digits,
            "payee_name": (cheque.payee_name if issued else cheque.drawer_name) or "",
            "amount_words_line1": l1,
            "amount_words_line2": l2,
            "amount_figures": figures,
            "ac_payee_crossing": "",  # filled from template.crossing_text at render time
            "signatory": "",
            "memo": cheque.remarks or "",
        }

    @staticmethod
    def _date_box_positions(spec, digits, ox, oy):
        """Per-digit positions for a boxed date (DDMMYYYY). `box_spacing` is the
        mm step between boxes; `group_gap` adds extra mm after DD and after MM."""
        base_x = float(spec.get("x_mm", 0)) + float(ox)
        y = float(spec.get("y_mm", 0)) + float(oy)
        spacing = float(spec.get("box_spacing", 0) or 0)
        gap = float(spec.get("group_gap", 0) or 0)
        out, x = [], base_x
        for i, ch in enumerate(digits):
            out.append((ch, x, y))
            x += spacing
            if i in (1, 3):  # after DD and after MM
                x += gap
        return out

    @staticmethod
    def _is_date_boxes(key, spec):
        return key == "date" and float(spec.get("box_spacing", 0) or 0) > 0

    def _layout(self, template):
        fields = template.fields or {}
        merged = {}
        for key, default in DEFAULT_CHEQUE_FIELDS.items():
            merged[key] = {**default, **(fields.get(key) or {})}
        # include any custom keys the user added
        for key, spec in fields.items():
            if key not in merged:
                merged[key] = spec
        return merged

    def _offsets(self, template, override=None):
        if override:
            return Decimal(str(override.get("x", 0))), Decimal(str(override.get("y", 0)))
        return template.calibration_offset_x or Decimal("0"), template.calibration_offset_y or Decimal("0")

    # ── preview (no side effects) ────────────────────────────────────────────
    def preview_payload(self, cheque, template):
        layout = self._layout(template)
        values = self.field_values(cheque)
        ox, oy = self._offsets(template)
        out = []
        for key, spec in layout.items():
            if not spec.get("enabled"):
                continue
            if self._is_date_boxes(key, spec):
                digits = values.get("date_digits", "")
                if not digits:
                    continue
                out.append({
                    "key": key, "mode": "boxes",
                    "x_mm": float(spec.get("x_mm", 0)) + float(ox),
                    "y_mm": float(spec.get("y_mm", 0)) + float(oy),
                    "font_size": spec.get("font_size", 11),
                    "align": "left",
                    "text": digits,
                    "box_spacing": float(spec.get("box_spacing", 0) or 0),
                    "group_gap": float(spec.get("group_gap", 0) or 0),
                })
                continue
            text = template.crossing_text if key == "ac_payee_crossing" else values.get(key, "")
            if not text:
                continue
            out.append({
                "key": key,
                "x_mm": float(spec.get("x_mm", 0)) + float(ox),
                "y_mm": float(spec.get("y_mm", 0)) + float(oy),
                "font_size": spec.get("font_size", 10),
                "align": spec.get("align", "left"),
                "text": text,
            })
        return {
            "page_width_mm": float(template.page_width_mm),
            "page_height_mm": float(template.page_height_mm),
            "fields": out,
        }

    # ── PDF builders ─────────────────────────────────────────────────────────
    def _draw_field(self, c, page_h_mm, spec, text, ox, oy):
        x = (float(spec.get("x_mm", 0)) + float(ox)) * mm
        y = (page_h_mm - (float(spec.get("y_mm", 0)) + float(oy))) * mm
        c.setFont("Helvetica", spec.get("font_size", 10))
        align = spec.get("align", "left")
        if align == "right":
            c.drawRightString(x, y, text)
        elif align == "center":
            c.drawCentredString(x, y, text)
        else:
            c.drawString(x, y, text)

    def build_pdf(self, cheque, template):
        layout = self._layout(template)
        values = self.field_values(cheque)
        ox, oy = self._offsets(template)
        w, h = float(template.page_width_mm), float(template.page_height_mm)

        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=(w * mm, h * mm))
        for key, spec in layout.items():
            if not spec.get("enabled"):
                continue
            if self._is_date_boxes(key, spec):
                digits = values.get("date_digits", "")
                if digits:
                    c.setFont("Helvetica", spec.get("font_size", 11))
                    for ch, cx, cy in self._date_box_positions(spec, digits, ox, oy):
                        c.drawString(cx * mm, (h - cy) * mm, ch)
                continue
            text = template.crossing_text if key == "ac_payee_crossing" else values.get(key, "")
            if text:
                self._draw_field(c, h, spec, text, ox, oy)
        c.showPage()
        c.save()
        return buf.getvalue()

    def test_print(self, template, sample_cheque_values=None):
        """Calibration sheet: a cheque-sized page with corner crop marks, a faint
        1-cm grid, and the field layout filled with sample text so the user can
        nudge the calibration offsets until it lines up on real cheque paper."""
        layout = self._layout(template)
        ox, oy = self._offsets(template)
        w, h = float(template.page_width_mm), float(template.page_height_mm)

        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=(w * mm, h * mm))

        # faint grid every 10mm
        c.setStrokeColorRGB(0.85, 0.85, 0.85)
        c.setLineWidth(0.25)
        x = 0
        while x <= w:
            c.line(x * mm, 0, x * mm, h * mm)
            x += 10
        y = 0
        while y <= h:
            c.line(0, y * mm, w * mm, y * mm)
            y += 10

        # corner crop marks
        c.setStrokeColorRGB(0, 0, 0)
        c.setLineWidth(0.6)
        for (cx, cy) in [(0, 0), (w, 0), (0, h), (w, h)]:
            c.line(cx * mm, cy * mm, (cx + (5 if cx == 0 else -5)) * mm, cy * mm)
            c.line(cx * mm, cy * mm, cx * mm, (cy + (5 if cy == 0 else -5)) * mm)

        samples = sample_cheque_values or {
            "date": "01   01   2026",
            "date_digits": "01012026",
            "payee_name": "SAMPLE PAYEE NAME",
            "amount_words_line1": "Taka One Lakh Twenty Three Thousand Four Hundred",
            "amount_words_line2": "Fifty Six Only",
            "amount_figures": "**123,456.00**",
            "ac_payee_crossing": template.crossing_text,
            "signatory": "Authorised Signatory",
            "memo": "Calibration sample",
        }
        for key, spec in layout.items():
            if self._is_date_boxes(key, spec):
                c.setFont("Helvetica", spec.get("font_size", 11))
                for ch, cx, cy in self._date_box_positions(spec, samples["date_digits"], ox, oy):
                    c.drawString(cx * mm, (h - cy) * mm, ch)
                continue
            text = samples.get(key, key)
            if spec.get("enabled") or key in ("signatory", "memo"):
                self._draw_field(c, h, spec, text, ox, oy)

        c.showPage()
        c.save()
        return buf.getvalue()

    # ── render + audit ───────────────────────────────────────────────────────
    def render(self, cheque, template, is_reprint=False, reason="", user=None, user_name=""):
        pdf = self.build_pdf(cheque, template)
        cheque.print_count = (cheque.print_count or 0) + 1
        cheque.save(update_fields=["print_count"])
        log = ChequePrintLog.objects.create(
            cheque=cheque,
            template=template,
            printed_by=user if _is_db_user(user) else None,
            printed_by_name=user_name or "",
            is_reprint=is_reprint,
            reason=reason or "",
            calibration_used={
                "x": str(template.calibration_offset_x),
                "y": str(template.calibration_offset_y),
                "at": timezone.now().isoformat(),
            },
        )
        return pdf, log


def _is_db_user(user):
    try:
        from authentication.models import ERPUserModel
        return isinstance(user, ERPUserModel) and getattr(user, "pk", None)
    except Exception:
        return False
