"""
Pair this database with exactly one HRM database. See ``sync_consumer.models.IntegrationIdentity``.

``check_peer`` is called with the peer's id from the ``X-Nexora-Instance`` header. The first
peer seen is remembered; any other is refused with ``InstanceMismatch``. A missing header is
allowed (an older peer, a test client) and only logged, so rolling the two services out one
after the other does not break payroll posting in between.
"""

import logging

from django.db import transaction
from django.utils import timezone

from sync_consumer.models import IntegrationIdentity

logger = logging.getLogger(__name__)

HEADER = 'X-Nexora-Instance'
CODE = 'INSTANCE_MISMATCH'


class InstanceMismatch(Exception):
    code = CODE

    def __init__(self, own_id, paired_id, peer_id):
        self.own_id, self.paired_id, self.peer_id = str(own_id), paired_id, peer_id
        super().__init__(
            f"This database ({own_id}) is paired with HRM instance {paired_id}, but the "
            f"call came from HRM instance {peer_id}. The two sides are not each other's "
            "counterpart, so vouchers posted now would be recorded on one side only. "
            "Point the service at its own counterpart, or reconcile the payroll vouchers "
            "(manage.py reconcile_payroll_vouchers) and then run "
            "'manage.py nexora_pairing --reset' on both sides."
        )


def own_instance_id():
    return str(IntegrationIdentity.current().instance_id)


def check_peer(peer_id):
    """Pair with ``peer_id`` on first sight; raise ``InstanceMismatch`` for any other peer."""
    if not isinstance(peer_id, str) or not peer_id.strip():
        return None
    peer_id = peer_id.strip()[:64]
    identity = IntegrationIdentity.current()
    if identity.paired_peer_id == peer_id:
        return identity
    if identity.paired_peer_id:
        raise InstanceMismatch(identity.instance_id, identity.paired_peer_id, peer_id)
    with transaction.atomic():
        identity = IntegrationIdentity.objects.select_for_update().get(pk=identity.pk)
        if not identity.paired_peer_id:
            identity.paired_peer_id = peer_id
            identity.paired_at = timezone.now()
            identity.save(update_fields=['paired_peer_id', 'paired_at', 'updated_at'])
            logger.warning("Paired with HRM instance %s (own instance %s).",
                           peer_id, identity.instance_id)
        elif identity.paired_peer_id != peer_id:
            raise InstanceMismatch(identity.instance_id, identity.paired_peer_id, peer_id)
    return identity


def is_paired():
    return bool(IntegrationIdentity.current().paired_peer_id)


def reset_pairing():
    identity = IntegrationIdentity.current()
    previous = identity.paired_peer_id
    identity.paired_peer_id = ''
    identity.paired_at = None
    identity.save(update_fields=['paired_peer_id', 'paired_at', 'updated_at'])
    return previous
