"""
Voucher attachments — the supporting documents behind a voucher (bills, bank advices, receipts).

At most MAX_ATTACHMENTS_PER_VOUCHER per voucher. Each file is reviewed: PENDING until someone
other than its uploader approves or rejects it. An approved attachment is evidence for the
voucher and can no longer be deleted.

Files are stored under a generated name (never the uploaded one) and are only served through the
authenticated download endpoint.
"""

import os
import uuid

from django.db import models, transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver

MAX_ATTACHMENTS_PER_VOUCHER = 5


class AttachmentStatus(models.TextChoices):
    PENDING = 'PENDING', 'Pending Review'
    APPROVED = 'APPROVED', 'Approved'
    REJECTED = 'REJECTED', 'Rejected'


def voucher_attachment_path(instance, filename):
    """voucher_attachments/<company>/<voucher>/<random><ext> — the stored name is never the upload's."""
    ext = os.path.splitext(filename)[1].lower()
    entry = instance.journal_entry
    return f"voucher_attachments/{entry.company_id}/{entry.pk}/{uuid.uuid4().hex}{ext}"


class VoucherAttachment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', on_delete=models.CASCADE, related_name='attachments',
    )

    file = models.FileField(upload_to=voucher_attachment_path, max_length=500)
    original_name = models.CharField(max_length=255)
    # Detected from the file's own bytes, not from what the browser claimed.
    file_kind = models.CharField(max_length=20)
    content_type = models.CharField(max_length=100)
    size = models.PositiveBigIntegerField()
    sha256 = models.CharField(max_length=64)
    description = models.CharField(max_length=255, blank=True, default='')

    status = models.CharField(
        max_length=10, choices=AttachmentStatus.choices, default=AttachmentStatus.PENDING,
    )

    uploaded_at = models.DateTimeField(auto_now_add=True)
    uploaded_by_id = models.CharField(max_length=64, blank=True, default='')
    uploaded_by_name = models.CharField(max_length=255, blank=True, default='')

    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by_id = models.CharField(max_length=64, blank=True, default='')
    reviewed_by_name = models.CharField(max_length=255, blank=True, default='')
    review_note = models.TextField(blank=True, default='')

    class Meta:
        verbose_name = 'Voucher Attachment'
        verbose_name_plural = 'Voucher Attachments'
        ordering = ['uploaded_at']
        constraints = [
            # The same document uploaded twice to one voucher is a mistake, not a second proof.
            models.UniqueConstraint(fields=['journal_entry', 'sha256'], name='voucher_attachment_unique_file'),
        ]

    def __str__(self):
        return f"{self.original_name} ({self.get_status_display()})"


@receiver(post_delete, sender=VoucherAttachment)
def _remove_stored_file(sender, instance, **kwargs):
    """Drop the stored file once the row is really gone (also when a draft voucher is deleted)."""
    if instance.file:
        name, storage = instance.file.name, instance.file.storage
        transaction.on_commit(lambda: storage.exists(name) and storage.delete(name))
