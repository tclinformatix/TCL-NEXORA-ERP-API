"""
Phase 9 · Part 6 — Quality category providers.

Read the Phase-7 quality facts (``QualityKPISnapshot``, ``Defect``,
``NonConformanceReport``, ``CorrectivePreventiveAction``, ``AuditFinding``,
``Inspection``). The QA/QC KPI report reads the materialised snapshot the quality
dashboard reads (single source of truth).
"""

from datetime import date

from django.db.models import Count, Sum

from ...models import (
    QualityKPISnapshot, Defect, NonConformanceReport, CorrectivePreventiveAction,
    AuditFinding, Inspection, QualityPlan, AcceptanceCriterion, ChecklistRun,
)
from ...models.quality import (
    QUALITY_PLAN_STATUS_CHOICES, ACCEPTANCE_STATUS_CHOICES, CHECKLIST_RUN_RESULT_CHOICES,
    AUDIT_FINDING_TYPE_CHOICES, AUDIT_FINDING_STATUS_CHOICES, CAPA_STATUS_CHOICES,
    CAPA_EFFECTIVENESS_CHOICES, INSPECTION_RESULT_CHOICES, DEFECT_SEVERITY_CHOICES,
    DEFECT_STATUS_CHOICES, DEFECT_TYPE_CHOICES, NCR_STATUS_CHOICES,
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


# ---------------------------------------------------------------------------
# QA vs QC
#
# ``quality_kpi_dashboard`` above is the blended snapshot. These two split it the
# way the discipline does: **QA** asks whether the system that is meant to prevent
# defects is running (plans approved, criteria verified, checklists run, audit
# findings and CAPAs closed); **QC** asks whether the work actually conforms
# (inspections, defects, NCRs). Counts are live, not snapshotted, so they answer
# "right now" rather than "as of the last compute".
# ---------------------------------------------------------------------------

_SECTION_COLUMNS = [
    {'key': 'section', 'label': 'Section', 'type': 'string'},
    {'key': 'metric', 'label': 'Metric', 'type': 'string'},
    {'key': 'value', 'label': 'Value', 'type': 'string'},
]


def _counts(qs, field, choices):
    """Rows of label → count for every choice that occurs, in choice order."""
    seen = {r[field]: r['n'] for r in qs.values(field).annotate(n=Count('id'))}
    return [(label, seen.get(code, 0)) for code, label in choices if code in seen]


def _pct(part, whole):
    return str(round(part / whole * 100, 2)) if whole else None


@register('qa_dashboard', 'QA Dashboard', 'quality',
          description="Quality assurance: plan approval, acceptance criteria, checklist runs, "
                      "audit findings and CAPA closure.",
          params_schema={'company_id': _COMPANY},
          required_permission='quality-planning.view')
def qa_dashboard(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    plans = QualityPlan.objects.filter(company_id=company_id)
    criteria = AcceptanceCriterion.objects.filter(quality_plan__company_id=company_id)
    runs = ChecklistRun.objects.filter(company_id=company_id)
    findings = AuditFinding.objects.filter(company_id=company_id)
    capas = CorrectivePreventiveAction.objects.filter(company_id=company_id)

    rows = []
    for section, pairs in (
        ('Quality Plans', _counts(plans, 'status', QUALITY_PLAN_STATUS_CHOICES)),
        ('Acceptance Criteria', _counts(criteria, 'status', ACCEPTANCE_STATUS_CHOICES)),
        ('Checklist Runs', _counts(runs, 'result', CHECKLIST_RUN_RESULT_CHOICES)),
        ('Audit Findings', _counts(findings, 'finding_type', AUDIT_FINDING_TYPE_CHOICES)),
        ('Audit Findings', _counts(findings, 'status', AUDIT_FINDING_STATUS_CHOICES)),
        ('CAPA', _counts(capas, 'status', CAPA_STATUS_CHOICES)),
        ('CAPA', _counts(capas, 'effectiveness_result', CAPA_EFFECTIVENESS_CHOICES)),
    ):
        rows.extend({'section': section, 'metric': label, 'value': n} for label, n in pairs)
    if not rows:
        return C.empty(_SECTION_COLUMNS, 'Nothing recorded on the assurance side yet.',
                       company_id=str(company_id), title='QA Dashboard')

    run_total = runs.count()
    crit_total = criteria.count()
    today = date.today()
    return {
        'columns': _SECTION_COLUMNS, 'rows': rows,
        'summary': {
            'quality_plans': plans.count(),
            'plans_approved': plans.filter(status='approved').count(),
            'criteria': crit_total,
            'criteria_verified_pct': _pct(criteria.filter(status='verified').count(), crit_total),
            'checklist_runs': run_total,
            'checklist_pass_rate_pct': _pct(runs.filter(result='pass').count(), run_total),
            'audit_findings_open': findings.filter(status='open').count(),
            'capa_open': capas.exclude(status__in=['closed', 'cancelled']).count(),
            # A CAPA past its due date and still not closed is the one number QA acts on.
            'capa_overdue': capas.filter(due_date__lt=today).exclude(
                status__in=['closed', 'cancelled']).count(),
        },
        'meta': {'company_id': str(company_id), 'title': 'QA Dashboard', 'as_of': today.isoformat()},
    }


@register('qc_dashboard', 'QC Dashboard', 'quality',
          description="Quality control: inspection results, defects by severity and status, "
                      "and the NCR position with its cost.",
          params_schema={'company_id': _COMPANY},
          required_permission='quality-planning.view')
def qc_dashboard(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    inspections = Inspection.objects.filter(company_id=company_id)
    defects = Defect.objects.filter(company_id=company_id)
    ncrs = NonConformanceReport.objects.filter(company_id=company_id)

    rows = []
    for section, pairs in (
        ('Inspections', _counts(inspections, 'result', INSPECTION_RESULT_CHOICES)),
        ('Defects', _counts(defects, 'severity', DEFECT_SEVERITY_CHOICES)),
        ('Defects', _counts(defects, 'status', DEFECT_STATUS_CHOICES)),
        ('Defects', _counts(defects, 'defect_type', DEFECT_TYPE_CHOICES)),
        ('NCR', _counts(ncrs, 'status', NCR_STATUS_CHOICES)),
        ('NCR', _counts(ncrs, 'severity', DEFECT_SEVERITY_CHOICES)),
    ):
        rows.extend({'section': section, 'metric': label, 'value': n} for label, n in pairs)
    if not rows:
        return C.empty(_SECTION_COLUMNS, 'Nothing recorded on the control side yet.',
                       company_id=str(company_id), title='QC Dashboard')

    insp_total = inspections.count()
    ncr_total = ncrs.count()
    today = date.today()
    open_defects = defects.exclude(status__in=['closed', 'rejected'])
    return {
        'columns': _SECTION_COLUMNS, 'rows': rows,
        'summary': {
            'inspections': insp_total,
            'inspection_pass_rate_pct': _pct(inspections.filter(result='accepted').count(), insp_total),
            'defects_open': open_defects.count(),
            'defects_critical_open': open_defects.filter(severity='critical').count(),
            # Overdue is measured only on defects that were given a due date.
            'defects_overdue': open_defects.filter(due_date__lt=today).count(),
            'ncr_total': ncr_total,
            'ncr_open': ncrs.filter(status='open').count(),
            'ncr_closure_rate_pct': _pct(ncrs.filter(status='closed').count(), ncr_total),
            'cost_of_nonconformance': str(
                ncrs.aggregate(s=Sum('cost_of_nonconformance'))['s'] or 0),
        },
        'meta': {'company_id': str(company_id), 'title': 'QC Dashboard', 'as_of': today.isoformat()},
    }
