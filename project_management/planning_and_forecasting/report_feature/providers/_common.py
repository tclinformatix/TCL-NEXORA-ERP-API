"""
Shared helpers for report providers.

Keeps scope-resolution + JSON-safe coercion in one place so every provider stays a
thin reshape over an existing fact. Providers are request-free (they run under
Celery too), so these helpers take ``user_companies`` explicitly and never touch
``request``.
"""

from django.core.exceptions import ValidationError

from project_management.models import Project
from ...models import ProjectSchedule, DashboardKPISnapshot


def require(params, name):
    value = params.get(name)
    if not value:
        raise ValidationError(f"Parameter '{name}' is required.")
    return value


def dec(value):
    """JSON-safe decimal → str (None passes through)."""
    return None if value is None else str(value)


def isodate(value):
    return value.isoformat() if value else None


def _company_ids(user_companies):
    return {str(c.pk) for c in (user_companies or [])}


def resolve_project(scope_ref, user_companies):
    """Resolve a Project by code, enforcing company scope against ``user_companies``."""
    project = (Project.objects.select_related('project_type__company')
               .filter(project_code=scope_ref).first())
    if not project:
        raise ValidationError(f"Project '{scope_ref}' not found.")
    company = getattr(getattr(project, 'project_type', None), 'company', None)
    if company and user_companies and str(company.pk) not in _company_ids(user_companies):
        raise ValidationError(f"Project '{scope_ref}' is outside your company scope.")
    return project


def primary_schedule(project):
    """The active schedule for a project, else the highest-version one (or None)."""
    schedules = list(project.schedules.all())
    if not schedules:
        return None
    active = next((s for s in schedules if s.status == 'active'), None)
    return active or sorted(schedules, key=lambda s: (s.version or 0), reverse=True)[0]


def require_schedule(scope_ref, user_companies):
    """Resolve a project + its primary schedule, raising if either is missing."""
    project = resolve_project(scope_ref, user_companies)
    schedule = primary_schedule(project)
    if not schedule:
        raise ValidationError(f"Project '{scope_ref}' has no schedule.")
    return project, schedule


def latest_analysis(schedule):
    return schedule.analyses.order_by('-as_of_date').first()


def latest_dashboard_snapshot(scope_level, scope_ref, user_companies):
    qs = DashboardKPISnapshot.objects.filter(scope_level=scope_level, scope_ref=scope_ref)
    if user_companies:
        qs = qs.filter(company__in=user_companies)
    return qs.order_by('-as_of_date', '-computed_at').first()


def empty(columns, message=None, **meta):
    """A well-formed empty payload (keeps the shape stable when there's no data)."""
    return {'columns': columns, 'rows': [], 'summary': {},
            'meta': {**meta, **({'message': message} if message else {})}}
