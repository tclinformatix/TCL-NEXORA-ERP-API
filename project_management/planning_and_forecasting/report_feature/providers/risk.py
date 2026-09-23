"""
Phase 9 · Part 6 — Risk category providers.

Read the Phase-5 risk facts (``Issue``, ``RiskResponse``, ``RiskEscalation``,
``RootCauseAnalysis``) and reuse the pure ``engine_core.risk_scoring.analytics``
(``build_heatmap``, ``total_exposure``) so the heatmap/exposure match the risk
dashboard exactly. ``risk_register`` lives in ``demo.py`` (Part 1).
"""

from ...models import (Risk, Issue, RiskResponse, RiskEscalation, RootCauseAnalysis,
                       RiskMatrixConfig)
from ...engine_core.risk_scoring.analytics import build_heatmap, risk_trend as _risk_trend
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
    cols = [
        {'key': 'probability', 'label': 'Probability', 'type': 'string'},
        {'key': 'impact', 'label': 'Impact', 'type': 'string'},
        {'key': 'score', 'label': 'Score', 'type': 'number'},
        {'key': 'priority', 'label': 'Priority', 'type': 'string'},
        {'key': 'count', 'label': 'Risks', 'type': 'number'},
        {'key': 'exposure', 'label': 'Exposure', 'type': 'number'},
    ]
    # The grid's shape, scoring and priority bands all come from the company's
    # matrix config — the same one the risk dashboard scores against. Without it
    # there is no grid to lay risks on.
    config = (RiskMatrixConfig.objects.filter(company_id=company_id, is_default=True).first()
              or RiskMatrixConfig.objects.filter(company_id=company_id).order_by('name').first())
    if not config:
        return C.empty(cols, 'No risk matrix configured for this company.',
                       company_id=str(company_id), title='Risk Heatmap')
    risks = list(_company_risks(company_id, params.get('scope_ref')))
    heatmap = build_heatmap(risks, config)  # pure engine — same as the risk dashboard
    prob_labels = {p['level']: p['label'] for p in heatmap.get('probability_levels', [])}
    impact_labels = {i['level']: i['label'] for i in heatmap.get('impact_levels', [])}
    rows = [{'probability': prob_labels.get(c['probability_level'], c['probability_level']),
             'impact': impact_labels.get(c['impact_level'], c['impact_level']),
             'score': c['score'], 'priority': c['priority'],
             'count': c['count'], 'exposure': c.get('exposure')}
            for c in heatmap.get('cells', [])]
    occupied = [r for r in rows if r['count']]
    hottest = max(occupied, key=lambda r: float(r['exposure'] or 0)) if occupied else None
    return {
        'columns': cols, 'rows': rows,
        'summary': {
            'matrix': config.name, 'risks': heatmap.get('total', 0),
            'cells': len(rows), 'cells_occupied': len(occupied),
            'total_exposure': heatmap.get('total_exposure'),
            'priority_breakdown': heatmap.get('priority_breakdown'),
            'hottest_cell': f"{hottest['probability']} × {hottest['impact']}" if hottest else None,
        },
        'meta': {'company_id': str(company_id), 'title': 'Risk Heatmap',
                 'scoring': heatmap.get('scoring')},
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


@register('risk_trend', 'Risk Trend', 'risk',
          description="Risk count and exposure bucketed by month of identification.",
          params_schema={'company_id': _COMPANY,
                         'scope_ref': {'type': 'string', 'required': False, 'label': 'Project code'},
                         'include': {'type': 'string', 'required': False, 'choices': ['open', 'all']}},
          required_permission='risk-management.view')
def risk_trend(params, user_companies, request):
    """
    How the register has grown over time, monthly.

    The bucketing is `engine_core.risk_scoring.analytics.risk_trend` -- the same
    function the risk dashboard's trend chart calls -- so the report and the
    chart cannot disagree.
    """
    company_id = C.require(params, 'company_id')
    open_only = (params.get('include') or 'open') != 'all'
    risks = list(_company_risks(company_id, params.get('scope_ref'), open_only=open_only))
    cols = [
        {'key': 'period', 'label': 'Month', 'type': 'string'},
        {'key': 'count', 'label': 'Risks identified', 'type': 'number'},
        {'key': 'exposure', 'label': 'Exposure', 'type': 'number'},
    ]
    rows = _risk_trend(risks)
    if not rows:
        return C.empty(cols, 'No risks with an identified date in scope.',
                       scope_ref=params.get('scope_ref'), title='Risk Trend')
    total = sum(r['count'] for r in rows)
    peak = max(rows, key=lambda r: r['count'])
    return {'columns': cols, 'rows': rows,
            'summary': {'total_risks': total, 'months_covered': len(rows),
                        'peak_month': peak['period'], 'peak_count': peak['count'],
                        'latest_month': rows[-1]['period'],
                        'latest_exposure': rows[-1]['exposure'],
                        'basis': 'open risks only' if open_only else 'all risks'},
            'meta': {'scope_ref': params.get('scope_ref'), 'title': 'Risk Trend'}}
