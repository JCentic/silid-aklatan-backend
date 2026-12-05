"""A small limit on how often one account may call the server.

The counts are kept in memory. They start again when the server restarts, and each
server process counts on its own. Render's free service runs one.
"""

import threading
import time
from collections import deque
from collections.abc import Callable, Hashable
from math import ceil

WINDOW_SECONDS = 60


class RateLimiter:
    """Allows up to a number of calls for each key in any 60 seconds."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.calls: dict[Hashable, deque[float]] = {}
        # Requests run on several threads at once.
        self.lock = threading.Lock()
        self.next_cleanup = 0.0

    def wait_seconds(self, key: Hashable, limit: int) -> int:
        """Count one call and return 0, or return how long to wait if it is refused.

        A refused call is not counted.
        """
        with self.lock:
            now = self.clock()
            oldest_counted = now - WINDOW_SECONDS
            self.forget_quiet_keys(now, oldest_counted)
            times = self.calls.setdefault(key, deque())
            while times and times[0] <= oldest_counted:
                times.popleft()
            if len(times) >= limit:
                return max(ceil(times[0] - oldest_counted), 1)
            times.append(now)
            return 0

    def forget_quiet_keys(self, now: float, oldest_counted: float) -> None:
        """Once a minute, drop keys with no recent call, so the memory does not grow."""
        if now < self.next_cleanup:
            return
        self.next_cleanup = now + WINDOW_SECONDS
        quiet = [key for key, times in self.calls.items() if times[-1] <= oldest_counted]
        for key in quiet:
            del self.calls[key]

    def clear(self) -> None:
        with self.lock:
            self.calls.clear()
            self.next_cleanup = 0.0


limiter = RateLimiter()
