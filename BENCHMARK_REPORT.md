# Benchmark & Observability Report — Day 14

> Mọi con số dưới đây lấy từ report JSON trong [`reports/`](reports/) (bản gốc nằm ở `06-lab-complete/benchmark-observability/develop/reports/`), không ước lượng.

**Họ tên:** Nguyen Luong Nguyen (2A202604005)
**Ngày chạy:** 2026-11-26
**Môi trường:** Laptop Intel Core i5-10210U (4 nhân / 8 luồng), 8 GB RAM. Windows 11 + WSL2 Ubuntu 22.04, Python 3.12.16, Docker Desktop 28.5.1 (8 CPU, 7.6 GiB cấp cho WSL). Load test chạy **cùng máy** với agent.

---

## 1. SLO của agent

| SLI | SLO | Lý do chọn ngưỡng này |
|---|---|---|
| p95 latency `/ask` | < **500** ms | Ở tải bình thường (concurrency ≤ 20), p50 khoảng 190 ms và p95 khoảng 223 ms (bảng 2.1, 2.2). 500 ms là gấp khoảng 2,2 lần p95 bình thường: đủ chỗ cho jitter và retrieval, nhưng vẫn bắt được khi hệ thống quá tải (c=50 có p95 919 ms) hoặc khi tail latency lan sang p95 (`MOCK_SLOW_RATE=0.1` có p95 1680 ms). Người dùng chat vẫn thấy phản hồi "ngay lập tức" dưới 0,5 giây |
| Error rate `/ask` | < **2** % | Upstream LLM mock lỗi khoảng 1% (`MOCK_ERROR_RATE=0.01`). Mọi lần chạy đo được từ 0,67% đến 2,00%. Ngưỡng 2% chấp nhận lỗi nền của provider, tương ứng error budget 2%, nhưng sẽ báo khi lỗi tăng gấp đôi |
| Accuracy trên golden dataset | ≥ **85** % | Cũng là ngưỡng của job CI (`--min-accuracy 0.85`). v2 ban đầu đạt 91,3% nên vượt, còn v1 đạt 4,3% nên bị chặn. Chừa khoảng 15% để thêm câu hỏi mới khó hơn vào dataset mà không phải sửa gate liên tục. Kèm điều kiện **không có regression** so với baseline |

---

## 2. Benchmark hiệu năng (develop, `load_test.py`)

### 2.1 Concurrency vs latency (agent v2)

Lệnh: `python load_test.py --url http://localhost:8002 --requests 300 --concurrency $c --out reports/load_v2_c$c.json`, với `MOCK_SLOW_RATE=0.03` (mặc định).

| Concurrency | RPS | p50 (ms) | p95 (ms) | p99 (ms) | Error rate | SLO |
|---|---|---|---|---|---|---|
| 1 | 4.18 | 191.0 | 223.1 | 1701.3 | 1.00% | ✅ PASS |
| 10 | 36.24 | 190.4 | 224.0 | 1705.6 | 1.67% | ✅ PASS |
| 50 | 88.58 | 253.5 | 919.0 | 1791.3 | 2.00% | ❌ FAIL (p95) |
| 100 | 43.2 | 557.7 | 4691.2 | 4994.6 | 1.00% | ❌ FAIL (p95) |

Nguồn: [`load_v2_c1.json`](reports/load_v2_c1.json), [`load_v2_c10.json`](reports/load_v2_c10.json), [`load_v2_c50.json`](reports/load_v2_c50.json), [`load_v2_c100.json`](reports/load_v2_c100.json).

**Nhận xét: RPS có tăng tuyến tính theo concurrency không? Vì sao?**

- **Từ 1 lên 10: gần tuyến tính** (4,18 → 36,24 RPS, gấp 8,7 lần) và latency gần như không đổi (p50 khoảng 190 ms). Phần lớn thời gian của mỗi request là chờ LLM (`await asyncio.sleep`), một dạng chờ I/O, nên event loop xử lý song song 10 request mà không tốn thêm CPU. Theo định luật Little, `RPS ≈ concurrency / latency = 10 / 0,25 s ≈ 40`, khớp với số đo.
- **Ở 50: bắt đầu bão hoà.** RPS chỉ gấp 21 lần so với c=1, không phải 50 lần. p95 vọt lên 919 ms. Agent chạy **1 process, 1 event loop**, và phần CPU của mỗi request (parse JSON bằng pydantic, middleware, cập nhật metrics, `json.dumps` log ra stdout) cộng dồn lại khiến request phải **xếp hàng**. Latency tăng vì thời gian chờ trong hàng, không phải vì LLM chậm hơn.
- **Ở 100: RPS còn giảm** (88,6 → 43,2), p50 lên 558 ms, p95 lên 4,7 s. Qua điểm bão hoà, thêm concurrency chỉ làm hàng đợi dài thêm. Ngoài ra, client load test chạy **trên cùng laptop** và tranh CPU với agent, nên cả hai cùng chậm. Với 300 request ở c=100 chỉ có khoảng 3 "đợt", nên thời gian khởi động (mở 100 kết nối) chiếm tỉ trọng lớn. Kết luận: một instance này chịu tốt khoảng **20–40 request đồng thời**. Muốn hơn thì phải scale ngang (nhiều worker hoặc instance), không thể chỉ tăng tải.
- p99 khoảng 1,7 s ở **mọi** mức tải, kể cả c=1. Đó là 3% request bị mock làm chậm thêm 1500 ms (`MOCK_SLOW_RATE=0.03`), là tail latency có sẵn chứ không phải do tải.

### 2.2 Tail latency

Lệnh: khởi động lại v2 với từng `MOCK_SLOW_RATE`, chạy `--requests 300 --concurrency 20 --out reports/load_v2_slow_$s.json`.

| `MOCK_SLOW_RATE` | avg (ms) | p95 (ms) | p99 (ms) |
|---|---|---|---|
| 0 | 191.4 | 222.0 | 236.7 |
| 0.03 (mặc định) | 231.0 | 226.8 | 1687.7 |
| 0.1 | 306.1 | 1679.5 | 1720.0 |

Nguồn: [`load_v2_slow_0.json`](reports/load_v2_slow_0.json), [`load_v2_slow_0.03.json`](reports/load_v2_slow_0.03.json), [`load_v2_slow_0.1.json`](reports/load_v2_slow_0.1.json).

**Nhận xét: Chỉ số nào nhạy nhất với request chậm? Vì sao SLO không nên đặt theo average?**

- **Percentile ở đuôi nhạy nhất, và nhạy theo kiểu "bậc thang".** Khi 3% request chậm, **p99 tăng gấp 7,1 lần** (236,7 → 1687,7 ms), còn **p95 gần như đứng yên** (222,0 → 226,8 ms), vì 3% < 5% nên các request chậm chưa lọt vào top 5%. Khi 10% request chậm (> 5%), **p95 cũng nhảy lên 1679,5 ms** (gấp 7,6 lần). Một percentile pX chỉ "nhìn thấy" vấn đề khi tỉ lệ request chậm vượt (100 − X)%.
- **Average thì tăng từ từ và gây hiểu nhầm:** chỉ +21% (191 → 231 ms) ở 3% chậm, và +60% (→ 306 ms) ở 10% chậm. Với avg 306 ms, ai nhìn vào cũng nghĩ "vẫn dưới 500 ms, ổn". Thực tế là **1 trên 10 người dùng phải chờ khoảng 1,7 giây**. Average trộn rất nhiều request nhanh với vài request rất chậm, nên **che mất tail latency**, đúng phần người dùng khó chịu nhất và hay bỏ đi.
- Vì vậy SLO đặt theo **p95** (và theo dõi thêm p99), không đặt theo average. Ở `MOCK_SLOW_RATE=0.1`, SLO theo p95 báo **FAIL** đúng lúc, còn nếu đặt "avg < 500 ms" thì vẫn PASS.
- Phụ: RPS giảm từ 102 xuống 52 khi tăng request chậm. Với concurrency cố định 20, mỗi request chậm giữ một "chỗ" lâu hơn, nên thông lượng giảm theo định luật Little.

---

## 3. Benchmark chất lượng (develop, `eval/run_eval.py`)

| Chỉ số | Agent v1 | Agent v2 | Agent v2 (sau khi sửa KB) |
|---|---|---|---|
| Accuracy | 4.3% (1/23) | 91.3% (21/23) | **100.0% (23/23)** |
| Avg tokens / câu | 57.4 | 108.8 | 117.5 |
| Tổng cost (USD) | 0.000409 | 0.000758 | 0.000823 |
| Cost / câu đúng (USD) | 0.00040875 | 0.00003607 | 0.00003580 |
| Quality gate | ❌ FAIL (≥ 80%) | ✅ PASS (≥ 80%, 0 regression so với v1) | ✅ PASS (≥ 100%, 0 regression so với v2) |

Nguồn: [`eval_v1.json`](reports/eval_v1.json), [`eval_v2.json`](reports/eval_v2.json), [`eval_v2_fixed.json`](reports/eval_v2_fixed.json).

```bash
python eval/run_eval.py --url http://localhost:8001 --out reports/eval_v1.json
python eval/run_eval.py --url http://localhost:8002 --out reports/eval_v2.json --baseline reports/eval_v1.json
# sửa KNOWLEDGE_BASE → tắt và bật lại v2
python eval/run_eval.py --url http://localhost:8002 --min-accuracy 1.0 --baseline reports/eval_v2.json --out reports/eval_v2_fixed.json
#   → Quality gate (accuracy ≥ 100%, không regression): ✅ PASS · Câu được cải thiện: 2 · Câu bị regression: 0
```

**Những câu v2 trả lời sai ban đầu và cách sửa:**

| ID | Keyword bị thiếu | Đã sửa gì |
|---|---|---|
| `security-02` ("JWT khác gì API key trong xác thực?") | `token`, `hết hạn`, `chữ ký` | KB không có tài liệu nào chứa từ khoá của câu hỏi, nên retrieval trả rỗng và agent trả lời chung chung ("Câu hỏi hay!..."). Đã thêm vào `KNOWLEDGE_BASE` entry với keyword `["jwt", "json web token"]`, nội dung so sánh API key (chuỗi cố định, không tự hết hạn) với JWT (token có **chữ ký** số, chứa `exp` là thời điểm **hết hạn**, server kiểm chữ ký mà không tra DB) |
| `scaling-03` ("Kubernetes HPA scale dựa trên những chỉ số nào?") | `cpu`, `memory`, `custom metrics` | Thêm entry với keyword `["hpa", "horizontal pod autoscaler", "autoscal"]`: HPA scale số pod theo **CPU**, **memory** hoặc **custom metrics** (RPS, độ dài hàng đợi…) |

Cách tránh regression: dùng keyword **hẹp**. Không thêm keyword `"api key"` hay `"kubernetes"`, vì sẽ khớp cả câu hỏi khác và cướp mất tài liệu đúng của chúng. Trước khi sửa đã grep golden dataset: chỉ đúng 2 câu này chứa `jwt` và `hpa`. Không sửa `golden_dataset.jsonl`. Phần sửa KB được chép sang cả `production/utils/mock_llm.py` để stack Docker ở Part 7 Bước 2 cũng đạt 100%.

**Nhận xét về trade-off chất lượng / chi phí / latency giữa v1 và v2:**

- **Chất lượng:** v2 có retrieval (RAG) nên accuracy tăng từ 4,3% lên 91,3%, rồi 100% sau khi bổ sung KB. Không có retrieval, v1 chỉ trả lời đúng câu "Deploy nghĩa là gì?" nhờ một câu mẫu có sẵn.
- **Chi phí mỗi câu:** v2 tốn gần **gấp đôi token** (57,4 → 108,8, +90%) vì tài liệu retrieve được nhét vào prompt. Tổng cost cho 23 câu cũng gần gấp đôi (+85%).
- **Chi phí mỗi câu đúng:** đây mới là chỉ số nên dùng để so sánh. v2 **rẻ hơn khoảng 11 lần** ($0.00040875 → $0.00003607). Câu trả lời sai vẫn tốn tiền mà không mang lại giá trị. "Cost / câu" khiến v1 trông rẻ hơn, còn "cost / câu đúng" cho thấy v1 thực chất đắt nhất.
- **Latency:** p95 tăng 23 ms (191,7 → 214,7 ms) do bước retrieval (khoảng 20 ms) và prompt dài hơn (mock tính thêm 0,2 ms mỗi token input). Vẫn nằm xa dưới SLO 500 ms.
- **Sau khi sửa KB:** thêm 2 tài liệu làm avg tokens tăng 8% (2 câu trước đây không retrieve được gì, giờ có context). Cost / câu đúng vẫn giảm nhẹ vì thêm 2 câu đúng. Kết luận: **chấp nhận đánh đổi** khoảng 2 lần token và +23 ms để đổi lấy accuracy cao hơn khoảng 20 lần.

**Job CI (quality gate):** [`.github/workflows/eval.yml`](.github/workflows/eval.yml), chạy trên mỗi pull request đụng tới `develop/`:

1. Cài dependencies, bật agent v2 với `MOCK_ERROR_RATE=0` để gate không fail ngẫu nhiên (flaky) vì lỗi upstream giả lập, chờ `/health` trả 200.
2. Chạy `python eval/run_eval.py --url http://localhost:8000 --min-accuracy 0.85 --out reports/eval_ci.json`.
3. `run_eval.py` trả **exit code 1** khi accuracy < 85% hoặc có regression (khi truyền `--baseline`). Step fail kéo job fail, và nếu bật *Require status checks to pass* cho job `eval` trong branch protection của `main` thì **PR không merge được**. Report JSON được upload làm artifact để xem câu nào sai.

Kiểm chứng local cùng lệnh: v2 cho `Quality gate (accuracy ≥ 85%) ✅ PASS`. v1 cho `❌ FAIL`, **exit code 1**.

### Phụ lục: Exercise 7.1: đọc metrics

Output thật của `curl -s http://localhost:8002/metrics | grep -v "^#"` (rút gọn) sau 1 request `/ask`, 1 `/health` và 2 URL lạ (`/wp-admin`, `/.env`):

| Loại | Ví dụ trong output | Ý nghĩa |
|---|---|---|
| **Counter** (chỉ tăng) | `http_requests_total{method="POST",route="/ask",status="200"} 1.0`, `llm_tokens_total{model="mock-llm-small",type="input"} 91.0`, `llm_cost_usd_total{model="mock-llm-small"} 4.665e-05` | Đếm dồn từ lúc process khởi động. Muốn ra tốc độ thì dùng `rate()` |
| **Gauge** (lên xuống) | `agent_in_flight_requests 0.0`, `agent_info{model="mock-llm-small",version="v2"} 1.0` | Giá trị tức thời |
| **Histogram** (bucket) | `http_request_duration_seconds_bucket{le="0.2",method="POST",route="/ask"} 1.0` cùng `_sum` và `_count`, `llm_request_duration_seconds_bucket{...}` | Đếm số request rơi vào từng ngưỡng `le` (cộng dồn). Dùng `histogram_quantile()` để tính p95 hay p99 trên Prometheus |

**Metric mới** `agent_question_length_chars` (Histogram, bucket 20/50/100/200/500/1000/2000) đã thêm vào [`develop/app.py`](06-lab-complete/benchmark-observability/develop/app.py), đo bằng `QUESTION_LENGTH.observe(len(body.question))` ở đầu `/ask`:

```text
agent_question_length_chars_bucket{le="20.0"} 0.0
agent_question_length_chars_bucket{le="50.0"} 1.0
...
agent_question_length_chars_count 1.0
agent_question_length_chars_sum 40.0
```

Câu hỏi "Prometheus thu thập metrics như thế nào?" dài 40 ký tự nên rơi vào bucket `le="50"`. Dùng Histogram chứ không dùng label `length="40"`, vì độ dài có hàng nghìn giá trị khác nhau, mỗi giá trị sẽ thành một time series.

**Nếu dùng `request.url.path` làm label `route`:** hai URL lạ `/wp-admin` và `/.env` hiện được gom chung vào **một** series `route="unmatched"`:

```text
http_requests_total{method="GET",route="unmatched",status="404"} 2.0
```

Nếu dùng URL thật, mỗi URL bot quét được (`/wp-admin`, `/.env`, `/a1b2c3`…) sẽ tạo series mới cho `http_requests_total`, cộng thêm khoảng 14 series cho histogram (12 bucket + `_sum` + `_count`). Bot quét 10.000 URL lạ là thêm khoảng 150.000 time series. Prometheus phải giữ tất cả trong RAM và index, nên **cardinality bùng nổ**: Prometheus tốn RAM tới mức OOM, query và dashboard chậm. Kẻ xấu có thể cố tình gửi URL ngẫu nhiên để làm sập hệ thống giám sát. Dùng route template thì số series bị chặn trên bằng số route khai báo trong code.

---

## 4. Observability stack (production)

Stack chạy bằng `docker compose -p k5-day14-observability up -d --build` trong `06-lab-complete/benchmark-observability/production/`. Gồm agent (mỗi container 0,5 CPU / 256 MB), Nginx, Prometheus v3.16, Grafana 13.2, Jaeger 2.23, Locust 2.47. Unit test alert rule: `promtool test rules /p/alert_rules_test.yml` cho kết quả `SUCCESS`.

**Sửa lỗi trước khi chạy được:** lúc đầu container agent crash liên tục (`ModuleNotFoundError: No module named 'uvicorn'`) và Nginx trả **502 ở 100% request**. Nguyên nhân: Dockerfile có sẵn dùng `useradd -d /app`, nên HOME của user `agent` là `/app`, và Python tìm package cài kiểu `--user` ở `/app/.local`. Trong khi đó package lại được chép vào `/home/agent/.local`. Đã sửa bằng cách thêm `ENV PYTHONUSERBASE=/home/agent/.local` vào [`production/Dockerfile`](06-lab-complete/benchmark-observability/production/Dockerfile), giống cách Dockerfile của Part 5 làm. Hai file CSV của lần chạy hỏng (toàn 502) đã bị xoá và đo lại.

### 4.1 Screenshot

- [x] Dashboard Grafana khi đang có tải (thấy rõ Golden Signals): [`screenshots/grafana-dashboard.png`](screenshots/grafana-dashboard.png)
- [x] Một trace chậm trong Jaeger (thấy span nào chiếm thời gian): [`screenshots/jaeger-slow-trace.png`](screenshots/jaeger-slow-trace.png)
- [x] Một trace lỗi trong Jaeger (có event `exception`): [`screenshots/jaeger-error-trace.png`](screenshots/jaeger-error-trace.png)
- [x] Trang Alerts của Prometheus với **2 alert cùng firing** (`AgentHighErrorRate`, `AgentHighLatencyP95`): [`screenshots/prometheus-alert-firing.png`](screenshots/prometheus-alert-firing.png)

#### Exercise 7.4: đọc dashboard khi có tải

Số liệu lấy bằng Prometheus HTTP API, đúng các câu PromQL mà dashboard đang dùng. Điều kiện: Locust 30 user, 2 agent, cấu hình mặc định, sau khoảng 90 giây chạy tải.

| Panel / PromQL | Giá trị |
|---|---|
| p95 `/ask`: `histogram_quantile(0.95, sum by (le)(rate(http_request_duration_seconds_bucket{route="/ask"}[1m])))` | **1.566 s** |
| p99 `/ask` | 3.706 s |
| avg `/ask`: `rate(..._sum[1m]) / rate(..._count[1m])` | **0.427 s** |
| LLM p95: `histogram_quantile(0.95, ... llm_request_duration_seconds_bucket ...)` | 0.198 s |
| Req/s theo instance | `172.20.0.4` = 7.67 · `172.20.0.8` = 7.62 |
| Error rate | 0.95% |
| Tokens/s | input 1192 · output 634 |

1. **p95 = 1,57 s, avg = 0,43 s, chênh nhau khoảng 3,7 lần.** Khoảng cách lớn như vậy nghĩa là phân bố latency có **đuôi dài**: đa số request nhanh, nhưng 5% chậm nhất mất từ 1,6 s trở lên. Average không cho thấy điều này. Đáng chú ý là **LLM p95 chỉ 0,198 s**, nên phần chậm không nằm ở LLM. Mỗi container agent chỉ được 0,5 CPU và chạy 1 event loop, nên request phải **xếp hàng chờ CPU** (pydantic, middleware, export span OpenTelemetry, ghi log JSON). Cả stack cũng tranh 4 nhân của laptop với Locust.
2. **Nginx chia đều:** 7,67 và 7,62 req/s, lệch dưới 1%. Upstream dùng round-robin mặc định, và cả 2 instance đều khoẻ.
3. **Input tokens/s lớn hơn output tokens/s, khoảng 1,9 lần,** vì prompt gửi cho LLM gồm system prompt, **tài liệu retrieve được** (RAG của v2) và câu hỏi. Câu trả lời của mock chỉ là đoạn tài liệu đó. Với LLM thật cũng vậy: RAG làm phần input phình to. Tuy nhiên giá output đắt hơn khoảng 4 lần ($0.0006 so với $0.00015 cho mỗi 1K token), nên phải theo dõi cả hai.
4. **`curl -i http://localhost:8080/metrics` trả `HTTP/1.1 404 Not Found`.** `nginx.conf` có `location = /metrics { return 404; }`. Prometheus scrape thẳng từng agent qua `agent:8000` trong mạng Docker nội bộ, không đi qua Nginx. Nếu public `/metrics` ra ngoài, người lạ sẽ thấy danh sách route, lưu lượng, chi phí, version, đều là thông tin hữu ích để dò tấn công. Kẻ xấu còn có thể spam endpoint này cho tốn tài nguyên.

### 4.2 Thí nghiệm "phá hệ thống"

Cách làm: Locust chạy nền 20 user (`docker compose run -d ... --headless -u 20 -r 5`), đổi cấu hình bằng `production/.env` rồi chạy `docker compose up -d agent`. Thời gian được đo bằng một script hỏi `GET /api/v1/alerts` mỗi 2 giây, **tính từ lúc chạy lệnh đổi cấu hình**. Con số này gồm cả khoảng 32–35 giây để container agent được tạo lại và healthy.

Vì sao dùng 20 user thay vì 30: với 30 user, **`LLMCostBurnRateHigh` đã firing sẵn ngay ở cấu hình mặc định** ($3,12/giờ so với ngưỡng $2/giờ), nên không đo được thí nghiệm C. Với 20 user, cost nền là $1,65/giờ và không có alert nào trước khi bắt đầu.

| # | Thay đổi | Alert nào firing | Thời gian từ lúc đổi → firing | Panel nào phản ánh rõ nhất |
|---|---|---|---|---|
| A | `MOCK_ERROR_RATE=0.2` | `AgentHighErrorRate` (critical) | pending **39 s**, firing **100 s** | **Error rate** (Golden Signals) đỏ: 18,0% (nền khoảng 1%). LLM calls ok/error |
| B | `MOCK_SLOW_RATE=0.3` | `AgentHighLatencyP95` (warning) | pending **43 s**, firing **164 s** | **Latency p50/p95/p99/avg**: p95 lên 1,89 s, p99 1,98 s, còn avg chỉ 0,57 s |
| C | `LLM_MODEL=mock-llm-large` | `LLMCostBurnRateHigh` (warning) | pending **50 s**, firing **169 s** | **Cost USD/giờ**: từ $1,65 lên $22,66 (gấp 13,8 lần). LLM p95 từ 0,199 lên 0,498 s (gấp 2,5 lần, đúng `latency_factor`), p95 `/ask` từ 0,42 lên 0,73 s |
| D | `docker pause k5-day14-observability-agent-2` | `AgentInstanceDown` (critical) | pending **9 s**, firing **40 s** | **Instances up** từ 2 xuống 1 (`up{instance="172.20.0.4:8000"}=0`). Panel Error rate **vẫn xanh** (1,1%), trong khi Nginx ghi **16 lỗi 504** trong khoảng 42 giây pause |
| E | `AGENT_VERSION=v1` | **Không có** (sau 2 phút: `(no alerts)`) | không áp dụng | **Retrieval hit ratio** từ 10,1 hit/s xuống 0. **Tokens/s** input từ 794 xuống 456, output từ 424 xuống 248. **Bảng version** chuyển `v2` thành `v1`. Error rate 1,3% và p95 0,26 s vẫn xanh |

A và B được bật **cùng lúc** để có ảnh chụp thấy 2 alert cùng firing. Sau khi máy sleep rồi thức dậy, hai alert này firing lại (`AgentHighLatencyP95` firing 34 giây sau khi bắt đầu chờ) và stack được giữ ở trạng thái đó để chụp ảnh.

**Phân tích:**

- **Thời gian phát hiện xấp xỉ "thời gian để metric vượt ngưỡng" cộng thời gian `for`.** A có `for: 1m` nên firing khoảng 61 giây sau khi pending. B và C có `for: 2m` nên khoảng 120 giây. D có `for: 30s` nên khoảng 31 giây. Riêng phần chờ pending dài hay ngắn phụ thuộc cửa sổ `rate()`. Error rate dùng `[1m]` và vượt 5% chỉ vài giây sau khi agent mới nhận traffic. Cost dùng `[5m]` nên tăng từ từ, mất khoảng 15 giây mới vượt $2/giờ, dù cost tức thời đã gấp 13 lần.
- **B cho thấy average đánh lừa:** 30% request chậm thêm 1,5 s, nhưng avg chỉ lên 0,57 s. Một SLO đặt theo average sẽ không báo gì, còn p95 nhảy lên 1,89 s.
- **D cho thấy giới hạn của metric "tự báo cáo":** request treo ở instance bị pause hết `proxy_read_timeout 10s` thì Nginx trả 504 cho Locust. Nhưng instance đó không trả lời được, còn instance kia không hề thấy những request này, nên `http_requests_total` của agent **không đếm** chúng. Error rate trên dashboard vẫn xanh trong khi người dùng đang gặp lỗi. Chỉ có `up == 0` (Prometheus không scrape được) mới bắt được sự cố. Vì vậy dùng `docker pause` chứ không dùng `docker stop`: container bị stop sẽ biến mất khỏi Docker DNS, nên Prometheus coi target đó là không tồn tại chứ không phải "down", và không có alert nào.

**Thí nghiệm E không làm alert nào firing. Phát hiện loại sự cố này trong production bằng cách nào?**

Đây là lỗi **chất lượng**, không phải lỗi hạ tầng. Request vẫn ra 200, vẫn nhanh, vẫn rẻ (thậm chí rẻ hơn), chỉ có câu trả lời là sai. Ví dụ hỏi v1 "Kubernetes HPA scale dựa trên những chỉ số nào?", nó trả "Câu hỏi hay! Điều này phụ thuộc vào kiến trúc hệ thống...". Cách phát hiện:

1. **Chặn từ trước khi deploy:** chạy eval golden dataset trong CI với `--baseline` (job [`eval.yml`](.github/workflows/eval.yml)). v1 đạt 4,3% nên bị chặn với exit 1 và không lên được production. Đây là tuyến phòng thủ chính.
2. **Online eval trên production:** định kỳ, ví dụ mỗi 15 phút, chạy một bộ "synthetic probe" là các câu hỏi có đáp án biết trước vào URL thật. Đẩy `agent_eval_accuracy` thành metric và alert khi giảm. Có thể chấm điểm thêm một mẫu traffic thật bằng LLM-as-judge.
3. **Metric đại diện cho chất lượng:** alert khi **retrieval hit ratio** giảm đột ngột (ở E nó rơi về 0). Theo dõi tỉ lệ câu trả lời generic hoặc fallback, và feedback 👍/👎 của người dùng.
4. **Gắn version vào mọi thứ:** `agent_info{version}` đã có. Vẽ annotation deploy trên dashboard, và triển khai canary, so sánh metric chất lượng giữa bản cũ và bản mới trước khi chuyển 100% traffic.

### 4.3 Debug bằng trace

Lấy qua Jaeger API v3 (`/api/v3/traces?query.service_name=observable-agent...`), trong lúc chạy thí nghiệm B (`MOCK_SLOW_RATE=0.3`). Chọn trace có span LLM dài nhất trong 5 phút gần đó. Trên giao diện Jaeger: Service `observable-agent`, chọn **Find Traces**, sắp xếp **Longest First**.

- `trace_id`: `0dff4075de42de57d273bec7b7a1f018`
- Tổng thời gian: **1753,5 ms**
- Span chiếm nhiều thời gian nhất: **`chat mock-llm-small`** (**1725,1 ms, 98,4%**)

```text
POST /ask                   1753.5 ms 100.0%   http.status_code=200
└── agent.run               1749.0 ms  99.7%   agent.version=v2, agent.question.length=47
    ├── agent.retrieve_context  23.5 ms   1.3%   retrieval.documents=1
    └── chat mock-llm-small   1725.1 ms  98.4%   gen_ai.request.model=mock-llm-small
                                                  gen_ai.usage.input_tokens=85, output_tokens=47
```

**Kết luận:** chậm vì LLM upstream (request bị `MOCK_SLOW_RATE` cộng thêm 1500 ms), không phải vì code của agent hay vì retrieval (chỉ 23,5 ms). Cách xử lý vì vậy nằm ở phía LLM: timeout và retry với LLM call, streaming để người dùng thấy chữ sớm, hoặc fallback sang model khác. Tối ưu code agent sẽ không giúp gì.

- Dòng log tương ứng (`docker compose -p k5-day14-observability logs agent | grep 0dff4075de42de57d273bec7b7a1f018`):

```json
{"ts": "2026-11-26T13:17:11.348111+00:00", "level": "INFO", "service": "observable-agent", "instance": "3935d61c2520", "event": "llm_call", "trace_id": "0dff4075de42de57d273bec7b7a1f018", "span_id": "169ca3240b4f6df7", "request_id": "5e91a766354f", "model": "mock-llm-small", "agent_version": "v2", "input_tokens": 85, "output_tokens": 47, "cost_usd": 4.1e-05, "llm_ms": 1672.1}
{"ts": "2026-11-26T13:17:11.349376+00:00", "level": "INFO", "service": "observable-agent", "instance": "3935d61c2520", "event": "http_request", "trace_id": "0dff4075de42de57d273bec7b7a1f018", "span_id": "169ca3240b4f6df7", "request_id": "5e91a766354f", "method": "POST", "route": "/ask", "status": 200, "ms": 1752.3}
```

**Trace lỗi** (span có `status=ERROR`, thí nghiệm A):

- `trace_id`: `56a291b08799054c7131255ad0185f26`, tổng 117,2 ms, HTTP 503
- Span `chat mock-llm-small` (92,7 ms, `error.type=upstream_unavailable`) có event **`exception`**: `exception.type=utils.mock_llm.LLMError`, `exception.message="Upstream LLM error: 503 Service Unavailable (mock)"`. Span cha `agent.run` cũng ghi lại exception này.
- Log trùng `trace_id`:

```json
{"ts": "2026-11-26T13:16:38.196268+00:00", "level": "INFO", "service": "observable-agent", "instance": "115062b8c9d7", "event": "llm_error", "trace_id": "56a291b08799054c7131255ad0185f26", "span_id": "6c429b9b2acafdbd", "request_id": "ecb7245f7be5", "error": "Upstream LLM error: 503 Service Unavailable (mock)"}
```

Lỗi trả về nhanh (117 ms, thấp hơn latency bình thường khoảng 190 ms), vì mock cho lỗi về sau một nửa thời gian. Thực tế provider LLM cũng hay trả 429/503 sớm. Hệ quả là khi error rate cao, latency trung bình có thể **giảm**, và chỉ nhìn latency sẽ thấy hệ thống "khoẻ hơn".

---

## 5. Benchmark scaling (production, Locust headless, 100 users, 2 phút)

```bash
docker compose -p k5-day14-observability up -d --build --scale agent=1
docker compose -p k5-day14-observability run --rm locust -f /mnt/locust/locustfile.py --host http://nginx --headless -u 100 -r 10 -t 2m --csv /mnt/results/scale_1
docker compose -p k5-day14-observability up -d --scale agent=3      # chờ 3 agent healthy + 15 s để Prometheus/Nginx thấy instance mới
docker compose -p k5-day14-observability run --rm locust -f /mnt/locust/locustfile.py --host http://nginx --headless -u 100 -r 10 -t 2m --csv /mnt/results/scale_3
```

Số liệu là dòng `POST /ask` trong [`benchmark-results/scale_1_stats.csv`](benchmark-results/scale_1_stats.csv) và [`benchmark-results/scale_3_stats.csv`](benchmark-results/scale_3_stats.csv):

| Số instance | RPS | p50 (ms) | p95 (ms) | p99 (ms) | Failures |
|---|---|---|---|---|---|
| 1 | 38.04 | 470 | 3600 | 6500 | 40 / 4546 (0.88%) |
| 3 | 49.08 | 230 | 1800 | 3000 | 64 / 5772 (1.11%) |

(Aggregated, tính cả `/health`: 41,90 RPS ở 1 instance và 54,10 RPS ở 3 instance.) Failures đều là 503 do mock LLM lỗi khoảng 1%. Ở 3 instance có thêm đúng 1 lỗi 502, lúc Nginx chuyển kết nối sang instance mới.

**Giải thích kết quả: Scale có cải thiện p95 không? Nút thắt nằm ở đâu?**

- **Có cải thiện rõ.** p95 giảm **một nửa** (3600 → 1800 ms), p50 giảm một nửa (470 → 230 ms), p99 cũng giảm một nửa, RPS tăng 29%. Nhưng **không tăng gấp 3 lần**, và p95 ở 3 instance vẫn gấp 3,6 lần SLO 500 ms.
- **Nút thắt không phải LLM.** Panel LLM latency cho p95 chỉ khoảng **0,2 s** ở mọi lần đo (mục 4.1), nhưng p95 của `/ask` lên tới vài giây. Phần chênh lệch là **thời gian xếp hàng chờ CPU trong container agent**. Mỗi agent bị giới hạn `cpus: "0.5"` và chạy 1 event loop. Mỗi request tốn CPU cho pydantic, middleware, tạo và export 4 span OpenTelemetry qua HTTP, và ghi 2 dòng log JSON. Ở 1 instance với 100 user, hàng đợi rất dài. Thêm instance thì thêm CPU, nên latency giảm.
- **Vì sao không giảm tuyến tính:** (1) toàn bộ stack (3 agent, Nginx, Prometheus, Grafana, Jaeger, **và chính Locust với 100 user**) chạy chung **4 nhân / 8 luồng** của laptop, nên CPU của host cũng là một nút thắt. (2) Locust mô phỏng người dùng có `wait_time = between(0.5, 2)`, nên tải tối đa là khoảng `100 / (1,25 s + latency)`. Ở 3 instance, 49 RPS đã gần chạm mức này: latency giảm thì user gửi request nhanh hơn, tải tăng theo, nên một phần lợi ích bị "ăn" mất.
- **Để đạt SLO:** cần nhiều CPU hơn cho mỗi container hoặc nhiều instance hơn trên máy có nhiều nhân, giảm chi phí CPU mỗi request (sampling trace, ví dụ 10%, thay vì trace 100%), và đặt Locust trên một máy khác để không đo nhầm hiệu năng của chính client.

---

## 6. Kết luận

- 3 điều học được về benchmark & observability:
  1. **Average nói dối, percentile mới nói thật.** Ở `MOCK_SLOW_RATE=0.03`, p99 tăng 7 lần còn avg chỉ tăng 21%. p95 chỉ "thấy" vấn đề khi hơn 5% request bị chậm. SLO và alert phải đặt theo p95/p99, và phải xem đúng percentile tương ứng với tỉ lệ người dùng mình muốn bảo vệ.
  2. **Mỗi tầng chỉ thấy những gì nó tự xử lý.** Khi pause 1 instance, error rate của agent vẫn xanh trong khi Nginx đã trả 16 lỗi 504. Khi đổi sang v1, mọi metric hạ tầng đều xanh trong khi câu trả lời sai hết. Cần nhiều lớp quan sát: metric của service, metric của load balancer hoặc synthetic check từ bên ngoài, và eval chất lượng.
  3. **Metric cho biết *có* vấn đề, trace cho biết *ở đâu*, log cho biết *chuyện gì*,** và `trace_id` nối ba thứ lại với nhau. Trace chậm 1753 ms cho thấy ngay 98,4% thời gian là LLM, không phải code, nên khỏi mất công tối ưu nhầm chỗ. Ngoài ra, benchmark phải kiểm chứng: hai lần chạy đầu bị 100% lỗi 502 (Dockerfile hỏng) và 100% `ConnectError` (agent đã tắt). Nếu không đọc kỹ output, những số đó đã lọt vào report.
- Nếu đưa agent này lên production thật, sẽ thêm metric / alert nào nữa?
  - **Chất lượng:** `agent_eval_accuracy` từ synthetic probe định kỳ, alert khi dưới 85%. Alert khi **retrieval hit ratio** giảm hơn 50% so với 1 giờ trước. Tỉ lệ feedback 👎 của người dùng.
  - **Tầng ngoài:** đếm 5xx/504 và latency ở **Nginx hoặc load balancer** (nginx-prometheus-exporter hoặc log-based metric), cùng một synthetic check từ bên ngoài gọi `/ask` mỗi phút. Thí nghiệm D cho thấy đây là điểm mù.
  - **Error budget burn rate** (multi-window: 1 giờ và 6 giờ) thay cho ngưỡng tức thời, để giảm báo động giả. **Saturation:** CPU throttling của container (`container_cpu_cfs_throttled_seconds_total`) và `agent_in_flight_requests` theo instance. Ở mục 5, nút thắt chính là CPU.
  - **Cost:** budget theo ngày hoặc tháng tính theo model, alert khi `rate(llm_cost_usd_total[1h])` bị đẩy lên quá cao. Ngưỡng $2/giờ hiện tại quá chặt, vì 30 user với model nhỏ đã vượt. Nên đặt theo traffic dự kiến, hoặc theo **cost / request**, để không báo động khi traffic tăng một cách hợp lệ.
  - **LLM upstream:** tách `llm_requests_total{status="error"}` theo mã lỗi (429, 503, timeout) và alert riêng khi provider bị rate limit, để phân biệt "provider có vấn đề" với "code có vấn đề".
