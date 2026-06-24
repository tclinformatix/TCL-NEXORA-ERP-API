"""
Phase 10 · Chunk 6 — AI Forecast category providers (reporting integration).

Surfaces the Phase-10 AI outputs through the Phase-9 reporting framework: the latest
active predictions and the open insights for a scope. Read-only reshapes over
``Prediction`` / ``Insight`` — no recomputation (the AI engine owns the numbers).
"""

from ...models import Prediction, Insight
from ..report_registry import register
from . import _common as C

_COMPANY = {'type': 'string', 'required': False, 'label': 'Company'}
_SCOPE = {'type': 'string', 'required': True, 'label': 'Scope ref (e.g. project code)'}
_SCOPE_LEVEL = {'type': 'string', 'required': False, 'default': 'project', 'label': 'Scope level'}


@register('ai_predictions', 'AI Predictions', 'forecast',
          description="Latest active AI prediction per target for a scope (value + confidence).",
          params_schema={'company_id': _COMPANY, 'scope_ref': _SCOPE, 'scope_level': _SCOPE_LEVEL},
          required_permission='pf-ai.view')
def ai_predictions(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    scope_level = params.get('scope_level') or 'project'
    cols = [{'key': 'target', 'label': 'Target', 'type': 'string'},
            {'key': 'predicted_value', 'label': 'Predicted', 'type': 'json'},
            {'key': 'confidence', 'label': 'Confidence', 'type': 'string'},
            {'key': 'as_of_date', 'label': 'As of', 'type': 'date'}]
    preds = (Prediction.objects
             .filter(scope_level=scope_level, scope_ref=scope_ref, status='active')
             .order_by('target', '-as_of_date'))
    seen, rows = set(), []
    for p in preds:
        if p.target in seen:
            continue
        seen.add(p.target)
        rows.append({'target': p.target, 'predicted_value': p.predicted_value,
                     'confidence': C.dec(p.confidence), 'as_of_date': C.isodate(p.as_of_date)})
    if not rows:
        return C.empty(cols, 'No active predictions for this scope.', scope_ref=scope_ref,
                       title='AI Predictions')
    return {'columns': cols, 'rows': rows, 'summary': {'targets': len(rows)},
            'meta': {'scope_ref': scope_ref, 'scope_level': scope_level, 'title': 'AI Predictions'}}


@register('ai_insights', 'AI Insights & Early Warnings', 'forecast',
          description="Open AI insights / early warnings for a scope.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _SCOPE, 'scope_level': _SCOPE_LEVEL},
          required_permission='pf-ai.view')
def ai_insights(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    scope_level = params.get('scope_level') or 'project'
    cols = [{'key': 'title', 'label': 'Title', 'type': 'string'},
            {'key': 'insight_type', 'label': 'Type', 'type': 'string'},
            {'key': 'category', 'label': 'Category', 'type': 'string'},
            {'key': 'severity', 'label': 'Severity', 'type': 'string'},
            {'key': 'status', 'label': 'Status', 'type': 'string'},
            {'key': 'created_at', 'label': 'Raised', 'type': 'date'}]
    qs = (Insight.objects
          .filter(scope_level=scope_level, scope_ref=scope_ref,
                  status__in=('new', 'acknowledged'))
          .order_by('-created_at'))
    rows = [{'title': i.title, 'insight_type': i.insight_type, 'category': i.category,
             'severity': i.severity, 'status': i.status,
             'created_at': C.isodate(i.created_at.date() if i.created_at else None)}
            for i in qs]
    if not rows:
        return C.empty(cols, 'No open insights for this scope.', scope_ref=scope_ref,
                       title='AI Insights & Early Warnings')
    return {'columns': cols, 'rows': rows, 'summary': {'open_insights': len(rows)},
            'meta': {'scope_ref': scope_ref, 'scope_level': scope_level,
                     'title': 'AI Insights & Early Warnings'}}
