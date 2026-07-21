"""
ERP Logger Handlers Module

Custom logging handlers for the ERP logging stack.
"""

import logging.handlers


class SafeRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """
    A ``RotatingFileHandler`` that tolerates a locked log file during rollover.

    On Windows the Django dev-server autoreloader runs two processes (reloader
    parent + worker child); each initializes the same ``LOGGING`` config and
    opens the log file. When the file hits ``maxBytes`` and one process tries to
    rename ``requests.log`` -> ``requests.log.1``, the other process still holds
    the file open, so Windows refuses the rename with
    ``PermissionError: [WinError 32]`` and the standard handler emits a noisy
    "--- Logging error ---" traceback. The same race affects any multi-process
    deployment (e.g. multiple Gunicorn workers).

    Here we swallow that error: rotation is skipped for this emit and the handler
    keeps writing to the current file (``doRollover`` closes the stream before
    calling ``rotate`` and reopens it afterward, so the original file is reopened
    in append mode). Rotation simply retries on a later emit — no data loss.
    """

    def rotate(self, source, dest):
        try:
            super().rotate(source, dest)
        except (PermissionError, OSError):
            # File is locked by another process; leave it in place and let a
            # future emit retry the rollover rather than crashing the logger.
            pass
