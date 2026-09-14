"""
A small bounded, thread-safe, per-process TTL cache.

Used in front of Redis for values read on nearly every request (token
validation, company id mapping). A Redis hit still costs a network round trip
plus JSON/zlib decoding against a remote server; a local hit costs nothing.

Keep TTLs short: each worker process holds its own copy and nothing
invalidates it across processes.
"""
import threading
import time
from collections import OrderedDict

_MISSING = object()


class LocalTTLCache:

    def __init__(self, maxsize=2048, ttl=30):
        self.maxsize = maxsize
        self.ttl = ttl
        self._data = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key, default=None):
        with self._lock:
            item = self._data.get(key, _MISSING)
            if item is _MISSING:
                return default
            value, expires_at = item
            if expires_at <= time.monotonic():
                del self._data[key]
                return default
            self._data.move_to_end(key)
            return value

    def set(self, key, value, ttl=None):
        ttl = self.ttl if ttl is None else min(ttl, self.ttl)
        if ttl <= 0:
            return
        with self._lock:
            self._data[key] = (value, time.monotonic() + ttl)
            self._data.move_to_end(key)
            while len(self._data) > self.maxsize:
                self._data.popitem(last=False)

    def delete(self, key):
        with self._lock:
            self._data.pop(key, None)

    def clear(self):
        with self._lock:
            self._data.clear()
