from collections import OrderedDict, deque
from math import ceil
from threading import Lock
from time import monotonic
from typing import Callable


class SlidingWindowRateLimiter:
    """Thread-safe, bounded, process-local sliding-window limiter."""

    def __init__(
        self,
        *,
        limit: int = 60,
        window_seconds: float = 60.0,
        max_subjects: int = 10_000,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        if limit < 1 or window_seconds <= 0 or max_subjects < 1:
            raise ValueError("rate-limit settings must be positive")
        self.limit = limit
        self.window_seconds = window_seconds
        self.max_subjects = max_subjects
        self._clock = clock
        self._requests: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = Lock()

    def check(self, subject: str) -> int | None:
        """Return Retry-After seconds when limited, otherwise None."""
        now = self._clock()
        cutoff = now - self.window_seconds
        with self._lock:
            # Expire idle subjects first, keeping memory bounded under churn.
            for key in list(self._requests):
                timestamps = self._requests[key]
                while timestamps and timestamps[0] <= cutoff:
                    timestamps.popleft()
                if not timestamps:
                    del self._requests[key]

            timestamps = self._requests.get(subject)
            if timestamps is None:
                if len(self._requests) >= self.max_subjects:
                    self._requests.popitem(last=False)
                timestamps = deque()
                self._requests[subject] = timestamps
            else:
                self._requests.move_to_end(subject)

            if len(timestamps) >= self.limit:
                return max(1, ceil(self.window_seconds - (now - timestamps[0])))

            timestamps.append(now)
            return None
