import threading


class KeyedMutex:
    """A lock per key: with_lock('taskId', fn) serializes all calls sharing
    the same key (e.g. so a cancel and a results-continuation on the same
    task can't interleave), while different keys run fully concurrently.
    """

    def __init__(self):
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def _lock_for(self, key: str) -> threading.Lock:
        with self._guard:
            lock = self._locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._locks[key] = lock
            return lock

    def with_lock(self, key: str, fn):
        lock = self._lock_for(key)
        with lock:
            return fn()
