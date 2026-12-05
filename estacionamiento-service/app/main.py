"""Aplicacion FastAPI para control de estacionamiento y coordinacion de cobros."""

import os
import time
from contextlib import asynccontextmanager
from typing import List

import httpx
from fastapi import FastAPI, HTTPException, Request, status
from logzai_otlp import logzai

from shared.telemetry import (
    build_trace_headers,
    current_trace_id_hex,
    init_logzai,
    register_observability_middleware,
    shutdown_logzai,
)

from .models import (
    EntradaVehiculoRequest,
    Plaza,
    SalidaVehiculoRequest,
    SalidaVehiculoResponse,
    TicketEstacionamiento,
)
from .store import (
    ParqueaderoStore,
    PlazasAgotadasError,
    TicketNoEncontradoError,
    TicketYaPagadoError,
    VehiculoYaIngresadoError,
)

SERVICE_NAME = "estacionamiento-service"
PAGOS_SERVICE_URL = os.getenv("PAGOS_SERVICE_URL", "http://pagos-service:8002").rstrip("/")
PAGOS_TIMEOUT_SECONDS = float(os.getenv("PAGOS_TIMEOUT_SECONDS", "2.5"))
SLOW_THRESHOLD_MS = float(os.getenv("SLOW_REQUEST_THRESHOLD_MS", "800"))

store = ParqueaderoStore()


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_logzai(SERVICE_NAME)
    yield
    shutdown_logzai(SERVICE_NAME)


app = FastAPI(
    title="Estacionamiento Service",
    description="Microservicio de gestion de plazas, tickets y salida de vehiculos.",
    version="1.0.0",
    lifespan=lifespan,
)
register_observability_middleware(app, slow_threshold_ms=SLOW_THRESHOLD_MS)


@app.get("/health", tags=["Salud"])
async def health():
    return {"status": "ok", "service": SERVICE_NAME}


@app.get("/plazas", response_model=List[Plaza], tags=["Plazas"])
async def obtener_plazas():
    resumen = store.resumen_ocupacion()
    logzai.info(
        "Consulta de disponibilidad de plazas",
        evento="plazas.consultadas",
        total_plazas=resumen["total"],
        ocupadas=resumen["ocupadas"],
        disponibles=resumen["disponibles"],
    )
    return store.listar_plazas()


@app.get("/tickets", response_model=List[TicketEstacionamiento], tags=["Tickets"])
async def obtener_tickets():
    tickets = store.listar_tickets()
    logzai.info("Listado de tickets consultado", evento="tickets.listados", cantidad=len(tickets))
    return tickets


@app.get("/tickets/{ticket_id}", response_model=TicketEstacionamiento, tags=["Tickets"])
async def obtener_ticket(ticket_id: str):
    try:
        ticket = store.obtener_ticket(ticket_id)
    except TicketNoEncontradoError as exc:
        logzai.warning(
            "Consulta de ticket inexistente",
            evento="ticket.no_encontrado",
            ticket_id=ticket_id,
            detalle=str(exc),
        )
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    logzai.info(
        "Detalle de ticket consultado",
        evento="ticket.consultado",
        ticket_id=ticket.ticket_id,
        placa=ticket.placa,
        estado=ticket.estado.value,
    )
    return ticket


@app.post(
    "/vehiculos/entrada",
    response_model=TicketEstacionamiento,
    status_code=status.HTTP_201_CREATED,
    tags=["Operaciones"],
)
async def registrar_entrada(payload: EntradaVehiculoRequest):
    with logzai.span("asignar_plaza_estacionamiento") as span:
        span.set_attribute("vehiculo.placa", payload.placa.upper())
        span.set_attribute("vehiculo.tipo", payload.tipo_vehiculo.value)
        if payload.zona:
            span.set_attribute("estacionamiento.zona_solicitada", payload.zona.value)

        try:
            ticket = store.registrar_entrada(
                placa=payload.placa,
                tipo_vehiculo=payload.tipo_vehiculo,
                zona_preferida=payload.zona,
            )
        except VehiculoYaIngresadoError as exc:
            logzai.warning(
                "Intento de ingreso duplicado",
                evento="entrada.duplicada",
                placa=payload.placa.upper(),
                detalle=str(exc),
            )
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except PlazasAgotadasError as exc:
            logzai.warning(
                "Sin plazas disponibles para ingreso",
                evento="entrada.sin_plazas",
                placa=payload.placa.upper(),
                zona=payload.zona.value if payload.zona else "cualquiera",
            )
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

        span.set_attribute("ticket.id", ticket.ticket_id)
        span.set_attribute("plaza.codigo", ticket.plaza_codigo)
        resumen = store.resumen_ocupacion()

        if resumen["disponibles"] <= 2:
            logzai.warning(
                "Capacidad baja en estacionamiento",
                evento="estacionamiento.capacidad_baja",
                disponibles=resumen["disponibles"],
                total=resumen["total"],
                ticket_id=ticket.ticket_id,
            )

        logzai.info(
            "Ingreso de vehiculo registrado",
            evento="vehiculo.entrada",
            ticket_id=ticket.ticket_id,
            placa=ticket.placa,
            tipo_vehiculo=ticket.tipo_vehiculo.value,
            plaza_codigo=ticket.plaza_codigo,
            zona=ticket.zona.value,
            tarifa_hora=ticket.tarifa_hora,
        )
        return ticket


@app.post(
    "/vehiculos/salida",
    response_model=SalidaVehiculoResponse,
    tags=["Operaciones"],
)
async def registrar_salida(payload: SalidaVehiculoRequest, request: Request):
    request_id = request.headers.get("x-request-id")
    trace_id = current_trace_id_hex()

    with logzai.span("calcular_tarifa_estacionamiento") as span_tarifa:
        span_tarifa.set_attribute("ticket.id", payload.ticket_id)
        try:
            ticket, duracion_min, monto_usd = store.calcular_monto(
                payload.ticket_id, payload.minutos_simulados
            )
        except TicketNoEncontradoError as exc:
            logzai.error(
                "No existe ticket para procesar salida",
                exc_info=False,
                evento="salida.ticket_inexistente",
                ticket_id=payload.ticket_id,
            )
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except TicketYaPagadoError as exc:
            logzai.warning(
                "Intento de doble cobro sobre ticket pagado",
                evento="salida.ticket_ya_pagado",
                ticket_id=payload.ticket_id,
            )
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

        span_tarifa.set_attribute("vehiculo.placa", ticket.placa)
        span_tarifa.set_attribute("tarifa.duracion_minutos", duracion_min)
        span_tarifa.set_attribute("tarifa.monto_usd", monto_usd)

        if duracion_min >= 300:
            logzai.warning(
                "Estancia prolongada detectada al calcular tarifa",
                evento="salida.estancia_prolongada",
                ticket_id=ticket.ticket_id,
                placa=ticket.placa,
                duracion_minutos=duracion_min,
                monto_usd=monto_usd,
            )

        logzai.info(
            "Tarifa calculada, iniciando cobro remoto",
            evento="salida.tarifa_calculada",
            ticket_id=ticket.ticket_id,
            placa=ticket.placa,
            plaza_codigo=ticket.plaza_codigo,
            duracion_minutos=duracion_min,
            monto_usd=monto_usd,
            metodo_pago=payload.metodo_pago.value,
        )

    pago_payload = {
        "ticket_id": ticket.ticket_id,
        "placa": ticket.placa,
        "monto_usd": monto_usd,
        "metodo_pago": payload.metodo_pago.value,
        "simular_latencia_ms": payload.simular_latencia_ms,
        "simular_error": payload.simular_error,
    }

    with logzai.span("invocar_pagos_service") as span_http:
        span_http.set_attribute("peer.service", "pagos-service")
        span_http.set_attribute("ticket.id", ticket.ticket_id)
        span_http.set_attribute("pago.monto_usd", monto_usd)

        headers = build_trace_headers(request_id=request_id)
        inicio_llamada = time.perf_counter()

        try:
            async with httpx.AsyncClient(timeout=PAGOS_TIMEOUT_SECONDS) as client:
                respuesta = await client.post(
                    f"{PAGOS_SERVICE_URL}/pagos/procesar",
                    json=pago_payload,
                    headers=headers,
                )
        except httpx.TimeoutException as exc:
            latencia_ms = round((time.perf_counter() - inicio_llamada) * 1000, 2)
            span_http.set_attribute("error", True)
            span_http.set_attribute("http.duration_ms", latencia_ms)
            logzai.exception(
                "Timeout al comunicarse con pagos-service",
                evento="salida.pagos_timeout",
                ticket_id=ticket.ticket_id,
                placa=ticket.placa,
                monto_usd=monto_usd,
                timeout_segundos=PAGOS_TIMEOUT_SECONDS,
                latencia_ms=latencia_ms,
            )
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="El servicio de pagos excedio el tiempo maximo de respuesta.",
            ) from exc
        except httpx.RequestError as exc:
            span_http.set_attribute("error", True)
            logzai.exception(
                "Fallo de red al conectar con pagos-service",
                evento="salida.pagos_conexion_error",
                ticket_id=ticket.ticket_id,
                placa=ticket.placa,
                destino=PAGOS_SERVICE_URL,
                error=str(exc),
            )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="No fue posible contactar con el servicio de pagos.",
            ) from exc

        latencia_ms = round((time.perf_counter() - inicio_llamada) * 1000, 2)
        span_http.set_attribute("http.status_code", respuesta.status_code)
        span_http.set_attribute("http.duration_ms", latencia_ms)

        if latencia_ms >= SLOW_THRESHOLD_MS and respuesta.status_code < 500:
            logzai.warning(
                "Respuesta lenta recibida desde pagos-service",
                evento="salida.pagos_latencia_alta",
                ticket_id=ticket.ticket_id,
                placa=ticket.placa,
                latencia_ms=latencia_ms,
                umbral_ms=SLOW_THRESHOLD_MS,
            )

        if respuesta.status_code >= 400:
            detalle_error = respuesta.json().get("detail", respuesta.text)
            span_http.set_attribute("error", True)
            logzai.error(
                "Cobro rechazado o fallido en pagos-service",
                exc_info=False,
                evento="salida.pago_fallido",
                ticket_id=ticket.ticket_id,
                placa=ticket.placa,
                monto_usd=monto_usd,
                metodo_pago=payload.metodo_pago.value,
                pagos_status=respuesta.status_code,
                detalle=detalle_error,
            )
            raise HTTPException(status_code=respuesta.status_code, detail=detalle_error)

        pago_confirmado = respuesta.json()

    ticket_actualizado = store.confirmar_salida(ticket.ticket_id, pago_confirmado["pago_id"])
    logzai.info(
        "Salida autorizada y plaza liberada",
        evento="vehiculo.salida_exitosa",
        ticket_id=ticket_actualizado.ticket_id,
        placa=ticket_actualizado.placa,
        plaza_codigo=ticket_actualizado.plaza_codigo,
        pago_id=pago_confirmado["pago_id"],
        monto_usd=ticket_actualizado.monto_usd,
        metodo_pago=payload.metodo_pago.value,
        trace_id=trace_id,
    )

    return SalidaVehiculoResponse(
        mensaje="Salida autorizada correctamente",
        ticket=ticket_actualizado,
        pago=pago_confirmado,
        trace_id=trace_id,
    )
