"""
The analytics layer's error vocabulary.

Deliberately a duplicate of `HRM Backend/dashboard/core/errors.py` rather than a
shared package: HRM and ERP are separate services with separate deploys and no
common import path, so the only alternatives are a duplicated 60-line module or
a new shared distribution to version and release. The duplicate is cheaper and
cannot break one service when the other changes.

Three exception types, because a failure has to become a status code and there
are exactly three answers worth distinguishing:

  * `BadParameter` -> 400. The caller sent something unparseable.
  * `ScopeDenied`  -> 403. The caller asked for a company or location outside
    their grant. Not 404: a 200/404 difference across a range of ids enumerates
    the company table.
  * `ProviderError` -> 500, with a generic message and nothing internal in it.
"""


class AnalyticsError(Exception):
    """Base for everything the analytics layer raises deliberately."""

    status_code = 500
    default_detail = 'The dashboard could not build this widget.'

    def __init__(self, detail=None, code=None):
        self.detail = detail or self.default_detail
        self.code = code or self.__class__.__name__
        super().__init__(self.detail)

    def as_payload(self):
        return {'error': self.detail, 'code': self.code}


class BadParameter(AnalyticsError):
    """A query parameter is missing, malformed, or out of range."""

    status_code = 400
    default_detail = 'One of the request parameters was not valid.'


class ScopeDenied(AnalyticsError):
    """The caller asked for data outside their company/location grant."""

    status_code = 403
    default_detail = 'You do not have access to the requested company or location.'


class ProviderError(AnalyticsError):
    """A provider failed for a reason the caller cannot act on."""

    status_code = 500
