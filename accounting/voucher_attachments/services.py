"""
Voucher attachment rules.

  * Up to MAX_ATTACHMENTS_PER_VOUCHER files per voucher (rejected ones count until deleted).
  * Files can be added until the voucher is REVERSED or ARCHIVED — a bank advice often arrives
    after posting.
  * Review is maker-checker: the uploader can never approve or reject their own file.
  * APPROVED files are evidence and cannot be deleted; PENDING / REJECTED ones can.

Every change is written to the voucher's own audit trail.
"""

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from audit.mixins import AuditLogMixin
from authentication.user_handler import UserHandler

from accounting.models import JournalEntry
from accounting.voucher_attachments.models import (
    AttachmentStatus, MAX_ATTACHMENTS_PER_VOUCHER, VoucherAttachment,
)
from accounting.voucher_attachments.validators import validate_attachment

_CLOSED_VOUCHER_STATUSES = ('REVERSED', 'ARCHIVED')


class VoucherAttachmentService:

    def __init__(self, request):
        self.request = request
        self.audit = AuditLogMixin()
        user = getattr(request, 'user', None)
        self.user_id = str(UserHandler.get_user_id(user) or '') if user is not None else ''
        self.user_name = (UserHandler.get_user_display_name(user) or '') if user is not None else ''

    def _audit(self, action, entry, attachment, operation, changes=None):
        self.audit.log_action(
            request=self.request, action=action, instance=entry, operation=operation,
            changes=changes,
            additional_context={'attachment_id': str(attachment.pk), 'file': attachment.original_name},
        )

    @staticmethod
    def _ensure_open(entry, doing):
        if entry.status in _CLOSED_VOUCHER_STATUSES:
            raise ValidationError(
                f"This voucher is {entry.get_status_display().lower()}; attachments can no longer be {doing}.")

    # ── upload ───────────────────────────────────────────────────────────────
    def upload(self, entry, files, description=''):
        """Add ``files`` to ``entry``. All or nothing: one bad file rejects the batch."""
        files = [f for f in (files or []) if f]
        if not files:
            raise ValidationError('Choose at least one file to upload.')
        self._ensure_open(entry, 'added')

        described = [(f, validate_attachment(f)) for f in files]
        hashes = [d['sha256'] for _, d in described]
        if len(set(hashes)) != len(hashes):
            raise ValidationError('The same file was selected more than once.')

        with transaction.atomic():
            # Lock the voucher row so two uploads cannot both pass the count check.
            entry = JournalEntry.objects.select_for_update().get(pk=entry.pk)
            self._ensure_open(entry, 'added')
            existing = list(entry.attachments.values_list('sha256', 'original_name'))
            room = MAX_ATTACHMENTS_PER_VOUCHER - len(existing)
            if len(files) > room:
                raise ValidationError(
                    f"A voucher can hold at most {MAX_ATTACHMENTS_PER_VOUCHER} attachments. "
                    f"It has {len(existing)}, so {max(room, 0)} more can be added"
                    + (" — delete a rejected or pending one to make room." if room <= 0 else "."))
            already = {sha: name for sha, name in existing}
            for _, meta in described:
                if meta['sha256'] in already:
                    raise ValidationError(
                        f'"{meta["original_name"]}" is already attached to this voucher '
                        f'(as "{already[meta["sha256"]]}").')

            created = []
            try:
                for upload, meta in described:
                    attachment = VoucherAttachment(
                        journal_entry=entry, description=(description or '')[:255],
                        uploaded_by_id=self.user_id, uploaded_by_name=self.user_name, **meta,
                    )
                    attachment.file.save(meta['original_name'], upload, save=False)
                    attachment.save()
                    created.append(attachment)
            except Exception as exc:
                # Rows roll back with the transaction; stored files would not.
                for attachment in created:
                    attachment.file.delete(save=False)
                if isinstance(exc, IntegrityError):
                    raise ValidationError('One of these files is already attached to this voucher.')
                raise

        for attachment in created:
            self._audit('CREATE', entry, attachment, f'Attachment uploaded: {attachment.original_name}')
        return created

    # ── review ───────────────────────────────────────────────────────────────
    def _review(self, attachment, status, note):
        entry = attachment.journal_entry
        if attachment.status != AttachmentStatus.PENDING:
            raise ValidationError(
                f'"{attachment.original_name}" is already {attachment.get_status_display().lower()}.')
        if self.user_id and attachment.uploaded_by_id == self.user_id:
            raise ValidationError(
                'Maker-checker: an attachment must be reviewed by someone other than its uploader.')
        attachment.status = status
        attachment.reviewed_at = timezone.now()
        attachment.reviewed_by_id = self.user_id
        attachment.reviewed_by_name = self.user_name
        attachment.review_note = (note or '').strip()
        attachment.save(update_fields=[
            'status', 'reviewed_at', 'reviewed_by_id', 'reviewed_by_name', 'review_note'])
        verb = 'approved' if status == AttachmentStatus.APPROVED else 'rejected'
        self._audit(
            'APPROVE' if status == AttachmentStatus.APPROVED else 'REJECT', entry, attachment,
            f'Attachment {verb}: {attachment.original_name}',
            changes={'status': {'old': AttachmentStatus.PENDING, 'new': status}},
        )
        return attachment

    def approve(self, attachment, note=''):
        return self._review(attachment, AttachmentStatus.APPROVED, note)

    def reject(self, attachment, note):
        if not (note or '').strip():
            raise ValidationError('Say why the attachment is rejected.')
        return self._review(attachment, AttachmentStatus.REJECTED, note)

    # ── delete ───────────────────────────────────────────────────────────────
    def delete(self, attachment):
        entry = attachment.journal_entry
        self._ensure_open(entry, 'removed')
        if attachment.status == AttachmentStatus.APPROVED:
            raise ValidationError(
                f'"{attachment.original_name}" is approved evidence for this voucher and cannot be deleted.')
        self._audit('DELETE', entry, attachment, f'Attachment deleted: {attachment.original_name}')
        attachment.delete()  # the stored file goes with it (post_delete signal)

    def log_download(self, attachment):
        self._audit('DOWNLOAD', attachment.journal_entry, attachment,
                    f'Attachment downloaded: {attachment.original_name}')
