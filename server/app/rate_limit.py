"""
Sliding-Window Rate Limiter for API & Auth Endpoints.
"""
import threading
import time
from collections import defaultdict, deque
from functools import wraps
from flask import request, jsonify


class SlidingWindowLimiter:
    def __init__(self):
        self._buckets = defaultdict(deque)
        self._lock = threading.Lock()

    def is_allowed(self, key: str, limit: int, window_seconds: int):
        now = time.time()
        cutoff = now - window_seconds
        with self._lock:
            q = self._buckets[key]
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= limit:
                retry_after = max(1, int(q[0] + window_seconds - now))
                return False, retry_after
            q.append(now)
            return True, 0


limiter = SlidingWindowLimiter()


def rate_limit(max_requests: int, window_seconds: int, scope: str = "api"):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            client_ip = request.headers.get("X-Forwarded-For", request.remote_addr or "unknown").split(",")[0].strip()
            key = f"{scope}:{client_ip}"
            allowed, retry_after = limiter.is_allowed(key, max_requests, window_seconds)
            if not allowed:
                resp = jsonify({
                    "success": False,
                    "error": "rate_limit_exceeded",
                    "message": "Too many requests. Please retry shortly.",
                    "retry_after": retry_after,
                })
                resp.status_code = 429
                resp.headers["Retry-After"] = str(retry_after)
                return resp
            return fn(*args, **kwargs)
        return wrapper
    return decorator
