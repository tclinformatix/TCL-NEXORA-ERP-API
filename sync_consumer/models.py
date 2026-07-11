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
