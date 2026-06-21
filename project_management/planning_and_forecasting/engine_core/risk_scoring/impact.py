"""
Risk → schedule impact — pure DTO builder.

The risk service injects/updates a Phase-4 ``DelayEvent`` when a risk is in
treatment or has occurred and carries a schedule impact. The mapping itself is
pure here; the calling ``RiskUtils`` does the actual ``update_or_create`` against
``DelayEvent`` (keyed on schedule + ``source_reference`` for idempotency).
"""

# Risk statuses that warrant a live schedule delay, and the DelayEvent status each maps to.
RISK_STATUS_TO_DELAY_STATUS = {
    'in_treatment': 'projected',
    'occurred': 'active',
}


def should_inject(risk_status, schedule_impact_days):
    """A delay is injected only for in-treatment/occurred risks with a non-zero impact."""
    return risk_status in RISK_STATUS_TO_DELAY_STATUS and int(schedule_impact_days or 0) > 0


def build_delay_event_data(risk_status, schedule_impact_days, start_date,
                           risk_ref, description=None, impact_on_critical=False):
    """
    Build the ``DelayEvent`` field dict for a risk-sourced delay.

    ``source_reference = risk_ref`` is the idempotency key the service upserts on,
    so re-syncing the same risk updates the same DelayEvent instead of duplicating.
    """
    return {
        'delay_type': 'risk',
        'source_reference': risk_ref,
        'start_date': start_date,
        'expected_days': int(schedule_impact_days or 0),
        'status': RISK_STATUS_TO_DELAY_STATUS.get(risk_status, 'projected'),
        'impact_on_critical': bool(impact_on_critical),
        'description': description,
    }
