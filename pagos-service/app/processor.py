"""Logica de autorizacion de pagos, simulacion de latencia y excepciones."""

import asyncio
import random
import time
import uuid
from datetime import datetime, timezone
from typing import Dict, List

from logzai_otlp import logzai

from shared.telemetry import current_trace_id_hex

from .models import ComprobantePago, SolicitudPagoRequest


class PagoRechazadoError(Exception):
    """Se lanza cuando el emisor o pasarela rechaza la transaccion."""


class PagoNoEncontradoError(Exception):
    """Se lanza cuando no existe el comprobante de pago consultado."""


class ProcesadorPagos:
    """Ejecuta validaciones de cobro y conserva comprobantes en memoria."""

    def __init__(self, slow_threshold_ms: float = 800.0) -> None:
        self.slow_threshold_ms = slow_threshold_ms
        self.pagos: Dict[str, ComprobantePago] = {}
        self._secuencia = 1

    async def procesar(self, solicitud: SolicitudPagoRequest) -> ComprobantePago:
        trace_id = current_trace_id_hex()

        with logzai.span("validar_reglas_pago") as span_val:
            span_val.set_attribute("ticket.id", solicitud.ticket_id)
            span_val.set_attribute("pago.metodo", solicitud.metodo_pago.value)
            span_val.set_attribute("pago.monto_usd", solicitud.monto_usd)

            logzai.info(
                "Solicitud de cobro recibida en pagos-service",
                evento="pago.iniciado",
                ticket_id=solicitud.ticket_id,
                placa=solicitud.placa,
                monto_usd=solicitud.monto_usd,
                metodo_pago=solicitud.metodo_pago.value,
                trace_id=trace_id,
            )

        with logzai.span("autorizar_pasarela_pago") as span_pasarela:
            span_pasarela.set_attribute("ticket.id", solicitud.ticket_id)
            span_pasarela.set_attribute("pasarela.simular_latencia_ms", solicitud.simular_latencia_ms)

            inicio = time.perf_counter()

            # Pequena latencia base realista o latencia inducida para pruebas
            latencia_objetivo_ms = (
                solicitud.simular_latencia_ms
                if solicitud.simular_latencia_ms > 0
                else random.randint(40, 140)
            )
            await asyncio.sleep(latencia_objetivo_ms / 1000.0)

            latencia_real_ms = round((time.perf_counter() - inicio) * 1000, 2)
            span_pasarela.set_attribute("pasarela.latencia_ms", latencia_real_ms)

            if latencia_real_ms >= self.slow_threshold_ms:
                span_pasarela.set_attribute("payment.slow", True)
                logzai.warning(
                    "Latencia elevada en pasarela de pagos",
                    evento="pago.pasarela_lenta",
                    ticket_id=solicitud.ticket_id,
                    placa=solicitud.placa,
                    metodo_pago=solicitud.metodo_pago.value,
                    latencia_ms=latencia_real_ms,
                    umbral_ms=self.slow_threshold_ms,
                    trace_id=trace_id,
                )

            if solicitud.simular_error == "tarjeta_rechazada":
                try:
                    raise PagoRechazadoError(
                        f"Fondos insuficientes para {solicitud.metodo_pago.value} en ticket {solicitud.ticket_id}"
                    )
                except PagoRechazadoError as exc:
                    span_pasarela.set_attribute("error", True)
                    span_pasarela.set_attribute("pago.motivo_rechazo", "fondos_insuficientes")
                    logzai.error(
                        "Pago rechazado por entidad emisora",
                        evento="pago.rechazado",
                        ticket_id=solicitud.ticket_id,
                        placa=solicitud.placa,
                        monto_usd=solicitud.monto_usd,
                        metodo_pago=solicitud.metodo_pago.value,
                        motivo="fondos_insuficientes",
                        latencia_ms=latencia_real_ms,
                        trace_id=trace_id,
                    )
                    raise exc

            if solicitud.simular_error == "excepcion_interna":
                try:
                    raise RuntimeError(
                        "Fallo de comunicacion con el nucleo de conciliacion bancaria"
                    )
                except RuntimeError as exc:
                    span_pasarela.set_attribute("error", True)
                    span_pasarela.set_attribute("error.type", type(exc).__name__)
                    logzai.exception(
                        "Excepcion interna durante autorizacion de pago",
                        evento="pago.excepcion_interna",
                        ticket_id=solicitud.ticket_id,
                        placa=solicitud.placa,
                        monto_usd=solicitud.monto_usd,
                        metodo_pago=solicitud.metodo_pago.value,
                        latencia_ms=latencia_real_ms,
                        trace_id=trace_id,
                    )
                    raise exc

        pago_id = f"PAG-{self._secuencia:04d}"
        self._secuencia += 1
        codigo_autorizacion = f"AUTH-{uuid.uuid4().hex[:8].upper()}"

        comprobante = ComprobantePago(
            pago_id=pago_id,
            ticket_id=solicitud.ticket_id,
            placa=solicitud.placa,
            monto_usd=solicitud.monto_usd,
            metodo_pago=solicitud.metodo_pago,
            estado="aprobado",
            codigo_autorizacion=codigo_autorizacion,
            procesado_en=datetime.now(timezone.utc),
            latencia_ms=latencia_real_ms,
            trace_id=trace_id,
        )
        self.pagos[pago_id] = comprobante

        logzai.info(
            "Cobro procesado exitosamente",
            evento="pago.aprobado",
            pago_id=pago_id,
            ticket_id=solicitud.ticket_id,
            placa=solicitud.placa,
            monto_usd=solicitud.monto_usd,
            metodo_pago=solicitud.metodo_pago.value,
            codigo_autorizacion=codigo_autorizacion,
            latencia_ms=latencia_real_ms,
            trace_id=trace_id,
        )
        return comprobante

    def listar_pagos(self) -> List[ComprobantePago]:
        return list(self.pagos.values())

    def obtener_pago(self, pago_id: str) -> ComprobantePago:
        pago = self.pagos.get(pago_id)
        if not pago:
            raise PagoNoEncontradoError(f"Comprobante {pago_id} no encontrado")
        return pago
