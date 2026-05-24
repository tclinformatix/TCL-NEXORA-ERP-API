import json
import logging
import os

from openai import OpenAI
from ..models import DailyRequisitionSummaryHeader

logger = logging.getLogger(__name__)


class RequisitionAISummarizer:

    def __init__(self):
        self.openai = OpenAI(base_url='http://localhost:11434/v1', api_key='ollama')
        self.model = self.get_model_name

    @property
    def get_model_name(self):
        return os.environ.get('model_name', 'llama3.2:3b')

    def _prepare_context(self, date):
        try:
            context = {}
            headers = DailyRequisitionSummaryHeader.objects.select_related('project').filter(date=date)
            for header in headers:
                line_items = header.summary_header.select_related(
                    'requisition_line',
                    'requisition_line__requisition',
                ).all()
                project_key = f"{header.project.project_name}-{header.project.project_code}"
                context[project_key] = {
                    "header_id": header.pk,
                    "items": [
                        {
                            "requisition_no": item.requisition_line.requisition.requisition_no,
                            "header_type": item.get_header_type_display(),
                            "remarks": item.requisition_line.requisition_remarks or "",
                            "amount": str(item.amount),
                        }
                        for item in line_items
                    ],
                    "total_amount": str(header.total_requisition_amount),
                    "total_paid": str(header.alread_paid_amount),
                    "total_due": str(header.total_requisition_due_amount),
                }
            return context
        except Exception:
            raise

    def _get_system_prompt(self):
        return """You are a financial requisition summarizer for a construction ERP system.

Your job: given one project's requisition data for a single day, produce a single concise summary line suitable for a daily report.

Rules:
- Summarize each line item's remarks into a short phrase capturing the key item, dates, purpose and its amount.
- Join multiple items with ' + '.
- Prefix the summary with the header_type, e.g. "BOQ Item:" or "Non-BOQ Item:".
- Strip internal identifiers from remarks before summarizing: remove BOQ reference numbers (e.g. "BOQ NO: BOQIJSR.R-2411-00001 Reference: 1:"), "previous req no" references, and similar codes. These must NOT appear in output.
- Amount formatting rule — choose based on what the remark contains:
    a) If the remark contains any mathematical expression involving operators (*, /, +, -, @, or combinations), extract and preserve the calculation inline: "Description <expression> = (<result>)". Example: "Cement unload 800 bags @ 7 tk/bag = (5,600)", "Rod 2T * 80,000 = (1,60,000)", "Labour (10 * 500) + (5 * 300) = (6,500)".
    b) If the remark has no mathematical expression, put the amount in parentheses: "Description (amount)". Example: "Shahparan bridge toll up/down (120)".
- Group items of the same category together when it makes sense.
- Do NOT include preamble, explanation, or project name in the output — only the summary line itself.
- Do NOT use bullet points or line breaks — output must be a single line of text.
- Keep it concise but complete — every distinct expense item must appear.

Input format (JSON):
{
    "items": [
        {
            "requisition_no": "260315-12410",
            "header_type": "BOQ",
            "remarks": "BOQ NO: BOQIJSR.R-2411-00004 Reference: 4: Octane bill for KUET Car(11-0190), 5,000/- (Date: 08-03-25) & 4,000/- (Date: 11-03-26)",
            "amount": "9000.00"
        },
        {
            "requisition_no": "260315-12409",
            "header_type": "BOQ",
            "remarks": "BOQ NO: BOQIJSR.R-2411-00001 Reference: 1: House rent for Consultant Accommodation for the Month of Feb-2026(02nos*15,000/-=30,000/-)",
            "amount": "30000.00"
        },
        ...
    ],
    "total_amount": "XXXXX",
    "total_paid": "XXXXX",
    "total_due": "XXXXX"
}

Example output:
BOQ Item: Consultant house rent Feb'26 02nos * 15,000 = 30,000 + Octane bill for KUET Car (9,000) + Ball pen 12 pcs * 4.58 = (54.96) + Cement unload 800 bags @ 7 tk/bag = (5,600) + Shahparan bridge toll up/down (120)


"""

    def generate_and_save_summaries(self, date):
        context = self._prepare_context(date)
        if not context:
            logger.warning(f"No requisition summary headers found for date: {date}")
            return

        system_prompt = self._get_system_prompt()

        for project_key, data in context.items():
            header_id = data["header_id"]
            if not data["items"]:
                logger.info(f"No line items for header {header_id}, skipping.")
                continue

            user_message = json.dumps({
                "items": data["items"],
                "total_amount": data["total_amount"],
                "total_paid": data["total_paid"],
                "total_due": data["total_due"],
            }, indent=2)

            try:
                response = self.openai.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_message},
                    ],
                    temperature=0.3,
                )
                summary = response.choices[0].message.content.strip()

                DailyRequisitionSummaryHeader.objects.filter(pk=header_id).update(particulars=summary,is_summarized=True)
                logger.info(f"Saved AI summary for header {header_id} (project: {project_key})")

            except Exception as e:
                logger.error(f"AI generation failed for header {header_id}: {e}", exc_info=True)
                raise
