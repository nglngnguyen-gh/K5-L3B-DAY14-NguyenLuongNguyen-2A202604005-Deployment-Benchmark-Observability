# Day 14 Lab - Mission Answers

> Môi trường chạy: WSL2 Ubuntu 22.04, Python 3.12.16 (`os.name == "posix"`), Docker 28.5.1, Compose v2.40.0.

## Part 1: Localhost vs Production

### Exercise 1.1: Anti-patterns found

Trong [`01-localhost-vs-production/develop/app.py`](01-localhost-vs-production/develop/app.py):

| # | Anti-pattern | Dòng | Hậu quả khi lên production |
|---|---|---|---|
| 1 | **Hardcode secret**: `OPENAI_API_KEY = "sk-..."` | 17 | Push lên GitHub public là key bị bot quét lấy trong vài phút. Xoá file sau đó không đủ vì key vẫn nằm trong lịch sử git, phải revoke key |
| 2 | **Hardcode credentials DB**: `postgresql://admin:password123@...` | 18 | Lộ mật khẩu DB. Không đổi được DB giữa dev/staging/prod nếu không sửa code |
| 3 | **Log ra secret**: `print(f"[DEBUG] Using key: {OPENAI_API_KEY}")` | 34 | Key nằm trong log của platform, ai có quyền xem log là thấy. Đã xác nhận ở Ex 1.2 |
| 4 | **Dùng `print()` thay vì logging có cấu trúc**, không có level | 33, 38, 48 | Không lọc được theo level, log aggregator (Loki, Datadog) không parse được. In nguyên response có thể làm lộ dữ liệu người dùng |
| 5 | **Config cứng trong code**: `DEBUG = True`, `MAX_TOKENS = 500` | 21–22 | Muốn đổi cấu hình phải sửa code và deploy lại. Debug bật sẵn trên production |
| 6 | **Không có `/health` và `/ready`** | (thiếu) | Platform không biết agent đã chết hay treo để restart. Load balancer không biết khi nào nên dừng gửi traffic (Ex 1.2: `/health` → 404) |
| 7 | **Bind `host="localhost"`** | 51 | Trong container chỉ nhận kết nối từ chính container, nên từ bên ngoài không ai gọi vào được |
| 8 | **Port cố định `8000`** | 52 | Railway/Render cấp port qua biến `PORT`. Port cứng thì health check của platform fail và service bị restart liên tục |
| 9 | **`reload=True` ở mọi môi trường** | 53 | Tốn CPU để theo dõi file, process có thể tự restart giữa chừng, và không dùng được nhiều worker |
| 10 | **Không xử lý shutdown / SIGTERM** | (thiếu) | Khi platform deploy bản mới, request đang chạy bị cắt ngang và client nhận lỗi |
| 11 | **Input không được kiểm tra**: `question` nhận qua query string, không giới hạn độ dài | 31 | Câu hỏi nằm trên URL nên lộ vào access log và proxy log. Câu hỏi rất dài làm tăng chi phí LLM |

### Exercise 1.2: Chạy bản develop

```bash
cd 01-localhost-vs-production/develop
pip install -r requirements.txt
python app.py
```

Kết quả gọi từ terminal thứ hai:

```text
$ curl -i -X POST "http://localhost:8000/ask?question=Hello"
HTTP/1.1 200 OK
server: uvicorn
content-type: application/json

{"answer":"Đây là câu trả lời từ AI agent (mock). Trong production, đây sẽ là response từ OpenAI/Anthropic."}

$ curl -i http://localhost:8000/health
HTTP/1.1 404 Not Found

{"detail":"Not Found"}

$ curl -i -X POST http://localhost:8000/ask -H "Content-Type: application/json" -d '{"question":"Hello"}'
HTTP/1.1 422 Unprocessable Entity

{"detail":[{"type":"missing","loc":["query","question"],"msg":"Field required","input":null}]}
```

Log phía server: **secret bị in ra log** (anti-pattern 3):

```text
INFO:     Uvicorn running on http://localhost:8000 (Press CTRL+C to quit)
INFO:     Started reloader process [437] using WatchFiles
Starting agent on localhost:8000...
[DEBUG] Got question: Hello
[DEBUG] Using key: sk-hardcoded-fake-key-never-do-this
[DEBUG] Response: Đây là câu trả lời từ AI agent (mock). ...
INFO:     127.0.0.1:44224 - "POST /ask?question=Hello HTTP/1.1" 200 OK
INFO:     127.0.0.1:44230 - "GET /health HTTP/1.1" 404 Not Found
```

**Nhận xét:** app chạy được và trả lời 200, nhưng chưa production-ready. Không có health check (404). Server chỉ lắng nghe `localhost` và chạy reloader (`Started reloader process`). Mọi request đều làm secret xuất hiện trong log.

### Exercise 1.3: So sánh với bản production

```bash
cd ../production
cp .env.example .env        # .env nằm trong .gitignore
pip install -r requirements.txt
python app.py
```

```text
$ curl -i -X POST http://localhost:8000/ask -H 'Content-Type: application/json' -d '{"question":"Hello"}'
HTTP/1.1 200 OK
{"question":"Hello","answer":"Tôi là AI agent được deploy lên cloud. Câu hỏi của bạn đã được nhận.","model":"gpt-4o-mini"}

$ curl -i -X POST http://localhost:8000/ask -H 'Content-Type: application/json' -d '{}'
HTTP/1.1 422 Unprocessable Entity
{"detail":"question field is required"}

$ curl -i http://localhost:8000/health
HTTP/1.1 200 OK
{"status":"ok","uptime_seconds":0.5,"version":"1.0.0","environment":"development","timestamp":"2026-11-26T08:08:01.119853+00:00"}

$ curl -i http://localhost:8000/ready
HTTP/1.1 200 OK
{"ready":true}

$ kill -TERM <pid>
exit code: 0
```

Log khi nhận SIGTERM: uvicorn tắt theo đúng thứ tự, process thoát với mã 0:

```text
INFO:     Uvicorn running on http://0.0.0.0:8000 (Press CTRL+C to quit)
...
INFO:     Shutting down
INFO:     Waiting for application shutdown.
INFO:     Application shutdown complete.
INFO:     Finished server process [462]
```

Port lấy từ biến môi trường:

```text
$ PORT=9001 ENVIRONMENT=staging python app.py
$ curl -s http://localhost:9001/
{"app":"AI Agent","version":"1.0.0","environment":"staging","status":"running"}
```

#### Bảng so sánh

| Feature | Develop | Production | Tại sao quan trọng? |
|---|---|---|---|
| **Config** | Hardcode trong `app.py` | Gom vào `config.py`, đọc từ env (`os.getenv`) | Cùng một image chạy được ở dev/staging/prod, chỉ cần đổi biến môi trường, không phải build lại (12-factor: *Config*) |
| **Secrets** | `"sk-..."` nằm trong code và bị in ra log | `OPENAI_API_KEY`, `AGENT_API_KEY` đọc từ env. Chỉ commit `.env.example`, bắt buộc có key khi `ENVIRONMENT=production` (fail fast) | Secret không vào git và log. Khi lộ thì đổi key trên platform là xong, không phải sửa code |
| **Host binding** | `localhost` | `HOST` mặc định `0.0.0.0` | Container/cloud chỉ chuyển được traffic vào nếu app lắng nghe trên mọi interface |
| **Port** | Cứng `8000` | `PORT` từ env (đã thử `PORT=9001`) | Railway/Render tự cấp port, sai port thì health check fail |
| **Health check** | Không có (`/health` → 404) | `/health` (liveness) + `/ready` (readiness, 503 khi chưa sẵn sàng) | Liveness giúp platform biết khi nào restart container. Readiness giúp load balancer chỉ gửi traffic vào instance đã sẵn sàng |
| **Logging** | `print()`, không có level, lộ secret | `logging` với format JSON, chỉ log độ dài câu hỏi/câu trả lời | Log aggregator lọc và tìm kiếm được, không lộ secret hay dữ liệu người dùng |
| **Shutdown** | Tắt đột ngột | `lifespan` có bước dọn dẹp + handler SIGTERM, uvicorn tắt graceful, exit code 0 | Khi deploy bản mới, request đang chạy vẫn hoàn thành, client không bị lỗi |
| **Debug / reload** | `reload=True` luôn bật | `reload` chỉ bật khi `DEBUG=true` | Production không chạy reloader nên ổn định hơn và chạy được nhiều worker |
| **Input** | Query string, không kiểm tra | JSON body, thiếu `question` → 422 với thông báo rõ | Lỗi rõ ràng cho client, câu hỏi không bị lộ trên URL |
| **CORS** | Không cấu hình | `ALLOWED_ORIGINS` từ env | Chỉ frontend được phép mới gọi được API từ trình duyệt |

#### Những gì phát hiện thêm khi chạy thật

Chạy bản production cho thấy nó cũng chưa hoàn hảo:

1. **File `.env` không được nạp.** `config.py` chỉ dùng `os.getenv`, không gọi `load_dotenv()`, dù `python-dotenv` có trong `requirements.txt`. Kiểm chứng: trong `.env` có `ALLOWED_ORIGINS=http://localhost:3000,https://your-frontend.com`, nhưng app vẫn dùng giá trị mặc định:
   ```text
   $ python -c "from config import settings; print(settings.allowed_origins)"
   ['*']
   ```
   Biến đặt trực tiếp vào môi trường thì có tác dụng (`PORT=9001` ở trên). Trên cloud điều này không sao, vì platform inject biến môi trường thẳng vào process. Nhưng khi chạy local, ai nghĩ sửa `.env` là đủ sẽ bị nhầm.
2. **Log JSON của app không hiện ra.** Trong log ở trên chỉ có dòng của uvicorn, không có dòng `{"event": "startup"...}` hay `agent_request` nào. Nguyên nhân: `config.py` gọi `logging.warning(...)` (dòng `OPENAI_API_KEY not set`) **trước** `logging.basicConfig(...)` trong `app.py`. Lời gọi đó làm root logger tự cấu hình với level WARNING, nên `basicConfig` sau đó không còn tác dụng và mọi `logger.info` bị bỏ qua. Cách sửa: gọi `basicConfig(..., force=True)`, hoặc cấu hình logging trước khi import `config`.
3. **Handler SIGTERM tự viết không chạy.** Không thấy dòng `Received SIGTERM` trong log. Lý do là `uvicorn.run()` cài lại signal handler của chính nó, đè lên `signal.signal(...)` đặt lúc import. Phần tắt graceful vẫn hoạt động, nhưng là nhờ uvicorn và `lifespan`, không phải nhờ `handle_sigterm`.

---

## Part 2: Docker

### Exercise 2.1: Dockerfile questions

Đọc [`02-docker/develop/Dockerfile`](02-docker/develop/Dockerfile):

1. **Base image:** `python:3.11`. Đây là image nền được chọn bằng lệnh `FROM`, gồm sẵn hệ điều hành (Debian) và Python 3.11 runtime. Đây là bản **đầy đủ** (có cả compiler, header, tool), nên image develop rất nặng.
2. **Working directory:** `/app`. Lệnh `WORKDIR /app` tạo thư mục này trong container. Các lệnh `COPY`, `RUN`, `CMD` phía sau đều chạy với `/app` làm thư mục hiện tại.
3. **Vì sao `COPY requirements.txt` đứng trước `COPY` code:** Docker build theo từng layer, mỗi lệnh là một layer và được cache. Nếu nội dung đầu vào của một layer không đổi thì Docker dùng lại cache. `requirements.txt` ít khi thay đổi, còn code thay đổi liên tục. Copy requirements trước thì layer `RUN pip install` (tốn thời gian nhất) được dùng lại mỗi lần chỉ sửa code. Nếu copy chung với code, mỗi lần sửa một dòng code sẽ làm cache của layer đó mất hiệu lực và phải `pip install` lại từ đầu.
4. **`CMD` và `ENTRYPOINT`:** `CMD` là lệnh mặc định khi container chạy, và bị thay thế hoàn toàn nếu truyền lệnh khác vào `docker run <image> <lệnh>`. `ENTRYPOINT` là lệnh chính, cố định. Tham số truyền vào `docker run` chỉ được **nối thêm** vào sau `ENTRYPOINT` (muốn đổi phải dùng `--entrypoint`). Khi dùng cả hai, `CMD` đóng vai trò tham số mặc định cho `ENTRYPOINT`.

### Exercise 2.2: Build và run

Build từ gốc repo, vì Dockerfile `COPY` theo đường dẫn tính từ gốc:

```bash
docker build -f 02-docker/develop/Dockerfile -t my-agent:develop .
docker run -d -p 8000:8000 my-agent:develop
```

```text
$ curl -i -X POST "http://localhost:8000/ask?question=What%20is%20Docker"
HTTP/1.1 200 OK
{"answer":"Container là cách đóng gói app để chạy ở mọi nơi. Build once, run anywhere!"}

$ curl -i http://localhost:8000/health
HTTP/1.1 200 OK
{"status":"ok","uptime_seconds":1583.3,"container":true}
```

### Exercise 2.3: Multi-stage build

Đọc [`02-docker/production/Dockerfile`](02-docker/production/Dockerfile):

1. **Stage 1 (`builder`):** từ `python:3.11-slim`, cài build tool (`gcc`, `libpq-dev`) bằng apt, rồi `pip install --user` các dependency vào `/root/.local`. Stage này chỉ dùng để build, không được deploy.
2. **Stage 2 (`runtime`):** bắt đầu lại từ một `python:3.11-slim` sạch, chỉ `COPY --from=builder` thư mục `/root/.local` (các package đã cài) cùng `main.py` và `utils/`. Stage này còn tạo user non-root `appuser`, khai báo `HEALTHCHECK`, và chạy `uvicorn` với 2 worker.
3. **Vì sao image nhỏ hơn:**
   - Base image là `python:3.11-slim` thay cho `python:3.11` đầy đủ. Đây là phần giảm nhiều nhất.
   - Build tool (`gcc`, `libpq-dev`) và apt cache chỉ nằm ở stage `builder`. Image cuối chỉ gồm các layer của stage `runtime`, nên những thứ đó bị bỏ lại.
   - `pip install --no-cache-dir` không để lại cache của pip.

Build và đo:

```bash
docker build -f 02-docker/production/Dockerfile -t my-agent:advanced .
docker images | grep my-agent
```

```text
my-agent:advanced   240MB
my-agent:develop    1.67GB
```

- Develop: **1.67 GB** (≈ 1670 MB)
- Production: **240 MB**
- Chênh lệch: (1670 − 240) / 1670 ≈ **giảm 85.6%**. Image production chỉ bằng khoảng 1/7 image develop.

### Exercise 2.4: Docker Compose stack

```bash
cd 02-docker/production
touch .env.local
docker compose -p k5-day14-docker up -d --build
```

**Services được start (4):** `agent`, `redis`, `qdrant`, `nginx`:

```text
$ docker compose -p k5-day14-docker ps
agent   Up 3 minutes (healthy)   8000/tcp
nginx   Up 4 minutes             0.0.0.0:80->80/tcp, 0.0.0.0:443->443/tcp
qdrant  Up 4 minutes (healthy)   6333-6334/tcp
redis   Up 4 minutes (healthy)   6379/tcp
```

**Sơ đồ kiến trúc:**

```text
  Client (máy host)
        │  HTTP :80 / :443   ← chỉ nginx publish cổng ra ngoài
        ▼
+------------------------- network "internal" (bridge) --------------------------+
|                                                                                |
|  +----------------+   proxy_pass agent:8000   +----------------------+         |
|  | nginx          | ------------------------> | agent :8000          |         |
|  | :80 / :443     |                           | uvicorn, 2 workers   |         |
|  | rate 10 r/s/IP |                           +----------------------+         |
|  +----------------+                              |                |            |
|                         REDIS_URL                 |                | QDRANT_URL |
|                         redis://redis:6379/0      |                | qdrant:6333|
|                                                   v                v            |
|                                   +----------------+    +-----------------+    |
|                                   | redis :6379    |    | qdrant :6333    |    |
|                                   | vol redis_data |    | vol qdrant_data |    |
|                                   +----------------+    +-----------------+    |
+--------------------------------------------------------------------------------+
  Thứ tự start: redis + qdrant (healthy) → agent → nginx
```

**Các service giao tiếp thế nào:**

- Cả 4 service nằm chung network bridge `internal`. Docker có DNS nội bộ nên các service gọi nhau bằng **tên service** (`agent`, `redis`, `qdrant`), không cần biết IP.
- **Client → nginx:** chỉ `nginx` publish cổng ra máy host (`80:80`, `443:443`). Agent, Redis và Qdrant **không** mở cổng ra ngoài, nên từ máy host không gọi thẳng vào được.
- **nginx → agent:** `nginx.conf` khai báo `upstream agent_backend { server agent:8000; }` và chuyển mọi request tới đó. Trước đó nginx áp rate limit 10 request/giây cho mỗi IP (vượt thì trả 429) và thêm các security header.
- **agent → redis / qdrant:** địa chỉ được truyền qua biến môi trường `REDIS_URL=redis://redis:6379/0` và `QDRANT_URL=http://qdrant:6333`. Tuy vậy, khi đọc `main.py` thì thấy bản demo này **chưa kết nối** Redis hay Qdrant: không có dòng code nào dùng hai biến đó. Hai service này chỉ được dựng sẵn hạ tầng.
- **Thứ tự khởi động:** agent `depends_on` redis và qdrant với `condition: service_healthy`. Nginx thì chỉ `depends_on: agent`, **không** đợi agent healthy.

**Test qua nginx:**

```text
$ curl -i http://localhost/health
HTTP/1.1 200 OK
Server: nginx
X-Frame-Options: DENY
X-Content-Type-Options: nosniff
X-XSS-Protection: 1; mode=block
{"status":"ok","uptime_seconds":12.6,"version":"2.0.0","timestamp":"2026-11-26T08:48:52.759235"}

$ curl -i -X POST http://localhost/ask -H "Content-Type: application/json" -d '{"question": "Explain microservices"}'
HTTP/1.1 200 OK
{"answer":"Tôi là AI agent được deploy lên cloud. Câu hỏi của bạn đã được nhận."}
```

Header `Server: nginx` và 3 security header cho thấy request thật sự đi qua nginx rồi mới tới agent.

**Sự cố gặp phải: `502 Bad Gateway`.** Lỗi xuất hiện khi gọi ngay sau `docker compose up`. Agent phải đợi Redis và Qdrant healthy rồi mới khởi động (khoảng 10–15 giây). Nginx chỉ đợi container agent **start**, không đợi agent **healthy**, nên nginx đã nhận request trong lúc agent chưa sẵn sàng. Chờ `docker compose ps` báo agent `(healthy)` rồi gọi lại thì được 200. Cách sửa tận gốc là đổi `depends_on` của nginx thành `agent: { condition: service_healthy }`. Ngoài ra, nếu tạo lại riêng container agent, nginx có thể vẫn giữ IP cũ của agent. Khi đó `docker compose restart nginx` là hết lỗi.

Debug container:

```bash
docker compose -p k5-day14-docker logs agent --tail 30   # xem log
docker compose -p k5-day14-docker exec agent sh          # vào trong container
docker compose -p k5-day14-docker down                   # dọn stack
```

---

## Part 3: Cloud Deployment

> K5: deploy luôn agent Part 6 (`06-lab-complete/`) thay cho app mẫu trong `03-cloud-deployment/`. Chi tiết: [`DEPLOYMENT.md`](DEPLOYMENT.md).

### Exercise 3.1: Railway deployment (nền tảng chính)

**Đề:** Cài Railway CLI, login, `railway init`, đặt biến môi trường, `railway up`, `railway domain`, rồi test URL public.

- **URL:** https://agent-production-f84b8695.up.railway.app
- **Screenshot:** [`screenshots/dashboard.png`](screenshots/dashboard.png), [`screenshots/running.png`](screenshots/running.png), [`screenshots/test.png`](screenshots/test.png)

**Các bước đã chạy** (từ `06-lab-complete/`, Railway CLI 5.75.0):

```bash
npm i -g @railway/cli
railway login
railway init --name k5-day14-agent             # tạo project + link thư mục
railway add --database redis                   # Redis cho rate limit / cost guard
railway add --service agent \
  --variables "AGENT_API_KEY=<random 32 bytes>" \
  --variables 'REDIS_URL=${{Redis.REDIS_URL}}' \
  --variables "ENVIRONMENT=production" --variables "RATE_LIMIT_PER_MINUTE=10" \
  --variables "DAILY_BUDGET_USD=1.0" --variables "MONTHLY_BUDGET_USD=10.0" --variables "LOG_LEVEL=INFO"
railway up --service agent --ci                # build Dockerfile trên Railway → "Deploy complete"
railway domain --service agent                 # → agent-production-f84b8695.up.railway.app
```

```text
Services in production:
Redis                | d416d247-... | SUCCESS
agent                | 0c330758-... | SUCCESS
```

**Bốn lệnh tự kiểm ở CP6:**

```text
GET  $BASE/health                    → 200
GET  $BASE/ready                     → 200   (Redis trên Railway kết nối được)
POST $BASE/ask  (không key)          → 401
POST $BASE/ask  (X-API-Key đúng)     → 200
```

Rate limit trên cloud: `200 ×8, 429 ×4` cho 12 request liên tiếp. `check_production_ready.py --public-url ...` báo `✅ Public URL: GET .../health → 200`.

**Sự cố khi làm:** lệnh `railway add --variables` **in lại giá trị** `AGENT_API_KEY` ra terminal. Mình coi key đó là đã lộ và **thay ngay** bằng một key mới (`railway variables --set ... --skip-deploys`, chặn toàn bộ output). Thao tác này xong trước lần deploy đầu tiên, nên key cũ chưa từng có hiệu lực. Bài học: secret nên đặt qua dashboard, hoặc qua lệnh không in ra giá trị.

### Exercise 3.2: So sánh `railway.toml` với `render.yaml` (nền tảng còn lại)

**Đề:** So sánh `render.yaml` với `railway.toml`. Khác nhau gì? (K5: so sánh thay cho deploy thêm lên Render.)

So sánh hai file trong [`06-lab-complete/railway.toml`](06-lab-complete/railway.toml) và [`06-lab-complete/render.yaml`](06-lab-complete/render.yaml):

| | `railway.toml` | `render.yaml` |
|---|---|---|
| **Loại file** | Config-as-code cho **một service**: chỉ mô tả cách build và chạy service chứa file | **Blueprint** (Infrastructure-as-code) cho **cả hệ thống**: khai báo mọi service (web + Key Value) trong một file |
| **Định dạng** | TOML, chia mục `[build]`, `[deploy]` | YAML, danh sách `services:` |
| **Build** | `builder = "DOCKERFILE"`, `dockerfilePath` | `runtime: docker`, `dockerfilePath`, và `rootDir: 06-lab-complete` vì Render build từ gốc repo GitHub |
| **Health check** | `healthcheckPath = "/health"`, `healthcheckTimeout` | `healthCheckPath: /health` |
| **Restart** | `restartPolicyType = "ON_FAILURE"`, `restartPolicyMaxRetries` | Render tự restart, không cấu hình trong file |
| **Redis** | **Không khai báo** trong file. Tạo riêng bằng `railway add --database redis` rồi nối qua biến tham chiếu `${{Redis.REDIS_URL}}` | Khai báo service `type: keyvalue` ngay trong file và nối vào agent bằng `fromService: {type: keyvalue, property: connectionString}` |
| **Biến môi trường và secret** | **Không** nằm trong file. Đặt bằng CLI hoặc dashboard | Biến thường ghi `value:`. Secret dùng `generateValue: true` (Render tự sinh) hoặc `sync: false` (nhập tay trên dashboard), không bao giờ ghi giá trị |
| **Cách deploy** | `railway up` tải thư mục **local** lên, không cần GitHub | Render **kéo code từ GitHub** (New → Blueprint → chọn repo), mỗi lần push là tự deploy lại |
| **Gói miễn phí** | Trial có credit, không ngủ | Free web service ngủ sau 15 phút không có request, lần gọi đầu chậm khoảng 30–60 giây |

**Vì sao khác nhau:** Railway coi mỗi service là một đơn vị độc lập. Cấu hình hạ tầng như database và biến nằm trên platform, file chỉ nói cách build và chạy. Render Blueprint muốn **cả hạ tầng nằm trong git** để tái tạo lại được bằng một lần bấm, nên phải mô tả luôn Redis, cách nối các service, và cách xử lý secret mà không làm lộ secret vào git. Điểm chung là cả hai đều build từ cùng một `Dockerfile`, cùng dùng `/health` làm health check, và cùng để platform cấp `PORT` (CMD đọc `${PORT:-8000}`). Nhờ vậy cùng một image chạy được trên cả hai nơi mà không sửa code.

### Exercise 3.3: Cloud Run CI/CD pipeline

**Đề:** Đọc `cloudbuild.yaml` và `service.yaml` trong `03-cloud-deployment/production-cloud-run/`, viết 3–5 dòng mô tả pipeline CI/CD đi qua những bước nào. (Không cần tài khoản GCP.)

1. **Trigger:** push lên nhánh `main` kích hoạt Cloud Build chạy [`cloudbuild.yaml`](03-cloud-deployment/production-cloud-run/cloudbuild.yaml) gồm 4 bước nối tiếp nhau bằng `waitFor`: **test → build → push → deploy**. Bước nào lỗi thì pipeline dừng ở đó.
2. **Test:** container `python:3.11-slim` cài requirements và chạy `pytest tests/`. **Build:** `docker build` gắn hai tag `:$COMMIT_SHA` và `:latest`, dùng `--cache-from :latest` để tận dụng layer cũ. **Push:** đẩy cả hai tag lên Container Registry `gcr.io/$PROJECT_ID/ai-agent`.
3. **Deploy:** `gcloud run deploy` dùng image `:$COMMIT_SHA` (đúng commit vừa test, không dùng `latest` hay thay đổi) lên `asia-southeast1`. Các thiết lập: `min-instances=1` để tránh cold start, `max-instances=10` để giới hạn chi phí, 512Mi / 1 CPU, timeout 60 giây. Secret `OPENAI_API_KEY` lấy từ **Secret Manager** (`--set-secrets`), không ghi trong file.
4. [`service.yaml`](03-cloud-deployment/production-cloud-run/service.yaml) là bản khai báo (IaC) của cùng service đó: autoscale 1–10 instance, mỗi instance nhận tối đa 80 request đồng thời. `livenessProbe` gọi `/health`, `startupProbe` gọi `/ready` (tức là chỉ nhận traffic khi đã sẵn sàng). `AGENT_API_KEY` và `OPENAI_API_KEY` đọc từ `secretKeyRef`.
5. **Nhận xét:** nếu đem pipeline này áp vào repo hiện tại, nó sẽ **dừng ngay ở bước test**, vì repo không có thư mục `tests/`. Ngoài ra, bước deploy không nối Redis (`REDIS_URL`). Agent Part 6 trên Cloud Run sẽ có `/ready` trả 503 cho tới khi có Memorystore hoặc một Redis bên ngoài.

---

## Part 4: API Security

> Token JWT trong các output dưới đây đã được che (`eyJhbGciOiJIUzI1NiIs...xxxxxx`).

### Exercise 4.1: API Key authentication

**Đề:** Đọc `04-api-gateway/develop/app.py` và trả lời: API key được check ở đâu? Điều gì xảy ra nếu sai key? Làm sao rotate key? Test gọi `/ask` khi không có key và khi có key.

**Trả lời:**

1. **Key được check ở đâu:** trong hàm dependency `verify_api_key` ([`develop/app.py` dòng 39–54](04-api-gateway/develop/app.py#L39-L54)). FastAPI đọc header `X-API-Key` qua `APIKeyHeader(name="X-API-Key", auto_error=False)` (dòng 36). Endpoint nào cần bảo vệ thì khai báo `Depends(verify_api_key)`. Key đúng được đọc từ biến môi trường `AGENT_API_KEY` (dòng 35), không nằm trong code.
2. **Khi sai key:**
   - **Thiếu** header thì trả **401 Unauthorized** (`Missing API key...`).
   - **Sai** key thì trả **403 Forbidden** (`Invalid API key.`).
   - Request bị chặn trước khi gọi LLM, nên không tốn tiền.
   - Lưu ý: Part 6 yêu cầu cả thiếu lẫn sai key đều trả **401**. Khi làm `06-lab-complete/app/auth.py` phải sửa điểm này.
3. **Rotate key:** vì key đọc từ env nên không phải sửa code. Đặt giá trị mới cho `AGENT_API_KEY` trên platform (Railway/Render) rồi restart hoặc redeploy, key cũ mất hiệu lực ngay. Muốn đổi key mà không có lúc client bị chặn thì cho server chấp nhận **cả key cũ và key mới** trong một khoảng thời gian (ví dụ `AGENT_API_KEYS=old,new`), báo client chuyển sang key mới, rồi mới xoá key cũ.

**Test** (`AGENT_API_KEY=secret-key-123 python app.py`):

```text
$ curl -i -X POST http://localhost:8000/ask -H 'Content-Type: application/json' -d '{"question": "Hello"}'
HTTP/1.1 401 Unauthorized
{"detail":"Missing API key. Include header: X-API-Key: <your-key>"}

$ curl -i -X POST http://localhost:8000/ask -H 'X-API-Key: wrong-key' -H 'Content-Type: application/json' -d '{"question": "Hello"}'
HTTP/1.1 403 Forbidden
{"detail":"Invalid API key."}

$ curl -i -X POST http://localhost:8000/ask -H 'X-API-Key: secret-key-123' -H 'Content-Type: application/json' -d '{"question": "Hello"}'
HTTP/1.1 200 OK
{"question":"Hello","answer":"Agent đang hoạt động tốt! (mock response) Hỏi thêm câu hỏi đi nhé."}
```

### Exercise 4.2: JWT authentication

**Đề:** Đọc `04-api-gateway/production/auth.py` để hiểu JWT flow. Lấy token, rồi dùng token gọi `/ask`. (K5: endpoint `POST /auth/token`, tài khoản `student` / `demo123`.)

**JWT flow:**

```text
1. Client  ── POST /auth/token {username, password} ──▶ Server
2. Server: authenticate_user() kiểm tra user/pass (sai → 401)
           create_token(): payload {sub, role, iat, exp = +60 phút}, ký HS256 bằng JWT_SECRET
3. Server  ── {"access_token": "eyJ..."} ──▶ Client
4. Client  ── POST /ask  + header "Authorization: Bearer eyJ..." ──▶ Server
5. Server: verify_token() kiểm chữ ký + hạn → lấy username, role từ payload
           (thiếu token → 401, hết hạn → 401, chữ ký sai → 403)
6. Server: rate limit theo role → cost guard → gọi LLM → trả lời
```

- JWT là **stateless**: server không lưu session và không phải tra DB ở mỗi request. Chỉ cần kiểm chữ ký bằng `JWT_SECRET` là tin được `sub` và `role` trong token.
- Payload chỉ được **ký**, không được **mã hoá**, nên ai cũng đọc được. Token của `student` khi decode ra (không cần secret): `{'sub': 'student', 'role': 'user', 'iat': 1795684548, 'exp': 1795688148}`. Vì vậy không đặt thông tin bí mật vào payload.
- `JWT_SECRET` đọc từ env. Giá trị mặc định `super-secret-change-in-production-please` bắt buộc phải thay khi lên production, vì ai biết secret là tự ký được token với `role: admin`.

**Test:**

```text
$ curl -i -X POST http://localhost:8000/auth/token -H 'Content-Type: application/json' -d '{"username": "student", "password": "wrong"}'
HTTP/1.1 401 Unauthorized
{"detail":"Invalid credentials"}

$ curl -s -X POST http://localhost:8000/auth/token -H 'Content-Type: application/json' -d '{"username": "student", "password": "demo123"}'
{"access_token":"eyJhbGciOiJIUzI1NiIs...xxxxxx","token_type":"bearer","expires_in_minutes":60,...}

$ curl -i -X POST http://localhost:8000/ask -H 'Content-Type: application/json' -d '{"question": "Explain JWT"}'
HTTP/1.1 401 Unauthorized
www-authenticate: Bearer
{"detail":"Authentication required. Include: Authorization: Bearer <token>"}

$ curl -i -X POST http://localhost:8000/ask -H 'Authorization: Bearer invalid.token.here' -H 'Content-Type: application/json' -d '{"question": "Explain JWT"}'
HTTP/1.1 403 Forbidden
{"detail":"Invalid token."}

$ curl -i -X POST http://localhost:8000/ask -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{"question": "Explain JWT"}'
HTTP/1.1 200 OK
x-content-type-options: nosniff
x-frame-options: DENY
{"question":"Explain JWT","answer":"Tôi là AI agent được deploy lên cloud. Câu hỏi của bạn đã được nhận.","usage":{"requests_remaining":9,"budget_remaining_usd":1.9e-05}}
```

### Exercise 4.3: Rate limiting

**Đề:** Đọc `04-api-gateway/production/rate_limiter.py` và trả lời: Algorithm nào được dùng? Limit là bao nhiêu requests/minute? Làm sao bypass limit cho admin? Test gọi liên tục 20 lần và quan sát khi chạm limit.

**Trả lời:**

1. **Algorithm: Sliding Window Log.** Mỗi user có một `deque` chứa timestamp của các request ([`rate_limiter.py` dòng 35–65](04-api-gateway/production/rate_limiter.py#L35-L65)). Mỗi lần check, code bỏ các timestamp cũ hơn 60 giây rồi đếm số còn lại. Nếu đã ≥ limit thì trả **429**, nếu chưa thì thêm timestamp hiện tại vào. Docstring trong file gọi là "Sliding Window Counter", nhưng vì lưu từng timestamp nên đúng tên là *sliding window log*. Thuật toán này không phải token bucket: không có "token" nào được nạp lại theo thời gian. Ưu điểm so với fixed window là không bị dồn gấp đôi request ở ranh giới hai phút.
2. **Limit:** `user` được **10 request / 60 giây**, `admin` được **100 request / 60 giây** (singleton ở cuối file).
3. **Bypass cho admin:** [`app.py` dòng 141](04-api-gateway/production/app.py#L141) chọn limiter theo `role` lấy từ JWT: `rate_limiter_admin if role == "admin" else rate_limiter_user`. Tài khoản `teacher` (role `admin`) nhờ vậy có limit 100/phút. Đây là nâng hạn mức chứ không bỏ hẳn limit. Muốn bỏ hẳn thì phải `if role == "admin": skip`, nhưng không nên làm vậy, vì token admin bị lộ thì cũng không còn gì chặn lại.

**Test** với token của `student`. Request "Explain JWT" ở 4.2 đã dùng mất 1 trong 10 lượt:

```text
$ for i in $(seq 1 20); do curl -s -o /dev/null -w "%{http_code}\n" -X POST http://localhost:8000/ask \
    -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d "{\"question\": \"Test $i\"}"; done
req  1..9  -> 200
req 10..20 -> 429

$ curl -i -X POST http://localhost:8000/ask -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{"question": "Test 21"}'
HTTP/1.1 429 Too Many Requests
x-ratelimit-limit: 10
x-ratelimit-remaining: 0
x-ratelimit-reset: 1795684610
retry-after: 59
{"detail":{"error":"Rate limit exceeded","limit":10,"window_seconds":60,"retry_after_seconds":59}}
```

Cùng lúc đó, tài khoản `teacher` (admin) gọi 15 request liên tiếp đều được **200**, vì hạn mức của admin là 100/phút.

**Hạn chế:** state nằm trong RAM của process, nên restart là mất. Chạy nhiều instance thì mỗi instance đếm riêng, tức chạy 3 instance thì user thực tế được 30 request/phút. Part 6 yêu cầu chuyển state này vào **Redis**.

### Exercise 4.4: Cost guard

**Đề:** Đọc `cost_guard.py` và implement `check_budget(user_id, estimated_cost) -> bool`: trả `True` nếu còn budget, `False` nếu vượt; mỗi user $10/tháng; track spending trong Redis; reset đầu tháng.

**Cost guard có sẵn ([`cost_guard.py`](04-api-gateway/production/cost_guard.py)) hoạt động thế nào:**

- **Trước** khi gọi LLM, `check_budget()` kiểm 2 mức. Thứ nhất, budget **toàn hệ thống** $10/ngày: vượt thì trả **503**. Thứ hai, budget **từng user** $1/ngày: vượt thì trả **402 Payment Required**. Khi user dùng tới 80% budget thì ghi log cảnh báo.
- **Sau** khi gọi LLM, `record_usage()` cộng số token input/output, đổi ra tiền theo giá GPT-4o-mini ($0.15 / 1M input, $0.60 / 1M output).
- Reset theo ngày: mỗi bản ghi có field `day`, sang ngày mới thì tạo bản ghi mới.
- **Lỗi phát hiện được:** response `/ask` trả `"budget_remaining_usd": usage.total_cost_usd` ([`app.py` dòng 160](04-api-gateway/production/app.py#L160)), tức là trả về số **đã dùng** chứ không phải số **còn lại**. Output ở 4.2 ra `1.9e-05` thay vì khoảng `0.99998`. Endpoint `/me/usage` thì tính đúng (`budget_remaining_usd: 0.999816`).
- **Hạn chế:** state cũng nằm trong RAM như rate limiter, nên restart là mất và mỗi instance có một bộ đếm riêng.

**Implement:** [`04-api-gateway/production/budget_redis.py`](04-api-gateway/production/budget_redis.py)

```python
def _budget_key(user_id, now=None):
    month = (now or datetime.now(timezone.utc)).strftime("%Y-%m")
    return f"budget:{user_id}:{month}"           # sang tháng mới → key mới = reset

_RESERVE_LUA = r.register_script("""
    local current = tonumber(redis.call('GET', KEYS[1]) or '0')
    local cost = tonumber(ARGV[1])
    if current + cost > tonumber(ARGV[2]) then return '-1' end
    local new = redis.call('INCRBYFLOAT', KEYS[1], cost)
    redis.call('EXPIRE', KEYS[1], tonumber(ARGV[3]))   -- 32 ngày, tự dọn key cũ
    return new
""")

def check_budget(user_id: str, estimated_cost: float) -> bool:
    result = _RESERVE_LUA(keys=[_budget_key(user_id)],
                          args=[estimated_cost, MONTHLY_BUDGET_USD, 32 * 24 * 3600])
    return float(result) >= 0
```

**Cách làm và lý do:**

- **Lưu trong Redis, không trong RAM:** mọi instance cùng đọc và ghi một bộ đếm, restart agent cũng không mất. Đây cũng là yêu cầu của Part 6.
- **Key theo tháng `budget:<user>:YYYY-MM`:** "reset đầu tháng" xảy ra tự nhiên vì sang tháng mới là một key mới, không cần cron job. Dùng giờ **UTC** để mọi instance cùng chốt tháng ở một thời điểm.
- **TTL 32 ngày:** key của tháng cũ tự bị xoá, Redis không phình dần theo thời gian.
- **Atomic bằng Lua script:** lời giải mẫu trong CODE_LAB dùng `GET` rồi `INCRBYFLOAT`, là hai lệnh tách rời. Hai request đồng thời có thể cùng đọc ra "còn tiền" rồi cùng cộng vào, kết quả là vượt budget. Redis chạy mỗi Lua script một cách nguyên tử, nên bước đọc, so sánh và cộng không bị request khác chen vào giữa.
- **Không cho vượt dù chỉ một chút:** chặn khi `current + cost > budget`, không đợi tới lúc `current >= budget` như `cost_guard.py`. Request cuối cùng không thể đẩy tổng chi tiêu vượt quá $10.
- Budget đọc từ env `MONTHLY_BUDGET_USD` (mặc định 10) để khớp với yêu cầu config ở Part 6.

**Test** với Redis thật (`redis:7-alpine`):

```text
$ REDIS_URL=redis://localhost:6390/0 python budget_redis.py
1) Chi tuần tự $3 mỗi lần (budget $10):
   lần 1: allowed=True  spent=$3.00
   lần 2: allowed=True  spent=$6.00
   lần 3: allowed=True  spent=$9.00
   lần 4: allowed=False  spent=$9.00
2) Còn $1, thử $1.5 rồi $1:
   $1.5 -> False  spent=$9.00
   $1.0 -> True  spent=$10.00
3) Race condition: 50 request đồng thời, mỗi cái $1, budget $10:
   allowed=10  rejected=40  spent=$10.00
4) Key và TTL: budget:test-user:2026-11  ttl=2764800s
   Tháng sau dùng key khác: budget:test-user:2026-12
```

Chạy cùng thử nghiệm 3 với **lời giải mẫu** (`GET` rồi `INCRBYFLOAT`):

```text
   [naive] allowed=16  spent=$16.00  (budget $10)
```

Lời giải mẫu để lọt 16 request, tiêu **$16 trên budget $10**. Bản dùng Lua dừng đúng ở $10.

**Vì sao cần cả rate limit lẫn cost guard:** rate limit bảo vệ **tốc độ** (chống spam, chống quá tải), cost guard bảo vệ **tiền**. Một user có thể gọi chậm, không bao giờ chạm 10 request/phút, nhưng mỗi request lại gửi prompt rất dài. Trong một ngày như vậy, rate limit không chặn được gì, còn bill LLM vẫn tăng. Ngược lại, cost guard một mình không ngăn được việc ai đó bắn hàng nghìn request rẻ để làm sập service.

---

## Part 5: Scaling & Reliability

### Exercise 5.1: Health checks

**Đề:** Implement 2 endpoint: `GET /health` (liveness probe: container còn sống không, trả 200 nếu process OK) và `GET /ready` (readiness probe: sẵn sàng nhận traffic chưa; check DB, Redis…; 200 nếu OK, 503 nếu chưa).

**Trả lời** (đã có trong [`05-scaling-reliability/develop/app.py`](05-scaling-reliability/develop/app.py)):

- **`/health` (liveness), [dòng 104–144](05-scaling-reliability/develop/app.py#L104-L144):** chỉ trả lời câu hỏi "process còn chạy và còn phản hồi không". Endpoint trả 200 kèm `uptime`, `version`, `environment` và check bộ nhớ (`psutil`: trên 90% RAM thì báo `degraded`). **Không** kiểm tra dependency bên ngoài. Nếu Redis chết mà `/health` lại trả lỗi, platform sẽ restart container liên tục, trong khi restart không sửa được Redis.
- **`/ready` (readiness), [dòng 147–168](05-scaling-reliability/develop/app.py#L147-L168):** trả **503** khi cờ `_is_ready = False`, tức là lúc đang khởi động (chưa load model xong) hoặc đang shutdown. Load balancer dựa vào đó để ngừng gửi traffic vào instance này. Bản production ([`production/app.py` dòng 208–215](05-scaling-reliability/production/app.py#L208-L215)) còn `ping()` Redis, mất Redis thì trả 503.

| | Liveness `/health` | Readiness `/ready` |
|---|---|---|
| Câu hỏi | Process còn sống không? | Có nên gửi traffic vào không? |
| Fail thì platform làm gì | **Restart** container | **Ngừng gửi traffic** (không restart) |
| Kiểm tra dependency | Không | Có (Redis, DB, model đã load) |

**Test:**

```text
$ curl -i http://localhost:8000/health
HTTP/1.1 200 OK
{"status":"ok","uptime_seconds":0.4,"version":"1.0.0","environment":"development","timestamp":"2026-11-26T09:19:37.903128+00:00","checks":{"memory":{"status":"ok","used_percent":12.8}}}

$ curl -i http://localhost:8000/ready
HTTP/1.1 200 OK
{"ready":true,"in_flight_requests":1}
```

`in_flight_requests` ra 1 vì middleware `track_requests` đếm luôn chính request `/ready` đang được xử lý.

### Exercise 5.2: Graceful shutdown

**Đề:** Implement signal handler cho SIGTERM: (1) ngừng nhận request mới, (2) hoàn thành request đang chạy, (3) đóng kết nối, (4) thoát. Test: chạy app, gửi request, rồi `kill -TERM` ngay lập tức. Request có hoàn thành không?

**Trả lời:** graceful shutdown ở đây do **uvicorn và `lifespan`** đảm nhận, cùng làm đủ 4 bước:

1. **Ngừng nhận request mới:** nhận SIGTERM thì uvicorn đóng socket đang lắng nghe (log `Shutting down`). Cùng lúc, `lifespan` đặt `_is_ready = False`, nên `/ready` trả 503 và load balancer ngừng gửi traffic vào.
2. **Hoàn thành request đang chạy:** uvicorn chờ các kết nối đang mở xử lý xong, tối đa `timeout_graceful_shutdown=30` giây ([dòng 198](05-scaling-reliability/develop/app.py#L198)). Phần shutdown của `lifespan` ([dòng 54–66](05-scaling-reliability/develop/app.py#L54-L66)) còn chờ bộ đếm `_in_flight_requests` (do middleware duy trì) về 0, cũng tối đa 30 giây.
3. **Đóng kết nối:** viết vào phần sau `yield` của `lifespan`, ví dụ đóng pool Redis hay DB.
4. **Thoát:** process kết thúc với **exit code 0**.

Hàm `handle_sigterm` ([dòng 175–187](05-scaling-reliability/develop/app.py#L175-L187)) chỉ để ghi log. `uvicorn.run()` cài signal handler của chính nó và đè lên handler này. Log cho thấy `Received signal 15` chỉ xuất hiện **sau cùng**, khi uvicorn chuyển lại signal cho handler cũ lúc đã tắt xong. Vì vậy logic shutdown thật phải nằm trong `lifespan`, không đặt trong `signal.signal`.

**Test** (mock LLM mất khoảng 3 giây, gửi SIGTERM 0,5 giây sau khi gửi request):

```text
$ python app.py &
$ curl -X POST 'http://localhost:8000/ask?question=Long%20task' &
$ kill -TERM 1898
{"answer":"Agent đang hoạt động tốt! (mock response) Hỏi thêm câu hỏi đi nhé."}
[client] HTTP 200 sau 3.039784s
[server] exit code: 0  — tắt sau 2.85s

$ curl http://localhost:8000/health
connection refused → process đã thoát
```

Log server:

```text
INFO:     Uvicorn running on http://0.0.0.0:8000 (Press CTRL+C to quit)
INFO:     Shutting down                                              ← nhận SIGTERM, ngừng nhận request mới
INFO:     127.0.0.1:33662 - "POST /ask?question=Long%20task HTTP/1.1" 200 OK   ← request dở dang vẫn xong
INFO:     Waiting for application shutdown.
2026-11-26 16:19:41,079 INFO 🔄 Graceful shutdown initiated...
2026-11-26 16:19:41,080 INFO ✅ Shutdown complete
INFO:     Application shutdown complete.
INFO:     Finished server process [1898]
2026-11-26 16:19:41,081 INFO Received signal 15 — uvicorn will handle graceful shutdown
```

**Kết luận:** request đang chạy **vẫn hoàn thành với 200**, process thoát với mã 0 và không cắt ngang client. Nếu tắt kiểu đột ngột (SIGKILL hoặc `kill -9`), client sẽ nhận lỗi `connection reset`.

**Nhận xét thêm:** `/ask` là `async def` nhưng bên trong lại gọi `time.sleep()` (mock LLM), nên nó **chặn cả event loop** trong 3 giây. Trong lúc đó instance không trả lời được cả `/health`. Code thật phải dùng `await asyncio.sleep()`, client async, hoặc khai báo endpoint bằng `def` thường để FastAPI chạy nó trong threadpool.

### Exercise 5.3: Stateless design

**Đề:** Refactor code để stateless: không giữ state (vd `conversation_history = {}`) trong memory, chuyển sang Redis. Giải thích tại sao.

**Trả lời** (đã có trong [`05-scaling-reliability/production/app.py`](05-scaling-reliability/production/app.py)):

- **Anti-pattern:** dùng `conversation_history = {}` trong RAM. Mỗi instance có một vùng nhớ riêng. Turn 1 của user A rơi vào instance 1, turn 2 rơi vào instance 2, và instance 2 không biết gì về turn 1. Chưa kể restart hay deploy lại là mất sạch history.
- **Cách làm stateless:**
  - Mọi session được lưu trong Redis bằng `save_session()` và `load_session()` ([dòng 59–73](05-scaling-reliability/production/app.py#L59-L73)): key `session:<session_id>`, giá trị là JSON, `SETEX` với TTL 3600 giây.
  - `append_to_history()` ([dòng 76–90](05-scaling-reliability/production/app.py#L76-L90)) giữ tối đa 20 message.
  - Client tự giữ `session_id` và gửi lại ở mỗi request, nên **instance nào cũng xử lý được** request của bất kỳ ai.
- **Lợi ích:** scale ngang chỉ cần thêm instance (`--scale agent=N`). Một instance có thể chết hoặc được deploy lại mà không làm mất phiên làm việc của user.

**Điểm yếu còn lại trong code:**

1. **Fallback về RAM** ([dòng 42–45](05-scaling-reliability/production/app.py#L42-L45)): nếu lúc khởi động không kết nối được Redis, app lặng lẽ chuyển sang dict trong RAM, tức là quay lại đúng anti-pattern. Lỗi kiểu này rất khó phát hiện trên production. Part 6 nên để `/ready` trả 503 thay vì fallback.
2. **Race condition:** `append_to_history` đọc toàn bộ JSON, sửa, rồi ghi đè (read-modify-write). Hai request cùng session tới hai instance khác nhau có thể làm mất một message. Cách đúng là dùng `RPUSH` + `LTRIM` trên một Redis list (lệnh atomic), giống ví dụ `r.lrange(f"history:{user_id}")` trong đề.
3. **`turn` bị đếm dư 1:** `history` được đọc **sau khi** đã thêm câu hỏi hiện tại, rồi lại `+ 1`. Câu thứ 2 của session vì thế báo `turn=3` (xem output bên dưới).

### Exercise 5.4: Load balancing

**Đề:** Chạy stack với Nginx load balancer, `--scale agent=3`. Quan sát: 3 instance được start, Nginx phân tán requests, 1 instance die thì traffic chuyển sang instance khác. Gọi 10 requests rồi xem `docker compose logs agent`.

K5: stack mở cổng **8080**, endpoint **`POST /chat`**, dùng `-p` riêng.

```bash
cd 05-scaling-reliability/production
touch .env.local
docker compose -p k5-day14-scaling up -d --build --scale agent=3
```

```text
NAME                       STATUS                    PORTS
k5-day14-scaling-agent-1   Up 9 seconds (healthy)    8000/tcp
k5-day14-scaling-agent-2   Up 8 seconds (healthy)    8000/tcp
k5-day14-scaling-agent-3   Up 8 seconds (healthy)    8000/tcp
k5-day14-scaling-nginx-1   Up 7 seconds              0.0.0.0:8080->80/tcp
k5-day14-scaling-redis-1   Up 20 seconds (healthy)   6379/tcp
```

**10 request qua nginx:**

```text
Request 1  -> served_by=instance-828a66 storage=redis
Request 2  -> served_by=instance-2b7d66 storage=redis
Request 3  -> served_by=instance-d0aaad storage=redis
Request 4  -> served_by=instance-828a66 storage=redis
Request 5  -> served_by=instance-2b7d66 storage=redis
Request 6  -> served_by=instance-d0aaad storage=redis
Request 7  -> served_by=instance-828a66 storage=redis
Request 8  -> served_by=instance-2b7d66 storage=redis
Request 9  -> served_by=instance-d0aaad storage=redis
Request 10 -> served_by=instance-828a66 storage=redis

$ docker compose -p k5-day14-scaling logs agent | grep 'POST /chat'   (đếm theo container)
      3 agent-1
      4 agent-2
      3 agent-3
```

**Giải thích:**

- Docker DNS phân giải tên `agent` ra IP của cả 3 container. Nginx đưa cả 3 IP vào `upstream agent_cluster` và chia request theo **round-robin**, đúng như thứ tự 1 → 2 → 3 → 1 ở trên.
- Có thể kiểm tra trên log: 10 request được chia 3/4/3 cho 3 container.
- Chỉ `nginx` publish cổng (`8080:80`). Các agent không mở cổng ra ngoài, và mỗi agent bị giới hạn `0.5 CPU / 256 MB`.

**Khi 1 instance chết** (`docker stop k5-day14-scaling-agent-1` giữa một cuộc hội thoại):

```text
200 Turn 2 -> turn=3 served_by=instance-d0aaad
200 Turn 3 -> turn=4 served_by=instance-828a66
200 Turn 4 -> turn=5 served_by=instance-d0aaad
200 Turn 5 -> turn=6 served_by=instance-d0aaad
200 Turn 6 -> turn=7 served_by=instance-828a66
```

Cả 5 request đều ra 200, chỉ còn 2 instance phục vụ. Có được kết quả này là nhờ `proxy_next_upstream error timeout http_503` và `proxy_next_upstream_tries 3` trong [`nginx.conf`](05-scaling-reliability/production/nginx.conf). Khi instance chết làm request lỗi, nginx tự thử lại ở instance tiếp theo, nên client không nhận lỗi.

### Exercise 5.5: Test stateless

**Đề:** Chạy `python test_stateless.py`: tạo conversation, gửi nhiều request, kiểm tra conversation còn nguyên dù các request đi qua các instance khác nhau. (K5: script gửi 5 câu trong cùng session rồi đọc history, không tự tắt instance.)

```text
$ python test_stateless.py
Session ID: ddbe6811-1645-4062-b9e9-38d5b0d39075

Request 1: [instance-2b7d66]   Q: What is Docker?
Request 2: [instance-d0aaad]   Q: Why do we need containers?
Request 3: [instance-828a66]   Q: What is Kubernetes?
Request 4: [instance-2b7d66]   Q: How does load balancing work?
Request 5: [instance-d0aaad]   Q: What is Redis used for?
------------------------------------------------------------
Total requests: 5
Instances used: {'instance-d0aaad', 'instance-828a66', 'instance-2b7d66'}
✅ All requests served despite different instances!

--- Conversation History ---
Total messages: 10
  [user]: What is Docker?...
  [assistant]: Container là cách đóng gói app để chạy ở mọi nơi. Build once...
  ...
  [user]: What is Redis used for?...
  [assistant]: Đây là câu trả lời từ AI agent (mock). Trong production, đây...

✅ Session history preserved across all instances via Redis!
```

**Giải thích kết quả:** 5 câu hỏi trong **cùng một session** được **cả 3 instance** xử lý. Dù vậy, history vẫn đủ **10 message** (5 câu hỏi và 5 câu trả lời) theo đúng thứ tự. Mỗi instance đọc và ghi cùng một key `session:<id>` trong Redis, không instance nào giữ history trong RAM của riêng mình. Nếu state nằm trong RAM, mỗi instance chỉ thấy 1–2 câu mà nó tự xử lý.

**Kiểm chứng thêm:**

1. **Tắt 1 instance giữa cuộc hội thoại** (output ở Ex 5.4): sau đó vẫn đọc được history đủ 12 message, gồm 6 câu của user từ `Turn 1 before kill` tới `Turn 6 after kill`. Không mất message nào.
2. **Restart toàn bộ 3 agent** (`docker compose -p k5-day14-scaling restart agent`): các instance khởi động lại với `INSTANCE_ID` mới (`instance-0350ba`), nhưng session cũ vẫn còn:
   ```text
   sau restart: count = 12
   turn = 8 served_by = instance-0350ba
   ```
3. **Dữ liệu nằm trong Redis:**
   ```text
   $ docker compose -p k5-day14-scaling exec redis redis-cli --scan --pattern 'session:*'
   session:ddbe6811-1645-4062-b9e9-38d5b0d39075
   ...
   $ redis-cli TTL session:<id>
   3599
   ```
   Session tự hết hạn sau 1 giờ không hoạt động. Mỗi lần ghi, `SETEX` lại đặt TTL về 3600 giây.

Dọn stack: `docker compose -p k5-day14-scaling down`.

---

## Part 6: Final Project

**Đề:** Tự xây production-ready agent từ bản khung trong `06-lab-complete/`, sửa hết các `TODO`, đạt đủ 12 tiêu chí: `python check_production_ready.py` (chạy đầy đủ, có Docker) phải báo **PASS 12/12**. Quy ước chấm nằm ở mục *Script chấm dựa vào những tiêu chí dưới đây* trong [`06-lab-complete/README.md`](06-lab-complete/README.md).

### Kết quả `check_production_ready.py` (chạy đầy đủ, WSL2 + Docker)

```text
================================================================
  📋 Checklist Deliverable
     ✅ Dockerfile (multi-stage, < 500 MB)
     ✅ docker-compose.yml (agent + redis)
     ✅ .dockerignore
     ✅ Health check endpoint (GET /health)
     ✅ Readiness endpoint (GET /ready)
     ✅ API Key authentication
     ✅ Rate limiting
     ✅ Cost guard
     ✅ Config từ environment variables
     ✅ Structured logging
     ✅ Graceful shutdown
     ✅ Public URL ready (Railway / Render config)
----------------------------------------------------------------
  Result: 12/12 tiêu chí đạt · 43/43 checks passed
  🎉 PASS 12/12 — PRODUCTION READY! Deploy nào!
================================================================
```

Một số dòng chi tiết trong output:

```text
✅ Docker: build image thành công — 45s
✅ Docker: image < 500 MB — 56 MB
✅ Khi chạy: vượt giới hạn → 429 — 429 sau 5 request thành công (RATE_LIMIT_PER_MINUTE=5)
✅ Khi chạy: state nằm trong Redis — restart agent vẫn bị 429
✅ Khi chạy: Redis mất kết nối → /ready 503 (còn /health vẫn 200)
✅ Khi chạy: hết budget → 402 — 402 ở request thứ 1
✅ Khi chạy: mọi dòng log của app là JSON hợp lệ — 15 dòng JSON
✅ Khi chạy: SIGTERM lúc đang có request → request vẫn 200, process tự thoát — exit code 0
✅ Docker: `docker stop` tắt êm (exit code 0, < 10s) — exit code 0, 0.9s
```

**Về kích thước image:** script đo bằng `docker image inspect` (dung lượng nội dung đã nén) được **56 MB**. Lệnh `docker images` báo dung lượng thực trên đĩa là **249 MB**. Cả hai đều dưới 500 MB.

### Từng tiêu chí: đề và cách làm

| # | Đề (yêu cầu) | Cách làm |
|---|---|---|
| 1 | Dockerfile multi-stage, slim, non-root, `HEALTHCHECK`, < 500 MB, nghe theo `PORT`, uvicorn là PID 1 | [`Dockerfile`](06-lab-complete/Dockerfile): stage `builder` chạy `pip install --prefix=/install`, stage `runtime` dùng `python:3.11-slim` và chỉ `COPY --from=builder /install /usr/local` cùng `app/` và `utils/`. Chạy bằng user `app` (uid 999). `HEALTHCHECK` gọi `/health` theo `$PORT`. Lệnh chạy là `CMD ["sh","-c","exec uvicorn ... --port ${PORT:-8000} --workers 2 --timeout-graceful-shutdown 8"]`: `exec` thay thế `sh`, nên uvicorn thành PID 1 và nhận SIGTERM trực tiếp |
| 2 | Compose: agent build từ Dockerfile + `redis:*`, agent có `REDIS_URL` trỏ tới redis và `depends_on` | [`docker-compose.yml`](06-lab-complete/docker-compose.yml): `REDIS_URL=redis://redis:6379/0`, `depends_on: redis: condition: service_healthy` (bài học về lỗi 502 ở Part 2). `env_file: .env` có `required: false`. Redis bật AOF và có volume để dữ liệu không mất khi restart |
| 3 | `.dockerignore` loại `.env`, `__pycache__`, `venv` | [`.dockerignore`](06-lab-complete/.dockerignore): loại thêm `.git`, tài liệu, `benchmark-observability/` và script chấm. Giữ lại `!.env.example` |
| 4 | `GET /health` luôn 200, kể cả khi Redis chết | [`main.py` `health()`](06-lab-complete/app/main.py): chỉ trả về uptime, environment, version, **không gọi Redis** |
| 5 | `GET /ready` 200 khi sẵn sàng, 503 khi mất Redis | `ready()` trả 503 khi `_state["ready"]` là False (đang khởi động hoặc đang tắt) hoặc khi `redis_healthy()` thất bại. [`redis_client.py`](06-lab-complete/app/redis_client.py) dùng `redis.from_url()`, hàm này không kết nối ngay lúc import, nên container vẫn khởi động được khi chưa có Redis. Timeout 2 giây để `/ready` trả lời nhanh |
| 6 | `X-API-Key` phải trùng `AGENT_API_KEY`; thiếu hoặc sai đều 401 | [`auth.py`](06-lab-complete/app/auth.py): `APIKeyHeader(auto_error=False)` để thiếu header không bị trả 403 hay 422. So sánh bằng `hmac.compare_digest` (thời gian hằng). Nếu `AGENT_API_KEY` rỗng thì từ chối **mọi** request, không có chuyện "quên đặt key thì mở cửa" |
| 7 | Tối đa `RATE_LIMIT_PER_MINUTE` / 60 giây mỗi key, vượt thì 429 + `Retry-After`, state trong Redis | [`rate_limiter.py`](06-lab-complete/app/rate_limiter.py): sliding window trên **Redis sorted set**. `ZREMRANGEBYSCORE`, `ZCARD`, `ZADD`, `PEXPIRE` gom trong **một Lua script** nên nguyên tử, 2 worker không thể cùng lọt qua (bài học race condition ở Ex 4.4). `Retry-After` tính từ request cũ nhất trong window. Key Redis là hash SHA-256 của API key, không lưu key gốc |
| 8 | Vượt `DAILY_BUDGET_USD` / `MONTHLY_BUDGET_USD` thì 402; `check_budget()` trước LLM, `record_cost()` sau LLM | [`cost_guard.py`](06-lab-complete/app/cost_guard.py): key theo ngày `cost:day:YYYY-MM-DD` và theo tháng `cost:month:YYYY-MM` (UTC). Sang ngày hoặc tháng mới là key mới, tự reset. `record_cost` dùng `MULTI/EXEC` để cộng cả hai key cùng lúc, có TTL dọn key cũ. Số token ước lượng khoảng 4 ký tự / token |
| 9 | Mọi cấu hình đọc từ env, `.env.example` đủ biến, không hardcode secret | [`config.py`](06-lab-complete/app/config.py): `Settings` đọc `PORT`, `ENVIRONMENT`, `LOG_LEVEL`, `AGENT_API_KEY`, `REDIS_URL`, `RATE_LIMIT_PER_MINUTE`, `DAILY_BUDGET_USD`, `MONTHLY_BUDGET_USD`. `validate()` dừng app ngay nếu `ENVIRONMENT=production` mà thiếu key. [`.env.example`](06-lab-complete/.env.example) có đủ biến, `AGENT_API_KEY` để trống |
| 10 | Mỗi dòng log của app là 1 JSON hợp lệ | `JsonFormatter` tự viết bằng `json.dumps`. Gắn vào root logger bằng cách **thay hẳn** `root.handlers`, không dùng `basicConfig`, để tránh lỗi log bị nuốt đã gặp ở Part 1. Field truyền qua `extra={}` được đưa thẳng vào JSON. Traceback nằm trong field `exc`, vẫn chỉ 1 dòng |
| 11 | SIGTERM khi đang có request: request vẫn 200, exit 0; `docker stop` < 10 giây | **Không** tự đăng ký `signal.signal`, vì uvicorn sẽ đè handler đó (Part 1, Part 5). uvicorn nhận SIGTERM, ngừng nhận kết nối mới, chờ request đang chạy xong (`--timeout-graceful-shutdown 8`, dưới 10 giây của `docker stop`), rồi chạy phần shutdown của `lifespan`: đặt `ready=False`, đóng Redis, ghi log |
| 12 | `railway.toml` hoặc `render.yaml` đúng | [`railway.toml`](06-lab-complete/railway.toml): `builder = "DOCKERFILE"`, `healthcheckPath = "/health"`. [`render.yaml`](06-lab-complete/render.yaml): web service `runtime: docker`, `healthCheckPath: /health`, `AGENT_API_KEY` dùng `generateValue: true`, Redis là service `keyvalue` nối vào agent qua `fromService` |

### Kiểm tra thêm ngoài script chấm (stack `docker compose`)

```bash
cd 06-lab-complete
AGENT_API_KEY=local-demo-key RATE_LIMIT_PER_MINUTE=3 docker compose -p k5-day14-final up -d --build
```

**Functional và xử lý lỗi.** Input sai trả mã lỗi rõ ràng, không lộ stack trace:

```text
GET  /health                                   → 200 {"status":"ok","uptime_seconds":0.8,"environment":"development","version":"1.0.0"}
GET  /ready                                    → 200 {"ready":true,"redis":"ok"}
POST /ask (không key)                          → 401 {"detail":"Invalid or missing API key. Include header: X-API-Key: <your-key>"}
POST /ask (sai key)                            → 401 (cùng thông báo — không cho biết key "gần đúng")
POST /ask {"question":"What is deployment?"}   → 200 {"question":"What is deployment?","answer":"Deployment là quá trình đưa code từ máy bạn lên server để người khác dùng được.","usage":{"cost_usd":1.2e-05,"requests_remaining":9}}
POST /ask {"question":""}                      → 422 {"error":"Invalid request","details":[{"field":"question","msg":"String should have at least 1 character"}]}
POST /ask {}                                   → 422 {"error":"Invalid request","details":[{"field":"question","msg":"Field required"}]}
POST /ask 'not json'                           → 422 {"error":"Invalid request","details":[{"field":"0","msg":"JSON decode error"}]}
POST /ask (question 2001 ký tự)                → 422 {"error":"Invalid request","details":[{"field":"question","msg":"String should have at most 2000 characters"}]}
```

**Rate limit (3/phút) và stateless:**

```text
200 200 200
HTTP/1.1 429 Too Many Requests
retry-after: 60
x-ratelimit-limit: 3
x-ratelimit-remaining: 0
{"detail":{"error":"Rate limit exceeded","limit_per_minute":3,"retry_after_seconds":60}}

$ docker compose -p k5-day14-final restart agent
POST /ask → 429        ← state nằm trong Redis, restart agent không reset được giới hạn
```

**Redis chết khi agent đang chạy** (`docker compose stop redis`):

```text
GET  /health → 200     ← liveness không phụ thuộc Redis → platform không restart vô ích
GET  /ready  → 503 {"detail":"Redis not available"}   ← load balancer ngừng gửi traffic
POST /ask    → 503 {"error":"Service temporarily unavailable"} + Retry-After: 5   ← không lộ ConnectionError
(start lại redis) GET /ready → 200     ← tự hồi phục, không cần restart agent
```

**Log JSON** (`docker compose logs agent`):

```text
{"ts": "2026-11-26T09:34:52.314+00:00", "lvl": "INFO", "logger": "agent", "msg": "llm call", "event": "llm_call", "user_id": null, "question_chars": 2, "cost_usd": 1.035e-05}
{"ts": "2026-11-26T09:34:52.316+00:00", "lvl": "INFO", "logger": "agent", "msg": "request", "event": "request", "request_id": "d3105d3a0778", "method": "POST", "path": "/ask", "status": 200, "ms": 119.6}
{"ts": "2026-11-26T09:35:01.031+00:00", "lvl": "ERROR", "logger": "agent", "msg": "redis unavailable", "event": "redis_error", "path": "/ask", "error": "ConnectionError"}
{"ts": "2026-11-26T09:35:01.031+00:00", "lvl": "INFO", "logger": "agent", "msg": "request", "event": "request", "request_id": "7cfa195cf9e9", "method": "POST", "path": "/ask", "status": 503, "ms": 4004.9}
```

Log không chứa API key hay nội dung câu hỏi, chỉ có độ dài câu hỏi. Mỗi request có `request_id`, được trả lại cho client qua header `X-Request-ID`.

**Container:**

```text
$ docker compose exec agent id
uid=999(app) gid=999(app) groups=999(app)            ← non-root
PID 1: /usr/local/bin/python3.11 /usr/local/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 2 --timeout-graceful-shutdown 8
$ docker compose stop agent → 1.7s, exit=0          ← tắt êm, không bị SIGKILL (137)
```

### Những quyết định thiết kế (rút ra từ Part 1–5)

1. **`/health` không kiểm tra Redis, `/ready` thì có.** Mất Redis là lỗi của dependency, restart agent không sửa được. Platform chỉ cần ngừng gửi traffic, không cần giết container.
2. **Không tự chuyển sang lưu RAM khi mất Redis** (khác `05-scaling-reliability/production`). Khi chạy 2 worker hay nhiều instance, mỗi process sẽ có bộ đếm riêng, nên rate limit và budget bị nhân lên mà không ai biết. Trả 503 rõ ràng tốt hơn.
3. **Mọi thao tác đếm trong Redis đều nguyên tử** (Lua cho rate limit, `MULTI/EXEC` cho cost). Lý do: ở Ex 4.4, lời giải mẫu dạng `GET` rồi `INCR` đã để lọt $16 trên budget $10.
4. **`/ask` khai báo bằng `def`, không dùng `async def`.** Mock LLM gọi `time.sleep` nên FastAPI sẽ chạy nó trong threadpool, không chặn event loop. Ở Part 5, endpoint `async` chứa `time.sleep` đã làm `/health` treo theo.
5. **Logic shutdown nằm trong `lifespan`, không dùng `signal.signal`.** Ở Part 1 và Part 5 đều thấy uvicorn đè handler tự viết.

**Hạn chế đã biết:**
- Cost guard kiểm tra trước, cộng chi phí sau. Nếu nhiều request cùng chạy khi budget sắp hết, tổng có thể vượt budget tối đa bằng chi phí của các request đang chạy dở. Muốn chặn hẳn thì phải đặt trước chi phí ước tính theo kiểu `check_budget` của Ex 4.4.
- Khi Redis chết, `/ask` mất khoảng 4 giây mới trả 503, vì redis-py thử kết nối lại. Có thể giảm `socket_connect_timeout` để trả lỗi nhanh hơn.

---

## AI log

| CP | Hỏi AI | Nhận được | Tự kiểm tra |
|---|---|---|---|
| CP0 | Claude Code: kiểm tra môi trường (WSL2, Python, Docker) | Hướng dẫn cài Python 3.11+ trong WSL, tạo venv, sửa lỗi Docker Desktop WSL integration (`docker-desktop-user-distro proxy has not started`) | `python -c "import os; print(os.name)"` → `posix`; `docker run --rm hello-world` chạy được trong Ubuntu |
| CP1 | Claude Code: chạy bản develop/production trong WSL, ghi lại output và soạn Part 1 | Các lệnh curl, log server, danh sách anti-pattern kèm số dòng, bảng so sánh, 3 điểm phát hiện thêm | Đọc lại hai file `app.py` và `config.py` để đối chiếu số dòng. Tự chạy lại các lệnh curl |
| CP2 | Claude Code: sửa lỗi `lstat 02-docker` khi build, lỗi nginx `502 Bad Gateway`; nhận xét và hoàn thiện câu trả lời Part 2 tự viết | Phải build từ gốc repo với `-f`; 502 do nginx không đợi agent healthy; sửa câu 2.1.1, 2.1.2, 2.3, đo lại size (1.67GB, không phải 1.76GB), sơ đồ 2.4, phát hiện agent chưa dùng Redis/Qdrant | Tự build hai image và đo bằng `docker images`; tự chạy stack và curl qua nginx; tự đọc `main.py` để xác nhận không có code Redis/Qdrant |
| CP3 | Claude Code: chạy Part 4 (develop + production), giải thích JWT/rate limit/cost guard, viết `check_budget` dùng Redis | Output 401/403/200/429, phân tích sliding window, phát hiện lỗi `budget_remaining_usd`, file `budget_redis.py` (Lua script nguyên tử) và phép thử race condition so với lời giải mẫu | Tự chạy lại vòng lặp curl để thấy 429; chạy `budget_redis.py` với Redis thật; đọc lại từng dòng Lua để giải thích được vì sao nguyên tử |
| CP4 | Claude Code: chạy Part 5 (health/ready, SIGTERM có request dở dang, stack 3 instance + nginx, `test_stateless.py`, tắt 1 instance, restart toàn bộ) và soạn đề + đáp án | Output thật của từng bước; giải thích liveness/readiness, vai trò của uvicorn + lifespan, round-robin và `proxy_next_upstream`; phát hiện 4 điểm yếu (`time.sleep` chặn event loop, fallback RAM, race ở `append_to_history`, `turn` dư 1) | Tự chạy lại `kill -TERM` khi có request; tự `docker stop` một instance và xem history; đọc lại code để xác nhận số dòng |
| CP5 | Claude Code: đọc `check_production_ready.py`, viết toàn bộ TODO trong `06-lab-complete/` (config, auth, Redis client, rate limiter Lua, cost guard, JSON logging, lifespan, Dockerfile, compose, .dockerignore, .env.example, railway.toml, render.yaml), chạy script chấm và test thêm bằng compose | Code + PASS 12/12 (43/43 checks); phát hiện compose chưa truyền `RATE_LIMIT_PER_MINUTE` vào container và đã sửa | Tự chạy `python check_production_ready.py` bản đầy đủ trong WSL; tự `docker compose stop redis` để xem `/health` 200, `/ready` 503; đọc lại từng file trong `app/` để giải thích được khi Lab Coach hỏi |
| CP6 | Claude Code: cài Railway CLI, tạo project + Redis + service agent, đặt biến môi trường, `railway up`, tạo domain, chạy 4 lệnh tự kiểm, viết `DEPLOYMENT.md` và Part 3 (so sánh railway.toml/render.yaml, pipeline Cloud Run) | URL public chạy đúng 200/200/401/200; phát hiện CLI in lộ API key và đã rotate trước lần deploy đầu; phát hiện pipeline Cloud Run sẽ fail ở bước test vì không có `tests/` | Tự `railway login`; tự chạy lại 4 lệnh curl với key của mình; tự chụp 3 ảnh dashboard / running / test |
| CP7 | Claude Code: Part 7 Bước 1 — thêm metric `agent_question_length_chars`, chạy load test 4 mức concurrency + 3 mức `MOCK_SLOW_RATE`, eval v1/v2, sửa `KNOWLEDGE_BASE` (develop + production), viết `.github/workflows/eval.yml`, điền mục 1–3 của `BENCHMARK_REPORT.md` | 10 file JSON trong `reports/`; giải thích bão hoà ở c=50/100 và vì sao p95 "bậc thang" theo slow rate; v2_fixed 23/23 không regression. Lần eval đầu bị lỗi `ConnectError` 23/23 do agent chạy nền đã tắt khi phiên WSL kết thúc → đã chạy lại, file cũ bị ghi đè | Tự đối chiếu từng số trong `BENCHMARK_REPORT.md` với file JSON; tự chạy lại lệnh eval cuối để thấy `✅ PASS` |
| CP8 | Claude Code: Part 7 Bước 2 — bật stack observability, promtool test, Locust headless scale 1/3, đọc metric bằng Prometheus API (Ex 7.4), lấy trace chậm/lỗi qua Jaeger API v3 + log cùng `trace_id` (Ex 7.5), chạy thí nghiệm A–E và đo thời gian tới firing (Ex 7.6), điền mục 4–6 `BENCHMARK_REPORT.md` | Phát hiện và sửa lỗi Dockerfile production (`PYTHONUSERBASE`) khiến agent crash → 502 toàn bộ; xoá CSV hỏng và đo lại; phát hiện `LLMCostBurnRateHigh` firing sẵn ở 30 user nên dùng 20 user cho thí nghiệm | 4 ảnh Part 7 do Claude Code chụp tự động bằng Chromium headless (Playwright, trong container nối vào mạng `obs_net` của stack) từ Grafana / Prometheus / Jaeger **của chính stack trên máy mình**, lúc 2 alert đang firing; tự mở lại từng ảnh đối chiếu với `trace_id` và số liệu trong report; đối chiếu số mục 5 với 2 file CSV |
