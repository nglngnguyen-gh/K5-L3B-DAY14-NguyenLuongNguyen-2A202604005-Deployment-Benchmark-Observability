# Deployment Information

## Public URL
https://agent-production-f84b8695.up.railway.app

## Platform
**Railway**, project `k5-day14-agent`, environment `production`, 2 service:

| Service | Nguồn | Vai trò |
|---|---|---|
| `agent` | `railway up` từ thư mục [`06-lab-complete/`](06-lab-complete/), build bằng [`Dockerfile`](06-lab-complete/Dockerfile) theo [`railway.toml`](06-lab-complete/railway.toml) | Agent Part 6 (FastAPI + uvicorn, 2 worker) |
| `Redis` | Railway Redis database | State của rate limit và cost guard |

`railway.toml`: `builder = "DOCKERFILE"`, `healthcheckPath = "/health"`. Railway chỉ chuyển traffic sang bản deploy mới khi `/health` trả 200.

## Test Commands

Đặt `BASE` là URL public và `AGENT_API_KEY` là key đã đặt trên Railway (key **không** ghi trong repo):

```bash
BASE=https://agent-production-f84b8695.up.railway.app
AGENT_API_KEY=<key trên Railway>   # railway variables --service agent  (không dán vào bài)
```

### Bốn lệnh tự kiểm (CP6)

```bash
curl -sS -o /dev/null -w '%{http_code}\n' "$BASE/health"     # 200
curl -sS -o /dev/null -w '%{http_code}\n' "$BASE/ready"      # 200
curl -sS -o /dev/null -w '%{http_code}\n' -X POST "$BASE/ask" -H 'Content-Type: application/json' -d '{"question":"Hello"}'   # 401
curl -sS -o /dev/null -w '%{http_code}\n' -X POST "$BASE/ask" -H 'Content-Type: application/json' -H "X-API-Key: $AGENT_API_KEY" -d '{"question":"Hello"}'   # 200
```

Kết quả chạy ngày 2026-11-26:

```text
$ curl -sS -o /dev/null -w "%{http_code}\n" "$BASE/health"
200
$ curl -sS -o /dev/null -w "%{http_code}\n" "$BASE/ready"
200
$ curl ... -X POST "$BASE/ask" (không key)
401
$ curl ... -X POST "$BASE/ask" -H "X-API-Key: $AGENT_API_KEY"
200
```

### Health Check

```bash
curl https://agent-production-f84b8695.up.railway.app/health
# {"status":"ok","uptime_seconds":34.8,"environment":"production","version":"1.0.0"}

curl https://agent-production-f84b8695.up.railway.app/ready
# {"ready":true,"redis":"ok"}
```

### API Test (with authentication)

```bash
curl -X POST https://agent-production-f84b8695.up.railway.app/ask \
  -H "X-API-Key: $AGENT_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"user_id": "test", "question": "What is deployment?"}'
# {"question":"What is deployment?","answer":"Deployment là quá trình đưa code từ máy bạn lên server để người khác dùng được.","usage":{"cost_usd":1.2e-05,"requests_remaining":8}}
```

Sai key:

```text
{"detail":"Invalid or missing API key. Include header: X-API-Key: <your-key>"} [401]
```

Rate limit trên cloud (`RATE_LIMIT_PER_MINUTE=10`, 12 request liên tiếp):

```text
200 200 200 200 200 200 200 200 429 429 429 429
```

Chỉ 8 request đầu được 200, vì 2 lượt đã dùng cho 2 request test ở trên. State nằm trong Redis nên giới hạn được tính chung cho cả 2 worker.

### Script chấm với URL public

```text
$ python check_production_ready.py --public-url https://agent-production-f84b8695.up.railway.app
✅ Public URL: GET https://agent-production-f84b8695.up.railway.app/health → 200
```

## Environment Variables Set

Các biến dưới đây đặt trên Railway bằng `railway add --variables` / `railway variables --set`, không ghi trong code hay trong git:

| Biến | Giá trị | Ghi chú |
|---|---|---|
| `AGENT_API_KEY` | *(secret, 43 ký tự ngẫu nhiên)* | Sinh bằng `RandomNumberGenerator`, chỉ lưu trên Railway |
| `REDIS_URL` | `${{Redis.REDIS_URL}}` | Biến tham chiếu: Railway tự điền URL nội bộ của service Redis |
| `ENVIRONMENT` | `production` | `config.py` dừng app ngay nếu production mà thiếu `AGENT_API_KEY` |
| `RATE_LIMIT_PER_MINUTE` | `10` | |
| `DAILY_BUDGET_USD` | `1.0` | |
| `MONTHLY_BUDGET_USD` | `10.0` | |
| `LOG_LEVEL` | `INFO` | |
| `PORT` | *(Railway tự cấp)* | CMD trong Dockerfile nghe `${PORT:-8000}` |

Railway hiểu log JSON của app và tách từng field thành thuộc tính có thể tìm kiếm:

```text
[INFO] request ts="2026-11-26T09:50:55.455+00:00" logger="agent" event="request" request_id="c27da0841c6b" method="POST" path="/ask" status=429 ms=2.1
```

## Screenshots
- [Deployment dashboard](screenshots/dashboard.png)
- [Service running](screenshots/running.png)
- [Test results](screenshots/test.png)
