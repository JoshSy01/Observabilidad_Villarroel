"""Aplicacion FastAPI para el servicio de cobro de estacionamiento."""

import os
from contextlib import asynccontextmanager
from typing import List

from fastapi import FastAPI, HTTPException, status
from logzai_otlp import logzai

from shared.telemetry import (
    init_logzai,
    register_observability_middleware,
    shutdown_logzai,
)

from .models import ComprobantePago, SolicitudPagoRequest
from .processor import PagoNoEncontradoError, PagoRechazadoError, ProcesadorPagos

SERVICE_NAME = "pagos-service"
SLOW_THRESHOLD_MS = float(os.getenv("SLOW_REQUEST_THRESHOLD_MS", "800"))

procesador = ProcesadorPagos(slow_threshold_ms=SLOW_THRESHOLD_MS)


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_logzai(SERVICE_NAME)
    yield
    shutdown_logzai(SERVICE_NAME)


app = FastAPI(
    title="Pagos Service",
    description="Microservicio de autorizacion y registro de pagos de estacionamiento.",
    version="1.0.0",
    lifespan=lifespan,
)
register_observability_middleware(app, slow_threshold_ms=SLOW_THRESHOLD_MS)


@app.get("/health", tags=["Salud"])
async def health():
    return {"status": "ok", "service": SERVICE_NAME}


@app.post(
    "/pagos/procesar",
    response_model=ComprobantePago,
    status_code=status.HTTP_201_CREATED,
    tags=["Pagos"],
)
async def procesar_pago(solicitud: SolicitudPagoRequest):
    try:
        return await procesador.procesar(solicitud)
    except PagoRechazadoError as exc:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error interno en pasarela de pagos: {exc}",
        ) from exc


@app.get("/pagos", response_model=List[ComprobantePago], tags=["Pagos"])
async def listar_pagos():
    pagos = procesador.listar_pagos()
    logzai.info("Historial de pagos consultado", evento="pagos.listados", cantidad=len(pagos))
    return pagos


@app.get("/pagos/{pago_id}", response_model=ComprobantePago, tags=["Pagos"])
async def obtener_pago(pago_id: str):
    try:
        return procesador.obtener_pago(pago_id)
    except PagoNoEncontradoError as exc:
        logzai.warning(
            "Consulta de pago inexistente",
            evento="pago.no_encontrado",
            pago_id=pago_id,
        )
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
