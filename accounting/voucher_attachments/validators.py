"""
Format validation for voucher attachments.

A file is accepted only when its extension is on the list AND its bytes are what that extension
says (a renamed .exe is not a PDF). Office files must be the modern, macro-free kind, and the
content type we later serve is ours, never the browser's.
"""

import hashlib
import os
import zipfile

from django.core.exceptions import ValidationError

MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB

_OLE = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'

# extension -> (kind, served content type)
ALLOWED_TYPES = {
    '.pdf': ('pdf', 'application/pdf'),
    '.png': ('image', 'image/png'),
    '.jpg': ('image', 'image/jpeg'),
    '.jpeg': ('image', 'image/jpeg'),
    '.webp': ('image', 'image/webp'),
    '.xlsx': ('spreadsheet', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
    '.xls': ('spreadsheet', 'application/vnd.ms-excel'),
    '.csv': ('spreadsheet', 'text/csv'),
    '.docx': ('document', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'),
    '.doc': ('document', 'application/msword'),
    '.txt': ('text', 'text/plain'),
}

ALLOWED_EXTENSIONS_LABEL = 'PDF, PNG, JPG, WEBP, XLSX, XLS, CSV, DOCX, DOC, TXT'


def _is_ooxml(head, upload, folder):
    """A real .xlsx/.docx: a zip with a content-types part, the right main folder and no macros."""
    if not head.startswith(b'PK\x03\x04'):
        return False
    upload.seek(0)
    try:
        with zipfile.ZipFile(upload) as archive:
            names = archive.namelist()
    except zipfile.BadZipFile:
        return False
    finally:
        upload.seek(0)
    if '[Content_Types].xml' not in names or not any(n.startswith(folder) for n in names):
        return False
    return not any(n.lower().endswith('vbaproject.bin') for n in names)


def _is_text(upload):
    upload.seek(0)
    sample = upload.read(64 * 1024)
    upload.seek(0)
    if b'\x00' in sample:
        return False
    try:
        sample.decode('utf-8')
    except UnicodeDecodeError as exc:
        # A multi-byte character cut at the sample edge is still text.
        if exc.start < len(sample) - 4:
            return False
    return True


def _content_matches(ext, head, upload):
    if ext == '.pdf':
        return head.startswith(b'%PDF-')
    if ext == '.png':
        return head.startswith(b'\x89PNG\r\n\x1a\n')
    if ext in ('.jpg', '.jpeg'):
        return head.startswith(b'\xff\xd8\xff')
    if ext == '.webp':
        return head[:4] == b'RIFF' and head[8:12] == b'WEBP'
    if ext == '.xlsx':
        return _is_ooxml(head, upload, 'xl/')
    if ext == '.docx':
        return _is_ooxml(head, upload, 'word/')
    if ext in ('.xls', '.doc'):
        return head.startswith(_OLE)
    if ext in ('.csv', '.txt'):
        return _is_text(upload)
    return False


def validate_attachment(upload):
    """
    Check an uploaded file and describe it.

    Returns {'original_name', 'file_kind', 'content_type', 'size', 'sha256'}; raises
    ValidationError with a message the user can act on.
    """
    if upload is None:
        raise ValidationError('Choose a file to upload.')

    original_name = os.path.basename(upload.name or '').strip()[:255]
    ext = os.path.splitext(original_name)[1].lower()
    if ext not in ALLOWED_TYPES:
        raise ValidationError(
            f'"{original_name}" is not an allowed file type. Allowed: {ALLOWED_EXTENSIONS_LABEL}.')

    size = upload.size or 0
    if size == 0:
        raise ValidationError(f'"{original_name}" is empty.')
    if size > MAX_FILE_SIZE:
        raise ValidationError(
            f'"{original_name}" is {size / (1024 * 1024):.1f} MB; the limit is '
            f'{MAX_FILE_SIZE // (1024 * 1024)} MB per file.')

    upload.seek(0)
    head = upload.read(16)
    upload.seek(0)
    if not _content_matches(ext, head, upload):
        raise ValidationError(
            f'"{original_name}" does not look like a real {ext[1:].upper()} file '
            '(its contents do not match its extension, or it contains macros).')

    digest = hashlib.sha256()
    for chunk in upload.chunks():
        digest.update(chunk)
    upload.seek(0)

    kind, content_type = ALLOWED_TYPES[ext]
    return {
        'original_name': original_name,
        'file_kind': kind,
        'content_type': content_type,
        'size': size,
        'sha256': digest.hexdigest(),
    }
