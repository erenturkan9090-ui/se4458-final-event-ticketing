import logging
import time

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import JSONResponse, PlainTextResponse

from . import metrics
from .errors import ApiError
from .routes_bookings import router as bookings_router
from .routes_reviews import router as reviews_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logging.getLogger("pika").setLevel(logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("booking-service")


app = FastAPI(
    title="Booking Service API",
    version="1.0.0",
    description="Ticket bookings and reviews (DynamoDB). Protected endpoints need a Cognito ID token "
                "(`Authorization: Bearer <token>`). Payments are simulated.",
    docs_url=None,
    servers=[{"url": "/", "description": "API Gateway"}],
)
app.include_router(bookings_router)
app.include_router(reviews_router)


def error_body(code, message, details=None):
    body = {"error": {"code": code, "message": message}}
    if details:
        body["error"]["details"] = details
    return body


@app.exception_handler(ApiError)
def api_error(request: Request, exc: ApiError):
    return JSONResponse(error_body(exc.code, exc.message), status_code=exc.status)


@app.exception_handler(RequestValidationError)
def validation_error(request: Request, exc: RequestValidationError):
    details = [{"field": ".".join(str(p) for p in e["loc"]), "message": e["msg"]} for e in exc.errors()]
    return JSONResponse(error_body("VALIDATION_ERROR", "request is not valid", details), status_code=400)


@app.exception_handler(Exception)
def unexpected_error(request: Request, exc: Exception):
    log.exception("unexpected error on %s %s", request.method, request.url.path)
    return JSONResponse(error_body("INTERNAL_ERROR", "something went wrong"), status_code=500)


@app.middleware("http")
async def access_log(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    ms = (time.perf_counter() - started) * 1000
    metrics.inc("http_requests_total")
    metrics.inc(f'http_responses_total{{status="{response.status_code}"}}')
    metrics.inc("http_request_ms_sum", ms)
    if request.url.path not in ("/health", "/metrics"):
        log.info("%s %s %s %.1fms req=%s", request.method, request.url.path, response.status_code, ms,
                 request.headers.get("x-request-id", "-"))
    return response


@app.get("/health", include_in_schema=False)
def health():
    return {"status": "ok", "service": "booking-service"}


@app.get("/metrics", include_in_schema=False)
def show_metrics():
    return PlainTextResponse(metrics.render())


# Swagger UI is served behind nginx at /docs/bookings/docs, so the spec URL is relative.
@app.get("/docs", include_in_schema=False)
def swagger():
    return get_swagger_ui_html(openapi_url="openapi.json", title="Booking Service API")
