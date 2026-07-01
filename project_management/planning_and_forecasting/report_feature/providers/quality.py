"""
Phase 9 · Part 6 — Quality category providers.

Read the Phase-7 quality facts (``QualityKPISnapshot``, ``Defect``,
``NonConformanceReport``, ``CorrectivePreventiveAction``, ``AuditFinding``,
``Inspection``). The QA/QC KPI report reads the materialised snapshot the quality
dashboard reads (single source of truth).
"""

from ...models import (
    QualityKPISnapshot, Defect, NonConformanceReport, CorrectivePreventiveAction,
    AuditFinding, Inspection,
)
from ..report_registry import register
from . import _common as C

_COMPANY = {'type': 'string', 'required': True, 'label': 'Company'}


@register('quality_kpi_dashboard', 'QA/QC Dashboard', 'quality',
          description="Latest QualityKPISnapshot KPIs (defects, NCR/CAPA closure, FPY, rework).",
          params_schema={'company_id': _COMPANY,
                         'scope_ref': {'type': 'string', 'required': False, 'label': 'Project code'}},
          required_permission='quality-planning.view')
def quality_kpi_dashboard(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    qs = QualityKPISnapshot.objects.filter(company_id=company_id)
    scope_ref = params.get('scope_ref')
    qs = (qs.filter(project__project_code=scope_ref) if scope_ref
          else qs.filter(project__isnull=True))
    snap = qs.order_by('-as_of_date').first()
    cols = [{'key': 'metric', 'label': 'Metric', 'type': 'string'},
            {'key': 'value', 'label': 'Value', 'type': 'string'}]
    if not snap:
        return C.empty(cols, 'No quality KPI snapshot — compute first.',
                       company_id=str(company_id), title='QA/QC Dashboard')
    rows = [
        {'metric': 'open_defects', 'value': snap.open_defects},
        {'metric': 'critical_defects', 'value': snap.critical_defects},
        {'metric': 'ncr_count', 'value': snap.ncr_count},
        {'metric': 'defect_density', 'value': C.dec(snap.defect_density)},
        {'metric': 'ncr_closure_rate', 'value': C.dec(snap.ncr_closure_rate)},
        {'metric': 'capa_closure_rate', 'value': C.dec(snap.capa_closure_rate)},
        {'metric': 'first_pass_yield', 'value': C.dec(snap.first_pass_yield)},
        {'metric': 'rework_pct', 'value': C.dec(snap.rework_pct)},
        {'metric': 'inspection_pass_rate', 'value': C.dec(snap.inspection_pass_rate)},
    ]
    return {'columns': cols, 'rows': rows,
            'summary': {'as_of_date': C.isodate(snap.as_of_date),
                        'cost_of_nonconformance': C.dec(snap.cost_of_nonconformance)},
            'meta': {'company_id': str(company_id), 'title': 'QA/QC Dashboard'}}


@register('defect_trends', 'Defect Trends', 'quality',
          description="Defects by severity / status with type breakdown.",
          params_schema={'company_id': _COMPANY},
          required_permission='quality-planning.view')
def defect_trends(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    qs = Defect.objects.filter(company_id=company_id).order_by('-found_date')
    rows = [{'defect_ref': d.defect_ref, 'title': d.title, 'severity': d.severity,
             'defect_type': d.defect_type, 'status': d.status,
             'found_date': C.isodate(d.found_date)} for d in qs]
    by_sev, by_status = {}, {}
    for d in qs:
        by_sev[d.severity] = by_sev.get(d.severity, 0) + 1
        by_status[d.status] = by_status.get(d.status, 0) + 1
    return {
        'columns': [
            {'key': 'defect_ref', 'label': 'Ref', 'type': 'string'},
            {'key': 'title', 'label': 'Title', 'type': 'string'},
            {'key': 'severity', 'label': 'Severity', 'type': 'string'},
            {'key': 'defect_type', 'label': 'Type', 'type': 'string'},
            {'key': 'status', 'label': 'Status', 'type': 'string'},
            {'key': 'found_date', 'label': 'Found', 'type': 'date'},
        ],
        'rows': rows,
        'summary': {'total': len(rows), 'by_severity': by_sev, 'by_status': by_status},
        'meta': {'company_id': str(company_id), 'title': 'Defect Trends'},
    }


@register('ncr_report', 'NCR Report', 'quality',
          description="Non-conformance reports with disposition, status and cost.",
          params_schema={'company_id': _COMPANY},
          required_permission='quality-planning.view')
def ncr_report(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    qs = NonConformanceReport.objects.filter(company_id=company_id).order_by('-created_at')
    rows = [{'ncr_ref': n.ncr_ref, 'severity': n.severity, 'disposition': n.disposition,
             'status': n.status, 'cost': C.dec(n.cost_of_nonconformance)} for n in qs]
    return {
        'columns': [
            {'key': 'ncr_ref', 'label': 'Ref', 'type': 'string'},
            {'key': 'severity', 'label': 'Severity', 'type': 'string'},
            {'key': 'disposition', 'label': 'Disposition', 'type': 'string'},
            {'key': 'status', 'label': 'Status', 'type': 'string'},
            {'key': 'cost', 'label': 'CoNC', 'type': 'number'},
        ],
        'rows': rows, 'summary': {'total': len(rows)},
        'meta': {'company_id': str(company_id), 'title': 'NCR Report'},
    }


@register('capa_report', 'CAPA Report', 'quality',
          description="Corrective/preventive actions with status and effectiveness.",
          params_schema={'company_id': _COMPANY},
          required_permission='quality-planning.view')
def capa_report(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    qs = CorrectivePreventiveAction.objects.filter(company_id=company_id).order_by('due_date')
    rows = [{'capa_ref': c.capa_ref, 'kind': c.action_kind, 'status': c.status,
             'effectiveness': c.effectiveness_result, 'due_date': C.isodate(c.due_date)} for c in qs]
    return {
        'columns': [
            {'key': 'capa_ref', 'label': 'Ref', 'type': 'string'},
            {'key': 'kind', 'label': 'Kind', 'type': 'string'},
            {'key': 'status', 'label': 'Status', 'type': 'string'},
            {'key': 'effectiveness', 'label': 'Effectiveness', 'type': 'string'},
            {'key': 'due_date', 'label': 'Due', 'type': 'date'},
        ],
        'rows': rows, 'summary': {'total': len(rows)},
        'meta': {'company_id': str(company_id), 'title': 'CAPA Report'},
    }


@register('audit_findings', 'Audit Findings', 'quality',
          description="Quality audit findings with type and status.",
          params_schema={'company_id': _COMPANY},
          required_permission='quality-planning.view')
def audit_findings(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    qs = AuditFinding.objects.filter(company_id=company_id).order_by('-created_at')
    rows = [{'finding_ref': a.finding_ref, 'audit_title': a.audit_title,
             'finding_type': a.finding_type, 'status': a.status} for a in qs]
    return {
        'columns': [
            {'key': 'finding_ref', 'label': 'Ref', 'type': 'string'},
            {'key': 'audit_title', 'label': 'Audit', 'type': 'string'},
            {'key': 'finding_type', 'label': 'Type', 'type': 'string'},
            {'key': 'status', 'label': 'Status', 'type': 'string'},
        ],
        'rows': rows, 'summary': {'total': len(rows)},
        'meta': {'company_id': str(company_id), 'title': 'Audit Findings'},
    }


@register('inspection_results', 'Inspection Results', 'quality',
          description="Executed inspections with result, score and linked material QC.",
          params_schema={'company_id': _COMPANY},
          required_permission='quality-planning.view')
def inspection_results(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    qs = Inspection.objects.filter(company_id=company_id).order_by('-inspection_date')
    rows = [{'inspection_date': C.isodate(i.inspection_date), 'result': i.result,
             'score': C.dec(i.score), 'linked_qc_ref': i.linked_qc_ref} for i in qs]
    by_result = {}
    for i in qs:
        by_result[i.result] = by_result.get(i.result, 0) + 1
    return {
        'columns': [
            {'key': 'inspection_date', 'label': 'Date', 'type': 'date'},
            {'key': 'result', 'label': 'Result', 'type': 'string'},
            {'key': 'score', 'label': 'Score', 'type': 'number'},
            {'key': 'linked_qc_ref', 'label': 'Material QC', 'type': 'string'},
        ],
        'rows': rows, 'summary': {'total': len(rows), 'by_result': by_result},
        'meta': {'company_id': str(company_id), 'title': 'Inspection Results'},
    }
