"""
Keep-alive HTTP sessions for calls to HRM.

Every service call used a bare `requests.post/get`, which opens a new TCP (and,
for the public auth URL, TLS) connection per call. A `Session` pools them.

Sessions are per thread: `requests.Session` is not documented as thread-safe,
and gthread workers would otherwise share one connection pool unsafely.
"""
import threading

import requests
from requests.adapters import HTTPAdapter

_local = threading.local()


def get_session():
    session = getattr(_local, 'session', None)
    if session is None:
        session = requests.Session()
        adapter = HTTPAdapter(pool_connections=4, pool_maxsize=8)
        session.mount('http://', adapter)
        session.mount('https://', adapter)
        _local.session = session
    return session
