"""FastAPI application: middleware, error handling, lifespan."""
from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.agents.graph import build_graph
from app.api.routes import router
from app.core.config import get_settings
from app.core.errors import AssistantError, RateLimitError, StoreUnavailableError
from app.core.logging import configure_logging, get_logger
from app.core.observability import configure_tracing
from app.retrieval.hybrid import get_retriever

__version__ = "1.0.0"
MAX_BODY_BYTES = 64 * 1024
log = get_logger("api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    configure_logging(s.log_level)
    configure_tracing()
    from app.core.modules import check_compatibility

    if problems := check_compatibility():  # refuse to run an incompatible set of module versions
        raise RuntimeError("incompatible module versions: " + "; ".join(problems))
    await get_retriever().warm_up()  # load the index and open vector-database connections before the first user
    log.info("startup", llm=s.llm_provider, vector=s.vector_backend, environment=s.environment,
             checkpointer=s.checkpointer)
    if s.checkpointer == "sqlite":  # durable agent state: sessions and pending approvals survive restarts
        from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

        async with AsyncSqliteSaver.from_conn_string(str(s.sqlite_path.with_name("checkpoints.db"))) as saver:
            app.state.graph = build_graph(saver)
            yield
    else:
        app.state.graph = build_graph()
        yield


_settings = get_settings()
app = FastAPI(title="Enterprise AI Assistant", version=__version__, lifespan=lifespan,
              docs_url=None if _settings.is_production else "/docs", redoc_url=None,
              openapi_url=None if _settings.is_production else "/openapi.json")
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in _settings.cors_origins.split(",") if o.strip()],
                   allow_methods=["GET", "POST", "DELETE"], allow_headers=["Authorization", "Content-Type"])


@app.middleware("http")
async def security_middleware(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id=request_id, path=request.url.path)
    if int(request.headers.get("content-length") or 0) > MAX_BODY_BYTES:
        return JSONResponse({"error": "payload_too_large"}, status_code=413)
    response = await call_next(request)
    response.headers.update({
        "X-Request-ID": request_id,
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Cache-Control": "no-store",
        "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
        "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    })
    return response


@app.exception_handler(AssistantError)
async def assistant_error(request: Request, exc: AssistantError):
    log.warning("request.error", code=exc.code, detail=str(exc))
    headers = {"Retry-After": f"{exc.retry_after:.0f}"} if isinstance(exc, RateLimitError) else None
    message = exc.user_message if exc.status_code >= 500 else (str(exc) or exc.user_message)
    if isinstance(exc, StoreUnavailableError):
        headers = {"Retry-After": "5"}
    return JSONResponse({"error": exc.code, "message": message}, status_code=exc.status_code, headers=headers)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    return JSONResponse({"error": "invalid_request",
                         "message": "; ".join(f"{'.'.join(map(str, e['loc'][1:]))}: {e['msg']}" for e in exc.errors())},
                        status_code=422)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.exception("request.unhandled")
    return JSONResponse({"error": "internal_error", "message": "Unexpected error."}, status_code=500)


app.include_router(router)
