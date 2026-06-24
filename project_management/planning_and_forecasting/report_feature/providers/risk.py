"""
Phase 9 · Part 6 — Risk category providers.

Read the Phase-5 risk facts (``Issue``, ``RiskResponse``, ``RiskEscalation``,
``RootCauseAnalysis``) and reuse the pure ``engine_core.risk_scoring.analytics``
(``build_heatmap``, ``total_exposure``) so the heatmap/exposure match the risk
dashboard exactly. ``risk_register`` lives in ``demo.py`` (Part 1).
"""

from ...models import Risk, Issue, RiskResponse, RiskEscalation, RootCauseAnalysis
from ...engine_core.risk_scoring.analytics import build_heatmap
from ..report_registry import register
from . import _common as C

_COMPANY = {'type': 'string', 'required': True, 'label': 'Company'}
_OPEN_RISK = ('identified', 'assessed', 'planned', 'in_treatment', 'occurred')


def _company_risks(company_id, scope_ref=None, open_only=True):
    qs = Risk.objects.filter(company_id=company_id)
    if scope_ref:
        qs = qs.filter(project__project_code=scope_ref)
    if open_only:
        qs = qs.filter(status__in=_OPEN_RISK)
    return qs


@register('issue_log', 'Issue Log', 'risk',
          description="Issue register with severity/priority/status (open by default).",
          params_schema={'company_id': _COMPANY,
                         'scope_ref': {'type': 'string', 'required': False, 'label': 'Project code'},
                         'include': {'type': 'string', 'required': False, 'choices': ['open', 'all']}},
          required_permission='risk-management.view')
def issue_log(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    qs = Issue.objects.filter(company_id=company_id).select_related('raised_by')
    if params.get('scope_ref'):
        qs = qs.filter(project__project_code=params['scope_ref'])
    if (params.get('include') or 'open') != 'all':
        qs = qs.exclude(status__in=('resolved', 'closed'))
    qs = qs.order_by('-priority', 'raised_date')
    rows = [{'issue_ref': i.issue_ref, 'title': i.title, 'severity': i.severity,
             'priority': i.priority, 'status': i.status, 'raised_date': C.isodate(i.raised_date)}
            for i in qs]
    return {
        'columns': [
            {'key': 'issue_ref', 'label': 'Ref', 'type': 'string'},
            {'key': 'title', 'label': 'Title', 'type': 'string'},
            {'key': 'severity', 'label': 'Severity', 'type': 'string'},
            {'key': 'priority', 'label': 'Priority', 'type': 'string'},
            {'key': 'status', 'label': 'Status', 'type': 'string'},
            {'key': 'raised_date', 'label': 'Raised', 'type': 'date'},
        ],
        'rows': rows, 'summary': {'total': len(rows)},
        'meta': {'company_id': str(company_id), 'title': 'Issue Log'},
    }


@register('risk_heatmap', 'Risk Heatmap', 'risk',
          description="Probability×impact heatmap with per-cell exposure (open risks).",
          params_schema={'company_id': _COMPANY,
                         'scope_ref': {'type': 'string', 'required': False, 'label': 'Project code'}},
          required_permission='risk-management.view')
def risk_heatmap(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    risks = list(_company_risks(company_id, params.get('scope_ref')))
    heatmap = build_heatmap(risks)  # pure engine — same as the risk dashboard
    cells = heatmap.get('cells', heatmap) if isinstance(heatmap, dict) else heatmap
    return {
        'columns': [{'key': 'cell', 'label': 'Cell', 'type': 'string'},
                    {'key': 'data', 'label': 'Data', 'type': 'json'}],
        'rows': [{'cell': k, 'data': v} for k, v in (cells.items() if isinstance(cells, dict) else [])],
        'summary': heatmap if isinstance(heatmap, dict) else {},
        'meta': {'company_id': str(company_id), 'title': 'Risk Heatmap'},
    }


@register('mitigation_status', 'Mitigation Status', 'risk',
          description="Risk responses with execution + approval status and effectiveness.",
          params_schema={'company_id': _COMPANY,
                         'scope_ref': {'type': 'string', 'required': False, 'label': 'Project code'}},
          required_permission='risk-management.view')
def mitigation_status(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    qs = RiskResponse.objects.filter(risk__company_id=company_id).select_related('risk', 'owner')
    if params.get('scope_ref'):
        qs = qs.filter(risk__project__project_code=params['scope_ref'])
    qs = qs.order_by('due_date')
    rows = [{'risk_ref': r.risk.risk_ref, 'response_kind': r.response_kind,
             'action': r.action_description[:120] if r.action_description else None,
             'status': r.status, 'approval_status': r.approval_status,
             'effectiveness': r.effectiveness, 'due_date': C.isodate(r.due_date)} for r in qs]
    done = sum(1 for r in qs if r.status in ('implemented', 'completed', 'closed'))
    total = len(rows)
    return {
        'columns': [
            {'key': 'risk_ref', 'label': 'Risk', 'type': 'string'},
            {'key': 'response_kind', 'label': 'Kind', 'type': 'string'},
            {'key': 'action', 'label': 'Action', 'type': 'string'},
            {'key': 'status', 'label': 'Status', 'type': 'string'},
            {'key': 'approval_status', 'label': 'Approval', 'type': 'string'},
            {'key': 'effectiveness', 'label': 'Effectiveness', 'type': 'string'},
            {'key': 'due_date', 'label': 'Due', 'type': 'date'},
        ],
        'rows': rows,
        'summary': {'total': total, 'completed': done,
                    'completion_pct': round((done / total) * 100, 2) if total else None},
        'meta': {'company_id': str(company_id), 'title': 'Mitigation Status'},
    }


@register('escalated_risks', 'Escalated Risks', 'risk',
          description="Risk escalation trail (from→to, level change, reason).",
          params_schema={'company_id': _COMPANY},
          required_permission='risk-management.view')
def escalated_risks(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    qs = (RiskEscalation.objects.filter(risk__company_id=company_id)
          .select_related('risk', 'escalated_to').order_by('-escalated_at'))
    rows = [{'risk_ref': e.risk.risk_ref,
             'escalated_to': e.escalated_to.employee_full_name if e.escalated_to_id else None,
             'level_before': e.level_before, 'level_after': e.level_after,
             'reason': e.reason[:120] if e.reason else None,
             'escalated_at': e.escalated_at.isoformat() if e.escalated_at else None} for e in qs]
    return {
        'columns': [
            {'key': 'risk_ref', 'label': 'Risk', 'type': 'string'},
            {'key': 'escalated_to', 'label': 'Escalated To', 'type': 'string'},
            {'key': 'level_before', 'label': 'From', 'type': 'string'},
            {'key': 'level_after', 'label': 'To', 'type': 'string'},
            {'key': 'reason', 'label': 'Reason', 'type': 'string'},
            {'key': 'escalated_at', 'label': 'When', 'type': 'datetime'},
        ],
        'rows': rows, 'summary': {'total': len(rows)},
        'meta': {'company_id': str(company_id), 'title': 'Escalated Risks'},
    }


@register('root_cause_analysis', 'Root Cause Analysis Report', 'risk',
          description="RCA records (method, root cause, corrective/preventive actions).",
          params_schema={'company_id': _COMPANY},
          required_permission='risk-management.view')
def root_cause_analysis(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    qs = RootCauseAnalysis.objects.filter(company_id=company_id).order_by('-created_at')
    rows = [{'method': r.method,
             'root_cause': (r.root_cause or '')[:160],
             'corrective': (r.corrective_action or '')[:160] if hasattr(r, 'corrective_action') else None,
             'created_at': r.created_at.isoformat() if r.created_at else None} for r in qs]
    return {
        'columns': [
            {'key': 'method', 'label': 'Method', 'type': 'string'},
            {'key': 'root_cause', 'label': 'Root Cause', 'type': 'string'},
            {'key': 'corrective', 'label': 'Corrective', 'type': 'string'},
            {'key': 'created_at', 'label': 'Created', 'type': 'datetime'},
        ],
        'rows': rows, 'summary': {'total': len(rows)},
        'meta': {'company_id': str(company_id), 'title': 'Root Cause Analysis'},
    }
