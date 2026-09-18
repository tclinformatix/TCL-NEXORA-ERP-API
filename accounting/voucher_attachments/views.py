"""
Voucher attachment endpoints (all under /api/accounting/voucher-attachments/):

  GET    ?entry=<voucher id>             list + limits          voucher-management.view
  POST   upload/  (multipart: entry, files[], description)       voucher-management.create | update
  GET    <id>/download/  (?inline=1 to preview)                  voucher-management.view
  POST   <id>/approve/   {note}                                  voucher-management.approve
  POST   <id>/reject/    {note}                                  voucher-management.reject
  DELETE <id>/delete-attachment/                                 voucher-management.update | delete
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import FileResponse
from rest_framework import status as STATUS, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_any_permission, require_hrm_permission
from system_manager.error_flattener import flatten_error
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

from accounting.models import JournalEntry
from accounting.voucher_attachments.models import MAX_ATTACHMENTS_PER_VOUCHER, VoucherAttachment
from accounting.voucher_attachments.serializers import VoucherAttachmentSerializer
from accounting.voucher_attachments.services import VoucherAttachmentService
from accounting.voucher_attachments.validators import ALLOWED_TYPES, MAX_FILE_SIZE

logger = logging.getLogger(__name__)


class _NotFound(Exception):
    pass


class VoucherAttachmentViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    # ── scoping: strictly the user's companies (no fallback to an unscoped lookup) ──
    def _companies(self):
        return UserAccessServiceUtils(self.request).get_user_company()[1]

    def _entry(self, entry_id):
        entry = JournalEntry.objects.filter(pk=entry_id, company__in=self._companies()).first() if entry_id else None
        if entry is None:
            raise _NotFound('Voucher not found.')
        return entry

    def _attachment(self, pk):
        attachment = (VoucherAttachment.objects.select_related('journal_entry')
                      .filter(pk=pk, journal_entry__company__in=self._companies()).first())
        if attachment is None:
            raise _NotFound('Attachment not found.')
        return attachment

    def _service(self):
        return VoucherAttachmentService(self.request)

    def _data(self, attachments, service=None, many=True):
        service = service or self._service()
        return VoucherAttachmentSerializer(attachments, many=many, context={'user_id': service.user_id}).data

    def _run(self, fn, action_label):
        try:
            return fn()
        except _NotFound as e:
            return Response({'error': str(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except DjangoValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Voucher attachment {action_label} failed: {message}", exc_info=True)
            return Response({'error': f"Could not {action_label} the attachment. {message}"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── endpoints ─────────────────────────────────────────────────────────────
    @require_hrm_permission('voucher-management', 'view')
    def list(self, request):
        def go():
            entry = self._entry(request.query_params.get('entry'))
            service = self._service()
            return Response({
                'results': self._data(entry.attachments.all(), service),
                'max_attachments': MAX_ATTACHMENTS_PER_VOUCHER,
                'max_file_size': MAX_FILE_SIZE,
                'allowed_extensions': sorted(ALLOWED_TYPES),
                'voucher_status': entry.status,
            })
        return self._run(go, 'list')

    @require_any_permission([('voucher-management', 'create'), ('voucher-management', 'update')])
    @action(detail=False, methods=['POST'], url_path='upload', permission_classes=[IsAuthenticated],
            parser_classes=[MultiPartParser, FormParser, JSONParser])
    def upload(self, request):
        def go():
            entry = self._entry(request.data.get('entry'))
            service = self._service()
            created = service.upload(entry, request.FILES.getlist('files'), request.data.get('description', ''))
            return Response({'results': self._data(created, service)}, status=STATUS.HTTP_201_CREATED)
        return self._run(go, 'upload')

    @require_hrm_permission('voucher-management', 'view')
    @action(detail=True, methods=['GET'], url_path='download', permission_classes=[IsAuthenticated])
    def download(self, request, pk=None):
        def go():
            attachment = self._attachment(pk)
            if not attachment.file or not attachment.file.storage.exists(attachment.file.name):
                raise _NotFound('The stored file is missing.')
            inline = request.query_params.get('inline') in ('1', 'true') and attachment.file_kind in ('pdf', 'image')
            self._service().log_download(attachment)
            response = FileResponse(
                attachment.file.open('rb'), as_attachment=not inline,
                filename=attachment.original_name, content_type=attachment.content_type,
            )
            response['X-Content-Type-Options'] = 'nosniff'
            response['Access-Control-Expose-Headers'] = 'Content-Disposition'
            return response
        return self._run(go, 'download')

    @require_hrm_permission('voucher-management', 'approve')
    @action(detail=True, methods=['POST'], url_path='approve', permission_classes=[IsAuthenticated])
    def approve(self, request, pk=None):
        def go():
            service = self._service()
            attachment = service.approve(self._attachment(pk), request.data.get('note', ''))
            return Response(self._data(attachment, service, many=False))
        return self._run(go, 'approve')

    @require_hrm_permission('voucher-management', 'reject')
    @action(detail=True, methods=['POST'], url_path='reject', permission_classes=[IsAuthenticated])
    def reject(self, request, pk=None):
        def go():
            service = self._service()
            attachment = service.reject(self._attachment(pk), request.data.get('note', ''))
            return Response(self._data(attachment, service, many=False))
        return self._run(go, 'reject')

    @require_any_permission([('voucher-management', 'update'), ('voucher-management', 'delete')])
    @action(detail=True, methods=['DELETE'], url_path='delete-attachment', permission_classes=[IsAuthenticated])
    def delete_attachment(self, request, pk=None):
        def go():
            self._service().delete(self._attachment(pk))
            return Response(status=STATUS.HTTP_204_NO_CONTENT)
        return self._run(go, 'delete')
