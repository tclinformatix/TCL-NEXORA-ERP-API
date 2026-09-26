"""
Refuse uploads of file types that a browser would run.

Uploaded files are served back from MEDIA_URL. An .html or .svg file served
from our own origin runs its scripts with the viewer's session, which turns any
upload field into stored XSS; executables and server scripts have no business
in an HR system either. Most FileFields here validate nothing, so this runs for
every multipart upload, whichever view or serializer handles it.

HRM keeps a copy in ``utils/upload_guard.py``; edit both together.
"""

import os

from django.core.exceptions import SuspiciousFileOperation
from django.core.files.uploadhandler import FileUploadHandler

BLOCKED_EXTENSIONS = frozenset({
    # Rendered by the browser, with scripts
    'html', 'htm', 'xhtml', 'shtml', 'svg', 'svgz', 'xml', 'xsl', 'xslt', 'mht', 'mhtml', 'hta',
    # Scripts
    'js', 'mjs', 'cjs', 'vbs', 'vbe', 'wsf', 'ps1', 'psm1', 'bat', 'cmd', 'sh', 'bash',
    # Server-side code
    'php', 'php3', 'php4', 'php5', 'phtml', 'phar', 'jsp', 'jspx', 'asp', 'aspx', 'cgi', 'pl', 'py',
    # Executables and installers
    'exe', 'dll', 'msi', 'com', 'scr', 'jar', 'apk', 'app', 'deb', 'rpm',
})


def is_blocked_filename(file_name):
    """True if any extension in the name is a blocked one ("cv.html.pdf" passes,
    "cv.pdf.html" does not)."""
    extension = os.path.splitext((file_name or '').strip().rstrip('.'))[1].lower().lstrip('.')
    return extension in BLOCKED_EXTENSIONS


class BlockedFileTypeUploadHandler(FileUploadHandler):
    """First handler in FILE_UPLOAD_HANDLERS; lets the defaults do the storing."""

    def new_file(self, field_name, file_name, *args, **kwargs):
        if is_blocked_filename(file_name):
            # SuspiciousOperation becomes a 400 response.
            raise SuspiciousFileOperation(f"Files of this type cannot be uploaded: {file_name}")
        return super().new_file(field_name, file_name, *args, **kwargs)

    def receive_data_chunk(self, raw_data, start):
        return raw_data

    def file_complete(self, file_size):
        return None
