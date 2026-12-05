"""Utilidades compartidas para inicializar LogzAI y propagar contexto de trazas."""

import logging
import os
import time
import uuid
from contextlib import contextmanager
from typing import Dict, Generator

from fastapi import FastAPI, Request, Response
from logzai_otlp import logzai
from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.propagate import extract, inject
from opentelemetry.trace import Span, Status, StatusCode


@contextmanager
def _span_compat(name: str, **kwargs) -> Generator[Span, None, None]:
    """Context manager de span que fija Status.ERROR antes de cerrar el span."""
    if not logzai.tracer:
        raise RuntimeError("LogzAI not initialized. Call logzai.init(...) first.")
    span = logzai.tracer.start_span(name, **kwargs)
    with trace.use_span(span, end_on_exit=True):
        try:
            yield span
        except Exception as exc:
            span.set_status(Status(StatusCode.ERROR, str(exc)))
            raise


def _make_log_exporter_compat(endpoint: str, headers: Dict[str, str], protocol: str = "http"):
    """Crea el exportador OTLP de logs pasando dict en HTTP (fix de logzai-otlp 1.0.13)."""
    log_url = endpoint.rstrip("/") + "/logs"
    if protocol.lower() == "grpc":
        from opentelemetry.exporter.otlp.proto.grpc._log_exporter import OTLPLogExporter

        return OTLPLogExporter(endpoint=log_url, headers=list(headers.items()))
    from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter

    return OTLPLogExporter(endpoint=log_url, headers=dict(headers))


def _make_trace_exporter_compat(endpoint: str, headers: Dict[str, str], protocol: str = "http"):
    """Crea el exportador OTLP de trazas pasando dict en HTTP (fix de logzai-otlp 1.0.13)."""
    trace_url = endpoint.rstrip("/") + "/traces"
    if protocol.lower() == "grpc":
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter

        return OTLPSpanExporter(endpoint=trace_url, headers=list(headers.items()))
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    return OTLPSpanExporter(endpoint=trace_url, headers=dict(headers))


def init_logzai(service_name: str) -> None:
    """Inicializa el cliente LogzAI OTLP para logs estructurados y trazas."""
    ingest_token = os.getenv("LOGZAI_INGEST_TOKEN", "").strip()
    ingest_endpoint = os.getenv("LOGZAI_INGEST_ENDPOINT", "https://ingest.logzai.com").strip()
    environment = os.getenv("LOGZAI_ENVIRONMENT", "development").strip()

    if not ingest_token or ingest_token == "<TU_INGEST_TOKEN_AQUI>":
        logging.warning(
            "LOGZAI_INGEST_TOKEN no esta configurado; los eventos podrian ser rechazados por el receptor."
        )

    # logzai-otlp 1.0.13 envia list(headers.items()) al exportador HTTP, lo cual falla en
    # opentelemetry-exporter-otlp-proto-http 1.45+ (espera Mapping/dict), y llama set_status
    # tras cerrar el span cuando ocurre una excepcion.
    logzai._make_log_exporter = _make_log_exporter_compat  # type: ignore[method-assign]
    logzai._make_trace_exporter = _make_trace_exporter_compat  # type: ignore[method-assign]
    logzai.span = _span_compat  # type: ignore[method-assign]

    logzai.init(
        ingest_token=ingest_token or "missing-token",
        ingest_endpoint=ingest_endpoint,
        min_level=logging.INFO,
        service_name=service_name,
        service_namespace="estacionamiento-distribuido",
        environment=environment,
        protocol="http",
        mirror_to_console=True,
    )
    logzai.info(
        "Servicio inicializado con telemetria LogzAI",
        evento="service.startup",
        ingest_endpoint=ingest_endpoint,
        environment=environment,
    )


def shutdown_logzai(service_name: str) -> None:
    """Fuerza el vaciado de buffers pendientes antes de detener el servicio."""
    try:
        logzai.info("Deteniendo servicio y cerrando exportadores OTLP", evento="service.shutdown", service=service_name)
    finally:
        logzai.shutdown()


def current_trace_id_hex() -> str:
    """Devuelve el trace_id hexadecimal del span activo para correlacion."""
    span = trace.get_current_span()
    ctx = span.get_span_context()
    if ctx and ctx.is_valid:
        return format(ctx.trace_id, "032x")
    return ""


def build_trace_headers(request_id: str | None = None) -> Dict[str, str]:
    """Construye cabeceras HTTP salientes inyectando el contexto W3C traceparent."""
    headers: Dict[str, str] = {}
    inject(headers)
    if request_id:
        headers["X-Request-ID"] = request_id
    return headers


def register_observability_middleware(app: FastAPI, slow_threshold_ms: float = 800.0) -> None:
    """Registra middleware FastAPI con extraccion W3C traceparent y registro por severidad."""

    @app.middleware("http")
    async def observability_middleware(request: Request, call_next) -> Response:
        carrier = {k.lower(): v for k, v in request.headers.items()}
        parent_context = extract(carrier)
        request_id = request.headers.get("x-request-id") or str(uuid.uuid4())
        route_path = request.url.path
        span_name = f"{request.method} {route_path}"

        token = otel_context.attach(parent_context)
        start_time = time.perf_counter()

        try:
            with logzai.span(span_name) as span:
                span.set_attribute("http.method", request.method)
                span.set_attribute("http.route", route_path)
                span.set_attribute("http.request_id", request_id)
                if request.client:
                    span.set_attribute("http.client_ip", request.client.host)

                trace_id_hex = current_trace_id_hex()
                try:
                    response: Response = await call_next(request)
                except Exception as exc:
                    route = request.scope.get("route")
                    if route and getattr(route, "path", None):
                        route_path = route.path
                        span.update_name(f"{request.method} {route_path}")
                        span.set_attribute("http.route", route_path)
                    duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
                    span.set_attribute("http.duration_ms", duration_ms)
                    span.set_attribute("error", True)
                    logzai.exception(
                        f"Excepcion no controlada en {request.method} {route_path}",
                        evento="http.request.unhandled_exception",
                        http_method=request.method,
                        http_route=route_path,
                        request_id=request_id,
                        duration_ms=duration_ms,
                        error=str(exc),
                    )
                    raise

                route = request.scope.get("route")
                if route and getattr(route, "path", None):
                    route_path = route.path
                    span.update_name(f"{request.method} {route_path}")
                    span.set_attribute("http.route", route_path)

                duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
                span.set_attribute("http.status_code", response.status_code)
                span.set_attribute("http.duration_ms", duration_ms)

                response.headers["X-Request-ID"] = request_id
                if trace_id_hex:
                    response.headers["X-Trace-ID"] = trace_id_hex

                if response.status_code >= 500:
                    logzai.error(
                        f"Error interno en {request.method} {route_path}",
                        exc_info=False,
                        evento="http.request.server_error",
                        http_method=request.method,
                        http_route=route_path,
                        http_status=response.status_code,
                        duration_ms=duration_ms,
                        request_id=request_id,
                    )
                elif response.status_code >= 400:
                    logzai.warning(
                        f"Respuesta de error cliente en {request.method} {route_path}",
                        evento="http.request.client_error",
                        http_method=request.method,
                        http_route=route_path,
                        http_status=response.status_code,
                        duration_ms=duration_ms,
                        request_id=request_id,
                    )
                elif duration_ms >= slow_threshold_ms:
                    span.set_attribute("http.slow_request", True)
                    logzai.warning(
                        f"Latencia elevada detectada en {request.method} {route_path}",
                        evento="http.request.slow",
                        http_method=request.method,
                        http_route=route_path,
                        http_status=response.status_code,
                        duration_ms=duration_ms,
                        umbral_ms=slow_threshold_ms,
                        request_id=request_id,
                    )
                else:
                    logzai.info(
                        f"Peticion completada: {request.method} {route_path}",
                        evento="http.request.completed",
                        http_method=request.method,
                        http_route=route_path,
                        http_status=response.status_code,
                        duration_ms=duration_ms,
                        request_id=request_id,
                    )

                return response
        finally:
            otel_context.detach(token)
