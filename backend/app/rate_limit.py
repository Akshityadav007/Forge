from collections import OrderedDict, deque
import time
from threading import Lock


class LoginRateLimiter:
    """Bounded per-client failed-login window for a single API process."""

    def __init__(self, max_attempts: int = 5, window_seconds: int = 900, max_clients: int = 2048):
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self.max_clients = max_clients
        self._attempts: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = Lock()

    def _prune(self, now: float) -> None:
        cutoff = now - self.window_seconds
        for client, attempts in list(self._attempts.items()):
            while attempts and attempts[0] <= cutoff:
                attempts.popleft()
            if not attempts:
                self._attempts.pop(client, None)

    def is_limited(self, client: str, now: float | None = None) -> bool:
        current = time.monotonic() if now is None else now
        with self._lock:
            self._prune(current)
            attempts = self._attempts.get(client)
            if attempts is None:
                if len(self._attempts) >= self.max_clients:
                    return True
                self._attempts[client] = deque()
                return False
            self._attempts.move_to_end(client)
            return len(attempts) >= self.max_attempts

    def record_failure(self, client: str, now: float | None = None) -> None:
        current = time.monotonic() if now is None else now
        with self._lock:
            self._prune(current)
            attempts = self._attempts.get(client)
            if attempts is None:
                if len(self._attempts) >= self.max_clients:
                    return
                attempts = self._attempts[client] = deque()
            attempts.append(current)
            self._attempts.move_to_end(client)

    def clear(self, client: str) -> None:
        with self._lock:
            self._attempts.pop(client, None)
