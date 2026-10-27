import uuid

from django.db import models


class SyncState(models.Model):
    """
    Per-entity high-water mark for incremental pull.

    Stores the timestamp of the last successful pull for an entity so the next
    reconciliation sweep can ask HRM for only the rows changed since then
    (``updated_since``), instead of re-transferring the whole table.
    """

    entity = models.CharField(max_length=50, unique=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    last_full_sync_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Sync State'
        verbose_name_plural = 'Sync States'
        ordering = ['entity']

    def __str__(self):
        return f"{self.entity} @ {self.last_synced_at}"


class IntegrationIdentity(models.Model):
    """
    Which database this is, and which database on the other side it talks to.

    HRM and ERP each hold half of every payroll voucher: ERP the journal entry, HRM the
    reference to it. That only means anything while both halves live in a matching pair of
    databases. Nothing used to check that, so a test HRM pointed at the wrong ERP (or a
    database restored on its own) quietly wrote voucher references to entries the paired
    ERP never had - the run 298/300 drift on true_test.

    One row per database, created on first use. ``instance_id`` travels in the
    ``X-Nexora-Instance`` header of every payroll accounting call; the first peer seen is
    remembered in ``paired_peer_id`` and any other peer is refused. A database copied with
    this row keeps its identity, so restoring both sides from one snapshot stays paired and
    restoring one alone is caught on its first call. ``manage.py nexora_pairing --reset``
    clears the pairing once the two sides have been reconciled.
    """

    SINGLETON_PK = 1

    instance_id = models.UUIDField(default=uuid.uuid4, editable=False)
    paired_peer_id = models.CharField(max_length=64, blank=True, default='')
    paired_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Integration Identity'
        verbose_name_plural = 'Integration Identity'

    def __str__(self):
        return f"{self.instance_id} <-> {self.paired_peer_id or 'unpaired'}"

    @classmethod
    def current(cls):
        identity, _ = cls.objects.get_or_create(pk=cls.SINGLETON_PK)
        return identity
