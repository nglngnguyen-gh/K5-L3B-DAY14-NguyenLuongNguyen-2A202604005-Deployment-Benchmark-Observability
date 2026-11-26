"""
Rate limiting (tiêu chí 7) — sliding window 60 giây trên Redis sorted set.

  • Mỗi API key tối đa RATE_LIMIT_PER_MINUTE request trong 60 giây
  • Vượt giới hạn → HTTP 429 kèm Retry-After
  • State nằm trong Redis: mọi worker / instance dùng chung, restart agent không mất

Bốn bước ZREMRANGEBYSCORE → ZCARD → ZADD → EXPIRE chạy trong MỘT Lua script nên
nguyên tử: 2 worker nhận request cùng lúc không thể cùng lọt qua khi chỉ còn 1 lượt.
"""
import hashlib
import math
import time
import uuid

from fastapi import HTTPException

from app.config import settings
from app.redis_client import r

WINDOW_SECONDS = 60

# KEYS[1] = zset key · ARGV: now_ms, window_ms, limit, member
# Trả về {1, remaining} nếu cho qua, {0, oldest_ms} nếu vượt giới hạn
_SLIDING_WINDOW = r.register_script(
    """
    local now = tonumber(ARGV[1])
    local window = tonumber(ARGV[2])
    local limit = tonumber(ARGV[3])
    redis.call('ZREMRANGEBYSCORE', KEYS[1], 0, now - window)
    local count = redis.call('ZCARD', KEYS[1])
    if count >= limit then
        local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
        return {0, tonumber(oldest[2])}
    end
    redis.call('ZADD', KEYS[1], now, ARGV[4])
    redis.call('PEXPIRE', KEYS[1], window)
    return {1, limit - count - 1}
    """
)


def _bucket_key(api_key: str) -> str:
    # Không lưu API key gốc trong Redis — chỉ lưu hash
    digest = hashlib.sha256(api_key.encode()).hexdigest()[:16]
    return f"ratelimit:{digest}"


def check_rate_limit(key: str) -> int:
    """Raise 429 nếu vượt giới hạn; trả về số request còn lại trong window."""
    limit = settings.rate_limit_per_minute
    now_ms = int(time.time() * 1000)
    window_ms = WINDOW_SECONDS * 1000
    allowed, value = _SLIDING_WINDOW(
        keys=[_bucket_key(key)],
        args=[now_ms, window_ms, limit, f"{now_ms}-{uuid.uuid4().hex}"],
    )
    if int(allowed) == 1:
        return int(value)

    retry_after = max(1, math.ceil((int(value) + window_ms - now_ms) / 1000))
    raise HTTPException(
        status_code=429,
        detail={
            "error": "Rate limit exceeded",
            "limit_per_minute": limit,
            "retry_after_seconds": retry_after,
        },
        headers={
            "Retry-After": str(retry_after),
            "X-RateLimit-Limit": str(limit),
            "X-RateLimit-Remaining": "0",
        },
    )
