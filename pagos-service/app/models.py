"""Modelos Pydantic para transacciones de cobro de estacionamiento."""

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class MetodoPago(str, Enum):
    TARJETA = "tarjeta"
    EFECTIVO = "efectivo"
    BILLETERA_DIGITAL = "billetera_digital"


class SolicitudPagoRequest(BaseModel):
    ticket_id: str = Field(..., min_length=4, examples=["TKT-0001"])
    placa: str = Field(..., min_length=5, max_length=12, examples=["PBC-4821"])
    monto_usd: float = Field(..., gt=0, examples=[5.0])
    metodo_pago: MetodoPago = Field(default=MetodoPago.TARJETA)
    simular_latencia_ms: int = Field(default=0, ge=0, le=15000)
    simular_error: Optional[str] = Field(default=None)


class ComprobantePago(BaseModel):
    pago_id: str
    ticket_id: str
    placa: str
    monto_usd: float
    metodo_pago: MetodoPago
    estado: str
    codigo_autorizacion: str
    procesado_en: datetime
    latencia_ms: float
    trace_id: str
