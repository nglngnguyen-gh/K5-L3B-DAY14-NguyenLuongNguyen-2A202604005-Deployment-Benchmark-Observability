"""
Exercise 4.4 — Cost guard theo tháng, lưu trong Redis.

Yêu cầu: mỗi user có $10/tháng, theo dõi chi tiêu trong Redis, tự reset đầu tháng.

Khác lời giải mẫu trong CODE_LAB (GET rồi mới INCRBYFLOAT, 2 lệnh tách rời):
đọc - so sánh - cộng được làm trong MỘT Lua script, Redis chạy script một cách
nguyên tử, nên hai request đồng thời không thể cùng lọt qua khi chỉ còn đủ tiền cho một.

Chạy thử (cần Redis):
    docker run -d --rm --name budget-redis -p 6379:6379 redis:7-alpine
    REDIS_URL=redis://localhost:6379/0 python budget_redis.py
"""
import os
from datetime import datetime, timezone

import redis

MONTHLY_BUDGET_USD = float(os.getenv("MONTHLY_BUDGET_USD", "10"))
KEY_TTL_SECONDS = 32 * 24 * 3600  # dư 1 ngày so với tháng dài nhất, key tự dọn sau khi hết tháng

r = redis.Redis.from_url(os.getenv("REDIS_URL", "redis://localhost:6379/0"), decode_responses=True)

# KEYS[1] = budget key, ARGV[1] = chi phí ước tính, ARGV[2] = budget, ARGV[3] = TTL
# Trả về chi tiêu mới nếu được phép, hoặc -1 nếu vượt budget (không cộng gì cả).
_RESERVE_LUA = r.register_script(
    """
    local current = tonumber(redis.call('GET', KEYS[1]) or '0')
    local cost = tonumber(ARGV[1])
    if current + cost > tonumber(ARGV[2]) then
        return '-1'
    end
    local new = redis.call('INCRBYFLOAT', KEYS[1], cost)
    redis.call('EXPIRE', KEYS[1], tonumber(ARGV[3]))
    return new
    """
)


def _budget_key(user_id: str, now: datetime | None = None) -> str:
    # Key theo tháng (UTC): sang tháng mới là key mới, tương đương "reset đầu tháng"
    month = (now or datetime.now(timezone.utc)).strftime("%Y-%m")
    return f"budget:{user_id}:{month}"


def check_budget(user_id: str, estimated_cost: float) -> bool:
    """
    Return True nếu còn budget (và đã giữ chỗ khoản chi này), False nếu vượt.
    """
    if estimated_cost < 0:
        raise ValueError("estimated_cost must be >= 0")
    result = _RESERVE_LUA(
        keys=[_budget_key(user_id)],
        args=[estimated_cost, MONTHLY_BUDGET_USD, KEY_TTL_SECONDS],
    )
    return float(result) >= 0


def get_spent(user_id: str) -> float:
    return float(r.get(_budget_key(user_id)) or 0)


if __name__ == "__main__":
    from concurrent.futures import ThreadPoolExecutor

    user = "test-user"
    r.delete(_budget_key(user))

    print("1) Chi tuần tự $3 mỗi lần (budget $10):")
    for i in range(1, 5):
        print(f"   lần {i}: allowed={check_budget(user, 3.0)}  spent=${get_spent(user):.2f}")

    print("2) Còn $1, thử $1.5 rồi $1:")
    print(f"   $1.5 -> {check_budget(user, 1.5)}  spent=${get_spent(user):.2f}")
    print(f"   $1.0 -> {check_budget(user, 1.0)}  spent=${get_spent(user):.2f}")

    print("3) Race condition: 50 request đồng thời, mỗi cái $1, budget $10:")
    r.delete(_budget_key(user))
    with ThreadPoolExecutor(max_workers=50) as pool:
        results = list(pool.map(lambda _: check_budget(user, 1.0), range(50)))
    print(f"   allowed={sum(results)}  rejected={results.count(False)}  spent=${get_spent(user):.2f}")

    print(f"4) Key và TTL: {_budget_key(user)}  ttl={r.ttl(_budget_key(user))}s")
    print(f"   Tháng sau dùng key khác: {_budget_key(user, datetime(2026, 12, 1, tzinfo=timezone.utc))}")
    r.delete(_budget_key(user))
