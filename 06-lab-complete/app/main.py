"""
Production AI Agent — Part 6 Final Project.

Chạy:   uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 2
Chấm:   python check_production_ready.py
"""
import json
import logging
import sys
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import redis
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.auth import verify_api_key
from app.config import settings
from app.cost_guard import check_budget, estimate_tokens, record_cost
from app.rate_limiter import check_rate_limit
from app.redis_client import r, redis_healthy
from utils.mock_llm import ask as llm_ask


# ─────────────────────────────────────────────────────────
# Structured logging (tiêu chí 10) — mỗi dòng log là 1 JSON object
# ─────────────────────────────────────────────────────────
_STD_ATTRS = set(vars(logging.LogRecord("", 0, "", 0, "", (), None))) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "lvl": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        # Field truyền qua extra={...} được đưa thẳng vào JSON
        for k, v in record.__dict__.items():
            if k not in _STD_ATTRS and not k.startswith("_"):
                entry[k] = v
        if record.exc_info:
            entry["exc"] = self.formatException(record.exc_info)  # json.dumps escape \n → vẫn 1 dòng
        return json.dumps(entry, ensure_ascii=False, default=str)


def _setup_logging() -> logging.Logger:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]          # thay mọi handler cũ (tránh lỗi basicConfig bị bỏ qua ở Part 1)
    root.setLevel(settings.log_level)
    return logging.getLogger("agent")


logger = _setup_logging()

START_TIME = time.time()
_state = {"ready": False, "in_flight": 0}


# ─────────────────────────────────────────────────────────
# Lifespan — startup / graceful shutdown (tiêu chí 11)
# ─────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("startup", extra={"event": "startup", "env": settings.environment,
                                  "port": settings.port,
                                  "rate_limit_per_minute": settings.rate_limit_per_minute,
                                  "daily_budget_usd": settings.daily_budget_usd})
    _state["ready"] = True
    yield
    # uvicorn đã nhận SIGTERM: ngừng nhận kết nối mới và chờ request đang chạy xong
    # rồi mới tới đây. Không tự đăng ký signal handler (sẽ đè handler của uvicorn).
    _state["ready"] = False
    logger.info("shutdown", extra={"event": "shutdown", "in_flight": _state["in_flight"]})
    try:
        r.close()
    except Exception:
        pass
    logger.info("shutdown complete", extra={"event": "shutdown_complete"})


app = FastAPI(title="Production AI Agent", version="1.0.0", lifespan=lifespan)


# ─────────────────────────────────────────────────────────
# Middleware: request log + đếm request đang chạy
# ─────────────────────────────────────────────────────────
@app.middleware("http")
async def access_log(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
    started = time.perf_counter()
    _state["in_flight"] += 1
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response
    finally:
        _state["in_flight"] -= 1
        if request.url.path not in ("/health", "/ready"):
            logger.info("request", extra={
                "event": "request", "request_id": request_id, "method": request.method,
                "path": request.url.path, "status": status,
                "ms": round((time.perf_counter() - started) * 1000, 1),
            })


# ─────────────────────────────────────────────────────────
# Error handling — lỗi rõ ràng, không lộ stack trace ra client
# ─────────────────────────────────────────────────────────
@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    errors = [{"field": ".".join(str(p) for p in e["loc"][1:]) or "body", "msg": e["msg"]}
              for e in exc.errors()]
    return JSONResponse(status_code=422, content={"error": "Invalid request", "details": errors})


@app.exception_handler(redis.RedisError)
async def redis_error(request: Request, exc: redis.RedisError):
    logger.error("redis unavailable", extra={"event": "redis_error", "path": request.url.path,
                                             "error": type(exc).__name__})
    return JSONResponse(status_code=503, content={"error": "Service temporarily unavailable"},
                        headers={"Retry-After": "5"})


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception):
    logger.exception("unhandled error", extra={"event": "unhandled_error", "path": request.url.path})
    return JSONResponse(status_code=500, content={"error": "Internal server error"})


# ─────────────────────────────────────────────────────────
# Health / readiness (tiêu chí 4, 5)
# ─────────────────────────────────────────────────────────
@app.get("/health")
def health():
    """Liveness: luôn 200 khi process còn chạy — KHÔNG phụ thuộc Redis."""
    return {
        "status": "ok",
        "uptime_seconds": round(time.time() - START_TIME, 1),
        "environment": settings.environment,
        "version": app.version,
    }


@app.get("/ready")
def ready():
    """Readiness: 503 khi đang khởi động / đang tắt hoặc Redis không kết nối được."""
    if not _state["ready"]:
        raise HTTPException(status_code=503, detail="Agent is starting up or shutting down")
    if not redis_healthy():
        raise HTTPException(status_code=503, detail="Redis not available")
    return {"ready": True, "redis": "ok"}


# ─────────────────────────────────────────────────────────
# Agent endpoint
# ─────────────────────────────────────────────────────────
class AskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000)
    user_id: str | None = Field(default=None, max_length=100)


@app.post("/ask")
def ask(body: AskRequest, api_key: str = Depends(verify_api_key)):
    # def (không async): mock LLM dùng time.sleep → FastAPI chạy trong threadpool,
    # không chặn event loop (bài học Part 5)
    remaining = check_rate_limit(api_key)      # 429
    check_budget()                             # 402 — TRƯỚC khi gọi LLM

    answer = llm_ask(body.question)

    cost = record_cost(estimate_tokens(body.question), estimate_tokens(answer))   # SAU khi gọi LLM
    logger.info("llm call", extra={"event": "llm_call", "user_id": body.user_id,
                                   "question_chars": len(body.question), "cost_usd": round(cost, 8)})
    return {
        "question": body.question,
        "answer": answer,
        "usage": {"cost_usd": round(cost, 8), "requests_remaining": remaining},
    }
