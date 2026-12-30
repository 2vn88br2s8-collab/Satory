from satory.rate_limit import SlidingWindowRateLimiter


def test_sliding_window_allows_requests_then_returns_retry_after():
    now = [0.0]
    limiter = SlidingWindowRateLimiter(
        limit=2, window_seconds=10, clock=lambda: now[0]
    )

    assert limiter.check("user-1") is None
    now[0] = 1.0
    assert limiter.check("user-1") is None
    now[0] = 2.0
    assert limiter.check("user-1") == 8
    now[0] = 10.1
    assert limiter.check("user-1") is None


def test_sliding_window_isolated_between_users_and_bounds_subject_storage():
    limiter = SlidingWindowRateLimiter(
        limit=1, window_seconds=60, max_subjects=2, clock=lambda: 1.0
    )

    assert limiter.check("user-1") is None
    assert limiter.check("user-1") == 60
    assert limiter.check("user-2") is None
    assert limiter.check("user-3") is None
    assert len(limiter._requests) == 2
    assert "user-1" not in limiter._requests
