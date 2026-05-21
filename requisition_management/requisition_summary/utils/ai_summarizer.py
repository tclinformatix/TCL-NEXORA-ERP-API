from openai import OpenAI
from ..models import (DailyRequisitionSummaryHeader)
import os

class RequisitionAISummarizer:

    def __init__(self):
        self.openai = OpenAI(base_url='http://localhost:11434/v1', api_key='ollama')
        self.model = self.get_model_name

    @property
    def get_model_name(self):
        return os.environ.get('model_name','qwen2.5:7b')
    
    def _get_projects(self,date):
        try:
            context = set()
            requisition_summary_header = DailyRequisitionSummaryHeader.objects.select_related('project').filter(date=date)
            for header in requisition_summary_header:
                project = header.project
                context.add(f"{project.project_name}-{project.project_code}")
            return list(context)
        except Exception:
            raise
    
    def _prepare_context(self,date):
        try:
            context = {}
            requisition_summary_header = DailyRequisitionSummaryHeader.objects.select_related('project').filter(date=date)
            print(requisition_summary_header)
            for header in requisition_summary_header:
                header_items = header.summary_header.select_related('requisition_line','requisition_line__requisition').all()
                project = header.project
                project_information = [{
                    'requisition_no':header.requisition_line.requisition.requisition_no,
                    'remarks':header.requisition_line.requisition_remarks,
                    'amount':header.amount

                } for header in header_items
                ]
                context[f"{project.project_name}-{project.project_code}"] = project_information
            return context
        except Exception:
            raise

    def _get_system_prompt(self):
        SYSTEM_PROMPT = """

You are a requisition summarizer. One project can have multiple requisitions.
You need to summarize them in one line. You will be given all the requisition data as a 
json object with the following format.
{
    'project_name-project_code':[
        {
            'requisition_no':'XXXXXX',
            'remarks':'XXXXXXXXXXX',
            'amount':'XXX'
        },
        .....
    
    ]

}

For this project there can be X number os requisitions. Each requisition remarks are written in
plain, non-structured sentence with some containing detailed mathematical breakdown. For example,
a remark can be 'Administrative Expenses Office Supplies: 1. Arresol purchase for office: 420/- 2.
Tissue, Water, Airfreshner for Office Car(PM): 1265/-3. Consultant Office:1,010/-'. For this remarks the
total Amount is given as 2695.



"""

    def test_message(self):
        message = "Hello, Llama! This is my first ever message to you! Hi!"
        response = self.openai.chat.completions.create(model="llama3.2", messages=[{"role":"user", "content":message}])
        result = response.choices[0].message.content
        return {'result':result}

    