"""
Cross-phase acceptance gate guard (Phase 7 → Phase 1).

A tiny, request-free helper that Phase-1 flows (deliverable acceptance, milestone
sign-off) call before allowing an entity to be *accepted*. Kept in its own module
(models + pure engine only, imported lazily) so Phase-1 features can import it
without pulling the whole quality feature/serializer stack and risking a circular
import.
"""

from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType

from ..engine_core.quality.acceptance import acceptance_gate


def evaluate_acceptance(target_instance):
    """Run the acceptance gate for one planning entity; returns the gate result dict."""
    from ..models import AcceptanceCriterion  # local import avoids app-load ordering issues
    ct = ContentType.objects.get_for_model(type(target_instance))
    criteria = AcceptanceCriterion.objects.filter(content_type=ct, object_id=str(target_instance.pk))
    return acceptance_gate(criteria)


def assert_acceptance_allowed(target_instance, label="item"):
    """
    Raise ``ValidationError`` if ``target_instance`` has unmet mandatory acceptance
    criteria. No criteria ⇒ allowed. Used to gate Phase-1 acceptance transitions.
    """
    result = evaluate_acceptance(target_instance)
    if not result['passed']:
        unmet = "; ".join(result['unmet_mandatory'][:5])
        raise ValidationError(
            f"This {label} cannot be accepted: {result['blocking_count']} mandatory "
            f"acceptance criterion(s) are not yet met — {unmet}."
        )
    return result
