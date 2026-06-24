"""
Phase 8 · Part 6 — request-free dashboard refresh helper.

``enqueue_refresh`` is the seam any prior phase can call after a state change
(progress log, baseline freeze, budget approval, risk re-score, defect close) to
invalidate the affected scope's cockpit. It enqueues a targeted Celery refresh for
the scope **and its ancestors** (project → its program(s) → portfolio(s)) so the
roll-ups stay consistent. Best-effort: it never raises into the caller's
transaction (mirrors ``stakeholder_feature/notify.py::dispatch_notification``).
"""

import logging

from django.db import transaction

logger = logging.getLogger(__name__)


def _project_ancestors(scope_ref):
    """Return [('program', id), ('portfolio', id), ...] for a project code."""
    targets = []
    try:
        from ..models import Program
        programs = (Program.objects
                    .filter(program_projects__project__project_code=scope_ref)
                    .distinct())
        profile_programs = (Program.objects
                            .filter(planning_profiles__project__project_code=scope_ref)
                            .distinct())
        seen = set()
        for program in list(programs) + list(profile_programs):
            if program.id in seen:
                continue
            seen.add(program.id)
            targets.append(('program', str(program.id)))
            if program.portfolio_id:
                targets.append(('portfolio', str(program.portfolio_id)))
    except Exception as e:  # pragma: no cover - defensive
        logger.warning(f"Dashboard ancestor resolution failed for project {scope_ref}: {e}")
    return targets


def _targets_with_ancestors(scope_level, scope_ref):
    targets = [(scope_level, str(scope_ref))]
    if scope_level == 'project':
        targets.extend(_project_ancestors(scope_ref))
    elif scope_level == 'program':
        try:
            from ..models import Program
            program = Program.objects.filter(pk=scope_ref).first()
            if program and program.portfolio_id:
                targets.append(('portfolio', str(program.portfolio_id)))
        except Exception as e:  # pragma: no cover
            logger.warning(f"Dashboard program ancestor lookup failed for {scope_ref}: {e}")
    return targets


def enqueue_refresh(scope_level, scope_ref, company_id=None):
    """Enqueue a targeted dashboard refresh for a scope + ancestors. Never raises."""
    try:
        from ..tasks import refresh_dashboard_snapshot_task
        targets = _targets_with_ancestors(scope_level, scope_ref)

        def _dispatch():
            for level, ref in targets:
                try:
                    refresh_dashboard_snapshot_task.delay(level, ref)
                except Exception as e:  # pragma: no cover - defensive
                    logger.warning(f"Dashboard refresh enqueue failed for {level}:{ref}: {e}")

        # Defer until the surrounding write commits so the task reads fresh state.
        transaction.on_commit(_dispatch)
    except Exception as e:  # pragma: no cover - defensive
        logger.warning(f"enqueue_refresh failed for {scope_level}:{scope_ref}: {e}")
